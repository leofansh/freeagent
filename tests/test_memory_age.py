"""注入时标年龄（V1.295）：旧偏好不能装成现行指令。

整段末尾那句「可能过期，以当前为准」是一百条记忆共用的一句定性 —— 太泛，
等于没说。这一版给超过 30 天的条目在行尾补一句「记于 N 天前」，让模型和
人都能一眼看出「这是旧话」。选法不动：挑哪几条仍是相关度与预算的事。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.memory import STALE_MARK_DAYS
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 9, 26, 9, 0)


def _app(tmp_path: Path, now: datetime = NOW) -> App:
    return build_app(
        tmp_path / "agent.db", clock=FrozenClock(now), energy_windows=EnergyWindows()
    )


def _aged(app: App, content: str, *, days: int, kind: str = "偏好") -> str:
    """记一条，然后把它的 created_at 挪到 ``days`` 天前（改的是真实列）。"""
    entry = app.memory.add(content, kind=kind)
    app.conn.execute(
        "UPDATE memory SET created_at = ? WHERE id = ?",
        ((NOW - timedelta(days=days)).isoformat(sep=" "), entry.id),
    )
    app.conn.commit()
    return entry.id


class TestStaleMark:
    def test_old_entry_carries_its_age(self, tmp_path: Path) -> None:
        app = _app(tmp_path)
        try:
            _aged(app, "周三下午不看会", days=93)
            text = app.memory.core_block(consumer="/test").text
            assert "记于 93 天前" in text
            assert "周三下午不看会" in text
        finally:
            app.close()

    def test_fresh_entry_is_not_cluttered(self, tmp_path: Path) -> None:
        """一个月内的不标：多一句年龄只加长度，没有信息量。"""
        app = _app(tmp_path)
        try:
            _aged(app, "回复先给结论", days=STALE_MARK_DAYS - 1)
            text = app.memory.core_block(consumer="/test").text
            assert "天前" not in text
            assert "回复先给结论" in text
        finally:
            app.close()

    def test_line_marks_only_what_is_old(self, tmp_path: Path) -> None:
        app = _app(tmp_path)
        try:
            _aged(app, "很久以前说的", days=200)
            _aged(app, "昨天说的", days=1)
            lines = app.memory.core_block(consumer="/test").text.splitlines()
            old = [ln for ln in lines if "很久以前说的" in ln][0]
            new = [ln for ln in lines if "昨天说的" in ln][0]
            assert "记于 200 天前" in old
            assert "天前" not in new
        finally:
            app.close()

    def test_selection_is_unchanged(self, tmp_path: Path) -> None:
        """标年龄不改选法：注入条数与 ids 与不加标记时同一批。"""
        app = _app(tmp_path)
        try:
            ids = [_aged(app, f"第 {i} 条约定", days=100 + i, kind="约定") for i in range(3)]
            block = app.memory.core_block(consumer="/test")
            assert set(block.ids) == set(ids)
            assert block.selected == 3
        finally:
            app.close()

    def test_age_uses_created_not_updated(self, tmp_path: Path) -> None:
        """改过错别字不算「变新」：要标的是这句话多久以前说的。"""
        app = _app(tmp_path)
        try:
            mid = _aged(app, "周三下午不看会", days=120)
            app.memory.edit(mid, "周三下午不看会（改过错字）")
            text = app.memory.core_block(consumer="/test").text
            assert "记于 120 天前" in text
        finally:
            app.close()

    def test_cli_ask_surface_still_says_may_be_stale(self, tmp_path: Path) -> None:
        """行级年龄不替代整段定性 —— 两句都要在。"""
        app = _app(tmp_path)
        try:
            _aged(app, "周三下午不看会", days=93)
            text = app.memory.core_block(consumer="/ask").text
            assert "可能过期" in text
            assert "记于 93 天前" in text
        finally:
            app.close()

    def test_recall_layer_uses_the_same_line(self, tmp_path: Path) -> None:
        """第二层与常驻层共用一份渲染 —— 各写一次格式迟早会漂。"""
        app = _app(tmp_path)
        try:
            old = _aged(app, "周三下午不看会", days=93)
            fresh = app.memory.add("周三下午可以排短会", kind="约定")
            app.conn.execute(
                "UPDATE memory SET created_at = ? WHERE id = ?",
                (NOW.isoformat(sep=" "), fresh.id),
            )
            app.conn.commit()
            block = app.memory.recall_block(
                "周三", exclude_ids=(fresh.id,), budget=2, consumer="/test"
            )
            assert old in block.ids
            assert "记于 93 天前" in block.text
        finally:
            app.close()