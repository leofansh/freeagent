"""「十分钟后提醒我」要真提醒（V1.369）。

坏掉的形状（实测）：库里**没有**「看日报」这条提醒时说「十分钟后提醒我看
日报」，它落成一条**没有时间的待办**，回执写「还没排日子，今天不用惦记
它」—— 而用户听到的是「十分钟后会叫我」。说了做不到，比不记更糟。

这里钉四件事：

1. 有提醒形状 → ``reminder_time = now + delay``，排期跟着走；
2. 没有提醒形状（「十分钟后开会」）→ 仍然是待办，不许凭空造提醒；
3. 已经说了钟点的句子不被这条规则改写（「八点十分提醒我」不是延后）；
4. 跨天要说日子（晚上十一点说「两小时后」落到明天，不能只念 01:00）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskKind
from freeagent.services.capture import capture_task
from freeagent.services.clock import FrozenClock
from freeagent.services.receipt import receipt_line
from freeagent.services.sorting import EnergyWindows


def _app(db: Path, clock: FrozenClock) -> App:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    app.roles.create("工作项目A", note="日报 周报 工作")
    return app


def _capture(app: App, text: str, kind: TaskKind = TaskKind.ACTION):
    return capture_task(
        text,
        kind=kind,
        resolve_roles=lambda: [r.id for r in app.roles.list_roles()],
        tasks=app.tasks,
        clock=app.clock,
        llm=app.llm,
        lock=app.lock,
    )


class TestTheDelayBecomesAReminder:
    def test_ten_minutes_from_now_is_a_real_reminder(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "a.db", clock)
        try:
            task = _capture(app, "十分钟后提醒我看日报").task
            assert task.reminder_time == datetime(2026, 12, 15, 10, 10)
            assert task.scheduled_for == date(2026, 12, 15)
        finally:
            app.close()

    def test_it_works_even_when_the_model_called_it_an_action(
        self, tmp_path: Path
    ) -> None:
        # 模型把「十分钟后提醒我看日报」判成 ACTION 是常事 —— 钟点那一路
        # 早就按「带提醒形状就落提醒」处理（V1.237），这里同样不许落成截止。
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "b.db", clock)
        try:
            task = _capture(app, "半小时后喊我一声看日报", kind=TaskKind.ACTION).task
            assert task.reminder_time == datetime(2026, 12, 15, 10, 30)
            assert task.due_time is None
        finally:
            app.close()

    def test_a_probe_saying_two_hours(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 12, 15, 9, 15))
        app = _app(tmp_path / "c.db", clock)
        try:
            task = _capture(app, "两小时后提醒我给张总回电话").task
            assert task.reminder_time == datetime(2026, 12, 15, 11, 15)
        finally:
            app.close()


class TestWhatItMustNotDo:
    def test_no_reminder_shape_means_no_reminder(self, tmp_path: Path) -> None:
        # 「十分钟后开会」只是在说以后有这么件事 —— 到点没人该被叫醒。
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "d.db", clock)
        try:
            task = _capture(app, "十分钟后开会", kind=TaskKind.ACTION).task
            assert task.reminder_time is None
            assert task.due_time is None
        finally:
            app.close()

    def test_a_clock_time_is_not_a_delay(self, tmp_path: Path) -> None:
        # 「八点十分提醒我」里也有「分」，但那是钟点。parse_delay 只认
        # 「分钟」，这里再钉一次，防有人把它放宽成「分」。
        clock = FrozenClock(datetime(2026, 12, 15, 8, 0))
        app = _app(tmp_path / "e.db", clock)
        try:
            task = _capture(app, "八点十分提醒我看日报", kind=TaskKind.REMINDER).task
            assert task.reminder_time == datetime(2026, 12, 15, 8, 10)
        finally:
            app.close()

    def test_a_recurring_sentence_keeps_its_rule(self, tmp_path: Path) -> None:
        # 「每天八点提醒我」不该被时长那条改写；它连时长都没有，这里只是
        # 钉住顺序：规则先算，别让后面的分支把下一次覆盖掉。
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "f.db", clock)
        try:
            task = _capture(app, "每天八点提醒我看日报", kind=TaskKind.REMINDER).task
            assert task.reminder_time == datetime(2026, 12, 16, 8, 0)
        finally:
            app.close()


class TestTheReceipt:
    def test_same_day_stays_short(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "g.db", clock)
        try:
            task = _capture(app, "十分钟后提醒我看日报").task
            line = receipt_line(title=task.title, today=clock.today(), scheduled=task.scheduled_for, reminder=task.reminder_time, role_names="工作项目A")
            assert "10:10 提醒你" in line
            assert "还没排日子" not in line
        finally:
            app.close()

    def test_crossing_midnight_says_the_day(self, tmp_path: Path) -> None:
        # 晚上十一点说「两小时后」，落到的是明天 01:00。只念「01:00 提醒你」
        # 会读成今天凌晨 —— 方向反了。
        clock = FrozenClock(datetime(2026, 12, 15, 23, 0))
        app = _app(tmp_path / "h.db", clock)
        try:
            task = _capture(app, "两小时后提醒我看日报").task
            assert task.reminder_time == datetime(2026, 12, 16, 1, 0)
            line = receipt_line(title=task.title, today=clock.today(), scheduled=task.scheduled_for, reminder=task.reminder_time, role_names="工作项目A")
            assert "明天 01:00 提醒你" in line
        finally:
            app.close()


class TestTheTitleDoesNotReadTheClock:
    """标题里不再写「十分钟后提醒」（V1.371）。

    回执已经说「12:53 提醒你」，标题再写一遍时间就是同一件事说两遍 ——
    实测原话：「记下了，十分钟后提醒你看日报，排在今天，今天 12:53 提醒你」。
    """

    def test_the_delay_prefix_leaves_the_title(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "i.db", clock)
        try:
            task = _capture(app, "十分钟后提醒我看日报").task
            assert task.title == "看日报", task.title
            assert task.reminder_time == datetime(2026, 12, 15, 10, 10)
        finally:
            app.close()

    def test_the_errand_survives_the_strip(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "j.db", clock)
        try:
            task = _capture(app, "两小时后提醒我给张总回电话").task
            assert "张总" in task.title and "两小时" not in task.title, task.title
        finally:
            app.close()

    def test_a_bare_delay_keeps_the_sentence(self, tmp_path: Path) -> None:
        # 剥完什么都不剩（「十分钟后再提醒我」）时不能把标题剥成空的。
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "k.db", clock)
        try:
            task = _capture(app, "十分钟后再提醒我").task
            assert task.title, "标题被剥空了"
        finally:
            app.close()

    def test_an_errand_without_a_reminder_keeps_its_time(self, tmp_path: Path) -> None:
        # 「十分钟后开会」没有提醒 —— 这条待办没有时间字段，标题是它唯一
        # 记住「十分钟后」的地方。剥掉就等于把时间弄丢了（V1.371 返修）。
        clock = FrozenClock(datetime(2026, 12, 15, 10, 0))
        app = _app(tmp_path / "l.db", clock)
        try:
            task = _capture(app, "十分钟后开会").task
            assert "十分钟" in task.title, task.title
            assert task.reminder_time is None
        finally:
            app.close()
