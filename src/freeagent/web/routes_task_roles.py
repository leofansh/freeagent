"""事务脉络归属写路由（V1.199）。

为什么单独一个文件：``routes_write.py`` 贴着 250 行体积守卫；归属调整是
「改一条事务挂在哪些脉络下」，与状态迁移白名单语义不同，拆出来主路由表
才读得下去。端点实现见 :mod:`endpoints_task_roles`，合法性判定全在服务层
（``TasksService.set_roles``）。POST-only：改归属不能挂 GET。
"""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from ..app import App
from . import endpoints_task_roles

_ReadBody = Callable[..., "dict[str, Any]"]


def route_task_roles(
    app: App, parts: list[str], read_body: _ReadBody
) -> tuple[int, "dict[str, Any]"] | None:
    """``/api/task/<id>/roles``：改一条事务的脉络归属。"""
    if len(parts) == 4 and parts[:2] == ["api", "task"] and parts[3] == "roles":
        return HTTPStatus.OK, endpoints_task_roles.set_task_roles(
            app, parts[2], read_body()
        )
    return None
