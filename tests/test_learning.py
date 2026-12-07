"""学习单元与到期抽测（P1 / V1.203 / 设计稿 §2–§3）。

这组测试守的是**四条会悄悄失效的东西**，不是「函数能跑」：

1. ``unjudged`` 绝不推进学习量 —— 把「判不出来」当「通过」是这套设计最想防的。
2. ``due_at`` 只有一处写，且 NULL 表示「不参与抽测」（不是「早到期」）。
3. ``dispatch`` 没有 ``evidence`` 不许记 ``pass``。
4. 失败必须把 ``mature`` 打回 0（``passes`` 归零而 ``mature`` 留 1 是自相矛盾）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from freeagent.app import App
from freeagent.domain import ValidationError
from freeagent.services.clock import FrozenClock
from freeagent.services.learning import (
    MIN_EASE,
    LearningService,
    apply_result,
    next_interval,
)
from freeagent.storage.repos import LearningItemRepo


@pytest.fixture()
def learning(app: App) -> LearningService:
    return app.learning


def _add_dispatch(learning: LearningService, **kw):
    base = {"kind": "dispatch", "ref": "workbench_turns:t1",
            "subject": "长任务先探目录再读文件"}
    base.update(kw)
    return learning.add(**base)


class TestSchedulePure:
    """SM-2 是纯函数，所以规则本身可以被逐条钉住。"""

    def test_first_pass_is_six_days_then_fifteen(self) -> None:
        # 初始 interval = 1（新建的一天后第一次抽测），通过后进入经典序列。
        assert next_interval(1, 2.5, "pass") == 6
        assert next_interval(6, 2.5, "pass") == 15

    def test_third_pass_multiplies_by_ease(self) -> None:
        assert next_interval(15, 2.5, "pass") == 38

    def test_fail_resets_interval(self) -> None:
        assert next_interval(15, 2.5, "fail") == 1

    def test_fail_lowers_ease_with_floor(self) -> None:
        one = apply_result(
            ease=2.5, interval_days=6, passes=2, lapses=0, result="fail")
        assert one.ease == pytest.approx(2.3)
        assert one.passes == 0
        assert one.lapses == 1
        assert one.interval_days == 1
        # 失败必须把成熟打回 0 —— 否则「通过 0 次、成熟 1」这种行会被当真。
        assert one.mature == 0

        floor = apply_result(
            ease=MIN_EASE, interval_days=1, passes=0, lapses=9, result="fail")
        assert floor.ease == pytest.approx(MIN_EASE)

    def test_mature_needs_both_interval_and_passes(self) -> None:
        # 两个条件同时满足才成熟：第 4 次通过、间隔 38 ≥ 30。
        reached = apply_result(
            ease=2.5, interval_days=15, passes=3, lapses=0, result="pass")
        assert reached.interval_days == 38
        assert reached.passes == 4
        assert reached.mature == 1

        # 次数够了但间隔不够（ease 被压到 1.3 后的早期档位）→ 不算成熟。
        still = apply_result(
            ease=MIN_EASE, interval_days=6, passes=3, lapses=0, result="pass")
        assert still.interval_days == 8
        assert still.passes == 4
        assert still.mature == 0

        # 间隔够了但次数不够 → 也不算。
        few = apply_result(
            ease=2.5, interval_days=15, passes=2, lapses=0, result="pass")
        assert few.interval_days == 38
        assert few.mature == 0


class TestAddGates:
    """两条闸门：收下但不排期，而不是拒收。"""

    def test_dispatch_without_evidence_is_draft_and_not_scheduled(
        self, learning: LearningService) -> None:
        row = _add_dispatch(learning, evidence=None)
        assert row["stage"] == "demo"
        assert row["due_at"] is None

    def test_dispatch_with_evidence_is_scheduled(
        self, learning: LearningService, clock: FrozenClock) -> None:
        row = _add_dispatch(learning, evidence="workbench_turns:t1")
        assert row["stage"] == "demo"
        assert row["due_at"] == (clock.now() + timedelta(days=1)).isoformat()

    def test_fact_without_source_cannot_claim_a_stage(
        self, learning: LearningService) -> None:
        """无出处的事实不能因为「我标它是 scaffold」就跳过草稿阶段。"""
        row = learning.add(
            kind="fact", ref="cnc:CuZn39-10.3", subject="CuZn 含铅 1.5%",
            evidence=None, stage="scaffold")
        assert row["stage"] == "demo"
        assert row["due_at"] is None

    def test_rejects_unknown_kind(self, learning: LearningService) -> None:
        with pytest.raises(ValidationError):
            learning.add(kind="skill", ref="x", subject="自动生成的技能")

    def test_rejects_empty_subject(self, learning: LearningService) -> None:
        with pytest.raises(ValidationError):
            learning.add(kind="fact", ref="x", subject="   ")

    def test_rejects_unknown_stage(self, learning: LearningService) -> None:
        with pytest.raises(ValidationError):
            learning.add(
                kind="fact", ref="x", subject="y", evidence="e", stage="mastered")


class TestReview:
    def test_pass_advances_and_reschedules(
        self, learning: LearningService, clock: FrozenClock) -> None:
        row = _add_dispatch(learning, evidence="workbench_turns:t1")
        clock.advance(days=1)
        after = learning.review(str(row["id"]), "pass")
        assert after["passes"] == 1
        assert after["interval_days"] == 6
        assert after["last_result"] == "pass"
        assert after["due_at"] == (clock.now() + timedelta(days=6)).isoformat()

    def test_unjudged_advances_nothing_but_delays_a_day(
        self, learning: LearningService, clock: FrozenClock) -> None:
        row = _add_dispatch(learning, evidence="workbench_turns:t1")
        before = learning.get(str(row["id"]))
        assert before is not None
        clock.advance(days=1)
        after = learning.review(str(row["id"]), "unjudged")
        # 学习量一格不动 —— 这是「没有真值就不评分」的落点。
        for field in ("ease", "interval_days", "passes", "lapses", "mature"):
            assert after[field] == before[field], field
        assert after["last_result"] == "unjudged"
        # 但仍然顺延：否则判不出的单元会永远挂在队列最前面。
        assert after["due_at"] == (clock.now() + timedelta(days=1)).isoformat()

    def test_fail_resets_and_clears_maturity(
        self, learning: LearningService, clock: FrozenClock) -> None:
        row = _add_dispatch(learning, evidence="workbench_turns:t1")
        item = str(row["id"])
        # 四次通过才成熟（1 → 6 → 15 → 38 → 95）：第 4 次才同时满足
        # interval ≥ 30 与 passes ≥ 4。
        for days in (1, 6, 15, 38):
            clock.advance(days=days)
            learning.review(item, "pass")
        matured = learning.get(item)
        assert matured is not None and matured["mature"] == 1

        clock.advance(days=1)
        after = learning.review(item, "fail")
        assert after["mature"] == 0
        assert after["passes"] == 0
        assert after["interval_days"] == 1

    def test_rejects_unknown_result(self, learning: LearningService) -> None:
        row = _add_dispatch(learning, evidence="e")
        with pytest.raises(ValidationError):
            learning.review(str(row["id"]), "great")

    def test_rejects_missing_item(self, learning: LearningService) -> None:
        with pytest.raises(ValidationError):
            learning.review("nope", "pass")


class TestPassGate:
    """`dispatch` 没有 evidence 时不许 pass —— 它没有一次真实轮次可指认。"""

    def test_pass_refused_without_evidence(
        self, learning: LearningService) -> None:
        row = _add_dispatch(learning, evidence=None)
        with pytest.raises(ValidationError) as err:
            learning.review(str(row["id"]), "pass")
        assert "evidence" in str(err.value)

    def test_unjudged_still_allowed_without_evidence(
        self, learning: LearningService) -> None:
        row = _add_dispatch(learning, evidence=None)
        after = learning.review(str(row["id"]), "unjudged")
        assert after["last_result"] == "unjudged"
        # 没排期的单元记 unjudged 也不该被偷偷排进来。
        assert after["due_at"] is None

    def test_pass_allowed_when_evidence_present(
        self, learning: LearningService, clock: FrozenClock) -> None:
        row = _add_dispatch(learning, evidence="workbench_turns:t1")
        clock.advance(days=1)
        assert learning.review(str(row["id"]), "pass")["passes"] == 1


class TestDueQueue:
    def test_null_due_at_never_enters_queue(
        self, learning: LearningService, clock: FrozenClock) -> None:
        _add_dispatch(learning, ref="r1", evidence=None)
        clock.advance(days=365)
        assert learning.due() == []

    def test_due_orders_earliest_first(
        self, learning: LearningService, clock: FrozenClock) -> None:
        early = _add_dispatch(learning, ref="r-early", evidence="e1")
        clock.advance(days=3)
        late = _add_dispatch(learning, ref="r-late", evidence="e2")
        clock.advance(days=5)
        rows = learning.due()
        refs = [r["ref"] for r in rows]
        assert refs == ["r-early", "r-late"]
        assert {str(early["id"]), str(late["id"])} == {str(r["id"]) for r in rows}

    def test_not_yet_due_is_not_listed(
        self, learning: LearningService) -> None:
        _add_dispatch(learning, evidence="e1")
        assert learning.due() == []


class TestRepoContract:
    """仓储只存取：`save` 不认识 SM-2，也不改它没被点名的列。"""

    def test_save_touches_only_named_columns(
        self, clock: FrozenClock, tmp_path) -> None:
        from freeagent.storage.db import connect, migrate

        conn = connect(tmp_path / "x.db")
        migrate(conn)
        repo = LearningItemRepo(conn)
        service = LearningService(repo, clock)
        row = service.add(
            kind="fact", ref="r", subject="s", evidence="doc:1")
        saved = repo.save(str(row["id"]), subject="另一个说法")
        assert saved is not None
        assert saved["subject"] == "另一个说法"
        assert saved["due_at"] == row["due_at"]
        conn.close()
