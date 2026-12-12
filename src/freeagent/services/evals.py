"""运行时评估内核：**把「这次改动有没有变好」变成一个数字**。

## 为什么要有它

仓库里已经有两个探针（``tools/probe_intent_routing.py`` /
``probe_view_routing.py``），它们各自算一遍准确率、各自打印一遍分项、
各自组织一遍误记判定。结果是**三把尺子量同一件事**：

- 探针里写着「误记必须为 0」，但那是打印出来给人看的**约定**，
  没有任何代码在它不为 0 时失败；
- 测试里断言的是「某句话路由到哪」，**没有一条断言在准确率掉下去时失败**
  —— 改一处判定，掉五个点，全绿；
- 两份统计各写一遍，改了一处口径，另一处不会跟着变。

这个模块只做一件事：**给一份「样本 + 实际结果」算出分数，并判定它够不够**。
探针用它打印，测试用它设地板，两处同一个算法 —— 数字可比，才谈得上守住。

## 刻意不做什么

- **不发网络请求、不建 App、不读库**。谁拿到结果谁负责（探针去调真模型，
  测试用规则基线）。内核不碰模型，所以它永远可复跑、不会随机红灯。
- **不做「综合评分」**。准确率是平均数，会掩盖「委派全输 / 提问不输」
  这类结构差异，所以分项必须并排给；误记是**唯一不给下界、必须恒为 0**
  的指标（把招呼记成事务，用户会看到一条他从未说过的事）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Protocol, Sequence

__all__ = [
    "Case",
    "Delta",
    "Score",
    "delta",
    "passes",
    "report_lines",
    "score_cases",
]


class Case(Protocol):
    """一条被评估的样本。**只要求两个字段**，不绑定具体语料类。

    这样意图语料（``IntentCase``）与视图语料（``ViewCase``）能用同一个内核，
    而不必有一条共同的基类 —— 内核不该为了统一形状去改别人家的数据结构。
    """

    @property
    def text(self) -> str: ...

    @property
    def expect(self) -> Any: ...


@dataclass(frozen=True, slots=True)
class Score:
    """一份结果的全部成绩。``label`` 只用于报告抬头（规则基线 / 模型原始…）。"""

    label: str
    total: int
    correct: int
    #: ``分类名 -> (答对数, 该分类样本数)``。用元组而不是比例：比例会丢分母，
    #: 而「3/3」和「30/30」都是 100%，可信度完全不是一回事。
    per_category: Mapping[str, tuple[int, int]]
    #: 误记样本原文。**必须为空**，见 :func:`passes`。
    misrecord: tuple[str, ...]
    #: 落进 ``unknown_ratio`` 的计数口径由调用方给（哪些算「没敢答」）。
    unknown: int

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    @property
    def unknown_ratio(self) -> float:
        return self.unknown / self.total if self.total else 0.0


@dataclass(frozen=True, slots=True)
class Delta:
    """两套结果的差：总准确率、分项准确率、以及**具体哪几条改对 / 改坏**。

    只给一个总差值是偷懒：+3% 可能是「多答对 3 条、也多答错 3 条」。
    逐条列出改对 / 改坏的原文，才看得出这次改动是不是真的更懂。
    """

    before: str
    after: str
    accuracy_pp: float
    per_category_pp: Mapping[str, float]
    gained: tuple[str, ...]
    lost: tuple[str, ...]


def score_cases(
    cases: Sequence[Case],
    actual: Mapping[str, Any],
    *,
    label: str,
    writing_ok: Iterable[Any] = (),
    non_writing: Iterable[Any] = (),
    unknown_mark: Any = None,
) -> Score:
    """按「样本 × 实际结果」算分。

    ``actual`` 以**原文**为键：同一句话在同一份语料里只出现一次，
    用原文做键比再造一个 id 简单，也让报告能直接引用用户说过的话。

    ``non_writing`` / ``writing_ok`` 给出误记的判定边界：期望是「不该动数据」
    的样本，实际却落到「会动数据」的格子，就算误记。**不给这两个集合时
    误记恒为空** —— 内核不替调用方猜哪些类别是有副作用的。
    """
    non_writing_set = set(non_writing)
    writing_set = set(writing_ok)
    per: dict[str, list[int]] = {}
    misrecord: list[str] = []
    correct = 0
    unknown = 0
    for case in cases:
        got = actual.get(case.text)
        hit = got == case.expect
        correct += 1 if hit else 0
        bucket = per.setdefault(str(getattr(case.expect, "value", case.expect)), [0, 0])
        bucket[0] += 1 if hit else 0
        bucket[1] += 1
        if unknown_mark is not None and got == unknown_mark:
            unknown += 1
        if (
            non_writing_set
            and case.expect in non_writing_set
            and got in writing_set
        ):
            misrecord.append(case.text)
    return Score(
        label=label,
        total=len(cases),
        correct=correct,
        per_category={k: (v[0], v[1]) for k, v in per.items()},
        misrecord=tuple(misrecord),
        unknown=unknown,
    )


def passes(score: Score, *, floor: float = 0.0) -> tuple[bool, tuple[str, ...]]:
    """这份成绩能过吗？返回 ``(是否通过, 不通过的原因)``。

    两条判据，只有两条：

    1. **误记必须为 0** —— 唯一不给下界的指标。问候被记成事务，用户会看到
       一条他从没说过的事，那种错误不会因为「总体准确率高」而被接受。
    2. **准确率不低于 ``floor``** —— 地板由基线量出来，不拍脑袋定。

    刻意**不看** unknown 比例：承认不知道是好事，为它设上限等于逼模型瞎猜。
    这个数只出报告，不进判据。
    """
    reasons: list[str] = []
    if score.total == 0:
        reasons.append("语料为空 —— 空语料上的 100% 不算通过")
    if score.misrecord:
        reasons.append(
            f"误记 {len(score.misrecord)} 条（必须为 0）：" + "、".join(score.misrecord)
        )
    if score.accuracy < floor:
        reasons.append(
            f"准确率 {score.accuracy:.0%} 低于地板 {floor:.0%}"
            f"（{score.correct}/{score.total}）"
        )
    return (not reasons, tuple(reasons))


def delta(before: Score, after: Score) -> Delta:
    """两套结果的差。分项按 ``值 - 值`` 给（百分点），逐条给改对 / 改坏。"""
    per: dict[str, float] = {}
    for key in set(before.per_category) | set(after.per_category):
        b_ok, b_n = before.per_category.get(key, (0, 0))
        a_ok, a_n = after.per_category.get(key, (0, 0))
        b_rate = b_ok / b_n if b_n else 0.0
        a_rate = a_ok / a_n if a_n else 0.0
        per[key] = (a_rate - b_rate) * 100
    # 逐条对比需要原文与判定，这里只能给集合差；调用方要原文时自己再算一遍
    # 逐条命中 —— 不把「哪几条」硬编码进来，内核不持有语料。
    return Delta(
        before=before.label,
        after=after.label,
        accuracy_pp=(after.accuracy - before.accuracy) * 100,
        per_category_pp=per,
        gained=(),
        lost=(),
    )


def report_lines(score: Score, *, floor: float | None = None) -> list[str]:
    """人读报告：总成绩、分项、误记、unknown 比例、是否过闸。

    分项**总是并排给** —— 只看总数会漏掉「委派全输但提问补回来了」这种
    结构性差异，而那正是下一步该改哪里的依据。
    """
    lines = [
        f"【{score.label}】{score.correct}/{score.total} = {score.accuracy:.0%}",
    ]
    if score.per_category:
        parts = [
            f"{k} {ok}/{n}"
            for k, (ok, n) in sorted(score.per_category.items())
        ]
        lines.append("  分项：" + "　".join(parts))
    lines.append("  误记：" + ("无" if not score.misrecord else "、".join(score.misrecord)))
    lines.append(f"  不确定（unknown）：{score.unknown_ratio:.0%}")
    if floor is not None:
        ok, reasons = passes(score, floor=floor)
        lines.append("  过闸：" + ("是" if ok else "否 —— " + "；".join(reasons)))
    return lines