"""一天的清单里有钟点就按钟点排（V1.429）。

真机：「明天下午三点跟张总对预算，四点给财务发材料」→ 那一屏念成「先给
财务发材料，再跟张总对预算」—— 排序信号压过了他的日程，而他看到的是
「秘书把我四点的活排到三点前面」。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import (
    EnergyWindows,
    ordered_by_clock,
    score_and_sort,
)

TODAY = date(2026, 12, 16)  # 周三


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 张总 合同")
    return app


class TestTheClockOrder:
    def test_今天屏有钟点就按钟点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("今天下午四点给财务发材料")
            app.chat.respond("今天下午三点跟张总对预算")
            reply = app.chat.respond("今天该做什么")
            text = reply.text
            assert "按时间排" in text, text
            assert text.index("张总") < text.index("财务"), text
            assert "启发式提示" in text, text
        finally:
            app.close()

    def test_某天清单也按钟点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天下午四点给财务发材料")
            app.chat.respond("明天下午三点跟张总对预算")
            text = app.chat.respond("明天有什么安排").text
            assert text.index("张总") < text.index("财务"), text
        finally:
            app.close()

    def test_有一件没钟点就退回信号顺序(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("今天下午三点跟张总对预算")
            app.chat.respond("今天之内把材料发出去")
            text = app.chat.respond("今天该做什么").text
            assert "按时间排" not in text, text
        finally:
            app.close()

    def test_helper_混一件没钟点保持原序(self) -> None:
        items = [("late", datetime(2026, 12, 16, 15, 0)), ("none", None)]
        out = ordered_by_clock(items, lambda x: x[1])
        assert out == items

    def test_全部视图同分按钟点升序(self, tmp_path: Path) -> None:
        """Web 全部待办：同分两件都有钟点时，与今天屏一样按时间排先后。"""
        app = _build(tmp_path / "f.db")
        try:
            role = app.roles.list_roles()[0].id
            app.tasks.create(
                "晚件 15:00", [role],
                scheduled_for=TODAY, reminder_time=datetime(2026, 12, 16, 15, 0),
            )
            app.tasks.create(
                "早件 14:00", [role],
                scheduled_for=TODAY, reminder_time=datetime(2026, 12, 16, 14, 0),
            )
            scored = score_and_sort(
                app.task_repo.list_all(), app.clock.now(), TODAY
            )
            assert [s.task.title for s in scored] == ["早件 14:00", "晚件 15:00"]
        finally:
            app.close()

    def test_全部视图混没钟点同分保持创建序(self, tmp_path: Path) -> None:
        """有一件没钟点就不进时间序，退回创建先后（与今天屏同口径）。"""
        app = _build(tmp_path / "f.db")
        try:
            role = app.roles.list_roles()[0].id
            app.tasks.create(
                "有钟点", [role],
                scheduled_for=TODAY, reminder_time=datetime(2026, 12, 16, 15, 0),
            )
            app.tasks.create("没钟点", [role], scheduled_for=TODAY)
            scored = score_and_sort(
                app.task_repo.list_all(), app.clock.now(), TODAY
            )
            assert [s.task.title for s in scored] == ["有钟点", "没钟点"]
        finally:
            app.close()