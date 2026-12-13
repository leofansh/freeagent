"""冷启动后的「记错了」（V1.323）：指针丢了，记性不该跟着丢。

V1.316 的撤回靠一个内存指针（``_last_capture``），它在 V1.317 又扩到
Web 的 ``context_ids``。两条都只在**同一个进程/同一次会话**里有效 ——
重启一次，昨天说得通的「记错了」今天就变成「刚才我没记下什么」。
而用户眼里，这还是同一个助手。

这一版的修法是回库里找，但边界一步都不松：

* **十分钟窗口**：短到不会误伤更早的事，长到中间重启一次也还认得；
* **恰好一条才动手**：多了**拒绝猜** —— 猜错就是删掉用户没见过的那条；
* 查不出来就如实说查不出来，不假装「没记过」。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.intent import (
    UNDO_EMPTY_REPLY,
    UNDO_RECENT_AMBIGUOUS_REPLY,
)
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    yield app, role, clock
    app.close()


def _add(app, role, title):
    return app.tasks.create(title, [role.id])


class TestColdStart:
    def test_single_recent_capture_is_dropped(self, env) -> None:
        app, role, _ = env
        _add(app, role, "周三前给报价")
        buf = io.StringIO()
        repl = Repl(app, out=buf)  # 新进程：指针是空的
        assert repl._last_capture is None
        repl._natural("记错了")
        assert app.tasks.list_all() == []
        assert "撤掉了" in buf.getvalue()

    def test_two_recent_captures_refuse_to_guess(self, env) -> None:
        app, role, _ = env
        _add(app, role, "第一件")
        _add(app, role, "第二件")
        buf = io.StringIO()
        Repl(app, out=buf)._natural("记错了")
        assert len(app.tasks.list_all()) == 2  # 一条都不动
        assert UNDO_RECENT_AMBIGUOUS_REPLY in buf.getvalue()

    def test_nothing_recent_says_so(self, env) -> None:
        app, _, _ = env
        buf = io.StringIO()
        Repl(app, out=buf)._natural("记错了")
        assert UNDO_EMPTY_REPLY in buf.getvalue()

    def test_old_captures_are_not_touched(self, env) -> None:
        """十五分钟前记的那条不算「刚才」—— 窗口是十分钟。"""
        app, role, clock = env
        _add(app, role, "很早就记的事")
        clock.advance(minutes=15)
        buf = io.StringIO()
        Repl(app, out=buf)._natural("记错了")
        assert len(app.tasks.list_all()) == 1
        assert UNDO_EMPTY_REPLY in buf.getvalue()


class TestPointerStillWins:
    def test_same_process_uses_the_pointer(self, env) -> None:
        """指针还在时照旧走指针（比回库更准：它知道自己刚记了哪条）。"""
        app, role, _ = env
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        repl._natural("工作 周五前给张总报价单")
        assert len(app.tasks.list_all()) == 1
        repl._natural("记错了")
        assert app.tasks.list_all() == []
        assert "撤掉了" in buf.getvalue()

    def test_second_undo_after_cold_start_is_empty(self, env) -> None:
        """撤掉之后再说一次「记错了」，不该把更早的那条也带走。"""
        app, role, clock = env
        _add(app, role, "更早的一件事")
        clock.advance(minutes=11)
        _add(app, role, "刚记的一件事")
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        repl._natural("记错了")
        titles = [t.title for t in app.tasks.list_all()]
        assert titles == ["更早的一件事"]
        buf.seek(0)
        buf.truncate()
        repl._natural("记错了")
        assert [t.title for t in app.tasks.list_all()] == ["更早的一件事"]
        assert UNDO_EMPTY_REPLY in buf.getvalue()
class TestWebPathColdStart:
    """Web / 飞书走 ``ChatService.respond`` —— 刷新页面后也要能撤（V1.324）。"""

    def _add(self, app, role, title):
        return app.tasks.create(title, [role.id])

    def test_single_recent_capture_is_dropped(self, env) -> None:
        app, role, _ = env
        self._add(app, role, "周三前给报价")
        reply = app.chat.respond("记错了")
        assert app.tasks.list_all() == []
        assert "撤掉了" in reply.text

    def test_two_recent_captures_refuse_to_guess(self, env) -> None:
        app, role, _ = env
        self._add(app, role, "第一件")
        self._add(app, role, "第二件")
        reply = app.chat.respond("记错了")
        assert len(app.tasks.list_all()) == 2
        assert UNDO_RECENT_AMBIGUOUS_REPLY in reply.text

    def test_nothing_recent_says_so(self, env) -> None:
        app, _, _ = env
        assert UNDO_EMPTY_REPLY in app.chat.respond("记错了").text
