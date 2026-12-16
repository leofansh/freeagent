# -*- coding: utf-8 -*-
"""有交期、却没排进今天的一件，要自己冒出来（V1.403）。

「不漏事」里最贵的一种漏是**有明确交期但今天没排进来**：
「周五前给财务」记在库里，今天这屏只列排今天的，于是它一整天不出现，
到周五才想起来 —— 那时已经晚了。

三条克制：只提一件 / 只看两天以内 / 已经排在今天这屏的不提。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _with_due(app: App, title: str, day: datetime, *, schedule: date | None) -> None:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.set_due_time(task.id, day)
    if schedule is not None:
        app.tasks.schedule(task.id, schedule)


class TestTheDeadlineLands:

    def test_a_deadline_without_a_clock_becomes_the_due_day(self, tmp_path: Path) -> None:
        """「周五前必须给到他」没有钟点，但它有**交期** —— 必须落进 ``due_time``。

        此前它只落成排期，于是「今天该做什么」怎么都看不到它：
        有交期的事不成交期，就是「不漏事」里最贵的那种漏。
        """
        from freeagent.domain import TaskKind
        from freeagent.services.capture import capture_task

        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            got = capture_task(
                "把报价单发给财务，周五前必须给到他",
                kind=TaskKind.ACTION,
                resolve_roles=lambda: (app.roles.create("工作", note="").id,),
                tasks=app.tasks,
                clock=app.clock,
                llm=app.llm,
                lock=app.lock,
            )

            assert got.task.due_time is not None, got
            assert got.task.due_time.date() == date(2026, 12, 18), got.task.due_time
        finally:
            app.close()

    def test_a_day_without_a_deadline_word_is_not_a_due(self, tmp_path: Path) -> None:
        """「周五开会」是那天做，不是那天之前得完。"""
        from freeagent.domain import TaskKind
        from freeagent.services.capture import capture_task

        app = _build(tmp_path / "g.db", datetime(2026, 12, 16, 9, 0))
        try:
            got = capture_task(
                "周五开会讨论预算",
                kind=TaskKind.ACTION,
                resolve_roles=lambda: (app.roles.create("工作", note="").id,),
                tasks=app.tasks,
                clock=app.clock,
                llm=app.llm,
                lock=app.lock,
            )

            assert got.task.due_time is None, got.task.due_time
        finally:
            app.close()


class TestTheOneThatIsDueSoon:

    def test_a_due_tomorrow_appears_even_if_not_scheduled_here(
        self, tmp_path: Path
    ) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "跟张总对预算", datetime(2026, 12, 17, 15, 0), schedule=date(2026, 12, 17))
            _with_due(app, "把报价单发给财务", datetime(2026, 12, 18, 18, 0), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "把报价单发给财务" in text, text
            assert "要交" in text, text
        finally:
            app.close()

    def test_already_on_this_screen_is_not_repeated(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "把报价单发给财务", datetime(2026, 12, 18, 18, 0), schedule=date(2026, 12, 17))

            text = app.chat.respond("今天该做什么").text

            assert "还没排进清单" not in text, text
        finally:
            app.close()

    def test_a_week_away_is_not_urgent(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "跟张总对预算", datetime(2026, 12, 17, 15, 0), schedule=date(2026, 12, 17))
            _with_due(app, "月底对账", datetime(2026, 12, 24, 18, 0), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "月底对账" not in text, text
        finally:
            app.close()

    def test_an_empty_day_still_warns(self, tmp_path: Path) -> None:
        """今天空着，但明天有一件要交 —— 不许只说「今天没事」。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "把报价单发给财务", datetime(2026, 12, 18, 18, 0), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "没有排进来的事务" in text, text
            assert "把报价单发给财务" in text, text
        finally:
            app.close()

    def test_only_one_is_named(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "跟张总对预算", datetime(2026, 12, 17, 15, 0), schedule=date(2026, 12, 17))
            _with_due(app, "把报价单发给财务", datetime(2026, 12, 17, 18, 0), schedule=None)
            _with_due(app, "写周报", datetime(2026, 12, 18, 12, 0), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "把报价单发给财务" in text, text
            assert "写周报" not in text, text
        finally:
            app.close()