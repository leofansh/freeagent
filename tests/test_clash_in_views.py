# -*- coding: utf-8 -*-
"""同一天撞在同一刻，秘书顺口说一句（V1.397 真机）。

探针原话：「明天上午有什么」→「明天有 2 件：09:00 项目评审会、10:00 跟
张总对预算」。事实没错，可 10:00 那一格**压着两件**，回复一个字没提。

这正是「像秘书」和「像列表机」的分界：列表机只负责把行摆出来，撞不撞是
用户自己的事；秘书会顺口说「十点那会儿你撞上了」。判据只看**有钟点**的
（只排了日子的撞不上），同刻两件以上才说。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 16, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date, at: datetime | None = None) -> None:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    if at is not None:
        app.tasks.set_due_time(task.id, at)


class TestTheClashIsSaidOutLoud:
    def test_two_things_at_the_same_hour_are_named(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 9, 0))
        _task(app, "跟张总对预算", tomorrow, datetime(2026, 12, 16, 10, 0))
        _task(app, "跟张总碰头", tomorrow, datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("明天有什么").text

        assert "10:00 那会儿撞了 2 件" in text
        assert "跟张总对预算" in text and "跟张总碰头" in text

    def test_it_stays_quiet_when_nothing_collides(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 9, 0))
        _task(app, "跟张总对预算", tomorrow, datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("明天有什么").text

        assert "撞" not in text, "没撞就别制造紧张感"

    def test_the_free_view_also_says_it(self, tmp_path: Path) -> None:
        """问空档也要知道「十点那格压着两件」，否则空档算错。"""
        app = _build(tmp_path / "c.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 10, 0))
        _task(app, "跟张总碰头", tomorrow, datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("明天几点有空").text

        assert "撞了 2 件" in text
        assert "10:00 以后没有排进来的事" in text

    def test_a_day_without_clocks_has_nothing_to_collide(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "看合同", tomorrow)
        _task(app, "写周报", tomorrow)

        text = app.chat.respond("明天有什么").text

        assert "撞" not in text, "只排了日子的两件不算撞（没有钟点可比）"