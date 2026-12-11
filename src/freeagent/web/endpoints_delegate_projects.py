"""委派白名单：只读查询（GET）与**授权动作**（POST）。设计文档 12.7.1。

## 读与写为什么不一样

查是纯观测、零风险；授权不是。所以两条长得不一样——否则「点一下刷新列表」
和「点一下授予权限」就分不清。

## 授权必须显式（安全硬约束）

**列表里出现一个项目 ≠ 授予权限。** 否则「在 OpenCode 里加一个项目」等于
「悄悄授权 FreeAgent 去改它」，这种授权不可审计。路径取自 OpenCode（不让手
抄绝对路径），但写进白名单必须按一下。

## 为什么只走 POST

浏览器预取、爬虫、`<img src>` 都会自动发 GET，能改权限的操作不能挂这种方法上。

## 三源并集（12.7.1.1）

候选三源：OpenCode 注册表、白名单里注册表不知道的（手加的/已删的）、可授权根
点选。只给第一个的话，手加的白名单行只是一行文字——看得见、撤不掉。每行带
``source``，三种来源都有同一个撤销/允许按钮。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..app import App
from ..config import load_config, save_config
from ..domain import FreeAgentError
from ..services import engine_host
from ..services.delegate_browse import pick_from_body
from ..services.opencode_projects import _basename, list_projects, resolve
from .endpoints_feishu import state_home_for

__all__ = ["delegate_projects", "delegate_projects_save"]


def delegate_projects(app: App) -> dict[str, Any]:
    """可委派项目清单 = OpenCode 项目 ∩ 已授权路径。每行带 ``allowed``。"""
    projects = list_projects()
    # 归一化后比：配置写 D:/x/y，OpenCode 可能写 D:\\x\\y 或带尾斜杠。
    cfg = load_config(state_home_for(app))
    allowed = {
        str(p).replace("\\", "/").rstrip("/").casefold()
        for p in cfg.delegate_projects
    }

    items = [
        {
            "name": p.display, "key": p.key, "path": p.worktree,
            "allowed": p.worktree.replace("\\", "/").rstrip("/").casefold() in allowed,
            "source": "opencode",
        }
        for p in projects
    ]

    # 白名单里 OpenCode 不知道的行：进 items 才有撤销按钮（12.7.1.1）。
    registry = {_norm(p.worktree) for p in projects}
    for path in cfg.delegate_projects:
        if _norm(path) in registry:
            continue
        disp = path.replace("\\", "/").rstrip("/")
        name = _basename(path) or disp
        items.append({"name": name, "key": name.casefold(), "path": disp,
                      "allowed": True, "source": "whitelist"})

    return {
        "kind": "delegate_projects",
        "items": items,
        "opencode_found": bool(projects),
        # 回显归一化后的路径，不回写原样：同一项两种写法不能显示成两条。
        "whitelist": sorted(
            p.replace("\\", "/").rstrip("/") for p in cfg.delegate_projects),
        "browse_roots": [
            p.replace("\\", "/").rstrip("/") for p in cfg.delegate_browse_roots],
    }


def _norm(path: str) -> str:
    """比对用归一化：统一斜杠、去尾斜杠、转小写。"""
    return path.replace("\\", "/").rstrip("/").casefold()


def _canon(path: str) -> str:
    """写入前归一化，与 ``load_config`` 同规则；读→写幂等，连续保存不产生 diff。"""
    return str(Path(path).expanduser())


def _add(cfg, path: str):
    """加一个路径。已在白名单里就返回 False，不重复写。"""
    if any(_norm(p) == _norm(path) for p in cfg.delegate_projects):
        return cfg, False
    return replace(
        cfg,
        delegate_projects=tuple(cfg.delegate_projects) + (_canon(path),),
    ), True


def _revoke(cfg, name: str, projects):
    """撤销授权，返回 ``(新配置, 是否真删掉)``。

    先按精确路径短路（白名单行按名字解析会落到 basename 兜底，同名兄弟会删
    错）；再按名字解析成路径比；解析不到按目录名兜底，清掉项目已删的死配置。
    """
    before = cfg.delegate_projects
    if any(_norm(p) == _norm(name) for p in before):
        kept = tuple(p for p in before if _norm(p) != _norm(name))
        return replace(cfg, delegate_projects=kept), len(kept) != len(before)
    hit = resolve(name, projects)
    if hit is not None:
        path_key = _norm(hit.worktree)
        kept = tuple(p for p in before if _norm(p) != path_key)
    else:
        target = _norm(name)
        kept = tuple(p for p in before if _norm(_basename(p)) != target)
    return replace(cfg, delegate_projects=kept), len(kept) != len(before)


def delegate_projects_save(app: App, body: dict[str, Any]) -> dict[str, Any]:
    """授权 / 撤销一个项目，返回保存后的完整列表（省掉界面二次请求）。"""
    unknown = sorted(set(body) - {"allow", "revoke", "allow_pick", "allow_path"})
    if unknown:
        raise FreeAgentError(
            f"不认识这些字段：{', '.join(unknown)}。"
            "只支持 allow / revoke / allow_pick / allow_path。"
        )

    allow = body.get("allow")
    revoke = body.get("revoke")
    pick = body.get("allow_pick")
    allow_path = body.get("allow_path")
    # 四个动作互斥且恰好给一个；空值不算「给了」。
    if sum(1 for v in (allow, revoke, pick, allow_path) if v) > 1:
        raise FreeAgentError(
            "一次只能改一个项目（allow / revoke / allow_pick / allow_path 只能给一个）"
        )
    if not (allow or revoke or pick or allow_path):
        raise FreeAgentError(
            "要给出 allow（项目名）、revoke（项目名或路径）、"
            "allow_pick（{root, path}）或 allow_path（绝对目录）"
        )

    home = state_home_for(app)
    cfg = load_config(home)

    if pick:
        # 载荷与路径校验都在 services.delegate_browse，这里只做接线。
        target = pick_from_body(cfg.delegate_browse_roots, pick)
        cfg, changed = _add(cfg, target)
        if not changed:
            raise FreeAgentError(f"{target} 已经在白名单里了")
        save_config(cfg, home)
    elif allow_path:
        # 档案有、注册表没有的目录：按绝对路径显式授权。
        # 目录校验与派发同一份 resolve_workdir（绝对 / 存在 / 是目录）。
        if not isinstance(allow_path, str):
            raise FreeAgentError("allow_path 必须是绝对目录字符串")
        try:
            target = engine_host.resolve_workdir(allow_path)
        except ValueError as exc:
            raise FreeAgentError(str(exc)) from exc
        cfg, changed = _add(cfg, target)
        if not changed:
            raise FreeAgentError(f"{target} 已经在白名单里了")
        save_config(cfg, home)
    elif allow:
        if not isinstance(allow, str):
            raise FreeAgentError("allow 必须是项目名字符串")
        hit = resolve(allow, list_projects())
        if hit is None:
            # 名字不认识时列出可用的，不让用户猜能填什么。
            names = "、".join(p.display for p in list_projects()) or "（一个都没有）"
            raise FreeAgentError(f"不认识项目 {allow!r}。可用的是：{names}")
        cfg, changed = _add(cfg, hit.worktree)
        if not changed:
            raise FreeAgentError(f"{hit.display} 已经在白名单里了")
        save_config(cfg, home)
    else:
        if not isinstance(revoke, str):
            raise FreeAgentError("revoke 必须是项目名字符串")
        cfg, removed = _revoke(cfg, revoke, list_projects())
        if not removed:
            raise FreeAgentError(f"{revoke} 不在白名单里，没什么可撤")
        save_config(cfg, home)

    # 授权 / 撤销后当场重建运行时能力视图：路由每次读 chat._capabilities
    # 的当前对象，不重建要等重启才认。
    from ..app import _capability_view

    chat = getattr(app, "chat", None)
    if chat is not None:
        chat._capabilities = _capability_view(cfg)

    return delegate_projects(app)
