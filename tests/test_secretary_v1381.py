# -*- coding: utf-8 -*-
"""一段真实工作日的三处答错题（V1.381）。

全部来自 2026-12-15 的 Web 探针第三批（``tools/probe_secretary_third.py``），
库里两条：明天上午十点跟张总碰头、明天下午两点跟财务对账。

* 「这周还剩几天能安排事」→ 答成清单「这周有 2 件」；
* 「这两天哪件最急」→ 答成「今天没有排进来的事，最急的也要到明天才排上」；
* 「帮我把明天要带的东西准备好」→ 被记成老板自己的一条待办。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

#: 2026-12-15 周二，这周剩到 12-20（周日）。明天 = 12-16。
NOW = datetime(2026, 12, 15, 9, 0)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date | None = None, at: datetime | None = None):
    task = app.tasks.create(title, [_role(app)])
    if day is not None:
        app.tasks.schedule(task.id, day)
    if at is not None:
        app.tasks.set_reminder_time(task.id, at)
    return task


class TestHowManyDaysAreLeft:
    """问「还剩几天能安排」是在问**空间**，不是问里面装着什么。"""

    def test_it_answers_capacity_not_a_list(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        _task(app, "跟张总碰头聊合同", date(2026, 12, 16),
              datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("这周还剩几天能安排事").text

        assert "空" in text
        assert "天是空的" in text or "天天都空着" in text

    def test_counting_still_belongs_to_the_week_list(self, tmp_path: Path) -> None:
        """别修过头：「这周有几件」仍是清单，不该被换成空档。"""
        app = _build(tmp_path / "b.db")
        _task(app, "跟张总碰头聊合同", date(2026, 12, 16))

        text = app.chat.respond("这周有几件").text

        assert "天是空的" not in text


class TestWhatIsMostUrgent:
    """「哪件最急」等的是一件，不是一句「今天没有」。"""

    def test_it_names_one_task_even_when_today_is_empty(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        _task(app, "跟财务对账", date(2026, 12, 16),
              datetime(2026, 12, 16, 14, 0))
        _task(app, "跟张总碰头聊合同", date(2026, 12, 16),
              datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("这两天哪件最急").text

        # 早的那件先动，而且说清是哪天
        assert "跟张总碰头聊合同" in text
        assert "14:00" not in text.split("跟张总")[0]

    def test_empty_library_does_not_invent_one(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        _role(app)
        text = app.chat.respond("哪件最急").text
        assert "跟" not in text.replace("跟我说", "")


class TestDoItRequests:
    """「帮我准备」是让我去做，不是又给老板记一条待办。"""

    def test_it_says_it_cannot_and_offers_a_reminder(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        _role(app)

        reply = app.chat.respond("帮我把明天要带的东西准备好")

        assert "做不了" in reply.text
        assert "提醒" in reply.text
        # 关键：库里不能多出一条「明天要带的东西准备好」
        assert all("要带的东西" not in t.title for t in app.tasks.list_open())

    def test_noting_one_is_still_noting(self, tmp_path: Path) -> None:
        """别修过头：「帮我记一下明天十点开会」是记事，不是让我开会。"""
        app = _build(tmp_path / "f.db")
        _role(app)

        reply = app.chat.respond("帮我记一下明天十点开会")

        # 只要没被那道「做不了」的闸拦下就是对的（跟着会走「放到哪条脉络」）
        assert "做不了" not in reply.text