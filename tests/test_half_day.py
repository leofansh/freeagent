"""「上午／下午／晚上」也是一个时刻，不是模糊（V1.415）。

此前这类句子只有日子没有钟点：「明天上午把材料给财务」落成一条**没有截止**
的待办，回执说「排到明天」—— 他说的是上午。当成交期读取半天末尾（上午 =
12:00 前），当成提醒读取半天开头（上午 = 09:00 叫他）。精确钟点（「上午
十点」）先命中上一层的解析，这里不许盖掉它。
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.capture import half_day_clock
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(TODAY), energy_windows=EnergyWindows())
    app.roles.create("工作项目", note="财务 材料 报价 张总")
    return app


class TestTheHalfDayIsATime:
    def test_上午_当交期读是中午前(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat._record("明天上午把材料给财务", ["明天上午把材料给财务"])
            task = app.tasks.list_all()[0]
            assert task.scheduled_for == date(2026, 12, 17), task.scheduled_for
            assert task.due_time == datetime(2026, 12, 17, 12, 0), task.due_time
        finally:
            app.close()

    def test_下午_当交期读是十八点前(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat._record("明天下午把报价单给财务", ["明天下午把报价单给财务"])
            task = app.tasks.list_all()[0]
            assert task.due_time == datetime(2026, 12, 17, 18, 0), task.due_time
        finally:
            app.close()

    def test_精确钟点不许被半天盖掉(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat._record("明天下午三点跟张总对预算", ["明天下午三点跟张总对预算"])
            task = app.tasks.list_all()[0]
            assert task.due_time == datetime(2026, 12, 17, 15, 0), task.due_time
        finally:
            app.close()

    def test_交了交期又交半天_取半天的末尾(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat._record("明天下午前把报价单给财务", ["明天下午前把报价单给财务"])
            task = app.tasks.list_all()[0]
            assert task.due_time == datetime(2026, 12, 17, 18, 0), task.due_time
        finally:
            app.close()

    def test_提醒两格都填_叫得早_交得晚(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat._record("明天上午提醒我给张总打电话", ["明天上午提醒我给张总打电话"])
            task = app.tasks.list_all()[0]
            # 真机第一次只填了提醒那一格，回执成了「明天 09:00 提醒你」——
            # 回答的是「什么时候叫」，他问的是「什么时候得给完」。
            assert task.reminder_time == datetime(2026, 12, 17, 9, 0), task.reminder_time
            assert task.due_time == datetime(2026, 12, 17, 12, 0), task.due_time
        finally:
            app.close()

    def test_今天之内那个之内不许留在标题里(self) -> None:
        # 真机（V1.419）：「今天之内把材料给财务」剥掉日子后标题成了
        # 「之内把材料给财务」—— 那两个字是时间壳，不是事情。
        from freeagent.services.capture import _strip_when_prefix

        assert _strip_when_prefix("今天之内把材料给财务") == "把材料给财务"
        assert _strip_when_prefix("明天以前把材料给财务") == "把材料给财务"
        # 只剩时间壳时整条退回，不许交出空标题
        assert _strip_when_prefix("今天之内") == "今天之内"

    def test_两张表_交期读末尾_提醒读开头(self) -> None:
        assert half_day_clock("明天上午给财务") == time(12, 0)
        assert half_day_clock("明天上午给财务", reminder=True) == time(9, 0)
        assert half_day_clock("明天晚上提醒我") == time(21, 0)
        assert half_day_clock("明天提醒我") is None