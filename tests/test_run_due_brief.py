"""run-due 的晨报抬头（V1.322）：每天 9:00 那一句「今天有多少事」。

CEO 秘书和记事本的分水岭之一就是**主动上门**。而系统里唯一会自己出声的
时刻就是每天 9:00 那条宿主检查 —— 它此前只说常设指令、承诺临期与桥接
状态，从不说「今天几件事」。这一版补上抬头，且**只报 TodayView 已有的数**：
自己再算一遍「什么算逾期」，就会与 ``/today`` 的口径漂移。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import run_due
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)
TODAY = date(2026, 12, 9)


@pytest.fixture()
def env(tmp_path: Path):
    app = build_app(tmp_path / "agent.db", clock=FrozenClock(NOW), energy_windows=EnergyWindows())
    yield app, app.roles.create("工作")
    app.close()


def _lines(app) -> list[str]:
    out: list[str] = []
    run_due(app, out=out.append)
    return out


def _brief(lines: list[str]) -> str:
    hit = [line for line in lines if line.startswith("今天 ·")]
    assert hit, f"没有晨报抬头：{lines}"
    return hit[0]


class TestBrief:
    def test_empty_day_is_silent(self, env) -> None:
        """空的一天不说话 —— 与 run-due 既有的静默原则同一条：日志里天天一句
        「0 件事」会稀释真正该看的那几行。"""
        app, _ = env
        assert not [line for line in _lines(app) if line.startswith("今天 ·")]

    def test_counts_todays_items(self, env) -> None:
        app, role = env
        for i in range(2):
            app.tasks.create(f"今天第{i + 1}件", [role.id], scheduled_for=TODAY)
        assert "今天 · 2026-12-09 · 2 件事" in _brief(_lines(app))

    def test_unscheduled_and_future_are_reported(self, env) -> None:
        app, role = env
        app.tasks.create("没排期的一件", [role.id])
        app.tasks.create("下周三的一件", [role.id], scheduled_for=date(2026, 12, 16))
        line = _brief(_lines(app))
        assert "0 件事" in line
        assert "另有 1 条没排期" in line
        assert "1 条排在后面" in line
        assert "2026-12-16" in line

    def test_broken_view_says_so(self, env, monkeypatch) -> None:
        app, _ = env

        def boom():
            raise RuntimeError("今天视图炸了")

        monkeypatch.setattr(app.today, "view", boom)
        lines = _lines(app)
        assert any("今天：读不出来" in line for line in lines)