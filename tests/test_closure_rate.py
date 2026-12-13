"""闭环率：近 7 天办成几件、其中几件逾期才办成、弃掉几件（V1.304）。

这是三条验收里第一条（不漏事）唯一能算出**率**的地方 —— 之前它能说
「现在有 3 件在拖」，答不了一句「这周交出去的活最后办成没有」。

口径的边界比数字重要，所以钉子都钉在边界上：

* **弃掉不算办成**：放弃是「决定不办」，与办成是两件事；合在一起就是把
  放弃包装成成绩。
* **没设 due_time 的事不算迟到也不算按期**：没有到期时刻就没有「是否按期」
  这回事，硬归类是编数据。
* **用 due_time 判迟到，不用 scheduled_for**：排期是「打算哪天做」，拿它
  算迟到会把顺延过的事全算成迟到。
* 读不出来写「没算出来」，不写 0。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.scorecard import CLOSURE_DAYS, ScorecardService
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
        repo=app.scorecard_repo, task_repo=app.task_repo,
    )


def _make(app: App, role, title: str, *, due: datetime | None = None):
    return app.tasks.create(title, [role.id], due_time=due)


class TestClosure:
    def test_done_on_time(self, env) -> None:
        app, _repl, _buf, clock, role = env
        task = _make(app, role, "按期办完", due=datetime(2026, 10, 21, 18, 0))
        app.tasks.complete(task.id)
        card = _svc(app, clock).snapshot()
        assert (card.closed_recent, card.late_closed_recent) == (1, 0)

    def test_done_late_counts_as_late(self, env) -> None:
        """到期时刻已过才关 = 逾期才办成。判据是 due_time，不是排期。"""
        app, _repl, _buf, clock, role = env
        task = _make(app, role, "拖到过期", due=datetime(2026, 10, 19, 18, 0))
        app.tasks.complete(task.id)
        card = _svc(app, clock).snapshot()
        assert (card.closed_recent, card.late_closed_recent) == (1, 1)

    def test_no_due_time_is_neither_late_nor_on_time(self, env) -> None:
        app, _repl, _buf, clock, role = env
        task = _make(app, role, "没定到期")
        app.tasks.complete(task.id)
        card = _svc(app, clock).snapshot()
        assert card.closed_recent == 1
        assert card.late_closed_recent == 0, "没定到期就不是迟到，也不该算进按期"

    def test_dropped_is_not_a_win(self, env) -> None:
        app, _repl, _buf, clock, role = env
        task = _make(app, role, "决定不办了")
        app.tasks.drop(task.id)
        card = _svc(app, clock).snapshot()
        assert card.closed_recent == 0, "弃掉不是办成"
        assert card.dropped_recent == 1

    def test_outside_window_is_not_counted(self, env) -> None:
        """窗口是近 7 天：19 天前办完的不进这个数。"""
        app, _repl, _buf, clock, role = env
        old = _make(app, role, "很久以前办完")
        app.tasks.complete(old.id)
        # 把它挪到窗口之外（直接改库：这条只测读取窗口）
        app.conn.execute(
            "UPDATE tasks SET completed_at = ? WHERE id = ?",
            ("2026-10-02T09:00:00", old.id),
        )
        card = _svc(app, clock).snapshot()
        assert card.closed_recent == 0

    def test_window_length_is_a_named_constant(self) -> None:
        assert CLOSURE_DAYS == 7


class TestClosureText:
    def test_line_carries_the_numbers(self, env) -> None:
        app, repl, buf, _clock, role = env
        a = _make(app, role, "逾期才办成的那件", due=datetime(2026, 10, 19, 18, 0))
        app.tasks.complete(a.id)
        b = _make(app, role, "按期办成的那件", due=datetime(2026, 10, 21, 18, 0))
        app.tasks.complete(b.id)
        c = _make(app, role, "弃掉的那件")
        app.tasks.drop(c.id)
        repl.handle("/scorecard")
        text = buf.getvalue()
        assert "近 7 天办成 2 件" in text
        assert "逾期才办成 1" in text
        assert "按期 1" in text
        assert "弃掉 1 件" in text

    def test_nothing_closed_is_worded_plainly(self, env) -> None:
        app, repl, buf, _clock, _role = env
        repl.handle("/scorecard")
        assert "近 7 天没有关掉的事" in buf.getvalue()

    def test_unknown_is_not_zero(self) -> None:
        from freeagent.services.scorecard import Scorecard

        text = Scorecard(closed_recent=None, late_closed_recent=None).lines()[0]
        assert "没算出来" in text
        assert "办成 0 件" not in text

    def test_missing_task_repo_says_unknown(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        svc = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
        )
        card = svc.snapshot()
        assert card.closed_recent is None
        assert "近来办成件数" in card.gaps


class TestClosureTrend:
    def test_snapshot_records_the_three_cells(self, env) -> None:
        app, _repl, _buf, clock, role = env
        task = _make(app, role, "办成一件", due=datetime(2026, 10, 21, 18, 0))
        app.tasks.complete(task.id)
        assert _svc(app, clock).record() is True
        row = app.scorecard_repo.recent(7, upto="2026-10-21")[0]
        assert (row.closed_7d, row.late_closed_7d, row.dropped_7d) == (1, 0, 0)

    def test_trend_shows_closed_line(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        for day, closed in (("2026-10-19", 1), ("2026-10-21", 4)):
            app.scorecard_repo.save(
                day, overdue_wait=0, overdue_promise=0, due_today=0,
                memory_total=0, review_open=0, captured=0, approvals=0,
                closed_7d=closed, late_closed_7d=0, dropped_7d=0,
                ts=NOW,
            )
        lines = _svc(app, clock).trend()
        closed_line = next(ln for ln in lines if "近七天办成" in ln)
        assert "1 → 4" in closed_line
        assert "往上走" in closed_line