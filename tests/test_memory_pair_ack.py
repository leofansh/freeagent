"""一对两条都说「都留着」之后，那一对别再催（V1.299）。

V1.291 给「内容相近 / 只差一处」配了 merge 命令，V1.298 给「好久没动静」
配了 confirm 行 —— 但 ``confirm`` 只让**条目**退出第一组：后两组只看正文，
于是**一对一确认就换来的还是「明天再问一遍」**，而 ``/today`` 那行计数天天
挂着，越确认越不掉。这一版把确认记录接到后两组上：两边都说过「还留着」，
这一对退一个窗口。
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.memory import DEFAULT_REVIEW_DAYS
from freeagent.services.sorting import EnergyWindows


@pytest.fixture()
def env(tmp_path: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf
    app.close()


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


def _near_ids(app: App) -> set[tuple[str, str]]:
    report = app.memory.review_candidates()
    return {frozenset((p.left.id, p.right.id)) for p in report.near_duplicates}


def _minimal_ids(app: App) -> set[tuple[str, str]]:
    report = app.memory.review_candidates()
    return {frozenset((p.left.id, p.right.id)) for p in report.minimal_pairs}


class TestNearPairAck:
    def test_pair_shows_before_anyone_speaks(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        assert frozenset((a.id, b.id)) in _near_ids(app)

    def test_both_confirmed_silences_the_pair(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        app.memory.confirm(a.id)
        app.memory.confirm(b.id)
        assert frozenset((a.id, b.id)) not in _near_ids(app)

    def test_one_side_is_not_enough(self, env) -> None:
        """只确认一条 = 另一条还没表态，可能正是要改口的那条 —— 不许替人闭嘴。"""
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        app.memory.confirm(a.id)
        assert frozenset((a.id, b.id)) in _near_ids(app)

    def test_silence_expires_with_the_window(self, env, clock: FrozenClock) -> None:
        """确认不是永久静音：窗口过后仍没人用，这对还会回来（同条目口径）。"""
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        app.memory.confirm(a.id)
        app.memory.confirm(b.id)
        assert frozenset((a.id, b.id)) not in _near_ids(app)
        clock.advance(days=DEFAULT_REVIEW_DAYS + 5)
        assert frozenset((a.id, b.id)) in _near_ids(app)


class TestMinimalPairAck:
    def test_minimal_pair_also_silenced(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("回复先给结论", kind="约定")
        b = app.memory.add("回复先给细节", kind="约定")
        assert frozenset((a.id, b.id)) in _minimal_ids(app), "前提：这一对属于「只差一处」"
        app.memory.confirm(a.id)
        app.memory.confirm(b.id)
        assert frozenset((a.id, b.id)) not in _minimal_ids(app)

    def test_minimal_pair_needs_both_too(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("回复先给结论", kind="约定")
        b = app.memory.add("回复先给细节", kind="约定")
        app.memory.confirm(b.id)
        assert frozenset((a.id, b.id)) in _minimal_ids(app)


class TestDeliveryLines:
    def test_today_hint_drops_after_both_confirmed(self, env) -> None:
        """送达链路要能收口：确认完，今天视图那行也得跟着少掉。"""
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        assert "待整理" in _run(repl, buf, "/today")
        _run(repl, buf, f"/memory review confirm {a.id} {b.id}")
        assert "待整理" not in _run(repl, buf, "/today")

    def test_batch_confirm_explains_the_pair_effect(self, env) -> None:
        """一次确认多条时交代一句对子的效果 —— 否则那一段像凭空少了两条。"""
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        text = _run(repl, buf, f"/memory review confirm {a.id} {b.id}")
        assert "还留着" in text
        assert "也不再提" in text

    def test_single_confirm_adds_no_pair_note(self, env) -> None:
        """只确认一条时别多话：它还没有「成对的表态」可以交代。"""
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        app.memory.add("周三下午不看会议", kind="偏好")
        text = _run(repl, buf, f"/memory review confirm {a.id}")
        assert "也不再提" not in text


class TestDegradedKeepsPairs:
    def test_unreadable_confirm_log_shows_pairs_anyway(self, env) -> None:
        """确认记录读不出来时不许静音：不知道就别当成「都说过了」。"""
        app, _repl, _buf = env
        app.memory.add("周三下午不看会", kind="偏好")
        app.memory.add("周三下午不看会议", kind="偏好")
        app.conn.execute("DROP TABLE memory_reviews")
        app.conn.commit()
        report = app.memory.review_candidates()
        assert report.degraded_reason, "读不出来必须自报"
        assert len(report.near_duplicates) == 1, "降级时对子照摆"
