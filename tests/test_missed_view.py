# -*- coding: utf-8 -*-
"""「有什么漏了的吗」：报过了点还没动的（V1.375）。

探针里这句被答成「今天到点还没提醒过什么」—— 它答的是**提醒那张账**
（`reminder_fired`），而用户问的是**排期**：有没有到了该做的时候还没动
的、有没有从前面顺延下来的。答错题比不答更坏：用户听到的是「没漏」。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 16, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date | None, due: datetime | None = None) -> str:
    task = app.tasks.create(title, [_role(app)])
    if day is not None:
        app.tasks.schedule(task.id, day)
    if due is not None:
        app.tasks.set_reminder_time(task.id, due)
    return task.id


class TestItAnswersTheSchedulingQuestion:
    def test_a_task_whose_time_has_passed_is_reported(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            _task(
                app,
                "看日报",
                date(2026, 12, 15),
                datetime(2026, 12, 15, 10, 0),
            )
            reply = app.chat.respond("有什么漏了的吗")
            assert "看日报" in reply.text
        finally:
            app.close()

    def test_it_is_not_the_reminder_ledger(self, tmp_path: Path) -> None:
        """不许再说「今天到点还没提醒过什么」—— 那句话回答的是别的问题。"""
        app = _build(tmp_path / "b.db")
        try:
            _task(
                app,
                "看日报",
                date(2026, 12, 15),
                datetime(2026, 12, 15, 10, 0),
            )
            reply = app.chat.respond("有什么漏了的吗")
            assert "还没提醒过" not in reply.text
        finally:
            app.close()

    def test_a_clean_day_says_what_it_checked(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            _task(app, "对预算", date(2026, 12, 15), datetime(2026, 12, 15, 18, 0))
            reply = app.chat.respond("有什么漏了的吗")
            assert reply.kind == ChatReplyKind.ANSWER
            assert "没有漏" in reply.text
            assert "还没过点" in reply.text
        finally:
            app.close()

    def test_a_question_about_reminders_still_goes_to_the_ledger(
        self, tmp_path: Path
    ) -> None:
        """「提醒漏了吗」问的是那张账 —— 别被这道新闸抢走。"""
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("今天有提醒漏了吗")
            assert "还没提醒过" in reply.text
        finally:
            app.close()