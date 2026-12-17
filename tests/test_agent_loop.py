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

    def test_提醒我提前二十分钟_语序反过来也认(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("把跟张总对预算改到明天下午四点，提醒我提前二十分钟")
            assert reply.route == "loop", reply.text
            task = app.tasks.get(reply.task_id)
            assert task.due_time == datetime(2026, 12, 17, 16, 0)
            assert task.reminder_time == datetime(2026, 12, 17, 15, 40)
        finally:
            app.close()


class TestRecordThenRemind:
    def test_记一件带时间的事并提前半小时提醒(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "r1.db")
        try:
            reply = app.chat.respond("记一下明天下午三点跟张总对报价，提前半小时提醒我")
            assert reply.route == "loop", reply.text
            task = app.tasks.get(reply.task_id)
            assert task.due_time == datetime(2026, 12, 17, 15, 0)
            assert task.reminder_time == datetime(2026, 12, 17, 14, 30)
            assert "提醒设好了" in reply.text, reply.text
        finally:
            app.close()

    def test_没排时间就如实说提醒没设成(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "r2.db")
        try:
            reply = app.chat.respond("记一下跟张总吃饭，提前十分钟提醒我")
            assert reply.route == "loop", reply.text
            assert "没设成" in reply.text and "没排时间" in reply.text, reply.text
            task = app.tasks.get(reply.task_id)
            assert task.reminder_time is None
        finally:
            app.close()


class TestCompoundCommands:
    def test_标完成然后改期_两件都办(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c1.db")
        try:
            app.chat.respond("明天下午三点给张总回电话")
            reply = app.chat.respond("把给张总回电话标完成，然后把跟张总对预算改到周五")
            assert reply.route == "loop", reply.text
            assert "标完成了" in reply.text and "改到" in reply.text, reply.text
            assert app.tasks.get(reply.task_id).scheduled_for == date(2026, 12, 18)
        finally:
            app.close()

    def test_改期同时标完成_顺序反过来也行(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c2.db")
        try:
            app.chat.respond("明天下午三点给张总回电话")
            reply = app.chat.respond("把跟张总对预算改到周五，同时把给张总回电话标完成")
            assert reply.route == "loop", reply.text
            moved = {t.title: t for t in app.tasks.list_open()}["跟张总对预算"]
            assert moved.scheduled_for == date(2026, 12, 18)
            assert "标完成了" in reply.text, reply.text
        finally:
            app.close()

    def test_第二步没成_第一步保留并说明哪步没成(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c3.db")
        try:
            app.chat.respond("明天下午三点给张总回电话")
            reply = app.chat.respond("把给张总回电话标完成，然后把不存在的事改到周五")
            assert reply.route == "loop", reply.text
            assert "标完成了" in reply.text and "这一步没办成" in reply.text, reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert "给张总回电话" not in titles
        finally:
            app.close()

    def test_两件事都是提醒_都记下(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c4.db")
        try:
            reply = app.chat.respond("提醒我明天九点给张总打电话，再提醒我后天下午两点提交合同")
            assert reply.route == "loop", reply.text
            titles = {t.title: t for t in app.tasks.list_open()}
            assert titles["给张总打电话"].reminder_time == datetime(2026, 12, 17, 9, 0)
            assert titles["提交合同"].reminder_time == datetime(2026, 12, 18, 14, 0)
        finally:
            app.close()

    def test_标完成后看清单_两件都办(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c5.db")
        try:
            app.chat.respond("明天下午三点给张总回电话")
            reply = app.chat.respond("把给张总回电话标完成，再看看今天还剩什么")
            assert reply.route == "loop", reply.text
            assert "标完成了" in reply.text, reply.text
            assert "给张总回电话" not in [t.title for t in app.tasks.list_open()]
        finally:
            app.close()


class TestSplitter:
    def test_连接词切子句(self) -> None:
        from freeagent.services.agent_loop import split_compound

        assert split_compound("把 A 标完成，然后把 B 改到周五") == ["把 A 标完成", "把 B 改到周五"]
        assert split_compound("把 A 改到周五，同时把 B 标完成") == ["把 A 改到周五", "把 B 标完成"]

    def test_不是命令的后半截_不当作复合命令(self) -> None:
        from freeagent.services.agent_loop import is_command_clause, split_compound

        parts = split_compound("记一下明天和张总开会，顺便问预算")
        assert not all(is_command_clause(p) for p in parts), "问预算不是一条命令，不切"

    def test_中文数词转数(self) -> None:
        from freeagent.services.chat import ChatService

        assert ChatService._cn_int("十") == 10
        assert ChatService._cn_int("二十") == 20
        assert ChatService._cn_int("二十五") == 25
        assert ChatService._cn_int("十五") == 15
        assert ChatService._cn_int("半小时") is None
        assert ChatService._remind_offset_minutes("半", "小时") == 30