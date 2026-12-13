"""秘书自评（V1.302）：三条验收摊成一屏数。

《秘书级产品定义》§1.3 把定位收成一句「不会漏事、也不会替你乱决定的秘书」，
三条验收各要一项看得见的数。这一版只做「可见」的那一半 ——
口径全部复用既有服务，不加新判定，也不写库。

这里要钉住的其实是**边界**，不是数字：缺数不能显示成 0（那是谎话）、
不能因为看它一眼就把台账顺延（写库）、某一行坏了另外两行照样出。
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
from freeagent.services.scorecard import Scorecard, ScorecardService
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 10, 21, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf, clock, role
    app.close()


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


def _promised(app: App, role, *, promised_for: datetime, title="给张总交付报价单"):
    task = app.tasks.create(title, [role.id])
    app.promise.promise(
        "周三前给张总报价单",
        contact_name="张总",
        promised_for=promised_for,
        task_id=task.id,
    )
    return task


class TestScorecardFacts:
    def test_empty_start_is_zero_not_unknown(self, env) -> None:
        """空库是「算过了，确实没有」，不是「没算出来」—— 两者不能混。"""
        app, _repl, _buf, _clock, _role = env
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert card.overdue == 0
        assert card.due_today == 0
        assert card.memory_total == 0
        assert card.approvals == 0
        assert card.closed_recent == 0
        assert card.gaps == ()

    def test_overdue_split_by_direction(self, env) -> None:
        """「等对方」与「我欠对方」分开报：这两件事的处置正好相反。"""
        app, _repl, _buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        _waiting(app, role, follow_up_at=datetime(2026, 10, 19, 9, 0), title="等李总")
        _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert (card.overdue_wait, card.overdue_promise) == (2, 1)
        assert card.overdue == 3

    def test_due_today_counts_open_scheduled_today(self, env) -> None:
        app, _repl, _buf, _clock, role = env
        app.tasks.create("今天要做", [role.id], scheduled_for=date(2026, 10, 21))
        app.tasks.create("明天要做", [role.id], scheduled_for=date(2026, 10, 22))
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert card.due_today == 1

    def test_scorecard_does_not_rollover(self, env) -> None:
        """自评**不写库**：看一眼前三天的过期事务，不能把它顺延到今天。

        ``today.view()`` 会顺延（那是 /today 的职责）；自评刻意走
        ``scheduled_for`` —— 不然「看一眼」就把台账改了，而用户看不出来。
        """
        app, _repl, _buf, _clock, role = env
        task = app.tasks.create(
            "前天没做完", [role.id], scheduled_for=date(2026, 10, 19)
        )
        before = app.conn.total_changes
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert app.conn.total_changes == before
        assert card.due_today == 0, "过期的不算今天到期（它该走 /today 的顺延）"
        assert app.tasks.get(task.id).scheduled_for == task.scheduled_for

    def test_pending_approval_is_counted(self, env) -> None:
        app, _repl, _buf, _clock, role = env
        task = app.tasks.create("要批的事", [role.id])
        app.approvals.ask(
            "跑一条外部命令：cmd /c dir", task_id=task.id, requested_by="test",
        )
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert card.approvals == 1

    def test_missing_capture_says_unknown_not_zero(self, env) -> None:
        """一项读不出来：这一项是 None（屏幕上写「读不出来」），别项照报。"""
        app, _repl, _buf, _clock, _role = env

        class _Boom:
            def count(self):
                raise RuntimeError("库坏了")

        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=_Boom(), approvals=app.approvals, clock=app.clock, task_repo=app.task_repo,
            corrections=app.corrections,
        ).snapshot()
        assert card.captured is None
        assert "待归属" in card.gaps
        assert card.overdue == 0, "坏一项不该把整屏拖成空白"


class TestScorecardText:
    def test_zero_overdue_is_worded_as_clean(self) -> None:
        text = Scorecard().lines()[0]
        assert "逾期 0 件" in text and "眼下没有在拖的" in text

    def test_unknown_overdue_is_not_zero(self) -> None:
        text = Scorecard(overdue_wait=None, overdue_promise=None).lines()[0]
        assert "读不出来" in text and "逾期 0" not in text

    def test_approvals_unknown_says_so(self) -> None:
        assert "读不出来" in Scorecard(approvals=None).lines()[2]

    def test_review_open_counts_pairs_once(self, env) -> None:
        """一个对子算一处待整理，不是两条 —— 要处理的是「这一对」。"""
        app, _repl, _buf, _clock, _role = env
        app.memory.add("汇报先给结论，再给依据", kind="偏好")
        app.memory.add("汇报先给结论，再给依据啊", kind="偏好")
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=app.clock,
            corrections=app.corrections, task_repo=app.task_repo,
        ).snapshot()
        assert card.memory_total == 2
        assert card.review_open == 1


class TestScorecardCommand:
    def test_command_prints_three_lines(self, env) -> None:
        app, repl, buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        repl.handle("/scorecard")
        text = buf.getvalue()
        assert "秘书自评" in text
        for word in ("不漏事", "不误事", "不越权"):
            assert word in text
        assert "逾期 1 件" in text
        assert "只读" in text

    def test_command_is_read_only(self, env) -> None:
        app, repl, _buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        app.memory.add("汇报先给结论", kind="偏好")
        before = app.conn.total_changes
        repl.handle("/scorecard")
        assert app.conn.total_changes == before

    def test_broken_ledger_is_stated(self, env, monkeypatch) -> None:
        app, repl, buf, _clock, _role = env

        def _boom():
            raise RuntimeError("待批表坏了")

        monkeypatch.setattr(app.approvals, "pending_for_web", _boom)
        repl.handle("/scorecard")
        text = buf.getvalue()
        assert "读不出来" in text
        assert "不漏事" in text, "一项坏了，别项照出"


