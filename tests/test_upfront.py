"""主动上门汇报（V1.334）：一天只敲一次门，并且说得比上次准。

V1.300 只在终端开工时报一句「N 件在拖」，每次启动都说，且只说件数。
两处都会让它失效：一天开五次终端就念五遍（第三遍起它就是开机横幅），
而「3 件在拖」这句话昨天说、今天说一模一样。

钉住四件事：

* **一天一次**：``daily_digests`` 里按用途占坑（``upfront:<日期>``），
  当天第二个出口安静；换一天照说。
* **零候选不说、也不占坑**：早上没事、下午才冒出一件，下午那趟仍要说。
* **跟上次比**：拿 ``scorecard_days`` 里已记的逾期件数当基准（与
  ``nudge.targets`` 同口径）；没有历史行或那一格是 ``NULL`` 时不说对比 ——
  「不知道上次几件」不能当成「上次 0 件」。
* **坏了自己说**：统计读不出来明说判不了，不安静地当成没事。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import run_due
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.domain.enums import WaitingKind
from freeagent.services.tasks import WaitingOn
from freeagent.services.upfront import UPFRONT_KEY_PREFIX, upfront_line

NOW = datetime(2026, 12, 14, 9, 0)
TODAY = date(2026, 12, 14)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    yield app, app.roles.create("工作"), clock
    app.close()


def _promise_overdue(app, role, statement="周五前给报价", *, days=2):
    task = app.tasks.create(f"兑现：{statement}", [role.id])
    app.promise.promise(
        statement,
        contact_name="张总",
        promised_for=NOW - timedelta(days=days),
        task_id=task.id,
    )
    return task


def _record_previous(app, day: date, *, wait: int | None, promise: int | None):
    """把「上一次开工」那一刻的自评写进 ``scorecard_days``（只写需要的两格）。"""
    app.scorecard_repo.save(
        day.isoformat(),
        overdue_wait=wait,
        overdue_promise=promise,
        due_today=0,
        memory_total=0,
        review_open=0,
        captured=0,
        approvals=0,
        ts=datetime.combine(day, datetime.min.time()),
    )


class TestWhatItSays:
    def test_empty_book_is_silent(self, env) -> None:
        app, _, _ = env
        assert upfront_line(app) == ""

    def test_counts_and_names_the_oldest(self, env) -> None:
        app, role, _ = env
        _promise_overdue(app, role)
        line = upfront_line(app)
        assert line.startswith("先报一句")
        assert "1 件在拖" in line
        assert "兑现：周五前给报价" in line
        assert "我答应对方的还欠着" in line
        assert "/today" in line

    def test_waiting_reads_as_waiting(self, env) -> None:
        app, role, _ = env
        task = app.tasks.create("等对方回合同", [role.id])
        app.tasks.block(
            task.id,
            WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what="张总",
                since=NOW - timedelta(days=3),
                follow_up_at=NOW - timedelta(days=3),
            ),
        )
        line = upfront_line(app)
        assert "我在等对方" in line

    def test_second_item_is_counted_not_listed(self, env) -> None:
        app, role, _ = env
        _promise_overdue(app, role, "给报价", days=3)
        _promise_overdue(app, role, "回合同", days=1)
        line = upfront_line(app)
        assert "2 件在拖" in line
        assert "另有的看 /today" in line
        assert "回合同" not in line

    def test_broken_stats_says_cannot_tell(self, env) -> None:
        app, _, _ = env

        class _Broken:
            def targets(self, now=None):
                raise RuntimeError("boom")

        app.nudge = _Broken()  # type: ignore[assignment]
        assert "判不了" in upfront_line(app)


class TestTodayIsDue:
    """「今天就得交」也算上门候选（V1.404）。

    原来的门槛只到逾期。可「今天要交」有明确的失败时刻：今天不问，
    明天就晚了 —— 它不是日程提醒，是今天之内必须落到手上的事。
    """

    def test_a_due_today_still_gets_a_word(self, env) -> None:
        app, role, _ = env
        task = app.tasks.create("把报价单发给财务", [role.id])
        app.tasks.set_due_time(task.id, datetime.combine(TODAY, datetime.min.time()).replace(hour=23, minute=59))

        line = upfront_line(app)

        assert "今天就得交" in line, line
        assert "把报价单发给财务" in line, line

    def test_a_late_one_says_how_late(self, env) -> None:
        app, role, _ = env
        task = app.tasks.create("交季度报表", [role.id])
        app.tasks.set_due_time(task.id, NOW - timedelta(days=2))

        line = upfront_line(app)

        assert "2 天前交" in line, line

    def test_tomorrows_is_not_today(self, env) -> None:
        app, role, _ = env
        task = app.tasks.create("把报价单发给财务", [role.id])
        app.tasks.set_due_time(task.id, NOW + timedelta(days=1))

        assert upfront_line(app) == ""

    def test_an_overdue_promise_still_wins(self, env) -> None:
        """两样都有时只说逾期那一类 —— 已经错了的比将错的更要紧。"""
        app, role, _ = env
        _promise_overdue(app, role)
        task = app.tasks.create("把报价单发给财务", [role.id])
        app.tasks.set_due_time(task.id, NOW)

        line = upfront_line(app)

        assert "件在拖" in line, line
        assert "今天就得交" not in line, line

    def test_the_due_word_also_burns_today_slot(self, env) -> None:
        app, role, _ = env
        task = app.tasks.create("把报价单发给财务", [role.id])
        app.tasks.set_due_time(task.id, NOW)

        assert upfront_line(app) != ""
        assert upfront_line(app) == ""


class TestOncePerDay:
    def test_second_time_the_same_day_is_silent(self, env) -> None:
        app, role, _ = env
        _promise_overdue(app, role)
        assert upfront_line(app) != ""
        assert upfront_line(app) == ""

    def test_next_day_speaks_again(self, env) -> None:
        app, role, clock = env
        _promise_overdue(app, role)
        assert upfront_line(app) != ""
        clock.advance(days=1)
        assert upfront_line(app) != ""

    def test_empty_morning_does_not_burn_the_slot(self, env) -> None:
        """早上没事不占坑：下午冒出一件逾期，当天仍说得出口。"""
        app, role, _ = env
        assert upfront_line(app) == ""
        _promise_overdue(app, role)
        assert upfront_line(app) != ""

    def test_key_is_namespaced(self, env) -> None:
        """与每日总览（纯日期键）同表不同键，不能互相吞掉当天的机会。"""
        app, role, _ = env
        _promise_overdue(app, role)
        upfront_line(app)
        assert app.daily_digests.already_sent(TODAY.isoformat()) is False
        assert app.daily_digests.already_sent(
            f"{UPFRONT_KEY_PREFIX}{TODAY.isoformat()}"
        )


class TestComparedWithLastTime:
    def test_fewer_than_last_time(self, env) -> None:
        app, role, _ = env
        _record_previous(app, TODAY - timedelta(days=1), wait=2, promise=1)
        _promise_overdue(app, role)
        assert "比上次少 2 件" in upfront_line(app)

    def test_more_than_last_time(self, env) -> None:
        app, role, _ = env
        _record_previous(app, TODAY - timedelta(days=1), wait=0, promise=0)
        _promise_overdue(app, role)
        _promise_overdue(app, role, "回合同")
        assert "比上次多 2 件" in upfront_line(app)

    def test_same_as_last_time(self, env) -> None:
        app, role, _ = env
        _record_previous(app, TODAY - timedelta(days=1), wait=0, promise=1)
        _promise_overdue(app, role)
        assert "和上次一样" in upfront_line(app)

    def test_no_history_no_comparison(self, env) -> None:
        app, role, _ = env
        _promise_overdue(app, role)
        line = upfront_line(app)
        assert "比上次" not in line
        assert "和上次" not in line

    def test_unknown_last_time_is_not_zero(self, env) -> None:
        """上次那格是 NULL（当时算不出来）→ 不说对比，不把「不知道」当 0。"""
        app, role, _ = env
        _record_previous(app, TODAY - timedelta(days=1), wait=None, promise=None)
        _promise_overdue(app, role)
        assert "比上次" not in upfront_line(app)


class TestAssemblyGaps:
    def test_bare_stub_is_silent(self) -> None:
        """``run-due`` 的降级装配只带 ``standing``：不是「没事」，是没这套装配。"""
        from types import SimpleNamespace

        assert upfront_line(SimpleNamespace(standing=None)) == ""


class TestRunDue:
    def test_host_run_says_it(self, env) -> None:
        app, role, _ = env
        _promise_overdue(app, role)
        out: list[str] = []
        run_due(app, out=out.append)
        assert any(s.startswith("先报一句") for s in out)

    def test_host_and_terminal_share_one_slot(self, env) -> None:
        """9:00 那条先说过了，晚上再开终端就不重复念。"""
        app, role, _ = env
        _promise_overdue(app, role)
        out: list[str] = []
        run_due(app, out=out.append)
        assert any(s.startswith("先报一句") for s in out)
        assert upfront_line(app) == ""