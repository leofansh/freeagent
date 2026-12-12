"""今天视图末尾那行「记忆待整理」（V1.296）。

``/memory review`` 的 docstring 一直写着「候选要自己找上门」，但它只在人
主动敲这条命令时才出现 —— 于是「该整理了」永远不会被它自己说出来。
这一版把它挂到每天都会看的那块屏上：一行、只报数、不给动作。
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _repl(db: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    return app, Repl(app, out=buf), buf


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


def _age(app: App, entry_id: str, days: int) -> None:
    app.conn.execute(
        "UPDATE memory SET created_at = ? WHERE id = ?",
        ((app.clock.now() - timedelta(days=days)).isoformat(sep=" "), entry_id),
    )
    app.conn.commit()


class TestTodayMemoryHint:
    def test_clean_memory_adds_no_line(self, tmp_path: Path, clock: FrozenClock) -> None:
        """刚记下的东西不算候选：今天视图不许多一行噪音。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            app.memory.add("回复先给结论", kind="约定")
            assert "待整理" not in _run(repl, buf, "/today")
        finally:
            app.close()

    def test_stale_memory_is_surfaced(self, tmp_path: Path, clock: FrozenClock) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            entry = app.memory.add("周三下午不看会", kind="偏好")
            _age(app, entry.id, 200)
            text = _run(repl, buf, "/today")
            assert "待整理" in text
            assert "/memory review" in text   # 说了去哪儿看
        finally:
            app.close()

    def test_near_duplicates_count_as_candidates(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            app.memory.add("周三下午不看会", kind="偏好")
            app.memory.add("周三下午不看会议", kind="偏好")
            assert "待整理" in _run(repl, buf, "/today")
        finally:
            app.close()

    def test_hint_is_read_only(self, tmp_path: Path, clock: FrozenClock) -> None:
        """看一眼今天视图不该改动任何数据（含留痕）。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            entry = app.memory.add("周三下午不看会", kind="偏好")
            _age(app, entry.id, 200)
            before = app.conn.total_changes
            _run(repl, buf, "/today")
            assert app.conn.total_changes == before
        finally:
            app.close()

    def test_broken_stats_say_so_instead_of_silence(
        self, tmp_path: Path, clock: FrozenClock, monkeypatch
    ) -> None:
        """统计读不出来时明说判不了 —— 安静显示「没有」会让人以为记忆很干净。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            def _boom(*a, **kw):
                raise RuntimeError("库坏了")

            monkeypatch.setattr(app.memory, "review_candidates", _boom)
            text = _run(repl, buf, "/today")
            assert "判断不了" in text
        finally:
            app.close()