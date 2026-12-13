"""「被改动」台账（V1.305）：人改过我记的东西几次。

三条验收里「不误事」一直没有运行时数 —— 记忆条数、待整理处数是**存量**，
不是质量。这一版在**改写发生的那一刻**记一笔结构化的账，屏上才敢说
「你改过我 3 次」。

这里要钉住的不是计数，而是**账本不撒谎**的几个边界：

1. 名字是「被改动」不是「判错」：改成本来那句不算（重复敲一遍不是纠错）；
2. 十分钟内改三次算**一次**（没有去抖的计数量的是手速）；
3. 删**单列**、不并进改动率（删里一半是收拾，并进去会让整理看着像犯错）；
4. 合并 / 确认 / 顺延**一律不算**（那是整理与决定，不是纠错）；
5. 记账失败**不许拦动作**（一笔账记不上不该让改记忆本身失败）。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.corrections import CORRECTION_DAYS
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.tasks import TaskService
from freeagent.services.scorecard import ScorecardService
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 13, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    yield app, clock
    app.close()


def _rows(app) -> list:
    return app.conn.execute(
        "SELECT kind, target_id, field, old_value, new_value, via"
        " FROM corrections ORDER BY at"
    ).fetchall()


def _card(app, clock):
    return ScorecardService(
        nudge=app.nudge, today=app.today, memory=app.memory,
        pending=app.pending, approvals=app.approvals, clock=clock,
        corrections=app.corrections,
        task_repo=app.task_repo,
    ).snapshot()


class TestRecorded:
    def test_edit_records_old_and_new(self, env) -> None:
        app, _clock = env
        entry = app.memory.add("周三和张总开会", kind="修正")
        app.memory.edit(entry.id, "周四和张总开会")

        rows = _rows(app)
        assert len(rows) == 1
        kind, target_id, field, old, new, via = rows[0]
        assert kind == "memory_edit"
        assert target_id == entry.id
        assert field == "content"
        # 全文都留：「当初记的是什么」只有这一刻还拿得到。
        assert old == "周三和张总开会"
        assert new == "周四和张总开会"
        assert via == "repl"
        assert app.memory.correction_counts() == (1, 0)

    def test_editing_to_the_same_text_is_not_a_correction(self, env) -> None:
        """重复敲了一遍、或界面重放一次，不是纠错 —— 记进去就是脏账。"""
        app, _clock = env
        entry = app.memory.add("回复先给结论", kind="约定")
        app.memory.edit(entry.id, "  回复先给结论  ")   # 只差空白
        assert app.memory.correction_counts() == (0, 0)

    def test_edit_missing_id_records_nothing(self, env) -> None:
        app, _clock = env
        assert app.memory.edit("mem-nope", "随便") is None
        assert app.memory.correction_counts() == (0, 0)

    def test_delete_keeps_the_text(self, env) -> None:
        """删掉的那条正文留在账上 —— 否则「删了什么」就永远查不到。"""
        app, _clock = env
        entry = app.memory.add("王工负责验收", kind="修正")
        assert app.memory.delete(entry.id) is True

        rows = _rows(app)
        assert [r[0] for r in rows] == ["memory_delete"]
        assert rows[0][3] == "王工负责验收"
        assert rows[0][4] == ""
        # 删**单列**：不计进「改过几次」那个数。
        assert app.memory.correction_counts() == (0, 1)

    def test_delete_missing_records_nothing(self, env) -> None:
        app, _clock = env
        assert app.memory.delete("mem-nope") is False
        assert app.memory.correction_counts() == (0, 0)


class TestDebounce:
    def test_three_quick_edits_count_once(self, env) -> None:
        """一边看一边改：十分钟内三次改动是一次改动，最后一版才算数。"""
        app, clock = env
        entry = app.memory.add("下周交周报", kind="约定")
        app.memory.edit(entry.id, "下周二交周报")
        clock.advance(minutes=3)
        app.memory.edit(entry.id, "下周三交周报")
        clock.advance(minutes=3)
        app.memory.edit(entry.id, "下周四交周报")

        rows = _rows(app)
        assert len(rows) == 1
        assert app.memory.correction_counts() == (1, 0)
        # 只把「改成了什么」往前推，不新增行；old 仍是最初那句。
        assert rows[0][3] == "下周交周报"
        assert rows[0][4] == "下周四交周报"

    def test_after_the_window_it_counts_again(self, env) -> None:
        app, clock = env
        entry = app.memory.add("预算 30 万", kind="修正")
        app.memory.edit(entry.id, "预算 35 万")
        clock.advance(minutes=11)
        app.memory.edit(entry.id, "预算 40 万")
        assert app.memory.correction_counts() == (2, 0)

    def test_debounce_is_per_entry(self, env) -> None:
        """去抖按「这一条」，不是按时间戳批处理：两条各改一次是两次。"""
        app, _clock = env
        one = app.memory.add("偏好早上开会", kind="偏好")
        two = app.memory.add("偏好下午看材料", kind="偏好")
        app.memory.edit(one.id, "偏好上午开会")
        app.memory.edit(two.id, "偏好傍晚看材料")
        assert app.memory.correction_counts() == (2, 0)


class TestNotCorrections:
    def test_merge_is_not_a_correction(self, env) -> None:
        """合并是「两条都对，只是重了」—— 算进去等于把整理做成错误。"""
        app, _clock = env
        keep = app.memory.add("张总喜欢先看结论", kind="偏好")
        drop = app.memory.add("张总习惯先看结论", kind="偏好")
        assert app.memory.merge(keep.id, [drop.id]) is not None
        assert app.memory.correction_counts() == (0, 0)

    def test_confirm_is_not_a_correction(self, env) -> None:
        """确认 = 「还留着」，是正反馈，不是纠错。"""
        app, _clock = env
        entry = app.memory.add("周五之前给报价", kind="约定")
        app.memory.confirm(entry.id)
        assert app.memory.correction_counts() == (0, 0)

    def test_outside_the_window(self, env) -> None:
        app, clock = env
        entry = app.memory.add("周三和张总开会", kind="修正")
        app.memory.edit(entry.id, "周四和张总开会")
        clock.advance(days=CORRECTION_DAYS + 1)
        assert app.memory.correction_counts() == (0, 0)


class TestLedgerNeverBlocks:
    def test_edit_survives_a_broken_ledger(self, env) -> None:
        """账记不上，改动本身必须生效 —— 否则记账成了改记忆的前置条件。"""
        app, _clock = env
        entry = app.memory.add("周三和张总开会", kind="修正")
        app.conn.execute("DROP TABLE corrections")

        edited = app.memory.edit(entry.id, "周四和张总开会")
        assert edited is not None
        assert edited.content == "周四和张总开会"
        assert app.memory.get(entry.id).content == "周四和张总开会"

    def test_delete_survives_a_broken_ledger(self, env) -> None:
        app, _clock = env
        entry = app.memory.add("周三和张总开会", kind="修正")
        app.conn.execute("DROP TABLE corrections")
        assert app.memory.delete(entry.id) is True
        assert app.memory.get(entry.id) is None

    def test_counts_raise_when_unreadable(self, env) -> None:
        """读不出来就**抛**，由调用方说「没算出来」—— 不吞成 0。"""
        app, _clock = env
        app.conn.execute("DROP TABLE corrections")
        with pytest.raises(Exception):
            app.memory.correction_counts()


class TestScorecardLine:
    def test_says_how_many_times(self, env) -> None:
        app, clock = env
        one = app.memory.add("周三和张总开会", kind="修正")
        two = app.memory.add("预算 30 万", kind="修正")
        three = app.memory.add("王工负责验收", kind="修正")
        app.memory.edit(one.id, "周四和张总开会")
        app.memory.edit(two.id, "预算 35 万")
        app.memory.delete(three.id)

        line = _card(app, clock).lines()[1]
        assert f"近 {CORRECTION_DAYS} 天你改过我 2 次" in line
        assert "另删掉 1 条" in line

    def test_clean_week_says_untouched(self, env) -> None:
        """一次没动就明说「没动过」—— 省略会让人以为没在算。"""
        app, clock = env
        app.memory.add("周三和张总开会", kind="修正")
        line = _card(app, clock).lines()[1]
        assert "没动过我记的东西" in line

    def test_unknown_is_not_zero(self, env) -> None:
        app, clock = env
        app.conn.execute("DROP TABLE corrections")
        card = _card(app, clock)
        assert card.edited_recent is None
        assert "改过几次" in card.gaps
        assert "没算出来" in card.lines()[1]


class TestThroughTheCli:
    def test_memory_edit_command_feeds_the_ledger(self, env) -> None:
        """走真实命令路径：/memory edit 之后自评就该看得见。"""
        app, clock = env
        entry = app.memory.add("周三和张总开会", kind="修正")
        repl = Repl(app, out=io.StringIO())
        repl.handle(f"/memory edit {entry.id} 周四和张总开会")

        assert app.memory.correction_counts() == (1, 0)
        assert "你改过我 1 次" in _card(app, clock).lines()[1]


class TestTaskFields:
    """事务字段（V1.305 第二步）：改到期 / 跟进时间也算「你改过我」。"""

    def test_due_time_change_is_recorded(self, env) -> None:
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create("交报价单", [role.id], due_time=datetime(2026, 12, 16, 18, 0))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 18, 18, 0))

        rows = _rows(app)
        assert len(rows) == 1
        kind, target_id, field, old, new, _via = rows[0]
        assert (kind, target_id, field) == ("field_edit", task.id, "due_time")
        assert old.startswith("2026-12-16")
        assert new.startswith("2026-12-18")
        assert app.corrections.counts() == (1, 0)

    def test_same_value_is_not_a_correction(self, env) -> None:
        """重复下发同一条指令不是纠错。"""
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create("交报价单", [role.id], due_time=datetime(2026, 12, 16, 18, 0))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 16, 18, 0))
        assert app.corrections.counts() == (0, 0)

    def test_system_change_is_not_attributed_to_the_user(self, env) -> None:
        """系统自己重排不算「你改过我」—— 宁可漏记，也不替机器记人的账。"""
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create("交报价单", [role.id], due_time=datetime(2026, 12, 16, 18, 0))
        app.tasks.set_due_time(
            task.id, datetime(2026, 12, 20, 18, 0), by_system=True
        )
        assert app.corrections.counts() == (0, 0)

    def test_followup_change_is_recorded(self, env) -> None:
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create(
            "等张总回合同", [role.id], kind=TaskKind.WAIT,
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what="张总回合同",
                since=datetime(2026, 12, 10, 9, 0),
                follow_up_at=datetime(2026, 12, 14, 9, 0),
            ),
        )
        app.tasks.set_followup(task.id, datetime(2026, 12, 16, 9, 0))

        rows = _rows(app)
        assert [r[0] for r in rows] == ["field_edit"]
        assert rows[0][2] == "follow_up_at"
        assert app.corrections.counts() == (1, 0)

    def test_cancelling_followup_is_a_decision_not_a_correction(self, env) -> None:
        """把跟进日取消 = 「不再等了」，那是决定，与 /drop 同源。"""
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create(
            "等张总回合同", [role.id], kind=TaskKind.WAIT,
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what="张总回合同",
                since=datetime(2026, 12, 10, 9, 0),
                follow_up_at=datetime(2026, 12, 14, 9, 0),
            ),
        )
        app.tasks.set_followup(task.id, None)
        assert app.corrections.counts() == (0, 0)

    def test_task_service_without_a_ledger_still_works(self, env) -> None:
        """没接台账的装配退化成「不记」，不是崩 —— 纯事务层测试不必先造账。"""
        app, _clock = env
        role = app.roles.create("工作")
        task = app.tasks.create("交报价单", [role.id], due_time=datetime(2026, 12, 16, 18, 0))
        bare = TaskService(app.task_repo, app.record_repo, app.clock)
        bare.set_due_time(task.id, datetime(2026, 12, 18, 18, 0))
        assert app.corrections.counts() == (0, 0)

    def test_scorecard_adds_both_kinds(self, env) -> None:
        """记忆改动与事务改动合成一个数 —— 但删除仍单列。"""
        app, clock = env
        role = app.roles.create("工作")
        entry = app.memory.add("周三和张总开会", kind="修正")
        gone = app.memory.add("王工负责验收", kind="修正")
        task = app.tasks.create("交报价单", [role.id], due_time=datetime(2026, 12, 16, 18, 0))
        app.memory.edit(entry.id, "周四和张总开会")
        app.memory.delete(gone.id)
        app.tasks.set_due_time(task.id, datetime(2026, 12, 18, 18, 0))

        line = _card(app, clock).lines()[1]
        assert "你改过我 2 次" in line
        assert "另删掉 1 条" in line


class TestNotWired:
    def test_missing_ledger_says_unknown(self, env) -> None:
        """没接台账的装配说「没算出来」，不报 0。"""
        app, clock = env
        card = ScorecardService(
            nudge=app.nudge, today=app.today, memory=app.memory,
            pending=app.pending, approvals=app.approvals, clock=clock,
            task_repo=app.task_repo,
        ).snapshot()
        assert card.edited_recent is None
        assert "改过几次" in card.gaps
