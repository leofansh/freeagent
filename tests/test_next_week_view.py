# -*- coding: utf-8 -*-
"""「下周」是另一段日子（V1.377）。

## 为什么值得写

探针里问「下周有什么安排」，回的是**这周**的清单 —— 屏幕上一点迹象都
没有，读起来完全正常。这类错法比答不出更坏：用户会照着一份错的清单
安排下周。所以断言按「范围」写：下周的事必须在，这周的事不许混进来。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import SCOPES, VIEW_PHRASE, TurnPlan

#: 2026-12-15 是周二。下周 = 12-21（周一）~ 12-27（周日）。
NOW = datetime(2026, 12, 15, 9, 0)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date) -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    return task.id


def test_next_week_words_give_next_week(tmp_path: Path) -> None:
    app = _build(tmp_path / "agent.db")
    _task(app, "本周的复盘", date(2026, 12, 17))
    _task(app, "下周的报价单", date(2026, 12, 22))

    reply = app.chat.respond("下周有什么安排")

    assert "下周" in reply.text
    assert "下周的报价单" in reply.text
    # 这周那件不许混进来 —— 混进来就是「范围错了但读着通顺」。
    assert "本周的复盘" not in reply.text


def test_next_week_is_monday_to_sunday(tmp_path: Path) -> None:
    """下周是那个周一到周日，不是「今天起第 8 天往后数七天」。"""
    app = _build(tmp_path / "agent.db")
    _task(app, "周一一早对账", date(2026, 12, 21))
    _task(app, "周日晚上复盘", date(2026, 12, 27))

    reply = app.chat.respond("下周有什么安排")

    assert "周一一早对账" in reply.text
    assert "周日晚上复盘" in reply.text


def test_next_week_empty_says_so(tmp_path: Path) -> None:
    app = _build(tmp_path / "agent.db")
    text = app.chat.respond("下周有什么安排").text
    assert "下周" in text
    assert "还没排" in text


def test_reschedule_is_not_a_week_view(tmp_path: Path) -> None:
    """「下周三交周报那件改到周五」里有「下周」，但那是改期，不是要一屏清单。"""
    app = _build(tmp_path / "agent.db")
    _task(app, "交销售周报", date(2026, 12, 23))

    text = app.chat.respond("下周三交周报那件改到周五").text

    assert "有 1 件：" not in text


def test_scope_and_phrase_are_registered() -> None:
    assert "next_week" in SCOPES
    assert "next_week" in VIEW_PHRASE


def test_an_unscheduled_next_week_task_is_mentioned(tmp_path: Path) -> None:
    """「下周约李总吃饭」没排日子，但它名字里就是下周（V1.377 实测）。

    只提一句，不替用户定日子 —— 替人拍日子与「猜」是同一种错。
    """
    app = _build(tmp_path / "agent.db")
    app.tasks.create("下周约李总吃饭", [_role(app)])

    reply = app.chat.respond("下周有什么安排")

    assert "下周约李总吃饭" in reply.text
    assert "还没定日子" in reply.text


def test_the_plan_maps_back_to_a_name_the_server_knows() -> None:
    plan = TurnPlan(verb="show", scope="next_week")
    assert plan.move == "next_week"