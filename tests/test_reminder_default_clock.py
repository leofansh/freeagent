"""「提醒我周五…」只说了日子、没说钟点（V1.427）。

真机里「提醒我周五问李总合同签了没」落成一条**没有提醒**的待办，回执
老实写着「没设提醒」—— 诚实，但他说的是「提醒我」。秘书该补一个说得
出口的时刻（早上九点），并且**在回执里念出来**，让他能改。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)  # 周三，09:00


def _build(db: Path, *, hour: int = 9) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, hour, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 李总 合同")
    return app


class TestTheDefaultClock:
    def test_说了提醒就真的会叫(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("提醒我周五问李总合同签了没")
            assert "09:00" in reply.text, reply.text
            assert "没设提醒" not in reply.text, reply.text
        finally:
            app.close()

    def test_库里的提醒时刻就是九点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("提醒我周五问李总合同签了没")
            task = app.tasks.get(reply.task_id)
            assert task.reminder_time == datetime(2026, 12, 18, 9, 0), task.reminder_time
        finally:
            app.close()

    def test_今天九点已经过了就不补(self, tmp_path: Path) -> None:
        # 补出来的时刻已经过去 = 永远不会响，回执会替它说谎
        app = _build(tmp_path / "f.db", hour=11)
        try:
            reply = app.chat.respond("提醒我今天问李总合同签了没")
            assert "09:00" not in reply.text, reply.text
        finally:
            app.close()

    def test_说了钟点就照他说的(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("提醒我周五下午三点问李总合同签了没")
            assert "15:00" in reply.text, reply.text
        finally:
            app.close()