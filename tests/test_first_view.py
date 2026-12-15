# -*- coding: utf-8 -*-
"""「我该先做哪件」：顺序来自参谋层（V1.376）。

探针里这句被答成「今天上午十点看日报，就这一件」—— 它只看了今天视图。
而秘书回答「先做哪件」时，第一顺位常常是**我欠出去、已经逾期**的那件；
那条可能排在今天视图很后面，甚至没排期。顺序不该在这里另排一遍。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from freeagent.app import App, build_app
from freeagent.services.advisor import SRC_PROMISE_OVERDUE, AdvisorItem
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 9, 0)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date | None = None) -> str:
    task = app.tasks.create(title, [_role(app)])
    if day is not None:
        app.tasks.schedule(task.id, day)
    return task.id


class TestTheOrder:
    def test_the_advisor_wins_over_today(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            owed = _task(app, "给张总回电话")  # 没排期，只在参谋层里靠前
            _task(app, "看日报", date(2026, 12, 15))
            app.chat._advisor = SimpleNamespace(
                report=lambda: SimpleNamespace(
                    top=(
                        AdvisorItem(
                            task_id=owed,
                            title="给张总回电话",
                            source=SRC_PROMISE_OVERDUE,
                            fact="答应张总两天前回电话",
                        ),
                    ),
                    watch=(),
                )
            )
            reply = app.chat.respond("我该先做哪件")
            assert "给张总回电话" in reply.text
            assert "看日报" not in reply.text
        finally:
            app.close()

    def test_without_an_advisor_it_still_answers(self, tmp_path: Path) -> None:
        """没注入参谋层就给今天第一条 —— 不给「我算不出来」。"""
        app = _build(tmp_path / "b.db")
        try:
            _task(app, "看日报", date(2026, 12, 15))
            app.chat._advisor = None
            reply = app.chat.respond("我该先做哪件")
            assert reply.kind == ChatReplyKind.ANSWER
            assert "看日报" in reply.text
        finally:
            app.close()

    def test_nothing_to_do_is_not_a_guess(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat._advisor = None
            reply = app.chat.respond("我该先做哪件")
            assert reply.kind == ChatReplyKind.ANSWER
            assert "看日报" not in reply.text
        finally:
            app.close()