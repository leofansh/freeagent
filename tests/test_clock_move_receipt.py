"""同一天只挪钟点，回执必须把「几点改到几点」说清（V1.431）。

真机两处：
1. 「把跟张总对预算改到四点」—— 那条的 15:00 落在 ``due_time``、提醒一格
   空着，于是「1–6 点沿用原来那半天的上下午」这一格不成立，落成 **04:00
   前办完**：秘书把下午的会挪到了凌晨，回执照念，看不出来。
2. 回执只写「改成 16:00 前办完」，没有「原来是 15:00」—— 他读不出这一句
   动的是哪一格，也就没法一次核对完。
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)  # 周三


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="张总 预算 开会 材料")
    return app


def _one(app: App, title: str):
    hits = [t for t in app.tasks.list_open() if t.title == title]
    assert hits, [t.title for t in app.tasks.list_open()]
    return hits[0]


class TestTheClockMoveReceipt:
    def test_没写上下午就沿用原来的半天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天下午三点跟张总对预算")
            before = _one(app, "跟张总对预算")
            assert before.due_time is not None and before.due_time.time() == time(15, 0)
            app.chat.respond("把跟张总对预算改到四点")
            after = _one(app, "跟张总对预算")
            at = after.due_time or after.reminder_time
            assert at is not None
            assert at.time() == time(16, 0), at
        finally:
            app.close()

    def test_回执里写着原来是几点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天下午三点跟张总对预算")
            reply = app.chat.respond("把跟张总对预算改到四点")
            assert "16:00" in reply.text, reply.text
            assert "15:00" in reply.text, reply.text
        finally:
            app.close()