"""学习单元的写路由（P1 / V1.203）。

为什么单独一个文件：``routes_write.py`` 贴着 250 行体积守卫。这里只有一条
路径（``/api/learning/<id>/review``），语义与「改事务状态」「改归属」都不同
—— 它是「记一次抽测结果」。POST-only：记结果不能挂 GET。

端点实现见 :mod:`endpoints_learning`；``pass`` 的合法性（``dispatch`` 必须
有 ``evidence``）全在 ``services/learning.py``。
"""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from ..app import App
from . import endpoints_learning

_ReadBody = Callable[..., "dict[str, Any]"]


def route_learning(
    app: App, parts: list[str], read_body: _ReadBody
) -> tuple[int, "dict[str, Any]"] | None:
    """``/api/learning/<id>/review``：记一次抽测结果。"""
    if (
        len(parts) == 4
        and parts[:2] == ["api", "learning"]
        and parts[3] == "review"
    ):
        return HTTPStatus.OK, endpoints_learning.review_item(
            app, parts[2], read_body()
        )
    return None
