# -*- coding: utf-8 -*-
"""「下周哪天能空出来」问的是**哪一天**，不是「这一周有什么」（V1.379）。

探针里这句被答成「下周（12 月 21 日到 12 月 27 日）还没排进来的事」——
看上去对，其实是在说整周都空。答案的形状不同：一屏是清单，这一屏是
「哪几天有事、哪几天空」。分不清这两种，秘书就只是换了个说法的列表机。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

#: 2026-12-15 是周二。下周 = 12-21（周一）~ 12-27（周日）。
NOW = datetime(2026, 12, 15, 16, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date) -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    return task.id


def test_it_names_the_busy_days_not_the_whole_week(tmp_path: Path) -> None:
    app = _build(tmp_path / "a.db")
    _task(app, "开预算会", date(2026, 12, 21))
    _task(app, "交报价单", date(2026, 12, 25))

    text = app.chat.respond("我下周哪天能空出来").text

    assert "周一" in text
    assert "周五" in text
    assert "另外 5 天是空的" in text


def test_an_empty_week_says_every_day_is_free(tmp_path: Path) -> None:
    app = _build(tmp_path / "b.db")
    _role(app)
    text = app.chat.respond("下周哪天有空").text
    assert "天天都空着" in text


def test_this_week_counts_only_the_remaining_days(tmp_path: Path) -> None:
    """问「这周」时从今天往后算 —— 说周一空着没有意义。"""
    app = _build(tmp_path / "c.db")
    _task(app, "看日报", date(2026, 12, 15))

    text = app.chat.respond("这周哪天能空出来").text

    assert "看日报" in text
    assert "周一" not in text


def test_the_date_keeps_its_space(tmp_path: Path) -> None:
    """「12 月 21 日到 12 月 27 日」——「到」后面不空格像手滑。"""
    app = _build(tmp_path / "d.db")
    _role(app)
    text = app.chat.respond("下周哪天有空").text
    assert "到12" not in text