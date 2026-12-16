"""「明早 / 明晚」是明天，不是今天；「提醒我」是壳，不是事情（V1.432）。

真机：「明早八点提醒我带合同」→ 排到**今天** 08:00（日期词表里没有
「明早」），标题写成「明早八点提醒带合同」——他明天早上到点不会响，
而回执上写着「明早八点提醒你」，两句话完全一致，看不出来存错了日子。
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 17)  # 周四
TOMORROW = date(2026, 12, 18)


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 17, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="合同 张总 材料")
    return app


class TestTheMorningWords:
    def test_明早排到明天而不是今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明早八点提醒我带合同")
            tasks = app.tasks.list_open()
            assert len(tasks) == 1, [(t.title, t.scheduled_for) for t in tasks]
            task = tasks[0]
            assert task.scheduled_for == TOMORROW, task.scheduled_for
            at = task.reminder_time or task.due_time
            assert at is not None and at.time() == time(8, 0), at
        finally:
            app.close()

    def test_标题里不留时间也不留提醒我(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明早八点提醒我带合同")
            titles = [t.title for t in app.tasks.list_open()]
            assert titles == ["带合同"], titles
        finally:
            app.close()

    def test_今晚就是今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("今晚九点提醒我给张总发合同")
            task = app.tasks.list_open()[0]
            assert task.scheduled_for == TODAY, task.scheduled_for
            assert task.title == "给张总发合同", task.title
        finally:
            app.close()