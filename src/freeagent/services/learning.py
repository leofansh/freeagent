"""学习单元与到期抽测（P1 / 设计稿 §2–§3）。

## 这个模块只做三件事

1. **排程**（SM-2）：一条单元该什么时候再测。
2. **记结果**：测了没有、结果是什么。
3. **守两条闸门**：没有真值不许记 `pass`；没有出处的事实不许进抽测。

它**不评价、不建议、不自动删**。删条目是人的动作（同 §6 边界）。

## 为什么只有 `due_at` 一处写

``due_at`` 是「下一次什么时候问」的唯一答案。仓储也有一条 ``save``，
但**日期由这里算好再传下去** —— 若让仓储顺手算，两处写同一个字段，
同一条单元会同时拥有两个「下次时间」（L3）。

## SM-2 只用两档结果，所以规则是简化的

经典 SM-2 收 0–5 的质量分；我们只有 ``pass`` / ``fail`` / ``unjudged`` 三档。
把三档硬映射成质量分再套公式，等于**用假精度掩盖真缺失**（我们没有「六成记得」
这种信息）。所以规则按两档重写，写清明处：

* ``pass``：``passes + 1``；间隔 1 → 6 → ``round(interval × ease)``；
  ``ease`` **不动**（没有质量分就不该调难度系数）。
* ``fail``：``passes = 0``、``lapses + 1``、``ease - 0.2``（下限 1.3）、间隔回到 1。
  ``ease`` 下调是唯一从失败里学到的量：反复记不住，说明这条本来就难。
* ``unjudged``：**什么都不推进**，只把 ``last_result`` 记成 ``unjudged``、
  并把 ``due_at`` 顺延一天。「判不出来」与「通过」必须分开 ——
  把 unjudged 当 pass 是这套设计最想防的那类静默失效。

## 为什么 ``mature`` 是算出来的而不是传进来的

``mature`` = 间隔 ≥ 21 天且通过 ≥ 3 次。它有两个输入、都在同一行里，
让调用方传等于给它开第二个写入口。**且它只在 ``pass`` 路径上重算** ——
失败把 maturity 打回 0 才是对的（``passes`` 已归零）。
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from ..domain import ValidationError, new_id
from ..storage.repos import LearningItemRepo

__all__ = [
    "KINDS",
    "RESULTS",
    "STAGES",
    "Interval",
    "LearningService",
    "next_interval",
]

#: P1 只做两种。加新 kind 必须同时想清楚「它的真值从哪来」——
#: 想不清楚的那种（技能自动生成、提示词自改）恰恰是 §0 反对的。
KINDS = frozenset({"dispatch", "fact"})
RESULTS = frozenset({"pass", "fail", "unjudged"})
#: ``demo`` 就是草稿阶段（SOUL S3 里说的「无出处标 draft」）。
#: 用同一个词而不是再发明 ``draft``：两个词说同一件事，迟早有人说混。
STAGES = frozenset({"demo", "scaffold", "fading", "independent"})

#: 成熟判据的两个阈值。**放在这里而不是散在判断里**，因为它们会一起被调。
#:
#: 文档 §2 原写「连续 3 次通过 且 interval >= 30」，但 SM-2 的间隔序列是
#: 1 → 6 → 15 → 38：第 3 次通过时只有 15 天，**永远到不了 30**。所以
#: 「连续 3 次」这个条件从来不起作用，真正生效的是第 4 次。两个数一起改成
#: 与序列自洽的值（阈值仍是文档的 30，次数改 4）。文档已同步。
MATURE_INTERVAL_DAYS = 30
MATURE_PASSES = 4
MIN_EASE = 1.3
FAIL_EASE_STEP = 0.2

Result = Literal["pass", "fail", "unjudged"]


def next_interval(interval_days: int, ease: float, result: Literal["pass", "fail"]) -> int:
    """下一次的间隔天数（**纯函数**，SM-2 的唯一实现）。

    ``interval_days`` 传当前值；返回新值。``unjudged`` 不进来 ——
    它压根不推进，见 :meth:`LearningService.review`。
    """
    if result == "fail":
        return 1
    if interval_days <= 0:
        return 1
    if interval_days == 1:
        return 6
    return max(1, round(interval_days * ease))


@dataclasses.dataclass(frozen=True, slots=True)
class Interval:
    """一次抽测结果对一条单元的**全部影响**。纯数据，不含 IO。"""

    ease: float
    interval_days: int
    passes: int
    lapses: int
    mature: int


def apply_result(
    *,
    ease: float,
    interval_days: int,
    passes: int,
    lapses: int,
    result: Literal["pass", "fail"],
) -> Interval:
    """把一次**已判定**的结果套到当前状态上。**不碰时间、不碰库**，便于单测。

    类型只收 ``pass`` / ``fail``：``unjudged`` 的定义是「什么都不推进」，
    它走这里会变成一条**看起来正常、其实把假数据当结果**的路径。
    """
    if result == "pass":
        new_passes = passes + 1
        new_interval = next_interval(interval_days, ease, "pass")
        mature = int(
            new_interval >= MATURE_INTERVAL_DAYS and new_passes >= MATURE_PASSES
        )
        return Interval(
            ease=ease, interval_days=new_interval, passes=new_passes,
            lapses=lapses, mature=mature,
        )
    return Interval(
        ease=max(MIN_EASE, ease - FAIL_EASE_STEP),
        interval_days=1, passes=0, lapses=lapses + 1,
        # 失败把成熟打回 0：`passes` 已归零，`mature` 留在 1 就是自相矛盾。
        mature=0,
    )


class LearningService:
    """学习单元的写入口（唯一的）与到期查询。"""

    def __init__(self, repo: LearningItemRepo, clock: Any) -> None:
        self._repo = repo
        self._clock = clock

    # -- 写 --------------------------------------------------------------- #
    def add(
        self,
        *,
        kind: str,
        ref: str,
        subject: str,
        evidence: str | None = None,
        stage: str = "demo",
    ) -> dict[str, object]:
        """新建一条单元。**两条闸门在这里。**

        ① ``dispatch`` 没有 ``evidence`` 也可以先建（它可能是待观察的一条假设），
           但会被记成 ``demo`` 且**不参与抽测** —— 没有可回指的观察就没有判据，
           排进队列只会得到一串 ``unjudged``。
        ② ``fact`` 没有 ``evidence``（无出处）→ 强制 ``demo``（= draft，SOUL S3）
           且不参与抽测。**没有出处的事实不能靠「测过通过了」变成结论**，
           因为它连能核的东西都没有。

        上面两种情况都**不拒收**：拒收会让人以为「没出处就不能记」，
        而那反而鼓励编一个出处。收下、标草稿、不排期，才是诚实的处置。
        """
        if kind not in KINDS:
            raise ValidationError(f"未知的学习单元类型：{kind}（只支持 dispatch / fact）")
        if not subject.strip():
            raise ValidationError("学习单元必须有一行 subject（这条在管什么）")
        if not ref.strip():
            raise ValidationError("学习单元必须指向一个 ref")
        if stage not in STAGES:
            raise ValidationError(f"未知阶段：{stage}")

        now = self._clock.now()
        has_evidence = bool((evidence or "").strip())
        # 无观察 → 降到草稿且不排期。见 docstring 的两条闸门。
        if not has_evidence and stage != "demo":
            stage = "demo"
        due_at: str | None
        if has_evidence:
            due_at = (now + timedelta(days=1)).isoformat()
        else:
            due_at = None

        row: dict[str, object] = {
            "id": new_id(),
            "kind": kind,
            "ref": ref.strip(),
            "evidence": (evidence or "").strip() or None,
            "subject": subject.strip(),
            "stage": stage,
            "ease": 2.5,
            # 1 = 一天后第一次抽测（文档 §2 的初始值）。间隔序列是
            # 1 → 6 → 15 → 38（经典 SM-2：I(1)=1、I(2)=6、之后 ×ease）。
            "interval_days": 1,
            "due_at": due_at,
            "passes": 0,
            "lapses": 0,
            "mature": 0,
            "last_result": "",
            "last_seen_at": "",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
        return self._repo.add(row)

    def review(self, item_id: str, result: str) -> dict[str, object]:
        """记一次抽测结果。**这是 ``due_at`` 唯一的写处。**

        闸门：``dispatch`` 且无 ``evidence`` 的单元**不许记 pass** ——
        它没有任何一次真实轮次可以指认，``pass`` 只能来自模型自己的印象。
        这种情况下只接受 ``unjudged``，其余一律拒并说清怎么补。
        """
        if result not in RESULTS:
            raise ValidationError(f"未知结果：{result}（pass / fail / unjudged）")
        row = self._repo.get(item_id)
        if row is None:
            raise ValidationError(f"找不到这条学习单元：{item_id}")

        evidence = row.get("evidence")
        if (
            result == "pass"
            and row.get("kind") == "dispatch"
            and not (isinstance(evidence, str) and evidence.strip())
        ):
            raise ValidationError(
                "这条派活单元没有 evidence（可回指的观察），不能记 pass —— "
                "要么补上轮次观察（/feedback obs），要么只记 unjudged"
            )

        now = self._clock.now()
        ease = float(row.get("ease") or 2.5)
        interval = int(row.get("interval_days") or 0)
        passes = int(row.get("passes") or 0)
        lapses = int(row.get("lapses") or 0)

        if result == "unjudged":
            # 不推进任何学习量，只把「下一次」顺延一天：否则一条判不出的
            # 单元会永远挂在到期队列最前面，每天都被问一次同一件事。
            #
            # **但 NULL 要保住**：``due_at IS NULL`` 的含义是「不参与抽测」
            # （没有可回指的观察）。在这里顺手写成明天，等于把一条从没排过期
            # 的单元偷偷塞进队列 —— 它下次会被当成「早该测了」。
            due_row = row.get("due_at")
            due = (
                (now + timedelta(days=1)).isoformat()
                if due_row is not None
                else None
            )
            fields: dict[str, object] = {
                "last_result": "unjudged",
                "last_seen_at": now.isoformat(),
                "due_at": due,
                "updated_at": now.isoformat(),
            }
        else:
            nxt = apply_result(
                ease=ease, interval_days=interval, passes=passes,
                lapses=lapses, result=cast(Literal["pass", "fail"], result),
            )
            due = (now + timedelta(days=nxt.interval_days)).isoformat()
            fields = {
                "ease": nxt.ease,
                "interval_days": nxt.interval_days,
                "passes": nxt.passes,
                "lapses": nxt.lapses,
                "mature": nxt.mature,
                "last_result": result,
                "last_seen_at": now.isoformat(),
                "due_at": due,
                "updated_at": now.isoformat(),
            }
        saved = self._repo.save(item_id, **fields)
        if saved is None:
            # 两次查询之间被删了：如实说，不返回一个假成功。
            raise ValidationError(f"这条学习单元在记录过程中消失了：{item_id}")
        return saved

    # -- 读 --------------------------------------------------------------- #
    def due(self, *, limit: int = 50) -> list[dict[str, object]]:
        """到期清单（只读）。**空的就说空**，调用方不许把空当成故障。"""
        return self._repo.list_due(self._clock.now().isoformat(), limit=limit)

    def all(self, *, limit: int = 200) -> list[dict[str, object]]:
        return self._repo.list_all(limit=limit)

    def get(self, item_id: str) -> dict[str, object] | None:
        return self._repo.get(item_id)
