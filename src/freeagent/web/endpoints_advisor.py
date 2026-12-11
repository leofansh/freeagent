"""端点实现：综合参谋聚合（P2.1 / V1.258）。

为什么单独一个文件：``endpoints_read.py`` 已顶到 250 行上限
（``TestWebPackageStaysSmall`` 守着），而参谋是跨今日 / 等候承诺逾期 / 本周回顾
的只读聚合 —— 一个端点、一个关注点，与 ``endpoints_model.py`` 同族。

**不做的事**：这里不重新发明任何聚合规则。分组、先后顺序、空库判定全部委托
给 :mod:`advisor` 服务层，web 层只取数 + 拼形状（12.1.1「一份能力一份实现」）。
"""

from __future__ import annotations

from ..app import App
from . import serialize_advisor

__all__ = ["advisor"]


def advisor(app: App) -> dict:
    """``GET /api/advisor`` —— 综合参谋（先看 / 风险面 + 本周回顾计数），只读。

    复用 :class:`~freeagent.services.advisor.AdvisorService`，不新写聚合逻辑；
    空库返回空骨架 + ``empty`` 标记，前端据此说「信息不够」，不补一段参谋。
    """
    return serialize_advisor.advisor_payload(app.advisor.report())
