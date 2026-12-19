"""综合参谋聚合（P2.1）：把今日事项、等候 / 承诺逾期、本周回顾聚成一段带出处的连贯判断。

## 它解决什么

既有总览（``render_daily_digest``）只报数 + 前 3 条标题，回答「今天有没有事」，
回答不了「先看哪个、为什么、几件事之间怎么取舍」。本服务在只读台账之上做一层
聚合：按台账既定信号把事项归到「建议先看」与「风险面并列」两组，每条结论都能
回指到事务 id。

## 四条纪律（与全仓一致）

1. **只读 + 不持通道**：不写任何表，不持有 sender / client；聚合不该留下痕迹。
2. **只摆事实与选项，不替用户拍板**：先后顺序来自既有排序信号（承诺逾期 >
   等候超时 > 今天排期）；冲突项并列摆代价，不替人取舍。不判「违约」、不评效率。
3. **每条结论可回指**：``task_id`` 原样带出；``fact`` 只取库内字段，库里没有的
   （对方邮箱、上次谈的结论）一律不编。
4. **信息不足返回 ``None``**：四面台账都空、本周回顾也空时明说信息不够，不硬凑
   一段参谋；不引外部未经核实的结论，不做逐句归因。

## 刻意不做

- 不调模型：连贯判断由规则从库内事实生成；模型主观判断沿用 P1.4 凭据档口径，
  不在本模块混排。
- 不新造权重 / 信号：优先级直接复用 ``nudge`` 两条逾期口径与 ``today`` 全局打分，
  一旦聚合有自己的「什么算该先看」，就会与排序信号漂移。
"""

from __future__ import annotations

from dataclasses import dataclass

from .sorting import clock_moment, ordered_by_clock

__all__ = [
    "AdvisorItem",
    "AdvisorReport",
    "AdvisorService",
    "SRC_PROMISE_OVERDUE",
    "SRC_WAIT_OVERDUE",
    "SRC_TODAY",
    "SRC_SLIP",
    "SRC_UNSCHEDULED",
]

#: 台账出处标签（内部口径；渲染层翻人话）。
SRC_PROMISE_OVERDUE = "promise_overdue"   # 我欠对方，承诺过了期限仍 open
SRC_WAIT_OVERDUE = "wait_overdue"         # 我在等对方，跟进时刻已过
SRC_TODAY = "today"                       # 今天排期（全局打分顺序）
SRC_SLIP = "slip"                         # 本周顺延过的未结束事务
SRC_UNSCHEDULED = "unscheduled"            # 记了但没排期的悬空事务

#: 「建议先看」里今天排期最多列几条 —— 沿用 digest 的克制口径，其余交给计数。
_TODAY_TOP_N = 3


@dataclass(frozen=True, slots=True)
class AdvisorItem:
    """一条被聚合进参谋的事务，及其库内事实。

    只装可回指的事实，不含「该怎么先做」的措辞；``reason`` 来自排序信号
    （面向用户、随任务展示），没有信号时为 ``None``。
    """

    task_id: str
    title: str
    source: str
    #: 库里事实短语：等谁 / 逾期多久 / 顺延次数 / 悬空；不编造库外信息。
    fact: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class AdvisorReport:
    """一次综合参谋的结果。

    ``top`` 是建议先看的条目，按既定优先级排序；``watch`` 是风险面并列提示，
    不参与先后取舍。本周回顾只摆计数，不在这里下结论。
    """

    top: tuple[AdvisorItem, ...]
    watch: tuple[AdvisorItem, ...]
    week_closed: int
    week_slips: int
    week_next: int
    week_unscheduled: int
    week_waiting: int

    @property
    def is_empty(self) -> bool:
        return not self.top and not self.watch and (
            self.week_closed == 0
            and self.week_slips == 0
            and self.week_next == 0
            and self.week_unscheduled == 0
            and self.week_waiting == 0
        )


class AdvisorService:
    """综合参谋聚合。**只读**，复用 today / nudge / week 三个既有视图。"""

    def __init__(self, today, nudge, week) -> None:
        self._today = today
        self._nudge = nudge
        self._week = week

    def report(self) -> AdvisorReport | None:
        """聚出一份参谋报告；信息不足时返回 ``None``。"""
        today_view = self._today.view()
        targets = self._nudge.targets()
        week_view = self._week.view()

        top: list[AdvisorItem] = []

        # 优先级 1：承诺逾期（我欠对方）—— 先于等候与今天排期。
        for target in targets:
            if target.direction == "promise":
                top.append(self._promise_item(target))
        # 优先级 2：等候超时（我在等对方）。
        for target in targets:
            if target.direction == "wait":
                top.append(self._wait_item(target))
        # 优先级 3：今天排期（前 N 条；先按全局打分，全有钟点再按时间排 —— V1.429 口径）。
        today_items = ordered_by_clock(
            list(today_view.items[:_TODAY_TOP_N]),
            lambda scored: clock_moment(scored.task),
        )
        for scored in today_items:
            reason = scored.signals[0].reason if scored.signals else None
            top.append(
                AdvisorItem(
                    task_id=scored.task.id,
                    title=scored.task.title,
                    source=SRC_TODAY,
                    fact="今天排期",
                    reason=reason,
                )
            )

        watch: list[AdvisorItem] = []
        for slip in week_view.slips:
            watch.append(
                AdvisorItem(
                    task_id=slip.task.id,
                    title=slip.task.title,
                    source=SRC_SLIP,
                    fact=f"本周顺延 {slip.times} 次",
                )
            )
        for task in week_view.unscheduled:
            watch.append(
                AdvisorItem(
                    task_id=task.id,
                    title=task.title,
                    source=SRC_UNSCHEDULED,
                    fact="记了但没排期",
                )
            )

        # 信息不足：四面都空、本周回顾也空 → None，不硬凑。
        if not top and not watch and week_view.is_empty:
            return None

        return AdvisorReport(
            top=tuple(top),
            watch=tuple(watch),
            week_closed=len(week_view.closed),
            week_slips=week_view.slipped_times,
            week_next=len(week_view.next_week),
            week_unscheduled=len(week_view.unscheduled),
            week_waiting=len(week_view.waiting),
        )

    # -- 条目事实组装（只取库内字段）---------------------------------------- #

    def _promise_item(self, target) -> AdvisorItem:
        promise = target.promise
        who = target.contact_name or "[未挂关系对象]"
        statement = promise.statement if promise is not None else ""
        fact = f"对象：{who}　{target.elapsed}；答应过：{statement}".strip("；")
        return AdvisorItem(
            task_id=target.task.id,
            title=target.task.title,
            source=SRC_PROMISE_OVERDUE,
            fact=fact,
            reason=None,
        )

    def _wait_item(self, target) -> AdvisorItem:
        waiting = target.task.waiting_on
        who = target.contact_name or (
            waiting.who_or_what if waiting is not None else "[未挂关系对象]"
        )
        since = waiting.since.strftime("%Y-%m-%d") if waiting is not None else ""
        fact = f"在等：{who}" + (f"（从 {since}）" if since else "") + f"　{target.elapsed}"
        return AdvisorItem(
            task_id=target.task.id,
            title=target.task.title,
            source=SRC_WAIT_OVERDUE,
            fact=fact,
            reason=None,
        )
