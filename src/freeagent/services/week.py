"""周回顾：这一周推进了什么、卡在哪、下周承诺了什么（设计文档 6.5）。

## 为什么值得单独一个视图

``/today`` 回答「现在做什么」，回答不了「这一周我到底推进了什么」。
GTD 的核心仪式是**定期回顾** —— 没有它，事务只会一直向前滚动，
没人回头看；而「助人变得更有能力」恰恰需要人看见自己的节奏。

回顾**不需要任何新数据**：``TaskRecord`` 是只追加日志（5.1），
``TaskRepo.list_closed_between`` 已能按结束时间查（V1.20 加的），
顺延次数直接数 ``ROLLOVER`` 记录的条数。所以这是纯查询视图，
不加表、不迁移。

## 刻意不做的事

| 不做 | 为什么 |
|---|---|
| **不排序打分** | 打分用的是「此刻的精力与紧迫度」（7.2）。拿它衡量已经过去的一周没有意义；下周的承诺更不该被**今天**的精力权重左右 |
| **不给结论、不提建议** | 「这周效率不高」「下周别再拖了」是替用户做判断。视图只摆事实（第七章） |
| **不解析记录正文** | 顺延次数数的是 ``ROLLOVER`` 记录的**条数**。正文「原定 X，顺延到 Y」是给人看的 —— 一旦程序去解析它，改文案就等于改数据 |
| **不写库、不发提醒** | 纯查询。回顾是用户主动要的，不是系统催的 |

## 为什么先顺延再统计

与 ``/today`` 同一条理由（6.3 收口机制）：逾期未结束的事务如果不先
顺延，它们既不在「本周结束」里、也不在「下周承诺」里、也不在「没排期」
里 —— 会从四个分区里同时消失。那正是本仓最忌讳的**静默**。
``rollover()`` 幂等、且每次移动都落一条记录（所以顺延次数仍然可数）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from ..domain import DecisionLog, Promise, RecordType, Task
from ..storage.repos import (
    DecisionLogRepo,
    PromiseRepo,
    RecordRepo,
    TaskRepo,
    WorkbenchTurnRepo,
)
from .clock import Clock
from .today import TodayService
import logging

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .memory import MemoryService

__all__ = ["SlipItem", "WeekService", "WeekView"]

#: ``list_closed_between`` 的区间是**左闭右开**：右端要 +1 秒，否则
#: 「刚刚完成（``completed_at`` 恰好等于 now）」会被判成不在窗口内 ——
#: 表现为「刚做完的事在周回顾里看不见」，而那是本仓最忌讳的静默。
#: ``chat.py`` 的 ``_time_window`` 用同一条口径（``now + timedelta(seconds=1)``）。
_ONE_SECOND = timedelta(seconds=1)


def _local_day(value: str | datetime | None) -> date | None:
    """取**本地日历日**；读不懂返回 ``None``（宁可漏掉，不猜）。

    仓储读回来的 ``decided_at`` / ``created_at`` 已是 ``datetime``，而工作台
    轮次是原始 ISO 串 —— 两种形状都要接住。取日期用 ``.date()`` 而不是
    SQLite 的 ``date()``：后者对带时区偏移的串先折 UTC，日期可能整体挪一天，
    而「这一周」是按本地日 + 7 天算的（V1.113 在对峙日上踩过同一个坑）。
    """
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).date()
    except (ValueError, TypeError) as exc:
        log.warning("【_local_day】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        return None


@dataclass(frozen=True, slots=True)
class SlipItem:
    """本周顺延过的事务。``times`` 是**这一周内**的顺延次数。"""

    task: Task
    times: int


@dataclass(frozen=True, slots=True)
class WeekView:
    """一周的事实。四个分区互不重叠，合起来覆盖「该看见的全部」：

    * ``closed``：本周结束（完成或放弃）；
    * ``slips``：本周被顺延过的未结束事务（卡在哪）；
    * ``next_week``：下周已排期的未结束事务（承诺了什么）；
    * ``unscheduled``：没排期的未结束事务（记了却没进任何一天）；
    * ``waiting``：在等的未结束事务（卡在别人手里）。

    ``unscheduled`` 与 ``waiting`` **可能重叠**（在等的事也可能没排期）——
    那不是 bug：一条事务可以同时是「悬空」和「在等」。视图分层是为了
    回答不同问题，不是为了把事务归档到唯一一格。
    """

    start: date
    end: date
    closed: tuple[Task, ...]
    slips: tuple[SlipItem, ...]
    next_week: tuple[Task, ...]
    unscheduled: tuple[Task, ...]
    waiting: tuple[Task, ...]
    #: 成长目标（V1.71，有意提示 / 20.1.12）：记忆里「目标」类的原文。
    #: 刻意独立于四个「事务」分区 —— 目标是长期自我期许，不属于某一周，
    #: 也不混进 ``care`` 的责任提醒（〇.8.6：对成长的事有意提示，不与责任并）。
    growth_goals: tuple[tuple[str, str], ...]        # (kind, text)　kind 恒为「目标」

    # V1.133：拍板 / 承诺 / 工作台痕迹。带默认值放最后 —— 旧构造（含测试）
    # 不必跟着改；这三段是「本周做过的事」的补充事实，不是事务分区的一员。
    # 刻意只存**原样快照**（逐字冻结的 conflict_text/reason_text、承诺原文），
    # 不在这里解析 options_json、不评价 —— 理由同模块文档的「不给结论」。
    decisions: tuple[DecisionLog, ...] = ()
    promises: tuple[Promise, ...] = ()
    turn_count: int = 0

    @property
    def completed(self) -> tuple[Task, ...]:
        return tuple(t for t in self.closed if t.completed_at is not None)

    @property
    def dropped(self) -> tuple[Task, ...]:
        return tuple(t for t in self.closed if t.completed_at is None)

    @property
    def slipped_times(self) -> int:
        return sum(item.times for item in self.slips)

    @property
    def is_empty(self) -> bool:
        return not (
            self.closed or self.slips or self.next_week
            or self.unscheduled or self.waiting or self.growth_goals
            or self.decisions or self.promises or self.turn_count
        )


class WeekService:
    def __init__(
        self,
        tasks: TaskRepo,
        records: RecordRepo,
        clock: Clock,
        *,
        today: TodayService | None = None,
        memory: MemoryService | None = None,
        decisions: DecisionLogRepo | None = None,
        promises: PromiseRepo | None = None,
        turns: WorkbenchTurnRepo | None = None,
    ) -> None:
        self._tasks = tasks
        self._records = records
        self._clock = clock
        # 顺延的**唯一实现**在 TodayService 里。不复制一份 —— 复制就会漂移，
        # 而「顺延到哪天」漂移的后果是两条通道给出不同答案。
        self._today = today
        # 成长目标数据源（memory「目标」类）。可空：空则成长头为空。
        self._memory = memory
        # V1.133 三处痕迹数据源。都可空：空则对应段落缺席，不编造。
        self._decisions = decisions
        self._promises = promises
        self._turns = turns

    def view(self) -> WeekView:
        if self._today is not None:
            self._today.rollover()          # 幂等；理由见模块文档
        now = self._clock.now()
        today = self._clock.today()
        monday = today - timedelta(days=today.weekday())
        start = datetime.combine(monday, time.min)
        week_end = datetime.combine(monday + timedelta(days=7), time.min)
        next_end = datetime.combine(monday + timedelta(days=14), time.min)

        closed = tuple(self._tasks.list_closed_between(start, now + _ONE_SECOND))
        open_tasks = [t for t in self._tasks.list_open()]

        slips: list[SlipItem] = []
        for task in open_tasks:
            times = sum(
                1
                for record in self._records.list_for_task(task.id)
                if record.type is RecordType.ROLLOVER
                and start <= record.ts < week_end
            )
            if times:
                slips.append(SlipItem(task=task, times=times))
        # 顺延最多的排前面；同次数按创建先后（稳定、可复现）。
        slips.sort(key=lambda item: (-item.times, item.task.created_at))

        next_week = tuple(
            sorted(
                (
                    t for t in open_tasks
                    if t.scheduled_for is not None
                    and monday + timedelta(days=7) <= t.scheduled_for < next_end.date()
                ),
                key=lambda t: (t.scheduled_for, t.created_at),
            )
        )
        unscheduled = tuple(
            sorted(
                (t for t in open_tasks if t.scheduled_for is None),
                key=lambda t: t.created_at,
            )
        )
        waiting = tuple(
            sorted(
                (t for t in open_tasks if t.waiting_on is not None),
                key=lambda t: (t.waiting_on.since, t.created_at),
            )
        )
        # 成长目标（V1.71，有意提示 / 20.1.12）：memory「目标」类的原文，原样列出。
        growth_goals: tuple[tuple[str, str], ...] = ()
        if self._memory is not None:
            growth_goals = tuple(
                (entry.kind, entry.content)
                for entry in self._memory.list_all()
                if entry.kind == "目标"
            )

        # V1.133：本周拍的板 / 许下的承诺 / 交给引擎的轮数。
        # 三项都按**本地日**过滤 [monday, monday+7)，与上面各分区同一周界。
        # 读不出来的时间戳直接跳过（_local_day 返回 None），不把它算进任何一天。
        week_end_day = monday + timedelta(days=7)
        decisions: tuple[DecisionLog, ...] = ()
        if self._decisions is not None:
            decisions = tuple(
                d for d in self._decisions.list_all()
                if (day := _local_day(d.decided_at)) is not None
                and monday <= day < week_end_day
            )
        promises: tuple[Promise, ...] = ()
        if self._promises is not None:
            promises = tuple(
                p for p in self._promises.list_open()
                if (day := _local_day(p.created_at)) is not None
                and monday <= day < week_end_day
            )
        turn_count = 0
        if self._turns is not None:
            turn_count = sum(
                1 for t in self._turns.recent(limit=500)
                if (day := _local_day(t.get("started_at"))) is not None
                and monday <= day < week_end_day
            )
        return WeekView(
            start=monday,
            end=monday + timedelta(days=7),
            closed=closed,
            slips=tuple(slips),
            next_week=next_week,
            unscheduled=unscheduled,
            waiting=waiting,
            growth_goals=growth_goals,
            decisions=decisions,
            promises=promises,
            turn_count=turn_count,
        )
