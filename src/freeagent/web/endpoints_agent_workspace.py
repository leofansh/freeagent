"""派活端点：工作目录与「一次开一轮」（设计文档 21.4 / V1.114）。

目录列举与开一轮归这里；状态 / 答卡 / 停止在 ``endpoints_agent``；项目档案归
``endpoints_agent_projects``，这里只复用其仓储与偏好助手，不重复建档逻辑。
"""

from __future__ import annotations

import os
import pathlib
import string
import sys
from typing import Any

from ..app import App
from ..domain import FreeAgentError
from ..services import (
    agent_router, agent_turn, engine_host, oc_selection, workbench_context,
)
from ..services.delegate import check_project_allowed
from .endpoints_feishu import state_home_for
from .endpoints_agent_projects import (
    _leaf_name,
    _project_repo,
    agent_project_delete,
    agent_project_recent,
    agent_project_save,
    agent_project_select,
    agent_project_update,
    agent_projects,
    load_prefs,
    save_prefs,
)

__all__ = ["agent_dirs", "agent_start", "load_prefs", "save_prefs",
           "agent_projects", "agent_project_save", "agent_project_select",
           "agent_project_update", "agent_project_delete"]

#: 目录列表最多返回多少项。不设上限时，一个 ``node_modules`` 就能把一次
#: GET 拖成几秒 —— 而人只需要知道「往下该点哪个」。
_MAX_DIRS = 300
#: Windows 文件属性：重解析点（junction / 符号链接 / 挂载点）。
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

def _is_reparse(path: pathlib.Path) -> bool:
    # junction/符号链接不列：家目录遗留壳目录指向别处或空壳，还会把授权边界
    # 引到软链身后；读不到属性按「不列」处理，fail-closed。
    try:
        if path.is_symlink():
            return True
        return sys.platform == "win32" and bool(
            os.stat(path, follow_symlinks=False).st_file_attributes
            & _FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def _available_roots() -> list[str]:
    """浏览起点根：Windows 枚存在的盘符，其它平台就 ``/``。枚举不是放行依据。"""
    if sys.platform == "win32":
        return [f"{letter}:\\" for letter in string.ascii_uppercase
                if pathlib.Path(f"{letter}:\\").is_dir()]
    return ["/"]


def _quick_places(home: pathlib.Path) -> list[dict[str, str]]:
    """家目录与常见个人目录：只收真实存在的；这是快捷入口，不是白名单。"""
    candidates = [
        ("家目录", home),
        ("桌面", home / "Desktop"),
        ("下载", home / "Downloads"),
        ("文档", home / "Documents"),
    ]
    return [{"label": label, "path": str(path)}
            for label, path in candidates if path.is_dir()]


def agent_dirs(app: App, q: dict[str, list[str]]) -> dict[str, Any]:
    """``GET /api/agent/dirs?path=`` 列出某目录下的子目录（只一层、不读内容）。"""
    raw = (q.get("path") or [""])[0].strip()
    if not raw:
        raw = str(load_prefs(app).get("directory") or pathlib.Path.home())
    try:
        resolved = engine_host.resolve_workdir(raw)
    except ValueError as exc:
        raise FreeAgentError(str(exc)) from exc
    path = pathlib.Path(resolved)
    try:
        entries = [de.name for de in os.scandir(path)
                   if de.is_dir(follow_symlinks=False)
                   and not _is_reparse(pathlib.Path(de.path))]
    except OSError as exc:
        raise FreeAgentError(f"读不出这个目录：{path}（{exc}）") from exc
    # 普通目录在前、点目录在后；组内大小写不敏感 —— 找常用目录不必先翻过一堆隐藏项。
    entries.sort(key=lambda n: (n.startswith("."), n.lower()))
    truncated = len(entries) > _MAX_DIRS
    return {
        "kind": "agent_dirs",
        "path": str(path),
        "parent": "" if path.parent == path else str(path.parent),
        "items": entries[:_MAX_DIRS],
        "truncated": truncated,
        "total": len(entries),
        "drives": _available_roots(),
        "places": _quick_places(pathlib.Path.home()),
        "recent": agent_project_recent(app),
    }


def _selected_project_note(app: App, resolved: str) -> str:
    """选中项目的备注（只读）；仓储缺席 / 档案已删返回空串，不挡这一轮。"""
    repo = getattr(app, "project_repo", None)
    if repo is None:
        return ""
    try:
        prefs = load_prefs(app)
        project_id = str(prefs.get("project_id") or "").strip()
        row = repo.get(project_id) if project_id else None
        if row is None:
            row = repo.find_by_directory(resolved)
        note = str((row or {}).get("note") or "").strip()
    except Exception:  # noqa: BLE001 - 档案读失败不挡这一轮，备注本来就是附加项
        return ""
    return " ".join(note.split())


def _context_for(app: App, text: str, *, inject: bool,
                 project_note: str = "") -> tuple[str, str]:
    """这一轮要带的背景（21.5 / V1.115）。**读不出来就不带，但说出来。**

    ``inject=False`` 时返回一句「你关掉了」的说明 —— 不是空串：空串会被
    显示成「这一版还没有这个能力」，而那是两件事。
    """
    if not inject:
        return "", "你关掉了上下文注入 —— 只带了你那句话"
    try:
        brief = workbench_context.build_context(
            app, text, project_note=project_note)
    except Exception as exc:  # noqa: BLE001 - 注入失败不该让一轮发不出去
        return "", f"上下文没读成（{exc}）—— 这一轮只带了你那句话"
    return brief.text, brief.note


def agent_start(app: App, body: dict[str, Any], turns: Any) -> dict[str, Any]:
    """``POST /api/agent/start`` —— 先判一次，再（可能）开一轮。

    ``turns`` 由 :mod:`endpoints_agent` 传进来（同一条懒建的服务实例）。
    """
    text = str(body.get("text") or "").strip()
    directory = str(body.get("directory") or "").strip()
    mode = str(body.get("mode") or engine_host.ENGINE_ASK).strip()
    force = bool(body.get("force"))
    # 会话归属（V1.176/V1.182）：前端带了就照用，否则沿用工偏好里选中的那个。
    session_id = str(body.get("session_id") or load_prefs(app).get("session_id") or "").strip()
    # 模型 / 工作模式 / 推理档：前端没带就回退**选择文件**（V1.184）——
    # 那是飞书、执行器、对话页输入栏共用的同一份；workbench.json 从来不是它的真源。
    sel = oc_selection.load_selection(state_home_for(app))
    model, agent, variant = (str(body.get(k) or getattr(sel, k, "") or "").strip()
                             for k in ("model", "agent", "variant"))
    if not text:
        raise FreeAgentError("一句话都没说")
    if not directory:
        raise FreeAgentError("先选工作目录 —— 没有目录就不知道该在哪儿动手")
    if mode not in (engine_host.ENGINE_ASK, engine_host.ENGINE_AUTO_DIR):
        raise FreeAgentError(f"不认识的授权档：{mode!r}")
    # 目录在起线程之前就挡住：坏目录先落库、再起一轮后台失败，人只会看到一张
    # 失败的卡，却不知道是自己路径写错了。校验口径与宿主 ``ensure`` 同一份。
    try:
        resolved = engine_host.resolve_workdir(directory)
    except ValueError as exc:
        raise FreeAgentError(str(exc)) from exc

    # 准入硬闸（V1.254）：与 /delegate 同一份 check_project_allowed；未授权目录
    # 在起线程前拒，不进线程、不落库。策略取运行时 app.config，与 CLI/飞书同源。
    check_project_allowed(app.config.delegate_policy(), resolved)

    # 可用性在这里**不判**：路由只回答「要不要」；引擎起不来会在那一轮留下原因，
    # 预判一次等于同一件事说两遍、还会说错（装没装、登没登录）。
    decision = agent_router.decide(text, directory=resolved, engine_available=True)
    if not decision.needs_engine and not force:
        return {
            "kind": "agent_decision",
            "routed": False,
            "decision": {
                "needs_engine": False,
                "reason": decision.reason,
                "hits": list(decision.hits),
                "brief": decision.brief,
            },
            "turn": None,
        }

    project_note = _selected_project_note(app, resolved)
    context, context_note = _context_for(
        app, decision.brief, inject=body.get("inject", True) is not False,
        project_note=project_note,
    )
    # 会话归属（V1.182）：真派活时当前目录还没会话就先开一条，已有则复用。
    from .endpoints_agent_session_keep import dispatch_session
    session_id = dispatch_session(app, directory=resolved, given=session_id, mode=mode,
        model=model, agent=agent, variant=variant, title=decision.brief[:20])
    try:
        view = turns.start(
            text=decision.brief, directory=resolved, mode=mode,
            model=model, agent=agent, variant=variant,
            context=context, context_note=context_note,
            session_id=session_id,
        )
    except ValueError as exc:
        raise FreeAgentError(str(exc)) from exc

    # 选用即建档（V1.124）：这个目录第一次被选用就登记成项目，名取末段；
    # 已有档案则只刷新最近使用。备注不在这一步填 —— 建档时人通常还没想好。
    repo = _project_repo(app)
    project_id = ""
    if repo is not None:
        row = repo.register(
            directory=resolved, name=_leaf_name(resolved), note="",
            now=app.clock.now(),
        )
        project_id = str(row["id"])
    # 只写目录 / 授权档 / 会话：模型三项归选择文件（V1.184）—— 以前这里按 body
    # 写回 workbench.json，等于每次派活都把界面上选的模型抹成空。
    save_prefs(app, {
        "directory": resolved, "project_id": project_id, "mode": mode,
        "session_id": session_id,
    })
    # 延迟 import：``endpoints_agent`` 在模块级 import 本模块（派发表要用
    # ``agent_start``），顶层再反着 import 会成环。
    from .endpoints_agent import turn_dict

    reason = decision.reason if not force else (
        "你强制交给了引擎（规则本来判：" + decision.reason + "）")
    return {
        "kind": "agent_decision",
        "routed": True,
        "decision": {
            "needs_engine": True,
            "reason": reason,
            "hits": list(decision.hits),
            "brief": decision.brief,
        },
        # 这一轮归属的会话（V1.182）：前端要当场换 key 把这段对话搬过去，
        # 否则消息落在「没有会话」的基座 key 上，刷新后 boot 见到库里有
        # 会话就不再迁移 —— 那段话等于丢了。
        "session_id": session_id,
        "turn": turn_dict(view),
    }
