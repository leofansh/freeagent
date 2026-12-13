"""「该催了」那一行（V1.325）：别人欠我的那一半也要浮上来。

承诺行（V1.319）管**我欠别人**；这一行管**别人欠我**。排序层早就在算
``OVERDUE_WAIT``，但那条信号只在排序里体现 —— 一件排到第五位的事务，
用户看不出「它是被该催了才排上来的」。

钉住三件事：

* 判据与排序层**同一个**（``follow_up_at`` 已过），不新造窗口；
* 没设跟进日的不算（「在等」不等于「该催」）；
* 只读、只一句，多的只报数。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl, run_due
from freeagent.domain import WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.cli.app import waiting_due_line

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    yield app, app.roles.create("工作")
    app.close()


def _waiting(app, role, title, *, who="张总", follow_shift=timedelta(days=-2)):
    task = app.tasks.create(title, [role.id])
    return app.tasks.block(
        task.id,
        WaitingOn(
            kind=WaitingKind.PERSON,
            who_or_what=who,
            since=NOW + timedelta(days=-5),
            follow_up_at=None if follow_shift is None else NOW + follow_shift,
        ),
        reason="放一放",
    )


class TestLine:
    def test_empty(self, env) -> None:
        app, _ = env
        assert waiting_due_line(app) == ""

    def test_no_follow_up_is_quiet(self, env) -> None:
        app, role = env
        _waiting(app, role, "在等报价", follow_shift=None)
        assert waiting_due_line(app) == ""

    def test_future_follow_up_is_quiet(self, env) -> None:
        app, role = env
        _waiting(app, role, "周五再问", follow_shift=timedelta(days=2))
        assert waiting_due_line(app) == ""

    def test_overdue_wait_is_named(self, env) -> None:
        app, role = env
        _waiting(app, role, "在等报价单")
        line = waiting_due_line(app)
        assert "该催了：1 件" in line
        assert "在等报价单" in line and "张总" in line and "已过 2 天" in line
        assert "/nudge" in line

    def test_three_or_more_only_reports_count(self, env) -> None:
        app, role = env
        for i in range(3):
            _waiting(app, role, f"第{i + 1}件", follow_shift=timedelta(days=-(i + 1)))
        line = waiting_due_line(app)
        assert "该催了：3 件" in line
        assert "等 3 件" in line

    def test_closed_task_drops_out(self, env) -> None:
        app, role = env
        blocked = _waiting(app, role, "已经拿到的东西")
        app.tasks.complete(blocked.id)
        assert waiting_due_line(app) == ""


class TestWhereItShowsUp:
    def test_today_screen_carries_it(self, env) -> None:
        import io

        app, role = env
        _waiting(app, role, "在等报价单")
        buf = io.StringIO()
        Repl(app, out=buf)._cmd_today([])
        assert "该催了：1 件" in buf.getvalue()

    def test_run_due_carries_it(self, env) -> None:
        app, role = env
        _waiting(app, role, "在等报价单")
        lines: list[str] = []
        run_due(app, out=lines.append)
        assert any("该催了：1 件" in line for line in lines)