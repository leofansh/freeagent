"""上下文总预算与可观测裁剪（Context 层，V1.282）。

守的是什么
----------
单句裁剪（``TURN_CHARS``）只压得住一句话，压不住「六句都长 + 记忆也长」。
这里钉住**整段**的预算口径与裁剪顺序，以及「裁了什么」必须留痕：

1. 预算内原样返回，``trim`` 为空，渲染与裁剪前逐字相同；
2. 超预算先丢**最旧的对话句**，最近的留在；
3. 句子丢光仍超，丢**最旧的事务引用**；
4. 仍超则**截断记忆**；剩下的不够 ``MIN_MEMORY`` 就整段不带；
5. **身份称呼永不裁**，待答原句最后才裁；
6. ``context_digest`` 把「带了什么、裁了什么、共多少字」说成人话；
7. 裁剪后的总重不超过预算。
"""

from __future__ import annotations

from freeagent.services.context import (
    CONTEXT_BUDGET,
    MIN_MEMORY,
    ContextItem,
    ContextSnapshot,
    ContextTurn,
    context_digest,
    fit_budget,
    render_context,
    snapshot_weight,
)


def _snap(*, turns=(), memory="", pending="", items=(), speaker="") -> ContextSnapshot:
    return ContextSnapshot(
        turns=tuple(ContextTurn(role=r, text=t) for r, t in turns),
        memory=memory,
        pending=pending,
        items=tuple(ContextItem(id=i, title=t) for i, t in items),
        speaker=speaker,
    )


class TestWithinBudget:
    def test_small_snapshot_is_untouched(self) -> None:
        snap = _snap(
            turns=[("user", "给张总打电话"), ("bot", "记下了")],
            memory="偏好：先看现金流。",
            pending="周报那条挂哪个脉络？",
            items=[("t1", "周报"), ("t2", "预算会")],
            speaker="范总",
        )
        fitted = fit_budget(snap)
        assert fitted.turns == snap.turns
        assert fitted.items == snap.items
        assert fitted.memory == snap.memory
        assert fitted.pending == snap.pending
        # 没裁也要留一笔量：预算多少、实际多重要，能事后查
        assert fitted.trim is not None
        assert fitted.trim.any is False
        assert fitted.trim.limit == CONTEXT_BUDGET
        assert fitted.trim.chars == snapshot_weight(snap)

    def test_render_unchanged_when_within_budget(self) -> None:
        snap = _snap(turns=[("user", "这事下周再说")], speaker="范总")
        assert render_context(fit_budget(snap)) == render_context(snap)

    def test_zero_limit_means_no_budget(self) -> None:
        snap = _snap(turns=[("user", "很长很长的一句" * 50)])
        assert fit_budget(snap, limit=0) == snap


class TestTrimOrder:
    def test_drops_oldest_turns_first(self) -> None:
        turns = [("user", f"第{i}句" + "填充" * 40) for i in range(6)]
        snap = _snap(turns=turns, speaker="范总")
        fitted = fit_budget(snap, limit=300)
        trim = fitted.trim
        assert trim is not None and trim.any
        assert trim.dropped_turns > 0
        assert trim.dropped_items == 0
        # 最近的句子留下，最旧的先走
        assert fitted.turns[-1].text == turns[-1][1]
        assert fitted.turns[0].text != turns[0][1]
        assert snapshot_weight(fitted) <= 300

    def test_items_dropped_after_turns_are_gone(self) -> None:
        # 句子全丢光了还超，才轮到事务引用 —— 否则会先丢「第二条是什么」的线索。
        snap = _snap(
            turns=[("user", "第二件事呢")],
            items=[("t1", "旧事" * 30), ("t2", "中事" * 30), ("t3", "新事" * 30)],
        )
        fitted = fit_budget(snap, limit=120)
        trim = fitted.trim
        assert trim is not None
        assert trim.dropped_turns == 1
        assert trim.dropped_items > 0
        # 留下的是最新的那条
        assert [i.id for i in fitted.items][-1] == "t3"
        assert snapshot_weight(fitted) <= 120

    def test_memory_is_clipped_with_ellipsis(self) -> None:
        memory = "约定：" + "先看现金流的账" * 40
        snap = _snap(memory=memory)
        fitted = fit_budget(snap, limit=200)
        assert fitted.trim is not None and fitted.trim.memory_clipped
        assert fitted.memory.endswith("…")
        assert len(fitted.memory) <= 200

    def test_short_memory_is_dropped_whole(self) -> None:
        # 只剩几十个字可留时，不带半截记忆 —— 半截会被模型当成完整事实读。
        memory = "约定：" + "先看现金流的账" * 40
        snap = _snap(memory=memory)
        fitted = fit_budget(snap, limit=MIN_MEMORY)
        assert fitted.memory == ""
        assert fitted.trim is not None and fitted.trim.memory_clipped

    def test_speaker_is_never_cut_and_pending_is_last(self) -> None:
        snap = _snap(
            turns=[("user", "旧句" * 60) for _ in range(3)],
            memory="记忆" * 100,
            pending="这条待归属的事" * 40,
            speaker="范总",
        )
        fitted = fit_budget(snap, limit=200)
        assert fitted.speaker == "范总"  # 身份几十个字，砍掉只会让模型乱喊人
        assert fitted.trim is not None
        assert fitted.trim.pending_clipped
        assert snapshot_weight(fitted) <= 200


class TestDigest:
    def test_empty_snapshot_has_no_digest(self) -> None:
        assert context_digest(ContextSnapshot()) == ""

    def test_untouched_snapshot_says_untouched(self) -> None:
        snap = fit_budget(_snap(turns=[("user", "记一下给张总打电话")]))
        text = context_digest(snap)
        assert "1 句对话" in text
        assert "未裁剪" in text
        assert str(CONTEXT_BUDGET) in text

    def test_trimmed_snapshot_names_what_was_cut(self) -> None:
        turns = [("user", "第" + str(i) + "句" + "填充" * 40) for i in range(6)]
        snap = fit_budget(_snap(turns=turns), limit=300)
        text = context_digest(snap)
        assert "裁掉" in text and "句旧对话" in text
        assert "300 字" in text

    def test_digest_counts_memory_and_items(self) -> None:
        snap = fit_budget(
            _snap(items=[("t1", "周报")], memory="偏好：先看现金流。")
        )
        text = context_digest(snap)
        assert "1 条事务" in text
        assert f"记忆 {len('偏好：先看现金流。')} 字" in text