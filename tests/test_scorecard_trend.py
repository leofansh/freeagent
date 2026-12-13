"""趋势：一天一行的自评数字（V1.303）。

「成熟度可见」的第二块砖。上一版只有**当下**那一屏 —— 而只有当下，
就分不出「一直不拖」与「从拖到不拖」，后者才是秘书在长本事。

这一版的全部风险都在「一行数字怎么记」上，所以钉子都钉在边界：

* 一天**一行**：开工是每天都会发生好几次的事，不同步幂等就会长成一片尖点。
* 算不出来的落 ``NULL`` 而不是 0：0 是「确实没有」，``NULL`` 是「不知道」；
  混在一起，一条下跌的线可能只是那天库坏了。
* 缺的日子**不补行、不补 0**：补出来的曲线是编的。
* 记不上**不许挡开工**：它只是天气记录，不是开工条件。
"""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.scorecard import ScorecardService
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 10, 21, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(
        tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows()
    )
    role = app.roles.create("工作")
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf, clock, role
    app.close()


def _svc(app: App, clock) -> ScorecardService:
    return ScorecardService(
        nudge=app.nudge, today=app.today, memory=app.memory,
        pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
        repo=app.scorecard_repo,
    )


def _waiting(app: App, role, *, follow_up_at: datetime, title="等张总回合同"):
    return app.tasks.create(
        title,
        [role.id],
        kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            kind=WaitingKind.PERSON,
            who_or_what="张总回合同",
            since=datetime(2026, 10, 10, 9, 0),
            follow_up_at=follow_up_at,
        ),
    )


class TestRecord:
    def test_one_row_per_day(self, env) -> None:
        """同一天记三次还是一条 —— 开工是每天都发生好几次的事。"""
        app, _repl, _buf, clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        svc = _svc(app, clock)
        assert svc.record() is True
        assert svc.record() is True
        svc.record()
        rows = app.scorecard_repo.recent(7, upto="2026-10-21")
        assert len(rows) == 1
        assert rows[0].day == "2026-10-21"
        assert rows[0].overdue == 1

    def test_unknown_lands_as_null_not_zero(self, env) -> None:
        """算不出来的那项落 NULL：记成 0 等于在趋势线上编数。"""
        app, _repl, _buf, clock, _role = env

        class _Boom:
            def count(self):
                raise RuntimeError("库坏了")

        svc = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=_Boom(), approvals=app.approvals, clock=clock,
            repo=app.scorecard_repo,
        )
        svc.record()
        row = app.scorecard_repo.recent(7, upto="2026-10-21")[0]
        assert row.captured is None
        assert row.overdue == 0, "别的项照记 —— 一项坏不该让整条快照空着"

    def test_no_repo_is_a_noop(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        svc = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
        )
        assert svc.record() is False

    def test_record_never_raises(self, env) -> None:
        """仓坏了也不许把开工流程带崩。"""
        app, _repl, _buf, clock, _role = env

        class _BadRepo:
            def save(self, *a, **kw):
                raise RuntimeError("磁盘满了")

        svc = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
            repo=_BadRepo(),
        )
        assert svc.record() is False

    def test_run_records_a_row(self, env, monkeypatch) -> None:
        """开工就记一笔 —— 趋势的料得有人放进去。"""
        app, repl, _buf, _clock, _role = env

        def _eof(_prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", _eof)
        repl.run()
        assert len(app.scorecard_repo.recent(7, upto="2026-10-21")) == 1


class TestTrend:
    def _seed(self, app, rows: list[tuple[str, int | None, int]]) -> None:
        for day, overdue, review in rows:
            app.scorecard_repo.save(
                day, overdue_wait=overdue, overdue_promise=0,
                due_today=0, memory_total=3, review_open=review,
                captured=0, approvals=0,
                ts=datetime(2026, 10, 21, 9, 0),
            )

    def test_one_day_says_need_two(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        self._seed(app, [("2026-10-21", 2, 1)])
        text = " ".join(_svc(app, clock).trend())
        assert "两天以上" in text

    def test_series_shows_the_shape(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        self._seed(app, [
            ("2026-10-19", 4, 3), ("2026-10-20", 3, 2), ("2026-10-21", 1, 1),
        ])
        lines = _svc(app, clock).trend()
        overdue = next(ln for ln in lines if "逾期件数" in ln)
        assert "4 → 3 → 1" in overdue
        assert "往下走" in overdue

    def test_unknown_day_is_a_dash_not_a_zero(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        self._seed(app, [
            ("2026-10-19", 4, 3), ("2026-10-20", None, 2), ("2026-10-21", 2, 1),
        ])
        overdue = next(
            ln for ln in _svc(app, clock).trend() if "逾期件数" in ln
        )
        assert "4 → — → 2" in overdue
        assert "4 → 0" not in overdue

    def test_missing_day_is_not_filled(self, env) -> None:
        """中间那天没记，就不出现 —— 不补行、不补 0（补出来的线是编的）。"""
        app, _repl, _buf, clock, _role = env
        self._seed(app, [("2026-10-19", 4, 3), ("2026-10-21", 2, 1)])
        overdue = next(
            ln for ln in _svc(app, clock).trend() if "逾期件数" in ln
        )
        assert "近 2 天" in overdue and "4 → 2" in overdue

    def test_broken_repo_says_so(self, env) -> None:
        app, _repl, _buf, clock, _role = env

        class _BadRepo:
            def recent(self, *a, **kw):
                raise RuntimeError("库坏了")

        svc = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
            repo=_BadRepo(),
        )
        assert "读不出来" in svc.trend()[0]

    def test_command_shows_trend(self, env) -> None:
        app, repl, buf, _clock, _role = env
        self._seed(app, [("2026-10-19", 4, 3), ("2026-10-21", 1, 1)])
        repl.handle("/scorecard")
        text = buf.getvalue()
        assert "近 2 天逾期件数" in text
        assert "往下走" in text

    def test_viewing_still_writes_nothing(self, env) -> None:
        """看趋势是只读的：`/scorecard` 不落行，只有开工才落。"""
        app, repl, _buf, clock, _role = env
        self._seed(app, [("2026-10-19", 4, 3), ("2026-10-21", 1, 1)])
        before = app.conn.total_changes
        repl.handle("/scorecard")
        assert app.conn.total_changes == before


class TestCorrectionsTrend:
    """改动率那条线（V1.314）：画的是滚动件数，不是比率；历史行留断点。"""

    def test_record_keeps_the_rolling_count(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        entry = app.memory.add("汇报先给结论", kind="偏好")
        app.memory.edit(entry.id, "汇报先给结论，再给依据")
        assert _svc(app, clock).record() is True
        row = app.scorecard_repo.recent(7, upto="2026-10-21")[0]
        assert row.corrections_7d == 1

    def test_trend_draws_the_line(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        for day, count in (("2026-10-19", 3), ("2026-10-21", 1)):
            app.scorecard_repo.save(
                day, overdue_wait=0, overdue_promise=0, due_today=0,
                memory_total=0, review_open=0, captured=0, approvals=0,
                corrections_7d=count, ts=NOW,
            )
        line = next(
            ln for ln in _svc(app, clock).trend() if "近七天被改动" in ln
        )
        assert "3 → 1" in line
        assert "往下走" in line

    def test_old_rows_show_a_gap_not_a_zero(self, env) -> None:
        """V1.303 那批历史行没有这一格 —— 画成「—」，不补 0。"""
        app, _repl, _buf, clock, _role = env
        for day in ("2026-10-19", "2026-10-20"):
            app.scorecard_repo.save(
                day, overdue_wait=0, overdue_promise=0, due_today=0,
                memory_total=0, review_open=0, captured=0, approvals=0,
                ts=NOW,
            )
        line = next(
            ln for ln in _svc(app, clock).trend() if "近七天被改动" in ln
        )
        assert "— → —" in line
