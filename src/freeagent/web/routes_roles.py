"""角色（脉络）写路由（V1.198）。

为什么单独一个文件：``routes_write.py`` 贴着 250 行体积守卫，角色这一组
新建 / 改名 / 备注 / 完成标准 / 图标颜色 / 静置 / 删除 / 合并是独立的一组
组织结构操作，拆出来主路由表才读得下去。端点实现见 :mod:`endpoints_roles`，
合法性判定全在服务层（:class:`RoleService`）。
"""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from ..app import App
from . import endpoints_roles

_ReadBody = Callable[..., "dict[str, Any]"]


def route_role(
    app: App, parts: list[str], read_body: _ReadBody
) -> tuple[int, "dict[str, Any]"] | None:
    """``/api/roles`` 及其子动作。POST-only：改组织结构的动作不能挂 GET。

    删除 / 合并是结构性重定向，端点要求 ``confirmed`` 真布尔兜底；
    与批量硬删事务同一条口径。
    """
    if parts == ["api", "roles"]:
        return HTTPStatus.CREATED, endpoints_roles.role_create(app, read_body())
    if len(parts) == 3 and parts[:2] == ["api", "roles"]:
        action = parts[2]
        if action == "update":
            return HTTPStatus.OK, endpoints_roles.role_update(app, read_body())
        if action == "silence":
            return HTTPStatus.OK, endpoints_roles.role_silence(app, read_body())
        if action == "delete":
            return HTTPStatus.OK, endpoints_roles.role_delete(app, read_body())
        if action == "merge":
            return HTTPStatus.OK, endpoints_roles.role_merge(app, read_body())
    return None
