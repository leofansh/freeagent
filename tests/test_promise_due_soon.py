"""承诺临期浮起（V1.319）：24 小时内到期的那一类，得自己露面。

这一版钉的不是「提醒」，是**两个窗口不重叠**与**它到底在哪儿露面**：

* 过期的归 ``is_overdue``，临期的归 ``due_soon`` —— 同一件事被报两遍
  （「快到了」+「已经过了」）比漏报更糟。
* 没写日期的承诺（「尽快」也是一种承诺）不进临期：没有时间就没有窗口。
* 它必须出现在**人每天都会看的两处**：``/today`` 屏尾与宿主 ``run-due``。
  只留在 ``/promise`` 里的功能，等于没做 —— 没人会为提醒自己去看提醒。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl, promise_due_line, run_due
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    yield app, role, clock
    app.close()


def _promise(app, role, statement, *, shifts=timedelta(hours=3), who="张总"):
    """建一条事务 + 一条承诺，返回承诺。``shifts`` 相对 NOW。"""
    task = app.tasks.create(f"兑现：{statement}", [role.id])
    return app.promise.promise(
        statement,
        contact_name=who,
        promised_for=None if shifts is None else NOW + shifts,
        task_id=task.id,
    )


class TestDueSoon:
    def test_empty_ledger(self, env) -> None:
        app, _, _ = env
        assert app.promise.due_soon() == []

    def test_no_date_never_shows_up(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "尽快把方案发过去", shifts=None)
        assert app.promise.due_soon() == []

    def test_overdue_is_not_due_soon(self, env) -> None:
        """过期的归另一条路 —— 这里一条都不该有。"""
        app, role, _ = env
        _promise(app, role, "昨天就该给的报价", shifts=timedelta(hours=-20))
        assert app.promise.due_soon() == []

    def test_within_window_counts(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "今晚前回邮件", shifts=timedelta(hours=3))
        assert [p.statement for p in app.promise.due_soon()] == ["今晚前回邮件"]

    def test_edges_are_inclusive(self, env) -> None:
        """正好「现在」与正好「24 小时」都算临期 —— 边界写死，别靠感觉。"""
        app, role, _ = env
        _promise(app, role, "现在就要", shifts=timedelta(0))
        _promise(app, role, "整整一天后", shifts=timedelta(hours=24))
        got = {p.statement for p in app.promise.due_soon()}
        assert got == {"现在就要", "整整一天后"}

    def test_just_outside_window_is_quiet(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "后天一早", shifts=timedelta(hours=25))
        assert app.promise.due_soon() == []

    def test_kept_promise_drops_out(self, env) -> None:
        app, role, _ = env
        item = _promise(app, role, "已经给了", shifts=timedelta(hours=2))
        app.promise.keep(item.id)
        assert app.promise.due_soon() == []

    def test_sorted_by_promised_time(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "晚上那件", shifts=timedelta(hours=9))
        _promise(app, role, "马上那件", shifts=timedelta(hours=1))
        assert [p.statement for p in app.promise.due_soon()] == ["马上那件", "晚上那件"]


class TestWhereItShowsUp:
    def test_line_names_the_person_and_the_statement(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "周三前给报价", shifts=timedelta(hours=5))
        line = promise_due_line(app)
        assert "24 小时内到期 1 条" in line
        assert "张总" in line and "周三前给报价" in line
        assert "/promise" in line

    def test_line_is_empty_when_nothing_due(self, env) -> None:
        app, _, _ = env
        assert promise_due_line(app) == ""

    def test_three_or_more_only_reports_count(self, env) -> None:
        app, role, _ = env
        for i in range(3):
            _promise(app, role, f"第{i + 1}件", shifts=timedelta(hours=i + 1))
        line = promise_due_line(app)
        assert "24 小时内到期 3 条" in line
        assert "等 3 条" in line

    def test_today_screen_carries_the_line(self, env) -> None:
        app, role, _ = env
        _promise(app, role, "周三前给报价", shifts=timedelta(hours=5))
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        try:
            repl._cmd_today([])
        finally:
            pass
        assert "24 小时内到期 1 条" in buf.getvalue()

    def test_run_due_carries_the_line(self, env) -> None:
        """宿主那条每天 9:00 的检查也要说 —— 那才是「主动上门」。"""
        app, role, _ = env
        _promise(app, role, "周三前给报价", shifts=timedelta(hours=5))
        lines: list[str] = []
        code = run_due(app, out=lines.append)
        assert code in (0, 2)
        assert any("24 小时内到期 1 条" in line for line in lines)

    def test_broken_ledger_says_it_cannot_tell(self, env, monkeypatch) -> None:
        """读不出来就明说判不了 —— 安静显示「没有」会让人以为账很干净。"""
        app, _, _ = env

        def boom():
            raise RuntimeError("库读不出来")

        monkeypatch.setattr(app.promise, "due_soon", boom)
        assert "判断不了" in promise_due_line(app)