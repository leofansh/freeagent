"""提醒引擎。

V1 的诚实边界（设计文档 9.2）：**系统不运行时不会通知**。
这是轮询式实现的固有局限，原型阶段接受。

两条不扰民规则：
* 一个周期内所有到期提醒**合并成一条摘要**；
* 超过 6 小时的提醒标记为**已错过**，如实说明，不当作刚发生的新提醒。

## 两阶段：查与确认分开

取提醒是**纯查询** :meth:`ReminderEngine.due`，落去重令牌是**送达之后**的
:meth:`ReminderEngine.acknowledge`。两者曾经是一个方法，于是令牌在推送之前
就落库 —— 进程死在中间、或推送失败，那条提醒就被永久标记成「已发过」，
而用户从没收到。分开的代价是**允许重复**：不承诺恰好一次。

## 安静窗口（9.8）：只改推送时机，不新增状态

:class:`QuietHours` 在 :meth:`ReminderEngine.due` 外面套一层「现在是不是
低打扰时段」。窗口内**照常查出提醒但不推送** —— 更准确地说，`due()` 在窗口
内返回**空摘要 + `quiet_until`**，于是调用方（终端 / 飞书 / Web）走各自
「这轮没提醒」的既有分支，窗口一过下一轮自然推。

刻意**不引入「推迟到某时刻」的持久状态**：那要加一张表或一列、还要写
唤醒调度器，而轮询本来就每分钟一次，窗口一过自动就推了。多一个状态就多
一处能与现实不一致的地方。窗口内也**不 acknowledge**（令牌不落库），
所以它不会丢 —— 这一条完全复用 9.2 已有的「宁可重发不可静默丢弃」性质。

**为什么不在这个模块里做「为什么不复用 energy_windows」的论证**：
那是排序模块的东西，语义是「现在适合做什么」，与「能不能打扰」是两回事。
完整的否决理由写在设计文档 9.8，改这块前请先读那一段。
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from ..domain import NotFoundError, RecordType, Task
from ..storage.repos import (
    RecordRepo,
    ReminderSendsRepo,
    ReminderSnoozeRepo,
    TaskRepo,
)
from .clock import Clock
from .recurrence import RecurrenceError, parse_rule
import logging

log = logging.getLogger(__name__)

__all__ = [
    "ReminderEngine",
    "ReminderDigest",
    "ReminderEntry",
    "QuietHours",
    "MISSED_AFTER",
]

#: 超过这个时长算「已错过」。
MISSED_AFTER = timedelta(hours=6)

#: 占坑算陈旧的时限（V1.234）。占坑进程死在推送之前时，令牌留在
#: ``reminder_sends`` 里，超过这个时限的其他进程退坑重占 —— 不让一条
#: 真提醒因为一次崩溃被永久吞掉。轮询周期是分钟级，10 分钟足够宽：
#: 正常一轮「占坑 → 推送 → 确认」几秒内完成，活着的进程不会踩到彼此。
_STALE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class QuietHours:
    """安静窗口：本地墙钟起止（左闭右开），**可以跨天**。

    ``start`` / ``end`` 是 :class:`datetime.time`。构造时只允许
    ``start != end``（相等 = 零长度窗口 = 无意义，拒掉）。跨天由
    :meth:`contains` 自己判：``end <= start`` 即跨天（例如 22:00–08:00）。

    **这是「能不能打扰」的判定，与排序用的 `EnergyWindows` 无关** ——
    后者回答「现在适合做什么」。合并两者会把 18 点变成全网静音，
    理由见设计文档 9.8。
    """

    start: time
    end: time

    def __post_init__(self) -> None:
        if self.start == self.end:
            raise ValueError("安静窗口的起止时间不能相同（那是零长度窗口）")

    @property
    def crosses_midnight(self) -> bool:
        return self.end <= self.start

    def contains(self, moment: datetime) -> bool:
        """``moment`` 的本地墙钟是否落在窗口内（左闭右开）。"""
        now = moment.time()
        if self.crosses_midnight:
            # 22:00–08:00：``now >= start`` 或 ``now < end``。
            return now >= self.start or now < self.end
        return self.start <= now < self.end

    def describe(self) -> str:
        """人话，用于日志与界面（``22:00–08:00``，跨天加注）。"""
        text = f"{self.start:%H:%M}–{self.end:%H:%M}"
        return f"{text}（跨天）" if self.crosses_midnight else text

    def quiet_note(self, moment: datetime) -> str:
        """窗口内（``moment`` 落在窗口里）的压后说明（V1.60）。

        供每日总览这类**独立于到点提醒**的推送用：窗口内不落去重令牌，
        把「压后到何时」说出来，窗口一过自然再推 —— 与 ``ReminderDigest``
        的 ``quiet_note`` 同一语义，只是不依赖 digest 自己的 ``quiet_until``。
        """
        until = _end_of_quiet(self, moment)
        return (
            f"安静窗口内（到 {until:%H:%M}），每日总览已压后，"
            "窗口结束会自动推送。"
        )


def _end_of_quiet(hours: QuietHours, moment: datetime) -> datetime:
    """窗口内时，返回本窗口结束的**瞬时**（供 `due()` 报告「压后到何时」）。"""
    end = datetime.combine(moment.date(), hours.end, tzinfo=moment.tzinfo)
    if hours.crosses_midnight and moment.time() >= hours.start:
        # 22:00–08:00 且现在是 23:00：结束点在**次日** 08:00。
        end += timedelta(days=1)
    return end



@dataclass(frozen=True, slots=True)
class ReminderEntry:
    task_id: str
    title: str
    due_at: datetime
    missed: bool

    #: 这一条是「延后到期」而不是「排程到点」（V1.365）。
    #:
    #: 两种条目都要推、都要去重，但送达之后的收尾相反：到点的那条若带
    #: 周期规则要推进到下一次；延后的这条只销掉延后行，``reminder_time``
    #: **一个字都不能动**（它已经是明天那一次了）。
    snoozed: bool = False


@dataclass(frozen=True, slots=True)
class ReminderDigest:
    """一次检查的合并结果。"""

    fired: tuple[ReminderEntry, ...] = ()
    missed: tuple[ReminderEntry, ...] = ()

    #: 处于安静窗口时，本窗口结束的瞬时；不在窗口内时为 ``None``。
    #:
    #: 窗口内 ``fired`` / ``missed`` **必为空**（9.8：不推送），所以它只用来
    #: 让调用方能说清「为什么这轮没有提醒」—— 有到点提醒却全空、且带着
    #: ``quiet_until``，就是「被安静窗口压后」而不是「真没有」。
    quiet_until: datetime | None = None

    @property
    def is_empty(self) -> bool:
        return not self.fired and not self.missed

    @property
    def is_quiet(self) -> bool:
        """是不是「因为安静窗口所以没推」。与「真没有提醒」必须能区分。"""
        return self.quiet_until is not None

    @property
    def entries(self) -> tuple[ReminderEntry, ...]:
        """全部条目（先到点、后已错过）。确认送达时按这个顺序落库。"""
        return self.fired + self.missed

    @property
    def count(self) -> int:
        return len(self.fired) + len(self.missed)

    def text(self) -> str | None:
        """渲染成**一条**摘要。``None`` 表示无事发生（含安静窗口内）。"""
        if self.is_empty:
            return None
        parts: list[str] = []
        if self.fired:
            parts.append("到点：" + "、".join(e.title for e in self.fired))
        if self.missed:
            parts.append(
                "已错过：" + "、".join(f"{e.title}（{e.due_at:%m-%d %H:%M}）" for e in self.missed)
            )
        body = "；".join(parts)
        return f"提醒 {self.count} 条 — {body}"

    def quiet_note(self) -> str | None:
        """安静窗口内的说明；不在窗口内返回 ``None``。

        9.8 的诚实纪律：**不许静默**。窗口把提醒压后这件事必须能说出来 ——
        特别是「窗口内到点、窗口结束时已经超过 6 小时」的情况，用户看到的是
        一条「已错过」，他有权知道那是因为怕打扰他而没有当场推。
        """
        if self.quiet_until is None:
            return None
        return (
            f"安静窗口内（到 {self.quiet_until:%H:%M}），"
            "到期提醒已压后，窗口结束会自动推送。"
        )


class ReminderEngine:
    def __init__(
        self,
        tasks: TaskRepo,
        records: RecordRepo,
        clock: Clock,
        *,
        quiet_hours: QuietHours | None = None,
        sends: ReminderSendsRepo | None = None,
        snoozes: "ReminderSnoozeRepo | None" = None,
    ) -> None:
        self._tasks = tasks
        self._records = records
        self._clock = clock
        #: 去重令牌仓储（V1.234，表 ``reminder_sends``）。``None`` = 旧装配
        #: （手工 new 的测试替身），此时退回只查 ``task_records`` —— 审计
        #: 令牌仍是唯一凭据。build_app 恒传；那个回退只给老测试兜底，
        #: 不许新代码依赖它（跨进程原子性只在 sends 存在时成立）。
        self._sends = sends
        #: 延后表（V1.365，表 ``reminder_snoozes``）。``None`` = 老装配
        #: （手工 new 的替身），此时 due() 只看到点的那一路，行为与从前一致。
        self._snoozes = snoozes
        #: 安静窗口（9.8）。``None`` = 不启用（默认朝关）。
        #:
        #: 刻意放在引擎里而不是调用方：三条通道（终端 / 飞书 / Web）共用
        #: ``due()``，窗口判定若各写一份，迟早分叉成「这三个通道什么时候
        #: 会静音」的三种答案。能力一份实现（12.1.1）。
        self._quiet = quiet_hours
        #: 最近一次「重复规则坏了 / 算不出下一次」的原因，空串 = 没问题。
        #: 由调用方（doctor / 启动日志）决定要不要告诉用户 ——
        #: 引擎自己不打印，理由同 :class:`~freeagent.secrets.SecretStr`：
        #: 错误信息会进日志，而这条里带着事务 id 与规则原文。
        self.last_rule_error: str = ""

    def set_quiet_hours(self, quiet_hours: QuietHours | None) -> None:
        """运行期改安静窗口（设置页用）。与 ``TodayService.set_energy_windows`` 同形。"""
        self._quiet = quiet_hours

    @staticmethod
    def _token(reminder_time: datetime) -> str:
        """去重令牌：同一次提醒只发一遍。"""
        return f"at:{reminder_time.isoformat()}"

    @staticmethod
    def _snooze_token(until: datetime) -> str:
        """延后那一次的去重令牌（V1.365）。

        前缀必须与 :meth:`_token` 不同：同一个事务在同一天既可能「到点」
        也可能「延后到期」，两条是**两次不同的打扰**，混用一个令牌会让
        第二次被当成「已发过」而静默吞掉。
        """
        return f"snooze:{until.isoformat()}"

    def token_of(self, entry: ReminderEntry) -> str:
        """一条提醒的去重令牌。两种条目各有各的前缀。"""
        if entry.snoozed:
            return self._snooze_token(entry.due_at)
        return self._token(entry.due_at)

    def _already_sent(self, task_id: str, token: str) -> bool:
        """审计记录里有没有这个令牌 = 这条**确认送达过**没有。

        只看审计，不看占坑表：占了坑但还没送达的不算「已发」——它的
        新鲜/陈旧判断在 :meth:`_claim` 里（超时退坑重占）。两件事两个
        判据，混在一起就会把「正在推」误判成「推过了」。
        """
        return any(
            r.type is RecordType.REMINDER_FIRED and r.content == token
            for r in self._records.list_for_task(task_id)
        )

    def due(self) -> ReminderDigest:
        """取到期且尚未确认送达的提醒，**顺手原子占坑**（V1.234）。

        占坑改变了这条方法的性质：不再是「纯查询」，而是「查询 + 原子占坑」
        —— 每条被选中的提醒先 ``INSERT OR IGNORE`` 占住 ``(task_id, token)``
        令牌再进摘要。这是 V1.233 给每日总览立的规矩（跨进程去重必须原子
        占坑，先查后写在两个进程下必然竞态）推广到它最后一个实例：真机
        2026-12-09 的四条连推里，总览与提醒是同一类竞态的两个受害面。

        ## 为什么不是回退到「先查后写」

        V1.233 之前的两阶段（纯查询 due / 送达后 acknowledge）允许重复：
        「宁可重复不吞掉」。但重复只在**两个进程同时轮询**时发生 —— 而那
        本身就是异常态。占坑式在这之上把两类失败都收进同一套语义：

        * **发送失败**：调用方 :meth:`release` 退坑，下一轮再推（不吞）；
        * **进程死在占坑与推送之间**：令牌留在坑里，:data:`_STALE_AFTER`
          后视为陈旧占坑，其他进程退坑重占（不永久丢）。9.2 的价函数
          「丢一条真提醒比重发一遍代价大」保持成立。

        ## 安静窗口（9.8）

        若现在落在安静窗口内，返回**空摘要 + ``quiet_until``** ——
        「有提醒、但现在不推」与「真没有提醒」必须能分开。窗口内**不占坑**
        （令牌不落库），窗口一过下一轮自然推：压后，不丢弃。
        """
        now = self._clock.now()
        if self._quiet is not None and self._quiet.contains(now):
            return ReminderDigest(quiet_until=_end_of_quiet(self._quiet, now))

        fired: list[ReminderEntry] = []
        missed: list[ReminderEntry] = []

        for task in self._tasks.list_due_reminders(now):
            reminder_time = task.reminder_time
            if reminder_time is None:
                continue
            token = self._token(reminder_time)
            if self._already_sent(task.id, token):
                continue
            if self._sends is not None and not self._claim(task.id, token, now):
                continue
            entry = ReminderEntry(
                task_id=task.id,
                title=task.title,
                due_at=reminder_time,
                missed=now - reminder_time > MISSED_AFTER,
            )
            (missed if entry.missed else fired).append(entry)

        # 延后到期的那一路（V1.365）：「十分钟后再叫我」推完之后
        # ``tasks.reminder_time`` 还是明天八点，延后时刻只活在这张表里。
        if self._snoozes is not None:
            for task_id, until in self._snoozes.due(now):
                token = self._snooze_token(until)
                if self._already_sent(task_id, token):
                    continue
                if self._sends is not None and not self._claim(task_id, token, now):
                    continue
                try:
                    task = self._tasks.get(task_id)
                except NotFoundError as exc:
                    # 事务没了，延后行也跟着级联没了；这里只是防御一次竞态。
                    log.warning("【due】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                    continue
                entry = ReminderEntry(
                    task_id=task_id,
                    title=task.title,
                    due_at=until,
                    missed=now - until > MISSED_AFTER,
                    snoozed=True,
                )
                (missed if entry.missed else fired).append(entry)

        return ReminderDigest(fired=tuple(fired), missed=tuple(missed))

    def _claim(self, task_id: str, token: str, now: datetime) -> bool:
        """占一条令牌的坑；坑被别人新鲜地占着就返回 ``False``。

        陈旧占坑（占坑进程死在推送之前）退坑重占 —— ``sent_at`` 超过
        :data:`_STALE_AFTER` 且没有审计记录（``_already_sent`` 已排除已确认
        的），说明那个进程没能走到 :meth:`acknowledge`。宁可重发，不永久丢。
        """
        sent_at = self._sends.sent_at(task_id, token)
        if sent_at is not None:
            if now - sent_at < _STALE_AFTER:
                return False  # 别人占着且新鲜：它在推或刚推完。
            self._sends.release(task_id, token)
        return self._sends.claim(task_id, token, now)

    def release(self, digest: ReminderDigest) -> None:
        """退坑：这批提醒没送达，把占掉的令牌退回去，下一轮再推。

        只退 ``reminder_sends`` 的坑；审计记录（本来就没写）不碰。与
        :class:`DailyDigestRepo.release` 同一条占坑语义的另一半。
        """
        if self._sends is None or digest.is_empty:
            return
        for entry in digest.entries:
            self._sends.release(entry.task_id, self.token_of(entry))

    def acknowledge(self, digest: ReminderDigest) -> None:
        """确认送达：写审计记录，并**推进重复提醒到下一次**。

        V1.234 起占坑在 :meth:`due` 里就完成了，这里只补审计与推进 ——
        令牌的「已发」状态由审计记录（append-only）承担；占坑表那行留着
        不碍事（``_already_sent`` 只认审计）。送达失败时调 :meth:`release`
        退坑，**不要**调本方法。

        刻意**不承诺恰好一次**：跨进程的原子性由占坑保证，单进程内
        「占坑后崩溃」由超时重占兜底 —— 语义是「最多一次 + 超时重占」，
        比旧的纯 at-least-once 少刷屏，比占坑无退路少丢提醒。

        ## 重复提醒怎么推进

        一次性提醒落完令牌就完事。**带规则**的还要问规则「下一个在哪」，
        把结果写回 ``reminder_time`` —— 那个字段始终是「下一次触发的瞬时」，
        所以到期查询、合并摘要、错过窗口都不需要知道规则存在。

        规则坏了（``parse_rule`` 抛）时**只跳过这一条的推进**，并把原因记进
        ``last_rule_error``，不去动令牌 —— 令牌照落，因为这条**确实送达了**。
        反过来做的话，一条坏规则会连累已经发出去的提醒被反复重发。
        """
        if digest.is_empty:
            return
        now = self._clock.now()
        for entry in digest.entries:
            self._records.append(
                entry.task_id,
                RecordType.REMINDER_FIRED,
                self.token_of(entry),
                now,
            )
            if entry.snoozed:
                # 延后那一次交付完了，销账。**不推进** ``reminder_time``：
                # 它已经是明天那一次，动它就是「延后一次，明天不响了」。
                if self._snoozes is not None:
                    self._snoozes.clear(entry.task_id)
                continue
            self._advance_recurring(entry.task_id, now)

    def _advance_recurring(self, task_id: str, now: datetime) -> None:
        """把带规则的事务推到下一次触发。无规则 / 规则坏 / 事务已消失都安静跳过。"""
        try:
            task = self._tasks.get(task_id)
        except NotFoundError as exc:
            log.warning("【_advance_recurring】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            return
        try:
            rule = parse_rule(task.reminder_rule)
        except RecurrenceError as exc:
            log.warning("【_advance_recurring】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self.last_rule_error = f"事务 {task_id} 的重复规则坏了：{exc}"
            return
        if rule is None:
            return
        try:
            nxt = rule.next_after(now)
        except RecurrenceError as exc:
            # 找不到下一个可触发时刻：规则配错了。已经把这条记成送达是
            # **对的**（它确实到了），所以不撤销，只是不再排下一次 ——
            # 否则它会每轮都冒出来。
            log.warning("【_advance_recurring】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self.last_rule_error = f"事务 {task_id} 的重复规则算不出下一次：{exc}"
            return
        self._tasks.update(dataclasses.replace(task, reminder_time=nxt), now)

    def due_count(self) -> int:
        return len(self._tasks.list_due_reminders(self._clock.now()))

    def pending(self) -> list[Task]:
        """已到点但仍未销账、且本次尚未推送的提醒事务。"""
        now = self._clock.now()
        out: list[Task] = []
        for task in self._tasks.list_due_reminders(now):
            if task.reminder_time is None:
                continue
            if self._already_sent(task.id, self._token(task.reminder_time)):
                continue
            out.append(task)
        return out
