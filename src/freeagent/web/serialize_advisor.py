"""综合参谋聚合（P2.1 / V1.258）的 JSON 投影。

与 ``endpoints_advisor.py`` / 服务层 ``advisor`` 同族：web 层只做「取数 +
拼形状」，不重新发明业务规则（12.1.1「一份能力一份实现」）。优先级、取舍、
空库判定全部由 :class:`~freeagent.services.advisor.AdvisorService` 说了算，
这里只把报告翻成前端认的形状。

**不做的事**：不判「违约」、不评效率、不替取舍；空库由服务层返回 ``None``，
投影给空骨架并标 ``empty``，前端据此说「信息不够」，不自己补一段参谋。
"""

from __future__ import annotations

__all__ = ["advisor_payload"]


def _item(item) -> dict:
    return {
        "task_id": item.task_id,
        "id8": item.task_id[:8],
        "title": item.title,
        "source": item.source,
        "fact": item.fact,
        "reason": item.reason,
    }


def advisor_payload(report) -> dict:
    """``GET /api/advisor`` 的只读投影；``report`` 为 ``None`` 即信息不足。"""
    if report is None:
        return {
            "kind": "advisor",
            "empty": True,
            "top": [],
            "watch": [],
            "week": None,
        }
    return {
        "kind": "advisor",
        "empty": False,
        "top": [_item(i) for i in report.top],
        "watch": [_item(i) for i in report.watch],
        "week": {
            "closed": report.week_closed,
            "slips": report.week_slips,
            "next": report.week_next,
            "unscheduled": report.week_unscheduled,
            "waiting": report.week_waiting,
        },
    }
