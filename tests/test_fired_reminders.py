# -*- coding: utf-8 -*-
"""响过的提醒：开会回来问「刚才提醒我什么」（V1.368）。

``reminder_time`` 会推到下一次、延后行会销账，一条**送达过**的提醒在库面上
几乎不留痕迹 —— 除了 ``reminder_fired`` 那张审计账。而「刚才提醒我什么」
正是老板最常问的一句：他被叫走了，回来只想知道刚才说了什么。

这一刀钉五件事：

* 那句问的是**过去**，不许被「接下来有什么提醒」抢走；
* 答出来的是真账（标题 + 时刻），不是模型编的；
* 响过之后动过没有，要说出来（标完成 / 延后 / 还没动）；
* 今天真没响过就照实说，别拿未来的提醒充数；
* 「再提醒我一次」这种祈使句不许被当成查旧账。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.parse import is_fired_question
from freeagent.services.clock import FrozenClock


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _fired(app: App, title: str, when: datetime) -> str:
    """造一条「到点响过并且确认送达」的提醒，返回 task_id。"""
    task = app.tasks.create(title, [_role(app)], reminder_time=when)
    app.clock.set(when)
    app.reminders.acknowledge(app.reminders.due())
    return task.id


class TestTheSentence:
    def test_it_is_a_question_about_the_past(self) -> None:
        assert is_fired_question("刚才提醒我什么")
        assert is_fired_question("今天提醒过我什么")
        assert is_fired_question("有没有什么提醒我漏了")
        assert is_fired_question("我刚才没看见")

    def test_an_order_is_not_a_question(self) -> None:
        """下单一律不接：这几句是要新设提醒，不是来查旧账。"""
        assert not is_fired_question("十分钟后再提醒我")
        assert not is_fired_question("记得提醒我交表")
        assert not is_fired_question("以后每天早上提醒我")

    def test_next_time_is_not_the_past(self) -> None:
        """「接下来有什么提醒」仍归未来那一路。"""
        assert not is_fired_question("有什么提醒")
        assert not is_fired_question("明天有什么提醒")


class TestTheAnswer:
    def test_it_names_what_fired(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _fired(app, "看日报", datetime(2026, 12, 15, 10, 0))
            app.clock.set(datetime(2026, 12, 15, 10, 12))
            reply = app.chat.respond("刚才提醒我什么")
            assert "看日报" in reply.text, reply.text
            assert "10:00" in reply.text, reply.text
        finally:
            app.close()

    def test_it_says_whether_you_touched_it(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            done_id = _fired(app, "看日报", datetime(2026, 12, 15, 10, 0))
            app.clock.set(datetime(2026, 12, 15, 10, 5))
            app.tasks.complete(done_id)
            app.clock.set(datetime(2026, 12, 15, 10, 12))
            reply = app.chat.respond("刚才提醒我什么")
            assert "已经标完成了" in reply.text, reply.text
        finally:
            app.close()

    def test_it_says_you_pushed_it_later(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _fired(app, "看日报", datetime(2026, 12, 15, 10, 0))
            app.clock.set(datetime(2026, 12, 15, 10, 3))
            app.chat.respond("十分钟后再提醒我看日报")
            app.clock.set(datetime(2026, 12, 15, 10, 12))
            reply = app.chat.respond("刚才提醒我什么")
            assert "延到" in reply.text, reply.text
        finally:
            app.close()

    def test_it_admits_a_quiet_day(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            reply = app.chat.respond("今天提醒过我什么")
            assert "还没提醒过" in reply.text, reply.text
        finally:
            app.close()

    def test_yesterday_stays_yesterday(self, tmp_path: Path) -> None:
        """今天没响、昨天响过：「今天提醒过我什么」不许拿昨天那笔充数。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _fired(app, "看日报", datetime(2026, 12, 14, 10, 0))
            app.clock.set(datetime(2026, 12, 15, 9, 0))
            today = app.chat.respond("刚才提醒我什么")
            assert "看日报" not in today.text, today.text
            yesterday = app.chat.respond("昨天提醒过我什么")
            assert "看日报" in yesterday.text, yesterday.text
        finally:
            app.close()

    def test_it_counts_only_untouched(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _fired(app, "看日报", datetime(2026, 12, 15, 10, 0))
            _fired(app, "跟张总碰头", datetime(2026, 12, 15, 10, 30))
            app.clock.set(datetime(2026, 12, 15, 10, 40))
            reply = app.chat.respond("刚才提醒我什么")
            assert "2 次" in reply.text, reply.text
            assert "2 次还没动" in reply.text, reply.text
            # 最近的那条排在最前：问「刚才」的人先要看到刚才。
            first = reply.text.splitlines()[1]
            assert "跟张总碰头" in first, reply.text
        finally:
            app.close()