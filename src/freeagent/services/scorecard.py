"""秘书自评：把「定位口径」的三条验收摊成一屏数（V1.302）。

《秘书级产品定义》§1.3 把定位收成一句「不会漏事、也不会替你乱决定的秘书」，
并落到三条可测项：不漏事（跟进闭环）、不误事（脏数据/漏记/意图）、
不越权（可追溯与红线）。定位写在文档里只是一句话，**每天看不见就等于没有**
—— 这一版是「成熟度可见」的第一块砖：只读的一屏，把当下这三个方向
各一项账面数摆出来。

三条边界，比三个数字重要：

1. **只读**。不写库、不落库、不占坑。「不漏事」用的是
   :meth:`TodayService.scheduled_for` 而**不是** ``view()`` —— 后者会顺延
   （把过期的重排到今天 = 写库），自评不能因为你想看一眼就把台账改了。
2. **不新增判定**。逾期件数直接用 ``nudge.targets()``（与 ``/nudge``、
   开机简报同一份口径），待整理用 ``memory.review_candidates()``。
   自评一旦有自己的「什么算拖」，它就会和催办漂移，而漂移的症状是
   「自评说 0 件、``/nudge`` 列三条」。
3. **读不出来就说读不出来**。某一项算不出来时那一行明写「这次读不出来」，
   **不省略、也不填 0** —— 缺数和零是两件事，把它当 0 是这里最容易犯的错。
"""

from __future__ import annotations

import dataclasses
from typing import Any

__all__ = ["Scorecard", "ScorecardService"]


@dataclasses.dataclass(frozen=True, slots=True)
class Scorecard:
    """一屏自评的全部事实。缺数据时对应字段为 ``None``，``gaps`` 记原因。

    ``None`` 与 ``0`` 刻意分开：0 是「算过了，确实没有」，``None`` 是
    「这次没算出来」。两者在屏上都说得清，但混用会让一句「0 件」变成
    谎话（用户看到 0 会以为干净了）。
    """

    overdue_wait: int | None = 0
    overdue_promise: int | None = 0
    due_today: int | None = 0
    memory_total: int | None = 0
    review_open: int | None = 0
    captured: int | None = 0
    approvals: int | None = 0
    gaps: tuple[str, ...] = ()

    @property
    def overdue(self) -> int | None:
        if self.overdue_wait is None or self.overdue_promise is None:
            return None
        return self.overdue_wait + self.overdue_promise

    # -- 渲染 --------------------------------------------------------------- #

    def lines(self) -> tuple[str, str, str]:
        """三行：不漏事 / 不误事 / 不越权。顺序与 §1.3 的验收顺序一致。"""
        return (self._no_slip(), self._no_false(), self._no_overreach())

    def _no_slip(self) -> str:
        if self.overdue is None:
            head = "不漏事：逾期件数这次读不出来"
        elif self.overdue == 0:
            head = "不漏事：逾期 0 件（眼下没有在拖的）"
        else:
            head = (
                f"不漏事：逾期 {self.overdue} 件"
                f"（等对方 {self.overdue_wait} / 我欠 {self.overdue_promise}）"
            )
        if self.due_today is None:
            tail = "；今天到期几件没算出来"
        else:
            tail = f"；今天到期 {self.due_today} 件"
        return head + tail

    def _no_false(self) -> str:
        parts = [
            "记忆" + ("这次读不出来" if self.memory_total is None
                      else f"{self.memory_total} 条"),
            "待整理" + ("判不了" if self.review_open is None
                        else f"{self.review_open} 处"),
            "待归属" + ("读不出来" if self.captured is None
                        else f"{self.captured} 条"),
        ]
        return "不误事：" + "，".join(parts)

    def _no_overreach(self) -> str:
        if self.approvals is None:
            return "不越权：待你点头的件数这次读不出来"
        if self.approvals == 0:
            return "不越权：眼下没有等你点头的事"
        return f"不越权：桌上 {self.approvals} 件等你点头"


class ScorecardService:
    """读三个方向、算一屏数；可选地把当天那笔记下来（趋势用）。

    依赖都用现成服务（不自己拼 SQL），理由同 :meth:`NudgeService.targets`：
    同一件事只留一份口径，自评才不会变成第二个真相。

    **只有 ``record()`` 会写库**，而且只写 ``scorecard_days`` 一行数字
    （同一天覆盖同一行）。``snapshot()`` 与 ``trend()`` 都是只读 ——
    「看一眼自评」绝不能顺手改台账。
    """

    #: 待整理 = 「好久没动静」候选 + 内容相近对子 + 只差一处处子。
    #: 三类各算一处：一个对子要处理的是**这一对**，不是两条。

    def __init__(
        self,
        *,
        nudge: Any,
        today: Any,
        memory: Any,
        pending: Any,
        approvals: Any,
        clock: Any,
        repo: Any = None,
    ) -> None:
        self._clock = clock
        self._nudge = nudge
        self._today = today
        self._memory = memory
        self._pending = pending
        self._approvals = approvals
        #: 快照仓（:class:`~freeagent.storage.repos.ScorecardRepo`）。
        #: ``None`` = 这一台装配不带趋势；那时 ``record()`` 空转、``trend()``
        #: 不说话 —— 不假装有数据。
        self._repo = repo

    def snapshot(self) -> Scorecard:
        gaps: list[str] = []
        wait = promise = None
        try:
            targets = self._nudge.targets()
            wait = sum(1 for t in targets if t.direction == "wait")
            promise = sum(1 for t in targets if t.direction == "promise")
        except Exception:            # noqa: BLE001 —— 自评不许因为一项坏掉就整屏空
            gaps.append("逾期件数")

        due_today = None
        try:
            # 刻意 **不调** ``today.view()``：它会顺延（写库）。自评只读。
            due_today = len(self._today.scheduled_for(self._clock.today()))
        except Exception:            # noqa: BLE001
            gaps.append("今天到期")

        total = review_open = None
        try:
            report = self._memory.review_candidates()
            total = report.total
            review_open = (
                len(report.candidates)
                + len(report.near_duplicates)
                + len(report.minimal_pairs)
            )
            if report.degraded_reason:
                # 留痕读不出来时「好久没动静」那一组是空的 —— 报数字等于
                # 说「整理干净了」。整项按「判不了」处理，不报数。
                review_open = None
                gaps.append("待整理")
        except Exception:            # noqa: BLE001
            gaps.append("记忆与待整理")

        captured = None
        try:
            captured = self._pending.count()
        except Exception:            # noqa: BLE001
            gaps.append("待归属")

        approvals = None
        try:
            approvals = len(self._approvals.pending_for_web())
        except Exception:            # noqa: BLE001
            gaps.append("待你点头")

        return Scorecard(
            overdue_wait=wait,
            overdue_promise=promise,
            due_today=due_today,
            memory_total=total,
            review_open=review_open,
            captured=captured,
            approvals=approvals,
            gaps=tuple(gaps),
        )

    # -- 落一笔（趋势用） --------------------------------------------------- #

    def record(self) -> bool:
        """把当天的数记一行（同一天覆盖同一行）。写成功返回 ``True``。

        **永不抛**：它挂在开工流程上，一条趋势账记不上不该让秘书开不了工。
        失败返回 ``False``，由调用方决定要不要说一句 —— 而大多数情况下
        不说也合理（明天还会再记一次）。

        算不出来的那项**落 NULL 而不是 0**：趋势线上 ``NULL`` 是断点，
        0 是「确实没有」；把「没算出来」记成 0，一条下跌的线可能只是
        那一天库坏了。
        """
        if self._repo is None:
            return False
        card = self.snapshot()
        try:
            self._repo.save(
                self._clock.today().isoformat(),
                overdue_wait=card.overdue_wait,
                overdue_promise=card.overdue_promise,
                due_today=card.due_today,
                memory_total=card.memory_total,
                review_open=card.review_open,
                captured=card.captured,
                approvals=card.approvals,
                ts=self._clock.now(),
            )
        except Exception:            # noqa: BLE001 —— 见 docstring：永不抛
            return False
        return True

    # -- 趋势 --------------------------------------------------------------- #

    def trend(self, days: int = 7) -> list[str]:
        """近 ``days`` 天的两条线：逾期件数、待整理处数。读不出来就直说。

        只画两样，理由：这两样是「秘书有没有长本事」的直接读数
        （漏没漏事、账乱不乱）；今天到期与待归属每天随工作量抖动，
        画出来只是噪音。
        """
        if self._repo is None:
            return []
        try:
            rows = self._repo.recent(days, upto=self._clock.today().isoformat())
        except Exception:            # noqa: BLE001
            return ["（近几天的记录这次读不出来 —— 不是没变化，是没读到。）"]
        if len(rows) < 2:
            return [
                f"（趋势要看两天以上：今天这笔已经记下了，"
                f"过几天再敲 /scorecard 就能看出走向。）"
            ]
        return [
            _trend_line("逾期件数", [r.overdue for r in rows]),
            _trend_line("待整理处数", [r.review_open for r in rows]),
            _trend_line("记忆条数", [r.memory_total for r in rows]),
        ]


def _trend_line(label: str, values: list[int | None]) -> str:
    """一条趋势线。``None`` 画成「—」，不补 0、也不跳过那一天。

    跳过会让人以为那几天没数据是「没变化」；补 0 更糟 —— 那是在编数据。
    """
    shown = " → ".join("—" if v is None else str(v) for v in values)
    known = [v for v in values if v is not None]
    if len(known) < 2:
        verdict = "还看不出走向"
    elif known[-1] < known[0]:
        verdict = "往下走"
    elif known[-1] > known[0]:
        verdict = "往上走"
    elif len(set(known)) == 1:
        verdict = "持平"
    else:
        verdict = "有起伏"
    return f"近 {len(values)} 天{label}：{shown}（{verdict}）"