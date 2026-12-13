"""三行提示只有一份文案（V1.326）：Web 今日页与终端说同一句话。

此前这三行各长在各自的出口上 —— 承诺临期（V1.319）与「该催了」（V1.325）
写死在 ``cli/app.py``，晨报抬头（V1.322）写在 ``run_due`` 里。结果是
**终端说得出、网页上看不见**：同一个「承诺快到了」，换个入口就消失。

这一版把「说什么」搬到 ``services/hints.py``，三个出口都调它。钉住：

* 三条都是**只读 + 空就空**（没有内容不占位）；
* 晨报抬头**空的一天不说话**（``run-due`` 的静默契约不能被抬头破坏）；
* Web 的 ``/api/today`` 真的带上了这几行，顺序与终端一致（欠我 → 我讨 → 今天）；
* ``cli/app.py`` 的老名字仍能用（老测试/老调用点不因搬家而断）。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli import app as cli_app
from freeagent.domain import WaitingKind, WaitingOn
from freeagent.services import hints
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.web import routes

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


class TestModuleIsTheOnlyCopy:
    def test_cli_still_exposes_the_same_functions(self) -> None:
        # 搬家不搬家对调用点透明：老名字必须是同一批函数，不是复制品。
        assert cli_app.promise_due_line is hints.promise_due_line
        assert cli_app.waiting_due_line is hints.waiting_due_line

    def test_three_lines_are_empty_on_a_clean_book(self, env) -> None:
        app, _ = env
        assert hints.promise_due_line(app) == ""
        assert hints.waiting_due_line(app) == ""
        assert hints.brief_line(app) == ""
        assert hints.today_hints(app) == []

    def test_all_three_speak_once_there_is_content(self, env) -> None:
        app, role = env
        _promise(app, role, "周五前给报价", timedelta(hours=3))
        _waiting(app, role, "等对账单")
        app.tasks.create("写周报", [role.id])
        lines = hints.today_hints(app)
        # 顺序与终端一致：我欠 → 我讨 → 今天。
        assert lines[0].startswith("承诺：24 小时内到期 1 条")
        assert lines[1].startswith("该催了：1 件")
        # 承诺/等候那两件不带 due_time，所以「今天」是 0 件而另有没排期的 ——
        # 这里只钉接上的顺序，不重复钉 TodayView 自己的算法。
        assert lines[2].startswith("今天 · ")
        assert "没排期" in lines[2]

    def test_brief_is_silent_on_a_day_without_work(self, env) -> None:
        # 空的一天不说话 —— 抬头不能成为每天一条的噪音。
        app, _ = env
        assert hints.brief_line(app) == ""

    def test_unscheduled_only_still_speaks(self, env) -> None:
        # 今天排 0 件、但有没排期的：这不是「没事」，得说。
        app, role = env
        app.tasks.create("还没定日子的事", [role.id])
        line = hints.brief_line(app)
        assert "0 件事" in line
        assert "没排期" in line


class TestTodayEndpointCarriesHints:
    def _get_today(self, app):
        return routes.READ_ROUTES["/api/today"](app, {})

    def test_payload_has_hints_list(self, env) -> None:
        app, _ = env
        payload = self._get_today(app)
        assert payload["hints"] == []
        # 原有字段一个不少 —— 这里是「加一栏」，不是「换一份」。
        assert "items" in payload

    def test_payload_hints_same_text_as_terminal(self, env) -> None:
        app, role = env
        _promise(app, role, "周五前给报价", timedelta(hours=3))
        _waiting(app, role, "等对账单")
        payload = self._get_today(app)
        assert payload["hints"] == hints.today_hints(app)
        assert len(payload["hints"]) == 3


class TestFailsLoudlyNotSilently:
    def test_broken_service_says_cannot_tell(self, env) -> None:
        # 读不出来时宁可说「判断不了」，也不能显示成「没有」——
        # 后者会让人以为账很干净。
        app, _ = env

        class _Broken:
            def due_soon(self):
                raise RuntimeError("boom")

        app.promise = _Broken()  # type: ignore[assignment]
        assert "判断不了" in hints.promise_due_line(app)