"""运行时评估内核 + 意图基线地板（V1.285）。

守的是什么
----------
1. 打分只有一份实现：探针与测试用同一个内核，不再各算一遍；
2. **误记为 0** 从「打印出来给人看」变成「不通过就红」；
3. 准确率有**可复跑的地板**：规则基线今天 78/99，掉到地板以下就失败 ——
   否则改一处判定、掉几个点，测试照样全绿；
4. 空语料上的 100% 不算通过（除零也不会被当成满分）；
5. unknown 比例只出报告、**不进判据** —— 为它设上限等于逼模型瞎猜。
"""

from __future__ import annotations

import pytest

from freeagent.services.evals import (
    Score,
    delta,
    passes,
    report_lines,
    score_cases,
)
from freeagent.services.intent import is_greeting
from freeagent.services.llm.provider import (
    InputIntent,
    IntentKind,
    read_intent,
)

from intent_golden import GOLDEN

#: 会动数据的格子。落到这些格子的招呼 / 提问就是误记（与探针同一份边界）。
WRITING = {IntentKind.RECORD, IntentKind.UPDATE, IntentKind.DELEGATION}
NON_WRITING = {IntentKind.GREETING, IntentKind.QUESTION}

#: 规则基线地板。今天实测 78/99 = 79%；地板 77/99 ≈ 78%，允许 1 条摆动 ——
#: 语料 99 条时 1 条约等于 1 个百分点，再松就是「掉四个点也算过」。
FLOOR = 0.77


class Case:
    """最小样本，只满足内核要的两个字段（内核故意不绑定具体语料类）。"""

    __slots__ = ("text", "expect")

    def __init__(self, text: str, expect) -> None:
        self.text = text
        self.expect = expect


class TestScoreKernel:
    def test_counts_and_per_category(self) -> None:
        cases = [Case("a", "x"), Case("b", "x"), Case("c", "y")]
        sc = score_cases(cases, {"a": "x", "b": "y", "c": "y"}, label="t")
        assert (sc.total, sc.correct) == (3, 2)
        assert sc.per_category == {"x": (1, 2), "y": (1, 1)}
        assert sc.accuracy == pytest.approx(2 / 3)

    def test_missing_result_counts_as_miss_not_crash(self) -> None:
        sc = score_cases([Case("a", "x")], {}, label="t")
        assert sc.correct == 0

    def test_misrecord_needs_both_sides(self) -> None:
        cases = [Case("你好", "greet"), Case("改一下", "record")]
        actual = {"你好": "record", "改一下": "record"}
        # 给了边界：招呼落到会动数据的格子 → 误记
        caught = score_cases(
            cases, actual, label="t", writing_ok={"record"}, non_writing={"greet"}
        )
        assert caught.misrecord == ("你好",)
        # 不给边界：内核不替调用方猜哪些格子有副作用
        assert score_cases(cases, actual, label="t").misrecord == ()

    def test_unknown_ratio_uses_mark(self) -> None:
        cases = [Case("a", "x"), Case("b", "x")]
        sc = score_cases(
            cases, {"a": "unknown", "b": "x"}, label="t", unknown_mark="unknown"
        )
        assert sc.unknown == 1
        assert sc.unknown_ratio == 0.5

    def test_empty_corpus_is_zero_not_perfect(self) -> None:
        sc = score_cases([], {}, label="t")
        assert sc.accuracy == 0.0
        ok, reasons = passes(sc)
        assert not ok
        assert any("语料为空" in r for r in reasons)


class TestGates:
    def _score(self, *, correct: int, total: int, misrecord=()) -> Score:
        return Score(
            label="t",
            total=total,
            correct=correct,
            per_category={},
            misrecord=misrecord,
            unknown=0,
        )

    def test_misrecord_blocks_even_with_perfect_accuracy(self) -> None:
        ok, reasons = passes(self._score(correct=10, total=10, misrecord=("你好",)))
        assert not ok
        assert any("误记" in r for r in reasons)

    def test_floor_blocks_regression(self) -> None:
        ok, reasons = passes(self._score(correct=70, total=100), floor=0.77)
        assert not ok
        assert any("低于地板" in r for r in reasons)
        assert passes(self._score(correct=78, total=100), floor=0.77)[0]

    def test_unknown_ratio_never_blocks(self) -> None:
        sc = Score("t", 10, 10, {}, (), unknown=10)
        assert passes(sc)[0] is True


class TestReportAndDelta:
    def test_report_lines_carry_every_dimension(self) -> None:
        sc = score_cases(
            [Case("a", "x"), Case("b", "y")],
            {"a": "x", "b": "x"},
            label="规则基线",
            writing_ok={"x"},
            non_writing={"y"},
        )
        text = "\n".join(report_lines(sc, floor=0.1))
        assert "规则基线" in text and "1/2" in text
        assert "分项" in text
        assert "误记" in text and "b" in text
        assert "过闸" in text

    def test_delta_reports_direction(self) -> None:
        before = self._pair(correct=1)
        after = self._pair(correct=2)
        d = delta(before, after)
        assert d.accuracy_pp == pytest.approx(50.0)
        assert d.before == "before" and d.after == "after"

    @staticmethod
    def _pair(*, correct: int) -> Score:
        return Score(
            label="before" if correct == 1 else "after",
            total=2,
            correct=correct,
            per_category={"x": (correct, 2)},
            misrecord=(),
            unknown=0,
        )


def _rules_intent(text: str) -> IntentKind:
    """规则基线的粗分类（与探针同一口径）：规则不判委派，落 RECORD / UNKNOWN。"""
    if is_greeting(text):
        return IntentKind.GREETING
    intent = read_intent(text)
    if intent is InputIntent.QUESTION:
        return IntentKind.QUESTION
    if intent is InputIntent.MUTATE:
        return IntentKind.UPDATE
    return IntentKind.RECORD


class TestIntentBaselineFloor:
    """每次跑测试都量一遍：误记必须 0，准确率不得掉到地板下。"""

    def test_baseline_holds(self) -> None:
        actual = {c.text: _rules_intent(c.text) for c in GOLDEN}
        sc = score_cases(
            GOLDEN, actual, label="规则基线",
            writing_ok=WRITING, non_writing=NON_WRITING,
            unknown_mark=IntentKind.UNKNOWN,
        )
        # 语料必须真有「应当失败」的样本，否则这份地板是自我安慰
        assert any(c.expect is IntentKind.DELEGATION for c in GOLDEN)
        ok, reasons = passes(sc, floor=FLOOR)
        assert ok, "；".join(reasons)
        # 分项也要在：总准确率是平均数，掩盖「委派全输 / 提问不输」的结构差异
        assert sc.per_category["greeting"] == (12, 12)
        assert sc.per_category["question"] == (26, 26)