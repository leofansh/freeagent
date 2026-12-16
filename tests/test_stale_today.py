# -*- coding: utf-8 -*-
"""今天这一屏要说「哪件挂了好几天」（V1.400）。

秘书与列表机的分水岭不在排序，在**记性**：老板看到一行「最久的那件
「报价单」从上周三就挂着了，5 天没动」，才知道自己漏了它。排序分数
他从来不看。

三条克制：

* 只提一件（最久的），多提就变成催命；
* 只提 ≥3 天的（两天以内还在正常节奏里）；
* 「挂了几天」看的是**记下来那天**，不是排哪天 —— 排期只说明打算何时做。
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


def _old_task(app: App, title: str, created: datetime, day: date) -> None:
    """造一条「记了很久、排在今天」的事（``create`` 不接受 created_at）。"""
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    app.conn.execute(
        "UPDATE tasks SET created_at=? WHERE id=?", (created.isoformat(" "), task.id)
    )
    app.conn.commit()


class TestTheOldestOne:

    def test_it_says_how_long_the_oldest_has_waited(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 18, 9, 0))
        try:
            today = date(2026, 12, 18)
            _old_task(app, "把报价单发给财务", datetime(2026, 12, 13, 10, 0), today)
            task = app.tasks.create("跟张总对预算", [_role(app)])
            app.tasks.schedule(task.id, today)

            text = app.chat.respond("今天该做什么").text

            assert "把报价单发给财务" in text
            assert "5 天" in text, text
            assert "最久的那件" in text, text
        finally:
            app.close()

    def test_two_days_is_still_normal(self, tmp_path: Path) -> None:
        """两天以内不提 —— 天天念就是催命。"""
        app = _build(tmp_path / "b.db", datetime(2026, 12, 18, 9, 0))
        try:
            today = date(2026, 12, 18)
            _old_task(app, "把报价单发给财务", datetime(2026, 12, 16, 10, 0), today)

            text = app.chat.respond("今天该做什么").text

            assert "把报价单发给财务" in text
            assert "最久的那件" not in text, text
        finally:
            app.close()

    def test_the_age_is_the_day_it_was_written_down(self, tmp_path: Path) -> None:
        """排在今天、但昨天才记下的，不算「挂了很久」。

        真机踩过同类：把「排期」当成「等了多久」—— 一条昨天记、排到今天的
        事会被说成「挂了好几天」，而它本来就在计划内。
        """
        app = _build(tmp_path / "c.db", datetime(2026, 12, 18, 9, 0))
        try:
            today = date(2026, 12, 18)
            _old_task(app, "昨天才记的事", datetime(2026, 12, 17, 10, 0), today)

            text = app.chat.respond("今天该做什么").text

            assert "最久的那件" not in text, text
        finally:
            app.close()

    def test_only_the_oldest_is_named(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 18, 9, 0))
        try:
            today = date(2026, 12, 18)
            _old_task(app, "最早的", datetime(2026, 12, 10, 10, 0), today)
            _old_task(app, "次早的", datetime(2026, 12, 14, 10, 0), today)

            text = app.chat.respond("今天该做什么").text

            assert "最早的" in text and "8 天" in text, text
            assert "次早的」从" not in text, text
        finally:
            app.close()