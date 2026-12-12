"""``/memory stats`` 的清单上限（V1.297）。

记忆上百条时，一屏到底的输出没人读得完；读不完的结果是整段滑过去 ——
连上面那行摘要一起被滑掉。只裁**显示**，不裁数据：超出的报数并给出处。
"""

from __future__ import annotations

import io
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.app import STATS_LIST_CAP, Repl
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


class TestStatsListCap:
    def test_stale_list_is_capped(self, tmp_path: Path, clock: FrozenClock) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            for i in range(STATS_LIST_CAP + 5):
                app.memory.add(f"第 {i} 条偏好", kind="偏好")
            text = _run(repl, buf, "/memory stats")
            assert f"…还有 5 条同样久没用过" in text
            assert "/memory list" in text      # 说了去哪儿看全部
            assert text.count("第 ") <= STATS_LIST_CAP
        finally:
            app.close()

    def test_used_list_is_capped_too(self, tmp_path: Path, clock: FrozenClock) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            for i in range(STATS_LIST_CAP + 3):
                app.memory.add(f"第 {i} 条约定", kind="约定")
                # 逐条搜：每次只命中它自己，才谈得上「13 条都用过」
                app.memory.retrieve(f"第 {i} 条约定", consumer="/memory search")
            text = _run(repl, buf, "/memory stats")
            assert "…还有 3 条用过的" in text
        finally:
            app.close()

    def test_under_cap_has_no_tail_line(self, tmp_path: Path, clock: FrozenClock) -> None:
        """没超出就别加尾巴 —— 「还有 0 条」是纯噪音。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            app.memory.add("回复先给结论", kind="约定")
            text = _run(repl, buf, "/memory stats")
            assert "…还有" not in text
        finally:
            app.close()

    def test_counts_still_report_the_truth(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """裁的是显示，不是数据：抬头那句条数必须仍是全量。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            total = STATS_LIST_CAP + 7
            for i in range(total):
                app.memory.add(f"第 {i} 条偏好", kind="偏好")
            text = _run(repl, buf, "/memory stats")
            assert f"（{total} 条）" in text
        finally:
            app.close()