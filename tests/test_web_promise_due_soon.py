"""Web 承诺视图的「临期」标（V1.320）：与终端同一个窗口，不自己发明口径。

上一次（V1.319）终端与 ``run-due`` 会说「24 小时内到期 N 条」，但 Web 的
承诺页只看得见「已逾期」—— 两处口径不同，症状是「终端说快到了，网页上
看不出来」。这一组测试就钉住三件事：

* 窗口与 ``PromiseService.due_soon`` 一致（闭区间、同一个常量）；
* ``due_soon`` 与 ``overdue`` 互不重叠（同一条不会两个标都亮）；
* 不知道 ``now`` 时一个标都不亮 —— 不猜。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.web import endpoints_pending
from freeagent.web import serialize

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    yield app, app.roles.create("工作")
    app.close()


def _promise(app, role, statement, shifts):
    task = app.tasks.create(f"兑现：{statement}", [role.id])
    return app.promise.promise(
        statement, contact_name="张总", promised_for=NOW + shifts, task_id=task.id
    )


def _payload(app):
    return endpoints_pending.promises(app)


class TestDueSoonFlag:
    def test_within_window_is_flagged(self, env) -> None:
        app, role = env
        _promise(app, role, "周三前给报价", timedelta(hours=5))
        row = _payload(app)["items"][0]
        assert row["due_soon"] is True
        assert row["overdue"] is False

    def test_far_away_is_not_flagged(self, env) -> None:
        app, role = env
        _promise(app, role, "下周再说", timedelta(hours=25))
        assert _payload(app)["items"][0]["due_soon"] is False

    def test_overdue_and_due_soon_never_both_on(self, env) -> None:
        """两个标互斥 —— 同一件事亮两次比漏一次更糟。"""
        app, role = env
        _promise(app, role, "昨天就该给", timedelta(hours=-3))
        row = _payload(app)["items"][0]
        assert row["overdue"] is True
        assert row["due_soon"] is False

    def test_exact_edge_counts(self, env) -> None:
        app, role = env
        _promise(app, role, "正好一天后", timedelta(hours=24))
        assert _payload(app)["items"][0]["due_soon"] is True

    def test_count_is_summed(self, env) -> None:
        app, role = env
        _promise(app, role, "一小时内", timedelta(hours=1))
        _promise(app, role, "两小时后", timedelta(hours=2))
        _promise(app, role, "下个月", timedelta(days=30))
        data = _payload(app)
        assert data["count"] == 3
        assert data["due_soon_count"] == 2

    def test_without_now_nothing_is_flagged(self, env) -> None:
        """不知道「现在」就一个标都不打 —— 不猜。"""
        app, role = env
        _promise(app, role, "周三前给报价", timedelta(hours=5))
        items = app.promise.open_promises()
        data = serialize.promises_payload(items, {})
        assert data["items"][0]["due_soon"] is False
        assert data["due_soon_count"] == 0

    def test_overdue_flag_still_works(self, env) -> None:
        """老字段一个都不能少 —— Web 页还在用它上色。"""
        app, role = env
        _promise(app, role, "昨天就该给", timedelta(hours=-3))
        assert _payload(app)["items"][0]["overdue"] is True