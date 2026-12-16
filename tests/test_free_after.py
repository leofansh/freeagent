# -*- coding: utf-8 -*-
"""「明天几点有空」问的是空档，不是「明天有什么」（V1.396 真机）。

探针原话：「明天几点有空」→ 回复是三件 09:00–10:00 的忙碌清单。清单本身
没错，但那答的是「明天有什么」。问空档的人要的是「什么时候能用」——
只列忙碌等于让他自己在脑子里做减法。

这一屏的诚实写法只有一半是能给的：**库里记的是钟点，不是时长**。所以
只说「HH:MM 以后没有排进来的事」，不替他算「11 点以后空两小时」。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 16, 30)   # 周二


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date, at: datetime | None = None) -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    if at is not None:
        app.tasks.set_due_time(task.id, at)
    return task.id


class TestWhatIsLeftAfterTheLastThing:
    def test_it_says_when_the_day_runs_out(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 9, 0))
        _task(app, "跟张总对预算", tomorrow, datetime(2026, 12, 16, 10, 0))

        text = app.chat.respond("明天几点有空").text

        assert "项目评审会" in text, "忙碌本身还要列出来（他得知道被什么占了）"
        assert "10:00 以后没有排进来的事" in text, (
            "问空档就要给空档；只列忙碌是把减法留给用户"
        )

    def test_it_does_not_guess_how_long_a_thing_takes(self, tmp_path: Path) -> None:
        """库里只有钟点没有时长 —— 说「11 点以后空」就是编。"""
        app = _build(tmp_path / "b.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 9, 0))

        text = app.chat.respond("明天几点有空").text

        assert "09:00 以后" in text
        assert "11:00" not in text and "一小时" not in text and "两个小时" not in text

    def test_a_part_of_the_day_does_not_get_the_tail(self, tmp_path: Path) -> None:
        """问「明天上午」时只说上午那截，别拿下午的结束时间当答案。"""
        app = _build(tmp_path / "c.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "项目评审会", tomorrow, datetime(2026, 12, 16, 9, 0))
        _task(app, "看合同", tomorrow, datetime(2026, 12, 16, 15, 0))

        text = app.chat.respond("明天上午有空吗").text

        assert "项目评审会" in text
        assert "以后没有排进来的事" not in text, "上午的空档不能拿 15:00 当终点"

    def test_a_half_day_says_the_rest_is_open(self, tmp_path: Path) -> None:
        """下午只有一件时，要说「其余时间没排」——光列那件等于让他自己算。"""
        app = _build(tmp_path / "d.db")
        tomorrow = date(2026, 12, 16)
        _task(app, "看合同", tomorrow, datetime(2026, 12, 16, 15, 0))

        text = app.chat.respond("明天下午有空吗").text

        assert "看合同" in text
        assert "下午就这 1 件，其余时间没排" in text
        assert "到" not in text.replace("排进来的", ""), "没有时长就别给区间"