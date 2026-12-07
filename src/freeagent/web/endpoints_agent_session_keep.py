"""会话归属的两件事（V1.182）：派活前确保有会话、旧轮次的读侧读数。

## 为什么独立成模块

``endpoints_agent_sessions.py`` 与 ``endpoints_agent_workspace.py`` 都贴着
250 行的体积上限（``TestWebPackageStaysSmall`` 守着），而这两件事都同时
被它们用到 —— 放谁那儿都会让另一方反向 import、把一份逻辑复制成两份。

## 边界

这里**不实现**会话的增删改查（那是 ``ChatSessionRepo``），也不判断引擎
能不能用（那是 ``EngineHost``）。它只回答两个问题：
「这一轮该归哪个会话」「这个目录上还有多少没归进会话的旧轮次」。
"""

from __future__ import annotations

import logging
import os
from typing import Any

from ..app import App
from ..services import engine_host
from .endpoints_agent_projects import load_prefs, save_prefs

log = logging.getLogger(__name__)

__all__ = ["ensure_session", "dispatch_session", "loose_for", "same_dir"]


def same_dir(a: str, b: str) -> bool:
    """Windows 大小写不敏感，末尾斜杠也不该把同一目录判成两个。"""
    return (os.path.normcase(os.path.normpath(a))
            == os.path.normcase(os.path.normpath(b)))


def _host(app: App) -> Any:
    # 延迟 import：endpoints_agent 在模块级 import 各端点模块，反着 import
    # 会成环；复用它的懒造实例以保证与派活同一个 EngineHost（一处真源）。
    from .endpoints_agent import _host as agent_host

    return agent_host(app)


def loose_for(app: App, directory: str) -> dict[str, Any]:
    """这个目录上「没有会话归属」的轮次读数（V1.182）。

    读侧兜底，不改历史：左栏拿它合成一条「没归进会话的旧委派」，免得人
    明明刚派过活、界面却说「这个项目还没有会话」。读不到报
    ``readable=False`` + 原因 —— **不报 0**：0 是「确实没有」，与读不到是
    两件事（V1.179 账三态同一条纪律）。
    """
    if not directory:
        return {"readable": False, "reason": "还没有工作目录", "count": 0, "last": ""}
    repo = getattr(app, "turn_repo", None)
    if repo is None:
        return {"readable": False, "reason": "没有轮次表", "count": 0, "last": ""}
    try:
        count, last = repo.loose_by_directory(directory)
    except Exception as exc:  # noqa: BLE001 - 读不到要说原因，不拿 0 冒充
        return {"readable": False, "reason": f"旧轮次读不到：{exc}",
                "count": 0, "last": ""}
    return {"readable": True, "reason": "", "count": count, "last": last}


def ensure_session(
    app: App, *, directory: str, mode: str = "", model: str = "",
    agent: str = "", variant: str = "", title: str = "",
) -> str:
    """确保这个目录上有一条可用会话（V1.182）；建不出来返回空串。

    ## 为什么补这一层

    会话行只由「＋ 新建会话」与历史迁移创建。人直接派活时压根没有会话，
    ``turn.session_id`` 记空串，左栏按会话表列就什么也没有 —— 活干了、
    产物有了、左边却说「还没有会话」。V1.176 只写了「派活时把轮次关联
    当前 session_id」，漏掉了「当前还没有会话时先开一条」。

    ## 已有会话就复用，绝不新建

    人正在这条对话里聊，这一次派活当然归它；为派活另建会话等于把人的
    上下文换掉（lens L3：会话归属只有一个写入口）。

    ## 引擎起不来时不建

    起引擎失败只说明「这一轮大概率失败」，而失败原因由那一轮自己写进
    卡片（``agent_start`` 的既有纪律：可用性不在路由层预判，否则同一件
    事说两遍、还会说错）。这里失败就不建会话、返回空串，派活照原路走。
    """
    directory = str(directory or "").strip()
    if not directory:
        return ""
    try:
        resolved = engine_host.resolve_workdir(directory)
    except ValueError:
        return ""
    repo = getattr(app, "chat_session_repo", None)
    if repo is None:
        return ""
    sid = str(load_prefs(app).get("session_id") or "").strip()
    if sid:
        row = repo.get(sid)
        if row is not None and same_dir(str(row["directory"]), resolved):
            # 服务没起来也允许切（只记 id，ensure 起服务时绑定）——同 switch_session。
            try:
                _host(app).switch_session(sid)
            except Exception as exc:  # noqa: BLE001 - 归属补不上不阻断这一轮
                log.warning("【会话】切回既有会话失败：%s", exc)
            return sid
    try:
        host = _host(app)
        host.ensure(
            directory=resolved, mode=mode or engine_host.ENGINE_ASK,
            model=str(model or "").strip(), agent=str(agent or "").strip(),
            variant=str(variant or "").strip(),
        )
        new_sid = host.new_session()
    except Exception as exc:  # noqa: BLE001 - 见 docstring：不替引擎下结论
        log.warning("【会话】派活前建会话失败（这一轮仍照原路派）：%s", exc)
        return ""
    repo.ensure(
        session_id=new_sid, directory=resolved,
        title=str(title or "").strip() or "新会话", now=app.clock.now(),
    )
    # 全量覆盖写：必须先 load 再 update（V1.174：单字段写入不许冲掉别的键）。
    prefs = load_prefs(app)
    prefs.update({"session_id": new_sid})
    save_prefs(app, prefs)
    return new_sid


def dispatch_session(
    app: App, *, directory: str, given: str, mode: str = "", model: str = "",
    agent: str = "", variant: str = "", title: str = "",
) -> str:
    """派活入口用：调用方给了会话就照用，没给就确保一条（V1.182）。"""
    given = str(given or "").strip()
    if given:
        return given
    return ensure_session(
        app, directory=directory, mode=mode, model=model,
        agent=agent, variant=variant, title=title,
    )
