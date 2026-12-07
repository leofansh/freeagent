"""事务脉络归属写端点（V1.199）。

把一条事务挂在哪些脉络下，从终端 ``/move`` ``/unrole`` 搬进 Web 详情页。
**规则全在服务层**：至少留一个角色、角色存在性、去重都由 ``set_roles`` 判；
这里只做参数清洗与解析，不另建规则。与 CLI 走同一个服务层入口
（12.1.1 一份能力一份实现）。归属变更落一条 ``ROLE_CHANGE`` 记录，历史可回看。
"""

from __future__ import annotations

from ..app import App
from ..domain import FreeAgentError
from .endpoints_read import resolve_task, task_state

__all__ = ["set_task_roles"]


def set_task_roles(app: App, task_id: str, payload: dict) -> dict:
    """改一条事务的脉络归属。请求体 ``{"role_ids": [...]}``。"""
    resolved = resolve_task(app, task_id)
    raw_ids = payload.get("role_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise FreeAgentError("至少要挂一个脉络")
    valid = {r.id for r in app.roles.list_roles(include_merged=True)}
    cleaned: list[str] = []
    for raw in raw_ids:
        rid = str(raw).strip()
        if not rid:
            continue
        if rid not in valid:
            raise FreeAgentError(f"脉络不存在：{rid}")
        if rid not in cleaned:
            cleaned.append(rid)
    if not cleaned:
        raise FreeAgentError("至少要挂一个脉络")
    with app.lock:
        task = app.tasks.set_roles(resolved, cleaned)
    return task_state(app, task)
