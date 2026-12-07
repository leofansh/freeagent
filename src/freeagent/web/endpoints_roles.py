"""端点实现：角色（脉络）的 Web 写入口。

为什么单独一个文件：``endpoints_write.py`` 守着事务写侧，角色是另一类
组织结构数据；且 ``endpoints_read.py`` 已顶到 250 行上限
（``TestWebPackageStaysSmall`` 守着）。

与 CLI 同一条纪律：合法性判定全在服务层（:class:`RoleService`），Web 只把
用户动作翻译成调用，不查表、不另建一套规则（12.1.1「一份能力一份实现」）。
删除 / 合并是结构性重定向，端点要求 ``confirmed`` 真布尔兜底 —— 前端二次
确认之外的第二道防线，与批量硬删事务同一条口径。
"""

from __future__ import annotations

from ..app import App
from ..domain import FreeAgentError
from . import serialize
from .endpoints_read import role_names

__all__ = [
    "role_create", "role_update", "role_silence",
    "role_delete", "role_merge",
]


def _clean(text: object) -> str | None:
    if text is None:
        return None
    value = str(text).strip()
    return value or None


def _resolve(app: App, role_id: str):
    role_id = str(role_id or "").strip()
    if not role_id:
        raise FreeAgentError("要指定一条脉络")
    for r in app.roles.list_roles(include_inactive=True, include_merged=True):
        if r.id == role_id or r.id.startswith(role_id) or r.name == role_id:
            return r
    raise FreeAgentError(f"找不到脉络：{role_id}")


def _payload(app: App, role) -> dict:
    listed = app.roles.list_roles(include_merged=True)
    return serialize.role_payload(role, role_names(app))


def role_create(app: App, payload: dict) -> dict:
    """新建一条脉络。名字必填；备注 / 完成标准 / 图标 / 颜色可空。"""
    name = _clean(payload.get("name"))
    if not name:
        raise FreeAgentError("脉络名不能为空")
    note = _clean(payload.get("note"))
    dod = _clean(payload.get("default_definition_of_done"))
    icon = _clean(payload.get("icon"))
    color = _clean(payload.get("color"))
    role = app.roles.create(name, note=note, default_definition_of_done=dod,
                            icon=icon, color=color)
    return {"ok": True, "role": _payload(app, role)}


def role_update(app: App, payload: dict) -> dict:
    """改名 / 备注 / 完成标准 / 图标颜色。只更新载荷里出现的字段。"""
    role = _resolve(app, payload.get("id"))
    if "name" in payload:
        name = _clean(payload.get("name"))
        if not name:
            raise FreeAgentError("脉络名不能为空")
        role = app.roles.rename(role.id, name)
    if "note" in payload:
        role = app.roles.set_note(role.id, _clean(payload.get("note")))
    if "default_definition_of_done" in payload:
        role = app.roles.set_default_definition_of_done(
            role.id, _clean(payload.get("default_definition_of_done")))
    if "icon" in payload or "color" in payload:
        role = app.roles.set_appearance(
            role.id, _clean(payload.get("icon")), _clean(payload.get("color")))
    return {"ok": True, "role": _payload(app, role)}


def role_silence(app: App, payload: dict) -> dict:
    """静置 / 恢复活跃。``active`` 为真=恢复活跃，假=静置（数据保留）。"""
    role = _resolve(app, payload.get("id"))
    active = bool(payload.get("active"))
    role = app.roles.set_active(role.id, active)
    return {"ok": True, "role": _payload(app, role)}


def role_delete(app: App, payload: dict) -> dict:
    """删除空脉络。有事务时服务层拒删并提示改走合并；``confirmed`` 兜底。"""
    if payload.get("confirmed") is not True:
        raise FreeAgentError("缺少 confirmed 标记，已拒绝删除")
    role = _resolve(app, payload.get("id"))
    app.roles.delete(role.id)
    return {"ok": True, "deleted": role.id}


def role_merge(app: App, payload: dict) -> dict:
    """把源脉络合并进目标脉络（原子重定向，历史可回看）。``confirmed`` 兜底。"""
    if payload.get("confirmed") is not True:
        raise FreeAgentError("缺少 confirmed 标记，已拒绝合并")
    source = _resolve(app, payload.get("source_id"))
    target = _resolve(app, payload.get("target_id"))
    report = app.roles.merge(source.id, target.id)
    return {
        "ok": True,
        "source": report.source_name,
        "target": report.target_name,
        "moved": list(report.moved_tasks),
    }
