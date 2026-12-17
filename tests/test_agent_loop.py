# -*- coding: utf-8 -*-
"""薄循环控制器（V1.498）：改期 → 设提醒，一句话两步、失败如实说。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.services.agent_loop import AgentLoop, Tool
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 合同 预算 报价单")
    app.chat.respond("明天下午三点跟张总对预算")
    return app


class TestLoopCore:
    def test_前一步失败_后面的步不跑(self) -> None:
        ran: list[str] = []
        loop = AgentLoop(
            {
                "a": Tool("a", lambda _: (True, "成了", None)),
                "b": Tool("b", lambda _: (False, "算不出时刻", None)),
                "c": Tool("c", lambda arg: (ran.append("c") or True, "成了", None)),
            }
        )
        out = loop.run([("a", None), ("b", None), ("c", None)])
        assert out.ok is False
        assert ran == [], "b 失败后 c 不该跑"
        assert [s.ran for s in out.steps] == [True, True, False]
        assert out.failed_step().tool == "b"
        assert "没跑" in out.trace[-1]

    def test_工具抛异常不吞_标失败并停(self) -> None:
        def boom(_):
            raise RuntimeError("库锁住了")

        loop = AgentLoop({"a": Tool("a", boom)})
        out = loop.run([("a", None)])
        assert out.ok is False
        assert "库锁住了" in out.steps[0].summary

    def test_超过步数上限直接拒绝(self) -> None:
        loop = AgentLoop({"a": Tool("a", lambda _: (True, "成了", None))}, max_steps=2)
        with pytest.raises(ValueError):
            loop.run([("a", None), ("a", None), ("a", None)])


class TestMoveThenRemind:
    def test_一句话改期并提前半小时提醒(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("把跟张总对预算改到周五下午三点，提前半小时提醒我")
            assert reply.kind.value == "recorded", reply.text
            assert reply.route == "loop"
            task = app.tasks.get(reply.task_id)
            assert task.scheduled_for == date(2026, 12, 18)
            assert task.reminder_time == datetime(2026, 12, 18, 14, 30)
            assert "改到" in reply.text and "14:30" in reply.text, reply.text
        finally:
            app.close()

    def test_算出来的提醒时刻已过_改期保留_如实说提醒没设成(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把跟张总对预算改到周五下午三点，提前三天提醒我")
            assert reply.kind.value == "recorded", reply.text
            assert "没设成" in reply.text and "已经过了" in reply.text, reply.text
            task = app.tasks.get(reply.task_id)
            assert task.scheduled_for == date(2026, 12, 18), "改期是成了的，不回滚"
            assert task.reminder_time is None
        finally:
            app.close()

    def test_不是这句话_照旧走原来的路(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("把跟张总对预算改到周五")
            assert reply.route != "loop"
            assert app.tasks.list_open()[0].scheduled_for == date(2026, 12, 18)
        finally:
            app.close()

    def test_没这条_落回常规路径给准话(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("把买牛奶改到周五，提前十分钟提醒我")
            assert reply.kind.value in ("cannot", "clarify", "answer"), reply.text
            before = app.tasks.list_open()[0]
            assert before.scheduled_for == date(2026, 12, 17)
            assert before.reminder_time is None
        finally:
            app.close()