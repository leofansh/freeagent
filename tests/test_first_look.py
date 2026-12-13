"""晨报里那句「先看哪件」（V1.328）：9:00 那一趟要说得出先干哪个。

报数回答「有没有事」，「先看」回答「先干哪个」—— 后者才是早上真正要的一句。
这句话此前只在 ``/today`` 与 Web 面板里，**要人先想起来打开**才算数；而
秘书长最该做的事，就是把「先想起来」这一步砍掉。

钉住四件事：

* 判据来自 ``AdvisorService``（不在这里另排一遍先后）；
* 账上空着就不说话（静默契约，与 ``run-due`` 的其它行同一条）；
* 读不出来说「判断不了」，不安静地当成「没事」；
* 它真的出现在 ``run-due`` 的输出里，位置在「今天 · …」之后。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import run_due
from freeagent.services import hints
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)
TODAY = date(2026, 12, 9)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    yield app, app.roles.create("工作")
    app.close()


def _promise_overdue(app, role, statement="周五前给报价"):
    task = app.tasks.create(f"兑现：{statement}", [role.id])
    app.promise.promise(
        statement,
        contact_name="张总",
        promised_for=NOW - timedelta(days=2),
        task_id=task.id,
    )
    return task


class TestLine:
    def test_empty_book_is_silent(self, env) -> None:
        app, _ = env
        assert hints.first_look_line(app) == ""

    def test_promise_overdue_is_first(self, env) -> None:
        app, role = env
        _promise_overdue(app, role)
        line = hints.first_look_line(app)
        assert line.startswith("先看：")
        assert "兑现：周五前给报价" in line
        assert "张总" in line

    def test_today_item_can_be_first(self, env) -> None:
        app, role = env
        app.tasks.create("写周报", [role.id], scheduled_for=TODAY)
        line = hints.first_look_line(app)
        assert "写周报" in line
        assert "今天排期" in line

    def test_second_item_is_counted_not_listed(self, env) -> None:
        app, role = env
        _promise_overdue(app, role, "给报价")
        _promise_overdue(app, role, "回合同")
        line = hints.first_look_line(app)
        assert "另有 1 件排后面" in line
        assert "回合同" not in line

    def test_long_fact_is_trimmed(self, env) -> None:
        app, role = env
        long_statement = "把华东区这一整年的报价口径与折扣梯度都重新过一遍再给我"
        _promise_overdue(app, role, long_statement)
        line = hints.first_look_line(app)
        assert "…" in line, line

    def test_broken_advisor_says_cannot_tell(self, env) -> None:
        app, _ = env

        class _Broken:
            def report(self):
                raise RuntimeError("boom")

        app.advisor = _Broken()  # type: ignore[assignment]
        assert "判断不了" in hints.first_look_line(app)


class TestRunDueOrder:
    def test_line_comes_after_today(self, env) -> None:
        app, role = env
        app.tasks.create("写周报", [role.id], scheduled_for=TODAY)
        out: list[str] = []
        run_due(app, out=out.append)
        today_at = next(i for i, s in enumerate(out) if s.startswith("今天 · "))
        look_at = next(i for i, s in enumerate(out) if s.startswith("先看："))
        assert look_at > today_at