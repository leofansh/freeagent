"""事务服务：创建、状态迁移、调度、角色归属。

承载设计文档第四章的全部规则：正交三字段、不变式、合法迁移表。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import TypeVar, cast

from ..domain import (
    FreeAgentError,
    InvariantViolation,
    RecordType,
    Task,
    TaskKind,
    TaskRecord,
    TaskState,
    ValidationError,
    WaitingOn,
    new_id,
)
from ..storage.repos import RecordRepo, TaskRepo
from .clock import Clock
from .corrections import FIELD_EDIT, CorrectionLedger
from .recurrence import RecurrenceError, RecurrenceRule, parse_rule
import logging

log = logging.getLogger(__name__)

__all__ = [
    "TaskService",
    "ALLOWED_TRANSITIONS",
    "BatchDropItem",
    "BatchDeleteItem",
    "validate_task",
]

_T = TypeVar("_T")


def _replace(obj: _T, **changes: object) -> _T:
    return cast(_T, dataclasses.replace(obj, **changes))


def _fmt_moment(value: datetime | None) -> str:
    """台账里的时间一律 ISO 字符串；没有就是空串（本仓「没有」不写成 ``None``）。"""
    return value.isoformat() if value is not None else ""


#: 合法状态迁移表（设计文档 4.4）。刻意宽松，不做死板流转。
ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.INBOX: frozenset(
        {TaskState.ACTIVE, TaskState.BLOCKED, TaskState.DONE, TaskState.DROPPED}
    ),
    TaskState.ACTIVE: frozenset(
        {TaskState.INBOX, TaskState.BLOCKED, TaskState.DONE, TaskState.DROPPED}
    ),
    TaskState.BLOCKED: frozenset(
        {TaskState.ACTIVE, TaskState.INBOX, TaskState.DONE, TaskState.DROPPED}
    ),
    TaskState.DONE: frozenset({TaskState.ACTIVE, TaskState.INBOX}),
    TaskState.DROPPED: frozenset({TaskState.INBOX, TaskState.ACTIVE}),
}

#: 终态不受「等候类必须 BLOCKED」约束。
_TERMINAL: frozenset[TaskState] = frozenset({TaskState.DONE, TaskState.DROPPED})

#: 会出现在进度摘要里的记录类型。
#:
#: **``RESUME`` 不在里面**（V1.401）：它由 ``open_task`` 每轮例行追加，
#: 一句话问下来能落三四条「恢复上下文」，把尾五行挤成同一件事的复印件。
#: ``render.py`` 早就只在展示层过滤它（说明早有共识），但摘要是在**拼的
#: 时候**就写坏的 —— 真机症状：「这条进度」印出五行「恢复上下文」。
_NOTE_WORTHY: frozenset[RecordType] = frozenset(
    {
        RecordType.NOTE,
        RecordType.STATUS_CHANGE,
        RecordType.KIND_CHANGE,
        RecordType.ROLE_CHANGE,
        RecordType.SCHEDULE_CHANGE,
        RecordType.ARTIFACT_CREATED,
        RecordType.ARTIFACT_ACCEPTED,
        RecordType.ROLLOVER,
        RecordType.PAUSE,
        RecordType.DELEGATION_RESET,
    }
)

_PROGRESS_TAIL = 5


@dataclasses.dataclass(frozen=True, slots=True)
class BatchDropItem:
    """批量「算了」里**一条**的结果。

    为什么是逐条结果而不是「要么全成要么全不成」：批量操作的典型场景是
    清理一批测试遗留，里头混着已经结束的很常见 —— 因为一条终态事务
    （legal 迁移其实允许 dropped）或一条不存在的 id 就整批拒绝，
    用户就得反复分批试，而那正是「批量」要消除的摩擦。

    ``reason`` 只在失败时有值，且必须是**能看懂的原因**（「找不到事务」
    「已是终态」），不是空泛的「失败」—— 界面要把原因显示给人看。
    """

    id: str
    ok: bool
    title: str
    reason: str = ""


@dataclasses.dataclass(frozen=True, slots=True)
class BatchDeleteItem:
    """批量**硬删**里一条的结果。形状与 :class:`BatchDropItem` 相同。

    为什么不直接复用 ``BatchDropItem``：两个字面同形但语义相反——
    「算了」是可逆的终态迁移（行全在、随时 reopen），硬删是**行没了**。
    复用会让 ``dropped=3`` 这种响应字段与真删数据的接口混名，
    下一个读响应的人分不清是「放进 DROPPED」还是「物理消失」。
    分开命名，读的人不用翻实现就知道发生了什么。
    """

    id: str
    ok: bool
    title: str
    reason: str = ""


def validate_task(task: Task) -> None:
    """校验设计文档 4.3 的全部不变式。"""
    if not task.title.strip():
        raise ValidationError("事务标题不能为空")
    if not task.role_ids:
        raise InvariantViolation("事务至少属于一个角色")
    if len(set(task.role_ids)) != len(task.role_ids):
        raise InvariantViolation(f"事务角色不可重复: {task.role_ids}")
    if task.state not in _TERMINAL and task.kind is TaskKind.WAIT:
        if task.state is not TaskState.BLOCKED:
            raise InvariantViolation("未结束的等候类事务必须处于 BLOCKED")
        if task.waiting_on is None:
            raise InvariantViolation("等候类事务必须提供 waiting_on")
    if task.state is TaskState.BLOCKED and task.waiting_on is None:
        raise InvariantViolation("BLOCKED 事务必须提供 waiting_on")
    if task.state in _TERMINAL and task.waiting_on is not None:
        raise InvariantViolation("已结束的事务不应保留 waiting_on")
    if task.state is TaskState.DONE and task.completed_at is None:
        raise InvariantViolation("DONE 事务必须有 completed_at")
    if task.state is TaskState.DROPPED and task.dropped_at is None:
        raise InvariantViolation("DROPPED 事务必须有 dropped_at")
    if task.state is not TaskState.DONE and task.completed_at is not None:
        raise InvariantViolation("非 DONE 事务不应有 completed_at")
    if task.state is not TaskState.DROPPED and task.dropped_at is not None:
        raise InvariantViolation("非 DROPPED 事务不应有 dropped_at")


class TaskService:
    def __init__(
        self,
        tasks: TaskRepo,
        records: RecordRepo,
        clock: Clock,
        *,
        has_pending: Callable[[str], bool] | None = None,
        leases: "LeaseRepo | None" = None,
        corrections: "CorrectionLedger | None" = None,
        snoozes: "ReminderSnoozeRepo | None" = None,
    ) -> None:
        self._tasks = tasks
        self._records = records
        self._clock = clock
        #: 「这条事务桌上有没有未决待批项」。**注入而非自建**：待批项住在
        #: :class:`~freeagent.services.approval.ApprovalStore` 里，直接拿那
        #: 个 store 会让 tasks ↔ approval 互相依赖（approval 已依赖任务侧
        #: 读仓库），所以这里只要一个最窄的布尔问题。装配处（app.py）用
        #: ``ApprovalStore.pending_for_web`` 过滤出答案。
        self._has_pending = has_pending
        #: 委派租约（12.11.3 / V1.94）。**可空**：没有它就退化成「只看形状」，
        #: 也就是这一列出现之前的行为。空着不报错，是因为它有且只有一个用途
        #: —— 判断一条「在跑」形状的事务是不是**失联**。没传就是「不知道」，
        #: 而「不知道」按「可能还在跑」处理（拒绝重派），与判定的保守方向一致。
        self._leases = leases
        #: 「被改动」台账（V1.305）。**可空**：没传就退化成「不记账」——
        #: 纯事务层的测试与脚本不必为了改一个到期时间先造一本账。但这意味着
        #: 那些路径上「你改过我几次」会偏小，所以装配处（app.py）一律传。
        self._corrections = corrections
        #: 延后表（V1.365）。**可空**：没传就无法延后（老测试与脚本），
        #: 此时 :meth:`snooze` 抛一句人话而不是静默什么都不做。
        self._snoozes = snoozes

    # -- 创建 --------------------------------------------------------------- #
    def create(
        self,
        title: str,
        role_ids: Sequence[str],
        *,
        kind: TaskKind = TaskKind.ACTION,
        intent: str | None = None,
        definition_of_done: str | None = None,
        scheduled_for: date | None = None,
        due_time: datetime | None = None,
        reminder_time: datetime | None = None,
        waiting_on: WaitingOn | None = None,
        blocked_by: Sequence[str] = (),
        task_id: str | None = None,
        project_path: str | None = None,
        delegate_chat_id: str | None = None,
        delegate_requested_by: str | None = None,
        origin: str | None = None,
    ) -> Task:
        now = self._clock.now()
        state = TaskState.BLOCKED if kind is TaskKind.WAIT else TaskState.INBOX
        task = Task(
            id=task_id or new_id(),
            title=title.strip(),
            role_ids=tuple(role_ids),
            state=state,
            kind=kind,
            intent=intent,
            definition_of_done=definition_of_done,
            scheduled_for=scheduled_for,
            due_time=due_time,
            reminder_time=reminder_time,
            waiting_on=waiting_on,
            blocked_by=tuple(blocked_by),
            entered_at=now,
            created_at=now,
            updated_at=now,
            project_path=project_path,
            delegate_chat_id=delegate_chat_id,
            delegate_requested_by=delegate_requested_by,
            origin=origin,
        )
        validate_task(task)
        saved = self._tasks.add(task)
        detail = f"[{kind.label}] " + (intent or "（意图待澄清）")
        if project_path:
            detail += f"｜委派到 {project_path}"
            # 委派**必然**从 inbox 起步。闸门是「你 /start 过才派」，
            # 所以创建时就必须是未开始状态，不能一上来就能被派出去。
            if state is not TaskState.INBOX:  # pragma: no cover - 内部不变量
                raise InvariantViolation("委派事务必须以待办状态创建")
        self._records.append(saved.id, RecordType.CREATED, detail, now)
        return self._tasks.get(saved.id)

    # -- 状态迁移 ----------------------------------------------------------- #
    def set_state(
        self,
        task_id: str,
        new_state: TaskState,
        *,
        waiting_on: WaitingOn | None = None,
        reason: str | None = None,
    ) -> Task:
        current = self._tasks.get(task_id)
        if new_state is current.state:
            return current
        if new_state not in ALLOWED_TRANSITIONS[current.state]:
            raise ValidationError(
                f"不允许从「{current.state.label}」直接迁到「{new_state.label}」"
                f"（可迁往：{self._allowed_text(current.state)}）"
            )
        now = self._clock.now()

        target_waiting = waiting_on
        if new_state is TaskState.BLOCKED and target_waiting is None:
            target_waiting = current.waiting_on
        if new_state is not TaskState.BLOCKED:
            target_waiting = None

        # 离开 BLOCKED：等候类自动转动作类（设计文档 4.4）
        kind = current.kind
        if current.state is TaskState.BLOCKED and kind is TaskKind.WAIT:
            if new_state not in _TERMINAL:
                kind = TaskKind.ACTION

        candidate = _replace(
            current,
            state=new_state,
            kind=kind,
            waiting_on=target_waiting,
            completed_at=now if new_state is TaskState.DONE else None,
            dropped_at=now if new_state is TaskState.DROPPED else None,
        )
        validate_task(candidate)

        saved = self._tasks.update(candidate, now)

        detail = f"{current.state.label} → {new_state.label}"
        if reason:
            detail += f"：{reason}"
        if target_waiting is not None:
            detail += f"（等 {target_waiting.who_or_what}）"
        if current.state is TaskState.BLOCKED and current.waiting_on is not None:
            detail += f"；原等候：{current.waiting_on.describe()}"
        self._records.append(task_id, RecordType.STATUS_CHANGE, detail, now)

        if kind is not current.kind:
            self._records.append(
                task_id,
                RecordType.KIND_CHANGE,
                f"{current.kind.label} → {kind.label}（不再等，转为要做的动作）",
                now,
            )
        if new_state is TaskState.ACTIVE:
            self._records.append(task_id, RecordType.RESUME, "开始处理", now)

        # 终态（做完/算了）连带撤掉延后（V1.366）：延后行是「还要它」的
        # 登记，事务已经不在了，到期再响一次就是幽灵提醒。
        if new_state in _TERMINAL:
            self.unsnooze(task_id)

        self.rebuild_progress_note(task_id)
        return saved

    def start(self, task_id: str, reason: str | None = None) -> Task:
        return self.set_state(task_id, TaskState.ACTIVE, reason=reason)

    def pause(self, task_id: str, reason: str | None = None) -> Task:
        return self.set_state(task_id, TaskState.INBOX, reason=reason)

    def block(
        self, task_id: str, waiting_on: WaitingOn, reason: str | None = None
    ) -> Task:
        return self.set_state(
            task_id, TaskState.BLOCKED, waiting_on=waiting_on, reason=reason
        )

    def complete(self, task_id: str, reason: str | None = None) -> Task:
        return self.set_state(task_id, TaskState.DONE, reason=reason)

    def drop(self, task_id: str, reason: str | None = None) -> Task:
        return self.set_state(task_id, TaskState.DROPPED, reason=reason)

    def drop_many(
        self, task_ids: Sequence[str], reason: str | None = None
    ) -> list[BatchDropItem]:
        """批量「算了」。**逐条走 :meth:`drop`**，单条失败不中断其余条。

        ## 为什么不在这里重写校验

        迁移合法性（:data:`ALLOWED_TRANSITIONS`）、不变式校验、记录落账
        全在 :meth:`set_state` 里。这里只做「批量」这一件事：把异常收敛成
        **逐条结果**。复制一份校验就等于把闸门抄成两份，而抄的那份必然
        先漂移（本仓在 delegate 那边已经为「抄规则」付过学费）。

        ## 为什么部分失败不是错误

        见 :class:`BatchDropItem`：终态/不存在的 id 混在批量里是常态。
        返回结果清单而不是抛异常，调用方（Web 端点）才能把
        「成了 3 条、这 2 条不行因为……」如实显示给人。

        ## 为什么不做成一条事务包起来（全成或全败）

        原子批量会逼出「重试一半」这种更复杂的状态；而 drop 是幂等的
        终态迁移，逐条落账本来就可审计。为原子性牺牲可部分完成，
        在这里是亏的。
        """
        results: list[BatchDropItem] = []
        seen: set[str] = set()
        for raw in task_ids:
            task_id = str(raw)
            if task_id in seen:
                continue  # 同一条传两遍：第二次必然是 failed/终态，跳过
            seen.add(task_id)
            try:
                task = self.drop(task_id, reason=reason)
            except FreeAgentError as exc:
                # NotFoundError / ValidationError 都从这里出。标题尽量带上：
                # 界面上要显示「哪一条不行、为什么」，光有 id 对不上人眼。
                log.warning("【drop_many】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                title = ""
                found = self._tasks.find(task_id)
                if found is not None:
                    title = found.title
                results.append(
                    BatchDropItem(id=task_id, ok=False, title=title,
                                  reason=str(exc))
                )
            else:
                results.append(
                    BatchDropItem(id=task_id, ok=True, title=task.title)
                )
        return results

    # -- 删除（不可恢复的硬删） ------------------------------------------------- #
    def delete_task(self, task_id: str) -> Task:
        """把一条事务**连侧行带历史**从库里抹掉，返回删除前的快照。

        ## 为什么硬删而不是再立一个「已删除」状态

        设计文档已背书这个方向（12.x）：「任务被删除时，其 TaskRecord 一并
        级联删除（原型不提供软删除任务，避免历史歧义）」。再立一个终态，
        就得给每次读都加「已删除要不要显示」的分支，而它永远只会是 False
        —— 一个只有 False 的开关不是开关，是特例。

        ## 为什么闸门在服务层而不是端点里

        「能不能删」是业务规则（正在跑、有待批项），不是某个通道的口味。
        端点里查一遍、CLI 里再查一遍，第二份必然先漂移（12.1.1 的学费）。

        ## 删前清 delegate_progress 的原因

        FK 级联覆盖得了 ``task_roles`` / ``artifacts`` / ``task_records`` /
        ``task_dependencies``，但 ``delegate_progress`` 是 task_id 做主键、
        没挂外键 —— 不清就留下一条任务已消失、恢复扫描还在啃的悬空行。

        刻意**不**碰 ``pending_approvals``：未决的会被下面的闸门拒掉，
        已定案与已过期的行是留痕（审批历史），随任务消失反而弄丢证据。
        """
        current = self._tasks.get(task_id)  # 不存在时 NotFoundError 由仓库抛
        self._ensure_deletable(current)
        self._tasks.clear_delegate_progress(task_id)  # 幂等、不抛
        self._tasks.delete(task_id)  # FK 级联清 roles/artifacts/records/deps
        return current

    def delete_many(self, task_ids: Sequence[str]) -> list[BatchDeleteItem]:
        """批量硬删。逐条走 :meth:`delete_task`，模式与 :meth:`drop_many` 相同。

        部分失败不是错误：批量里混着正在跑 / 有待批项的条目是常态，
        返回逐条结果才能让界面把「成了几条、哪几条为什么不行」说给人听。
        冷冻复制的校验等于第二份闸门，这里一条不抄。
        """
        results: list[BatchDeleteItem] = []
        seen: set[str] = set()
        for raw in task_ids:
            task_id = str(raw)
            if task_id in seen:
                continue  # 同一条传两遍:第二次必是 failed，跳过
            seen.add(task_id)
            try:
                task = self.delete_task(task_id)
            except FreeAgentError as exc:
                log.warning("【delete_many】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                title = ""
                found = self._tasks.find(task_id)
                if found is not None:
                    title = found.title
                results.append(
                    BatchDeleteItem(id=task_id, ok=False, title=title,
                                    reason=str(exc))
                )
            else:
                results.append(
                    BatchDeleteItem(id=task_id, ok=True, title=task.title)
                )
        return results

    def _ensure_deletable(self, task: Task) -> None:
        """删除前的两道闸门，理由**互相可区分**（判罚混同 = 用户不知道干嘛）。

        「正在跑」复用判定侧同一份 :func:`~freeagent.services.delegate.
        attempt_state` —— 形状推导各写一份，「校验说能删」与「判定还在跑」
        会在真跑时打架（reset_delegation 同一个坑，不再踩一次）。
        """
        from .delegate import attempt_state

        in_flight, _last = attempt_state(self._records.list_for_task(task.id))
        if in_flight:
            raise ValidationError(
                f"「{task.title}」的委派正在跑，不能删 —— 边跑边删会让恢复"
                "扫描指向一个不存在的项目。先等它跑完，或用「停止」把它"
                "停下来再删。"
            )
        if self._has_pending is not None and self._has_pending(task.id):
            raise ValidationError(
                f"「{task.title}」桌上还有没批完的待批项，不能删 —— "
                "先批完或拒掉那些卡再来删；卡悬着没人批，任务删了也没人记得。"
            )

    def reopen(self, task_id: str) -> Task:
        return self.set_state(task_id, TaskState.INBOX, reason="重新打开")

    def _allowed_text(self, state: TaskState) -> str:
        targets = sorted(ALLOWED_TRANSITIONS[state], key=lambda s: s.value)
        return "、".join(s.label for s in targets)

    # -- 字段编辑 ----------------------------------------------------------- #
    def set_kind(
        self,
        task_id: str,
        kind: TaskKind | str,
        *,
        waiting_on: WaitingOn | None = None,
        reason: str | None = None,
    ) -> Task:
        """改事务形状。改成等候类必须同时给出在等什么。

        ``kind`` 收字符串（``TaskKind`` 是 ``str`` 基枚举，所以
        ``TaskKind("action")`` 天然可行）。**刻意在边界转换**，因为不转换
        会静默丢掉一条校验：

        ``kind is TaskKind.WAIT`` 对普通字符串 ``"wait"`` 是 **False**，
        于是「等候类必须给 waiting_on」那条不变量被**跳过**、``target`` 被置
        ``None``，然后一路带到 ``storage/repos.py`` 的 ``task.kind.value``
        才炸出 ``AttributeError: 'str' object has no attribute 'value'``。

        症状离病因隔了两层，而**类型注解当时说这里是 ``TaskKind``**，于是
        排查时被引向「枚举用错了」而不是「这函数没校验输入」。先转换，两件事
        一起消失：拿到的一定是枚举，非法值立刻在门口报出**能看懂**的话。

        顺带 ``strip().lower()``：CLI 那侧有 ``args[1].lower()``，但
        **服务层不该依赖调用方已经归一化过** —— 下一个 Web 入口不会记得做，
        而 ``"Action"`` 撞上 ``ValueError`` 的报错对用户毫无信息量。
        """
        if not isinstance(kind, TaskKind):
            kind = TaskKind(str(kind).strip().lower())  # 非法值在这里就抛
        current = self._tasks.get(task_id)
        now = self._clock.now()
        if kind is TaskKind.WAIT:
            target = waiting_on or current.waiting_on
            if target is None:
                raise InvariantViolation("改成等候类必须同时提供 waiting_on")
            state = (
                current.state if current.state in _TERMINAL else TaskState.BLOCKED
            )
        else:
            target = None
            state = current.state
            if state is TaskState.BLOCKED:
                state = TaskState.INBOX

        candidate = _replace(
            current, kind=kind, state=state, waiting_on=target
        )
        validate_task(candidate)
        saved = self._tasks.update(candidate, now)
        detail = f"{current.kind.label} → {kind.label}"
        if target is not None:
            detail += f"（等 {target.who_or_what}）"
        if reason:
            detail += f"：{reason}"
        self._records.append(task_id, RecordType.KIND_CHANGE, detail, now)
        self.rebuild_progress_note(task_id)
        return saved

    def set_title(self, task_id: str, title: str) -> Task:
        """改标题（V1.354）。目前只有一个调用者：**改期时说不动日子了**。

        标题里那句「明天」是用户当初的原话，改期之后它就成了假话 —— 而
        标题会原样出现在每一屏上，紧挨着一个真的日子。这里只改字，不改
        别的；空标题直接拒（``invariant`` 不允许），因为那会让一整条事务
        变成无名的一行。
        """
        now = self._clock.now()
        current = self._tasks.get(task_id)
        cleaned = (title or "").strip()
        if not cleaned or cleaned == current.title:
            return current
        candidate = _replace(current, title=cleaned)
        validate_task(candidate)
        saved = self._tasks.update(candidate, now)
        self._records.append(
            task_id, RecordType.NOTE,
            f"标题：{current.title} → {cleaned}", now,
        )
        self.rebuild_progress_note(task_id)
        return saved

    def set_intent(self, task_id: str, intent: str) -> Task:
        now = self._clock.now()
        current = self._tasks.get(task_id)
        saved = self._tasks.update(_replace(current, intent=intent), now)
        self._records.append(task_id, RecordType.NOTE, f"意图：{intent}", now)
        self.rebuild_progress_note(task_id)
        return saved

    def set_definition_of_done(self, task_id: str, dod: str | None) -> Task:
        now = self._clock.now()
        current = self._tasks.get(task_id)
        saved = self._tasks.update(_replace(current, definition_of_done=dod), now)
        self._records.append(task_id, RecordType.NOTE, f"完成标准：{dod or '（清空）'}", now)
        self.rebuild_progress_note(task_id)
        return saved

    def set_due_time(
        self,
        task_id: str,
        due_time: datetime | None,
        *,
        via: str = "repl",
        by_system: bool = False,
    ) -> Task:
        """改到期时间。**人改才记账**（V1.305）。

        到期时间是「我答应的那一刻」，改它是最典型的「听岔了 / 记岔了」信号
        —— 所以人改一次就记一笔。但系统侧（重排、批量迁移）改它不是纠错，
        而这里**分不出调用者是谁**，所以由调用方显式声明 ``by_system=True``：
        宁可漏记，也不把机器自己的动作算成「你改过我」。

        值没变就不记（重复下发同一条指令不是纠错）。
        """
        now = self._clock.now()
        current = self._tasks.get(task_id)
        old = current.due_time
        saved = self._tasks.update(_replace(current, due_time=due_time), now)
        if not by_system and old != due_time:
            self._note_field_edit(task_id, "due_time", old, due_time, via)
        return saved

    def set_reminder_time(self, task_id: str, reminder_time: datetime | None) -> Task:
        now = self._clock.now()
        current = self._tasks.get(task_id)
        # 改时间＝换了一个新去向，旧的延后作废（V1.366）。留着它会让
        # 「改成九点」之后还多响一次十一点半。
        self.unsnooze(task_id)
        return self._tasks.update(_replace(current, reminder_time=reminder_time), now)

    def set_reminder_rule(
        self, task_id: str, rule: RecurrenceRule | None
    ) -> Task:
        """装/卸重复提醒规则，并把 ``reminder_time`` 对齐到下一次。

        规则存**原始 JSON 文本**（见 :class:`~freeagent.domain.models.Task`
        上 ``reminder_rule`` 的说明：domain 层零 I/O、零业务判断，解释留给
        services）。这里负责三件事：

        1. 规则为 ``None`` → **只清规则，不动时间**。留着时间当一次性提醒
           是合理的降级（用户可能只是暂时不重复了），而清掉时间会静默
           取消提醒 —— 那是另一种后果，得让用户显式说。
        2. 规则非空 → **立刻把 ``reminder_time`` 推到下一次**。
           不推的话，这条事务要么永远不响（时间在过去的空档），
           要么立刻响一次（时间还没到）—— 两种都是错的。
        3. 规则的时区**必填**，由 :class:`RecurrenceRule` 在构造时就校验。

        ``RecurrenceError`` 直接往上抛：规则配错是**配置错误**，
        该在设置时就说出来，不该表现成「提醒没响」。
        """
        now = self._clock.now()
        current = self._tasks.get(task_id)
        if rule is None:
            return self._tasks.update(
                _replace(current, reminder_rule=None), now
            )
        # 规则一变，下一次也变了，旧延后跟着作废（V1.366）。
        self.unsnooze(task_id)
        nxt = rule.next_after(now)
        return self._tasks.update(
            _replace(current, reminder_rule=rule.to_json(), reminder_time=nxt), now
        )

    def reminder_rule_of(self, task_id: str) -> RecurrenceRule | None:
        """读出规则并**校验**。规则坏了就抛，不返回半合法的东西。"""
        return parse_rule(self._tasks.get(task_id).reminder_rule)

    def set_blocked_by(self, task_id: str, blocked_by: Sequence[str]) -> Task:
        return self._tasks.set_dependencies(task_id, blocked_by)

    def set_followup(
        self,
        task_id: str,
        follow_up_at: datetime | None,
        *,
        via: str = "repl",
        by_system: bool = False,
    ) -> Task:
        """更新等候件的跟进时间（驱动 OVERDUE_WAIT 信号，文档 9.5）。

        必须是 BLOCKED 事务才有意义；非等候件会先要求提供 ``waiting_on``。

        **改到另一个时间才记账**（V1.305）。**取消（``None``）不算**：
        那是「不再等了」这个决定，与 :meth:`drop` 同源，不是纠错 ——
        把它算进「你改过我几次」，会让人一收拾等候件就看着像在纠错。
        """
        now = self._clock.now()
        current = self._tasks.get(task_id)
        if current.waiting_on is None:
            raise InvariantViolation(
                f"「{current.title}」没有在等什么，无法设跟进时间（先 /wait <id> <等谁>）"
            )
        old = current.waiting_on.follow_up_at
        updated = _replace(
            current,
            waiting_on=_replace(current.waiting_on, follow_up_at=follow_up_at),
        )
        saved = self._tasks.update(updated, now)
        when = f"{follow_up_at:%Y-%m-%d %H:%M}" if follow_up_at else "（取消）"
        self._records.append(
            task_id, RecordType.NOTE, f"跟进 {current.waiting_on.who_or_what}：{when}", now
        )
        self.rebuild_progress_note(task_id)
        if not by_system and follow_up_at is not None and old != follow_up_at:
            self._note_field_edit(task_id, "follow_up_at", old, follow_up_at, via)
        return saved

    def _note_field_edit(
        self,
        task_id: str,
        field: str,
        old: datetime | None,
        new: datetime | None,
        via: str,
    ) -> None:
        """把一次字段改动写进台账。没接台账就什么也不做（见 ``__init__``）。"""
        if self._corrections is None:
            return
        self._corrections.record(
            FIELD_EDIT,
            target="task",
            target_id=task_id,
            field=field,
            old_value=_fmt_moment(old),
            new_value=_fmt_moment(new),
            via=via,
        )

    def snooze(self, task_id: str, until: datetime) -> Task:
        """「这一次十分钟后再叫我」—— 只登记延后时刻（V1.365）。

        刻意**不动** ``reminder_time``：它在这个时刻已经是「下一次」了
        （周期任务响完就推到明天八点），写进去等于把明天那次覆盖掉。

        也刻意**不推进、不结束、不跳过**：这三个都是「这一下不再需要它」，
        而延后是「还需要它，晚十分钟」。四件事四个去向，混成一个就没有
        办法表达「我今天先不看，但别取消」。

        落一条 ``NOTE`` 记录，是为了在进度里看得见「他延后过一次」——
        一天延后三次和一次没延后，是两种完全不同的状态。
        """
        if self._snoozes is None:
            raise ValidationError("这个装配下不能延后提醒（没有接延后表）")
        now = self._clock.now()
        self._snoozes.set(task_id, until, now)
        self._records.append(
            task_id, RecordType.NOTE, f"延后到 {until:%H:%M}", now
        )
        return self._tasks.get(task_id)

    def snooze_of(self, task_id: str) -> datetime | None:
        """这一条事务当前登记的延后时刻（没有就是 ``None``）。"""
        if self._snoozes is None:
            return None
        return self._snoozes.until(task_id)

    def unsnooze(self, task_id: str) -> None:
        """撤掉这条事务的延后（V1.366）。

        延后行是**独立的一个去向**，所以「这次别叫了」「标完成」「改时间」
        这些动作必须连带把它撤掉 —— 否则延后到期还会再响一次，用户明明
        刚说了「不用了」。擦不干净比没擦更糟。
        """
        if self._snoozes is None:
            return
        self._snoozes.clear(task_id)

    def note(self, task_id: str, content: str) -> Task:
        now = self._clock.now()
        self._records.append(task_id, RecordType.NOTE, content, now)
        self.rebuild_progress_note(task_id)
        return self._tasks.get(task_id)

    def fired_reminders(
        self, since: datetime, until: datetime | None = None
    ) -> list[TaskRecord]:
        """某段窗口里**真的推出去过**的提醒（V1.368）。只读。

        为什么这条账单独问：延后行会销、``reminder_time`` 会推到下一次，
        于是「十分钟前那条提醒说的是什么」在库面上一点痕迹都没有了 ——
        而它恰恰是**送达过**的证据（``acknowledge`` 在送达确认之后才写，
        见 9.2 那条规范）。用户开会回来问「刚才提醒我什么」，只有这张表
        答得出。
        """
        return self._records.list_since(
            since, until=until, types=(RecordType.REMINDER_FIRED,)
        )

    def records_of(self, task_id: str) -> list[TaskRecord]:
        """这一条事务的全部记录，按时间升序（V1.368）。

        与 :meth:`done_occurrences`（跨任务、带窗口）互补：那个用来数成绩，
        这个用来答「提醒之后我动过它没有」—— 一条一条问，天然带窗口上限。
        """
        return self._records.list_for_task(task_id)

    def note_occurrence_done(self, task_id: str, moment: datetime) -> TaskRecord:
        """记一笔「这一次做完了」（V1.364）。**只记账，不动状态**。

        周期任务的「标完成」等于把指针推到下一次（V1.363），事务始终是
        同一条 open 的行。于是「今天这份看了」在库里完全不可见 —— 而「这周
        我看了几天」正是用户最想问的那类问题。

        ``moment`` 是**原定的那一次**（推进前的 ``reminder_time``），不是
        「现在」：他可能十点才回来点完成，但那一次是八点的那一次。
        写进 content 是为了事后能对上账，展示时不用它。

        刻意**不**进 :data:`_NOTE_WORTHY`：进度摘要里每天多一行「完成这一次」
        会把真正有用的三行挤掉，而这件事已经有自己的查询入口。
        """
        return self._records.append(
            task_id,
            RecordType.OCCURRENCE_DONE,
            f"完成这一次（原定 {moment:%Y-%m-%d %H:%M}）",
            self._clock.now(),
        )

    def done_occurrences(
        self, since: datetime, until: datetime | None = None
    ) -> list[TaskRecord]:
        """某段窗口里「这一次做完了」的记录（V1.364）。只读。

        给「这周看了几天」这类问题用。返回的是记录而不是计数：调用方要
        按任务分组，也要说清是哪几天 —— 一个总数答不了「哪天没做」。
        """
        return self._records.list_since(
            since, until=until, types=(RecordType.OCCURRENCE_DONE,)
        )

    # -- 委派：恢复入口 -------------------------------------------------------- #
    def reset_delegation(self, task_id: str, reason: str | None = None) -> Task:
        """落一条 :attr:`RecordType.DELEGATION_RESET`，让这条委派**可以重派**。

        ## 为什么需要这个方法（而不是让用户去 ``/note``）

        「派发前就被拒」（白名单不符 / 没有闸门）被判定侧**刻意不自动重派** ——
        改配置前重试多少次都是同一个结果，而 ``--watch`` 实测过这个坑：
        180 秒扫 60 轮、写 60 个产物版本，而真正的委派一条没干成。

        但那是「没改配置」的判定。**用户改好配置之后总得有办法让它重来**，
        而落库那句「可以 /note 记下原因后重派」是**空头承诺**：``note`` 不在
        terminal 集合里，对判定完全不可见，什么也重置不了。

        刻意**不复用** :meth:`note`：它没有任何校验，于是 ``/note`` 会变成
        一个隐形后门—— 而「用错入口就静默无效」正是这句话原本的病根。

        ## 校验：三条不许重派的情形，各给一句准确的话

        拒绝的理由必须**互相可区分**，否则用户不知道自己该做什么
        （同一个「不能重派」会让人以为是 bug）。

        函数内 import :func:`~freeagent.services.delegate.attempt_state` ——
        形状推导必须与判定侧**同一份实现**，否则「校验说能重派」与
        「判定说别派」会在真跑起来时才互相打架。
        """
        from .delegate import LEASE_LOST, LOST_MARK, attempt_state, lease_state

        current = self._tasks.get(task_id)
        if not current.project_path:
            raise ValidationError(
                f"「{current.title}」不是委派事务，没有东西可重派"
                "（委派是有项目路径的事务）"
            )

        records = self._records.list_for_task(task_id)
        in_flight, last = attempt_state(records)
        if in_flight:
            # 「在跑」这个形状在**两种情况下完全一样**：真在跑，和跑到一半
            # 进程没了（12.11.3 / V1.94）。形状分不出，租约能：过期 = 没人续。
            #
            # 失联时**先把这一次尝试落成终态，再放行重派**（V1.91 起的老规矩：
            # 先写终态、再动状态）。只落 RESET 是不够的 —— ``attempt_state``
            # 刻意不让 RESET 清「在跑」，所以放行之后 ``already_dispatched``
            # 还会继续拒派，用户看到的是一句「能重派了」接着一次「不派」。
            lease = self._leases.get(task_id) if self._leases is not None else None
            if lease_state(lease, self._clock.now()) != LEASE_LOST:
                raise ValidationError(
                    f"「{current.title}」正在跑，不能重派 —— 派第二个进程去改同一个"
                    "项目目录会互相覆盖。等它跑完，或者先 /pause 把它移出来。"
                    "（若确定它早就没了，等租约过期后再试）"
                )
            self._records.append(
                task_id,
                RecordType.DELEGATION_FAILED,
                (f"{LOST_MARK}：租约已过期，判为没人续。"
                 "执行器子进程可能还没退出 —— 确认没有进程在改这个项目目录。"),
                self._clock.now(),
            )
            records = self._records.list_for_task(task_id)
            in_flight, last = attempt_state(records)
        if last == "succeeded":
            raise ValidationError(
                f"「{current.title}」已经做完了，重派没有意义"
                "（要再做一遍的话，这是件新事，建条新事务）"
            )
        if last is None:
            raise ValidationError(
                f"「{current.title}」还没派出去过，不需要重派"
                "（执行器下一次扫到它就会派）"
            )

        now = self._clock.now()
        why = reason.strip() if reason and reason.strip() else "未说明原因"
        self._records.append(
            task_id,
            RecordType.DELEGATION_RESET,
            f"要求重新派发（上次结局：{last}）：{why}",
            now,
        )
        self.rebuild_progress_note(task_id)
        return self._tasks.get(task_id)

    # -- 调度 --------------------------------------------------------------- #
    def schedule(self, task_id: str, day: date) -> Task:
        now = self._clock.now()
        current = self._tasks.get(task_id)
        previous = current.scheduled_for
        saved = self._tasks.set_schedule(task_id, day, now)
        self._records.append(
            task_id,
            RecordType.SCHEDULE_CHANGE,
            f"排期：{previous or '未排'} → {day}",
            now,
        )
        self.rebuild_progress_note(task_id)
        return saved

    def unschedule(self, task_id: str) -> Task:
        """移出今天视图。**不改变 state** —— 进行中的事务也允许被移出。"""
        now = self._clock.now()
        current = self._tasks.get(task_id)
        if current.scheduled_for is None:
            return current
        saved = self._tasks.set_schedule(task_id, None, now)
        self._records.append(
            task_id,
            RecordType.SCHEDULE_CHANGE,
            f"移出排期（原 {current.scheduled_for}）",
            now,
        )
        self.rebuild_progress_note(task_id)
        return saved

    # -- 角色归属 ----------------------------------------------------------- #
    def set_roles(self, task_id: str, role_ids: Sequence[str]) -> Task:
        now = self._clock.now()
        current = self._tasks.get(task_id)
        before = set(current.role_ids)
        saved = self._tasks.replace_roles(task_id, role_ids, now)
        after = set(saved.role_ids)
        added = sorted(after - before)
        removed = sorted(before - after)
        if added or removed:
            self._records.append(
                task_id,
                RecordType.ROLE_CHANGE,
                f"角色：+{added or '无'} / -{removed or '无'}",
                now,
            )
            self.rebuild_progress_note(task_id)
        return saved

    def add_role(self, task_id: str, role_id: str) -> Task:
        current = self._tasks.get(task_id)
        if role_id in current.role_ids:
            return current
        return self.set_roles(task_id, (*current.role_ids, role_id))

    def remove_role(self, task_id: str, role_id: str) -> Task:
        current = self._tasks.get(task_id)
        remaining = tuple(r for r in current.role_ids if r != role_id)
        if not remaining:
            raise InvariantViolation("事务至少属于一个角色，不能移除最后一个")
        return self.set_roles(task_id, remaining)

    def move_to_role(self, task_id: str, role_id: str) -> Task:
        """快捷操作：只属于目标角色。"""
        return self.set_roles(task_id, (role_id,))

    # -- 恢复点 ------------------------------------------------------------- #
    def mark_resumed(self, task_id: str) -> Task:
        now = self._clock.now()
        self._records.append(task_id, RecordType.RESUME, "恢复上下文", now)
        updated = self._tasks.touch_resumed(task_id, now)
        self.rebuild_progress_note(task_id)
        return updated

    def rebuild_progress_note(self, task_id: str) -> str | None:
        """从只追加日志重建 ``progress_note``。

        ``progress_note`` 是**派生缓存**，不是真源（设计文档 5.1）。
        重建不更新 ``updated_at`` —— 见 ``TaskRepo.set_progress_note`` 的说明。
        """
        records = self._records.list_for_task(task_id)
        notable = [r for r in records if r.type in _NOTE_WORTHY]
        if not notable:
            self._tasks.set_progress_note(task_id, None)
            return None
        tail = notable[-_PROGRESS_TAIL:]
        note = "；".join(f"{r.ts:%m-%d %H:%M} {r.content}" for r in tail)
        self._tasks.set_progress_note(task_id, note)
        return note

    # -- 查询 --------------------------------------------------------------- #
    def get(self, task_id: str) -> Task:
        return self._tasks.get(task_id)

    def created_since(self, since: datetime) -> list[Task]:
        """``since`` 之后新建的事务（早 → 晚）。冷启动自纠用（V1.323）。"""
        return self._tasks.list_created_since(since)

    def list_all(self) -> list[Task]:
        return self._tasks.list_all()

    def list_open(self) -> list[Task]:
        return [t for t in self._tasks.list_all() if t.is_open]
