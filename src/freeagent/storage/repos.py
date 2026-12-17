"""仓储层：只存取，不做业务判断。

顺延、权重计算、状态迁移合法性一律不在这里 —— 见设计文档 12.3 分层纪律。
每个写方法都负责维护 ``updated_at``。
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from contextlib import AbstractContextManager, nullcontext
from datetime import date, datetime
from typing import Iterable, Mapping, Sequence, TypeVar, cast

from ..domain import (
    Artifact,
    ArtifactStatus,
    CapturedItem,
    CapturedStatus,
    CareArea,
    ConflictError,
    Contact,
    ContactKind,
    DecisionLog,
    InvariantViolation,
    NotFoundError,
    Promise,
    PromiseStatus,
    RecordType,
    Role,
    StaleRevisionError,
    StandingOrder,
    Task,
    TaskKind,
    TaskRecord,
    TaskState,
    ValidationError,
    WaitingKind,
    WaitingOn,
    new_id,
)

__all__ = [
    "RoleRepo",
    "TaskRepo",
    "RecordRepo",
    "ArtifactRepo",
    "CapturedRepo",
    "ContactRepo",
    "PromiseRepo",
    "WorkbenchProjectRepo",
    "LearningItemRepo",
    "ScorecardDay",
    "ScorecardRepo",
    "StandingOrderRepo",
]

_TERMINAL_VALUES = (TaskState.DONE.value, TaskState.DROPPED.value)
#: 未结束 = 全部状态减去已结束。顺序按生命周期，查询时的 IN 列表也用它。
_OPEN_VALUES = (
    TaskState.INBOX.value,
    TaskState.ACTIVE.value,
    TaskState.BLOCKED.value,
)

_TASK_COLUMNS = (
    "title",
    "state",
    "kind",
    "intent",
    "definition_of_done",
    "scheduled_for",
    "due_time",
    "reminder_time",
    "reminder_rule",
    "waiting_on",
    "entered_at",
    "created_at",
    "updated_at",
    "completed_at",
    "dropped_at",
    "last_resumed_at",
    "progress_note",
    "project_path",
    "delegate_chat_id",
    "delegate_requested_by",
    "current_artifact_id",
    "origin",
)

_TASK_INSERT_COLUMNS = ("id",) + _TASK_COLUMNS


# --------------------------------------------------------------------------- #
# 序列化helper
# --------------------------------------------------------------------------- #
def _dt_out(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _dt_in(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _d_out(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _d_in(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _waiting_out(value: WaitingOn | None) -> str | None:
    if value is None:
        return None
    return json.dumps(
        {
            "kind": value.kind.value,
            "who_or_what": value.who_or_what,
            "since": value.since.isoformat(),
            "follow_up_at": _dt_out(value.follow_up_at),
            "note": value.note,
            # V1.52 加的可选字段。历史行没有这个键，读侧用 .get 兜住。
            "contact_id": value.contact_id,
        },
        ensure_ascii=False,
    )


def _waiting_in(raw: str | None) -> WaitingOn | None:
    if not raw:
        return None
    payload = json.loads(raw)
    since = datetime.fromisoformat(payload["since"])
    return WaitingOn(
        kind=WaitingKind(payload["kind"]),
        who_or_what=payload["who_or_what"],
        since=since,
        follow_up_at=_dt_in(payload.get("follow_up_at")),
        note=payload.get("note"),
        contact_id=payload.get("contact_id"),
    )


def _dedup(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return tuple(out)


class _RepoBase:
    """仓储基类：统一管理事务所有权。

    ``autocommit=True``（默认）时每个写方法自己提交。
    ``autocommit=False`` 时**不提交**，由上层服务用
    :func:`freeagent.storage.db.transaction` 持有事务，
    从而支持「角色合并」这类跨仓储的原子操作。
    """

    def __init__(self, conn: sqlite3.Connection, *, autocommit: bool = True) -> None:
        self._conn = conn
        self._autocommit = autocommit

    def _tx(self) -> AbstractContextManager[sqlite3.Connection]:
        return self._conn if self._autocommit else nullcontext()


# --------------------------------------------------------------------------- #
# RoleRepo
# --------------------------------------------------------------------------- #
class RoleRepo(_RepoBase):
    def add(
        self,
        name: str,
        now: datetime,
        *,
        role_id: str | None = None,
        note: str | None = None,
        default_definition_of_done: str | None = None,
        active: bool = True,
        icon: str | None = None,
        color: str | None = None,
    ) -> Role:
        if not name.strip():
            raise ValidationError("角色名不能为空")
        role = Role(
            id=role_id or new_id(),
            name=name.strip(),
            created_at=now,
            updated_at=now,
            note=note,
            default_definition_of_done=default_definition_of_done,
            active=active,
            icon=icon,
            color=color,
        )
        try:
            with self._tx():
                self._conn.execute(
                    "INSERT INTO roles (id, name, note, default_definition_of_done,"
                    " active, icon, color, merged_into, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        role.id,
                        role.name,
                        role.note,
                        role.default_definition_of_done,
                        int(role.active),
                        role.icon,
                        role.color,
                        role.merged_into,
                        role.created_at.isoformat(),
                        role.updated_at.isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValidationError(f"角色名已存在: {name}") from exc
        return role

    def get(self, role_id: str) -> Role:
        row = self._conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
        if row is None:
            raise NotFoundError("角色", role_id)
        return self._row_to_role(row)

    def find(self, role_id: str) -> Role | None:
        row = self._conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
        return self._row_to_role(row) if row is not None else None

    def get_by_name(self, name: str) -> Role:
        row = self._conn.execute(
            "SELECT * FROM roles WHERE name = ?", (name.strip(),)
        ).fetchone()
        if row is None:
            raise NotFoundError("角色", name)
        return self._row_to_role(row)

    def find_by_name(self, name: str) -> Role | None:
        row = self._conn.execute(
            "SELECT * FROM roles WHERE name = ?", (name.strip(),)
        ).fetchone()
        return self._row_to_role(row) if row is not None else None

    def list_all(
        self, *, include_merged: bool = False, include_inactive: bool = True
    ) -> list[Role]:
        sql = "SELECT * FROM roles WHERE 1=1"
        params: list[object] = []
        if not include_merged:
            sql += " AND merged_into IS NULL"
        if not include_inactive:
            sql += " AND active = 1"
        sql += " ORDER BY created_at ASC, rowid ASC"
        return [self._row_to_role(r) for r in self._conn.execute(sql, params)]

    def update(self, role: Role, now: datetime) -> Role:
        updated = _replace(role, updated_at=now)
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE roles SET name=?, note=?, default_definition_of_done=?,"
                " active=?, icon=?, color=?, merged_into=?, updated_at=? WHERE id=?",
                (
                    updated.name,
                    updated.note,
                    updated.default_definition_of_done,
                    int(updated.active),
                    updated.icon,
                    updated.color,
                    updated.merged_into,
                    now.isoformat(),
                    updated.id,
                ),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("角色", updated.id)
        return updated

    def set_merged_into(self, role_id: str, target_id: str | None, now: datetime) -> Role:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE roles SET merged_into=?, updated_at=? WHERE id=?",
                (target_id, now.isoformat(), role_id),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("角色", role_id)
        return self.get(role_id)

    def resolve(self, role_id: str) -> Role:
        """沿 ``merged_into`` 传递追踪到根角色。成环则抛错。"""
        current = self.get(role_id)
        visited = {current.id}
        while current.merged_into is not None:
            nxt = self.get(current.merged_into)
            if nxt.id in visited:
                raise ValidationError(f"角色合并链成环: {role_id}")
            visited.add(nxt.id)
            current = nxt
        return current

    def delete(self, role_id: str) -> None:
        with self._tx():
            try:
                cursor = self._conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    f"角色 {role_id} 仍被事务引用，请先合并或改归属"
                ) from exc
        if cursor.rowcount == 0:
            raise NotFoundError("角色", role_id)

    def count_referencing_tasks(self, role_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM task_roles WHERE role_id = ?", (role_id,)
        ).fetchone()
        return int(row[0])

    @staticmethod
    def _row_to_role(row: sqlite3.Row) -> Role:
        return Role(
            id=row["id"],
            name=row["name"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            note=row["note"],
            default_definition_of_done=row["default_definition_of_done"],
            active=bool(row["active"]),
            icon=row["icon"],
            color=row["color"],
            merged_into=row["merged_into"],
        )


# --------------------------------------------------------------------------- #
# TaskRepo
# --------------------------------------------------------------------------- #
class TaskRepo(_RepoBase):
    # -- 写 ------------------------------------------------------------------ #
    def add(self, task: Task) -> Task:
        if not task.role_ids:
            raise InvariantViolation("事务至少属于一个角色")
        role_ids = _dedup(task.role_ids)
        if not role_ids:
            raise InvariantViolation("事务至少属于一个角色")
        try:
            with self._tx():
                self._conn.execute(
                    f"INSERT INTO tasks ({','.join(_TASK_INSERT_COLUMNS)})"
                    f" VALUES ({','.join('?' * len(_TASK_INSERT_COLUMNS))})",
                    self._task_params(task),
                )
                self._write_roles(task.id, role_ids)
                self._write_deps(task.id, task.blocked_by)
        except sqlite3.IntegrityError as exc:
            raise InvariantViolation(f"事务引用了不存在的角色: {task.role_ids}") from exc
        return _replace(task, role_ids=role_ids)

    def update(self, task: Task, now: datetime) -> Task:
        """写入，并把 ``revision`` 自增一。

        **乐观并发**：``task.revision`` 必须是**读出来那一刻**的值。
        库里当前值与之不符说明中间有人改过 —— 抛
        :class:`~freeagent.domain.errors.StaleRevisionError`，**不覆盖**。

        现有服务方法全是「``get()`` → ``_replace()`` → ``update()``」，
        ``get()`` 读到的就是当前 revision，所以它们全都照常工作；
        冲突只在真的有并发写入时触发。覆盖是最后手段 ——
        提醒改期与委派状态都是「读-改-写」，静默覆盖会把对方的改动吃掉，
        而症状是「我明明改过了，怎么又变回去了」。
        """
        role_ids = _dedup(task.role_ids)
        if not role_ids:
            raise InvariantViolation("事务至少属于一个角色")
        assignments = ", ".join(f"{col}=?" for col in _TASK_COLUMNS)
        with self._tx():
            row = self._conn.execute(
                "SELECT revision FROM tasks WHERE id=?", (task.id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("事务", task.id)
            current_revision = int(row[0])
            if current_revision != task.revision:
                raise StaleRevisionError(
                    "事务", task.id, task.revision, current_revision
                )
            next_revision = current_revision + 1
            updated = _replace(
                task, updated_at=now, revision=next_revision, role_ids=role_ids
            )
            cursor = self._conn.execute(
                f"UPDATE tasks SET {assignments}, revision=? WHERE id=?",
                (*self._task_field_params(updated), next_revision, updated.id),
            )
            if cursor.rowcount == 0:
                raise NotFoundError("事务", updated.id)
            self._write_roles(updated.id, role_ids)
            self._write_deps(updated.id, _dedup(updated.blocked_by))
        return _replace(updated, role_ids=role_ids)

    def replace_roles(self, task_id: str, role_ids: Sequence[str], now: datetime) -> Task:
        """事务性替换角色集合：去重、保序。"""
        new_roles = _dedup(role_ids)
        if not new_roles:
            raise InvariantViolation("事务至少属于一个角色")
        try:
            with self._tx():
                cursor = self._conn.execute(
                    "UPDATE tasks SET updated_at=?, revision=revision+1 WHERE id=?",
                    (now.isoformat(), task_id),
                )
                if cursor.rowcount == 0:
                    raise NotFoundError("事务", task_id)
                self._write_roles(task_id, new_roles)
        except sqlite3.IntegrityError as exc:
            raise InvariantViolation(f"角色不存在，无法归属: {role_ids}") from exc
        return self.get(task_id)

    def set_state(
        self,
        task_id: str,
        state: TaskState,
        now: datetime,
        *,
        completed_at: datetime | None = None,
        dropped_at: datetime | None = None,
    ) -> Task:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE tasks SET state=?, completed_at=?, dropped_at=?, updated_at=?,"
                " revision=revision+1 WHERE id=?",
                (
                    state.value,
                    _dt_out(completed_at),
                    _dt_out(dropped_at),
                    now.isoformat(),
                    task_id,
                ),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)
        return self.get(task_id)

    def set_schedule(self, task_id: str, scheduled_for: date | None, now: datetime) -> Task:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE tasks SET scheduled_for=?, updated_at=?,"
                " revision=revision+1 WHERE id=?",
                (_d_out(scheduled_for), now.isoformat(), task_id),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)
        return self.get(task_id)

    def set_dependencies(self, task_id: str, blocked_by: Sequence[str]) -> Task:
        try:
            with self._tx():
                self._write_deps(task_id, _dedup(blocked_by))
                cursor = self._conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,))
                if cursor.fetchone() is None:
                    raise NotFoundError("事务", task_id)
        except sqlite3.IntegrityError as exc:
            raise InvariantViolation(f"依赖的事务不存在: {blocked_by}") from exc
        return self.get(task_id)

    def set_progress_note(self, task_id: str, note: str | None) -> Task:
        """写入派生缓存 ``progress_note``。

        **刻意不更新 ``updated_at``，也不推进 ``revision``。**
        写派生缓存不是用户活动 —— 若在这里更新时间戳，每次重建进度摘要都会
        被当成「刚刚动过」，``RESUME_STALE`` 信号就永远不会触发了。

        不推进 ``revision`` 是同一个道理的第二面：``revision`` 回答的是
        「这条事务的状态被**人**改过吗」，而缓存是从日志重算出来的。
        跟着它一起 bump 的话，两人各记一笔笔记（``note()`` 会顺带重建缓存）
        就会互相冲突 —— 而那没有任何不变量被破坏，只是缓存重算了两遍。
        """
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE tasks SET progress_note=? WHERE id=?", (note, task_id)
            )
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)
        return self.get(task_id)

    def set_current_artifact(self, task_id: str, artifact_id: str | None, now: datetime) -> Task:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE tasks SET current_artifact_id=?, updated_at=?,"
                " revision=revision+1 WHERE id=?",
                (artifact_id, now.isoformat(), task_id),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)
        return self.get(task_id)

    def touch_resumed(self, task_id: str, now: datetime) -> Task:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE tasks SET last_resumed_at=?, updated_at=?,"
                " revision=revision+1 WHERE id=?",
                (now.isoformat(), now.isoformat(), task_id),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)
        return self.get(task_id)

    def delete(self, task_id: str) -> None:
        with self._tx():
            cursor = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        if cursor.rowcount == 0:
            raise NotFoundError("事务", task_id)

    # -- 委派执行期进度投影（12.8 / V1.35）---------------------------------- #
    #
    # 这一组方法**只存取不判断**（12.3 的分层纪律）。特别是：
    # 「这行算不算陈旧」「这条委派算不算还在跑」都不在这里判定 ——
    # 陈旧要按读方的时钟算（执行器与 Web 是两个进程，各有各的 now），
    # 而把「陈旧阈值」写进存储层就等于让存储层知道有个 Web 在读它。
    # 所以这里只给 ``updated_at``，判陈旧是读方的事。

    def set_delegate_progress(
        self,
        *,
        task_id: str,
        status: str,
        recent: str,
        tool_calls: int,
        allowed: int,
        project: str,
        now: datetime,
    ) -> None:
        """写下这条委派「此刻跑到哪了」。**UPSERT**。

        为什么是 UPSERT 而不是先删后插：一次委派会写几十次，
        「删+插」每次多一条事务，而执行器那边还要抢 ``App.lock``
        （另一个进程可能正在读同一条任务）。单条 UPSERT 是一趟往返，
        也让「这一瞬间只有一行」由数据库自己保证。
        """
        with self._tx():
            self._conn.execute(
                "INSERT INTO delegate_progress"
                " (task_id, status, recent, tool_calls, allowed, project,"
                "  updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(task_id) DO UPDATE SET"
                " status=excluded.status, recent=excluded.recent,"
                " tool_calls=excluded.tool_calls, allowed=excluded.allowed,"
                " project=excluded.project, updated_at=excluded.updated_at",
                (task_id, status, recent, tool_calls, allowed, project,
                 now.isoformat()),
            )

    def clear_delegate_progress(self, task_id: str) -> None:
        """清掉这条委派的进度行。**跑完就调用，幂等**。

        刻意**不**抛「行不存在」：四个收口点都会调它，而重复清理
        （正常结束 + 异常收口都走一遍）是常态。让它抛会把
        「已经清干净了」说成故障。
        """
        with self._tx():
            self._conn.execute(
                "DELETE FROM delegate_progress WHERE task_id = ?", (task_id,)
            )

    def delegate_progress(self, task_id: str) -> dict[str, object] | None:
        """读单条进度投影。没有行返回 ``None``（不抛）。"""
        row = self._conn.execute(
            "SELECT * FROM delegate_progress WHERE task_id = ?", (task_id,)
        ).fetchone()
        return _progress_row_to_dict(row) if row is not None else None

    def open_delegate_progress(self) -> list[dict[str, object]]:
        """全部进度投影，**按更新时间倒序**（最近动的在最前）。

        倒序而不是按 task_id：这张表的读取方是 WEB 面板，
        它要回答「现在有什么在动」，而那个顺序只由「最后动的时间」决定。
        """
        rows = self._conn.execute(
            "SELECT * FROM delegate_progress"
            " ORDER BY updated_at DESC, task_id"
        ).fetchall()
        return [_progress_row_to_dict(r) for r in rows]

    # -- 读 ------------------------------------------------------------------ #
    def get(self, task_id: str) -> Task:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise NotFoundError("事务", task_id)
        return self._hydrate(row)

    def find(self, task_id: str) -> Task | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._hydrate(row) if row is not None else None

    def list_all(self) -> list[Task]:
        """按创建顺序返回。排序的同分 tie-break 依赖这个顺序（稳定排序）。"""
        rows = self._conn.execute("SELECT * FROM tasks ORDER BY rowid ASC")
        return [self._hydrate(r) for r in rows]

    def list_by_state(self, state: TaskState) -> list[Task]:
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE state = ? ORDER BY entered_at ASC, rowid ASC",
            (state.value,),
        )
        return [self._hydrate(r) for r in rows]

    def list_closed_between(self, start: datetime, end: datetime) -> list[Task]:
        """在 ``[start, end)`` 内**结束**的事务，按结束时间倒序。

        问「我上周完成了什么」需要它 —— 之前没有按完成时间查的路径，
        只能靠 ``list_by_state`` 拿到全部再在内存里筛，那样没法分页也不准
        （``completed_at`` 和 ``dropped_at`` 是两列，要分别看）。
        """
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE"
            " (completed_at >= ? AND completed_at < ?)"
            " OR (dropped_at >= ? AND dropped_at < ?)"
            " ORDER BY COALESCE(completed_at, dropped_at) DESC, rowid DESC",
            (start.isoformat(), end.isoformat(),
             start.isoformat(), end.isoformat()),
        )
        return [self._hydrate(r) for r in rows]

    def list_created_since(self, start: datetime) -> list[Task]:
        """``start`` 之后**新建**的事务，按创建顺序（早 → 晚）。

        与 :meth:`count_created_since` 同一个起点口径，但返回实体：
        「记错了」在冷启动后要能回库里找回那一条（V1.323）——
        指针只在内存里，重启就没了，而用户眼里还是同一个助手。
        """
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE created_at >= ?"
            " ORDER BY created_at ASC, rowid ASC",
            (start.isoformat(),),
        )
        return [self._hydrate(r) for r in rows]

    def count_created_since(self, start: datetime) -> int:
        """``start`` 之后**新建**的事务条数（改动率的分母，V1.313）。

        只数「新记的」：改动率的问法是「我记下的这些里有多少要你动手改」，
        分母如果换成「库里现有多少条」，装得越久比率越小，那个数只会
        一路向好，跟质量无关。
        """
        row = self._conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE created_at >= ?",
            (start.isoformat(),),
        ).fetchone()
        return int(row[0])

    def list_open(self) -> list[Task]:
        """未结束的事务，按创建顺序。

        与 ``TaskService.list_open`` 同义，放到仓储层是因为「未结束」这个
        谓词属于数据，不属于某个用例。
        """
        placeholders = ", ".join("?" * len(_OPEN_VALUES))
        rows = self._conn.execute(
            f"SELECT * FROM tasks WHERE state IN ({placeholders})"
            " ORDER BY entered_at ASC, rowid ASC",
            tuple(_OPEN_VALUES),
        )
        return [self._hydrate(r) for r in rows]

    def list_by_kind(self, kind: TaskKind) -> list[Task]:
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE kind = ? ORDER BY entered_at ASC, rowid ASC",
            (kind.value,),
        )
        return [self._hydrate(r) for r in rows]

    def list_by_scheduled_for(self, day: date) -> list[Task]:
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE scheduled_for = ? ORDER BY entered_at ASC, rowid ASC",
            (day.isoformat(),),
        )
        return [self._hydrate(r) for r in rows]

    def list_open_between(self, start: date, end: date) -> list[Task]:
        """排期落在 ``[start, end]`` 且**未结束**的事（V1.346）。

        「这周我得盯哪几件事」要的就是这一条：此前只有「某一天」的查询，
        于是那句话只能被答成今天的清单 —— 问的是七天，答的是一天，
        而且看不出来答错了。按排期升序：这一屏本来就是按天读的。
        """
        placeholders = ", ".join("?" * len(_OPEN_VALUES))
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE scheduled_for IS NOT NULL"
            f" AND scheduled_for BETWEEN ? AND ? AND state IN ({placeholders})"
            " ORDER BY scheduled_for ASC, entered_at ASC, rowid ASC",
            (start.isoformat(), end.isoformat(), *_OPEN_VALUES),
        )
        return [self._hydrate(r) for r in rows]

    def list_open_before(self, day: date) -> list[Task]:
        """顺延候选：排期早于 ``day`` 且未结束。"""
        placeholders = ", ".join("?" * len(_TERMINAL_VALUES))
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE scheduled_for IS NOT NULL"
            f" AND scheduled_for < ? AND state NOT IN ({placeholders})"
            " ORDER BY scheduled_for ASC, rowid ASC",
            (day.isoformat(), *_TERMINAL_VALUES),
        )
        return [self._hydrate(r) for r in rows]

    def list_by_role(self, role_id: str) -> list[Task]:
        """按角色 id 精确匹配。合并解析由服务层负责。"""
        rows = self._conn.execute(
            "SELECT t.* FROM tasks t"
            " JOIN task_roles tr ON tr.task_id = t.id"
            " WHERE tr.role_id = ?"
            " ORDER BY t.entered_at ASC, t.rowid ASC",
            (role_id,),
        )
        return [self._hydrate(r) for r in rows]

    def list_due_reminders(self, now: datetime) -> list[Task]:
        """已到点但未销账的提醒。"""
        rows = self._conn.execute(
            "SELECT * FROM tasks WHERE reminder_time IS NOT NULL"
            " AND reminder_time <= ?"
            " AND state NOT IN (?, ?)"
            " ORDER BY reminder_time ASC",
            (now.isoformat(), *_TERMINAL_VALUES),
        )
        return [self._hydrate(r) for r in rows]

    def get_dependencies(self, task_id: str) -> tuple[str, ...]:
        rows = self._conn.execute(
            "SELECT depends_on_task_id FROM task_dependencies"
            " WHERE task_id = ? ORDER BY depends_on_task_id",
            (task_id,),
        )
        return tuple(r[0] for r in rows)

    def count_dependents(self, task_id: str) -> int:
        """有多少未完成事务在依赖本事务（``DEPENDED_ON`` 信号用）。"""
        placeholders = ", ".join("?" * len(_TERMINAL_VALUES))
        row = self._conn.execute(
            "SELECT COUNT(*) FROM task_dependencies d"
            " JOIN tasks t ON t.id = d.task_id"
            " WHERE d.depends_on_task_id = ?"
            f" AND t.state NOT IN ({placeholders})",
            (task_id, *_TERMINAL_VALUES),
        ).fetchone()
        return int(row[0])

    # -- 内部 ---------------------------------------------------------------- #
    def _write_roles(self, task_id: str, role_ids: Sequence[str]) -> None:
        self._conn.execute("DELETE FROM task_roles WHERE task_id = ?", (task_id,))
        self._conn.executemany(
            "INSERT INTO task_roles (task_id, role_id, ord) VALUES (?,?,?)",
            [(task_id, role_id, idx) for idx, role_id in enumerate(role_ids)],
        )

    def _write_deps(self, task_id: str, blocked_by: Sequence[str]) -> None:
        self._conn.execute("DELETE FROM task_dependencies WHERE task_id = ?", (task_id,))
        self._conn.executemany(
            "INSERT INTO task_dependencies (task_id, depends_on_task_id) VALUES (?,?)",
            [(task_id, dep) for dep in blocked_by],
        )

    def _hydrate(self, row: sqlite3.Row) -> Task:
        role_ids = tuple(
            r[0]
            for r in self._conn.execute(
                "SELECT role_id FROM task_roles WHERE task_id = ? ORDER BY ord ASC",
                (row["id"],),
            )
        )
        if not role_ids:
            raise InvariantViolation(f"事务 {row['id']} 没有关联角色，数据已损坏")
        return Task(
            id=row["id"],
            title=row["title"],
            role_ids=role_ids,
            state=TaskState(row["state"]),
            kind=TaskKind(row["kind"]),
            intent=row["intent"],
            definition_of_done=row["definition_of_done"],
            scheduled_for=_d_in(row["scheduled_for"]),
            due_time=_dt_in(row["due_time"]),
            reminder_time=_dt_in(row["reminder_time"]),
            reminder_rule=row["reminder_rule"],
            revision=row["revision"],
            waiting_on=_waiting_in(row["waiting_on"]),
            blocked_by=self.get_dependencies(row["id"]),
            entered_at=datetime.fromisoformat(row["entered_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            completed_at=_dt_in(row["completed_at"]),
            dropped_at=_dt_in(row["dropped_at"]),
            last_resumed_at=_dt_in(row["last_resumed_at"]),
            progress_note=row["progress_note"],
            project_path=row["project_path"],
            delegate_chat_id=row["delegate_chat_id"],
            delegate_requested_by=row["delegate_requested_by"],
            current_artifact_id=row["current_artifact_id"],
            origin=row["origin"],
        )

    def _task_params(self, task: Task) -> tuple[object, ...]:
        """INSERT 用：``id`` + 全部字段。"""
        return (task.id, *self._task_field_params(task))

    def _task_field_params(self, task: Task) -> tuple[object, ...]:
        """全部可变字段，不含 ``id``。UPDATE 用。"""
        return (
            task.title,
            task.state.value,
            task.kind.value,
            task.intent,
            task.definition_of_done,
            _d_out(task.scheduled_for),
            _dt_out(task.due_time),
            _dt_out(task.reminder_time),
            task.reminder_rule,
            _waiting_out(task.waiting_on),
            task.entered_at.isoformat(),
            task.created_at.isoformat(),
            task.updated_at.isoformat(),
            _dt_out(task.completed_at),
            _dt_out(task.dropped_at),
            _dt_out(task.last_resumed_at),
            task.progress_note,
            task.project_path,
            task.delegate_chat_id,
            task.delegate_requested_by,
            task.current_artifact_id,
            task.origin,
        )


# --------------------------------------------------------------------------- #
# RecordRepo
# --------------------------------------------------------------------------- #
class RecordRepo(_RepoBase):
    def append(
        self, task_id: str, type_: RecordType, content: str, ts: datetime,
        *, error_kind: str = "",
    ) -> TaskRecord:
        with self._tx():
            # seq 本任务内取 MAX+1（12.10.6 / V1.37）。不交由调用方传、
            # 也不用全局 AUTOINCREMENT —— 取号必须和 INSERT 同事务，
            # 否则并发写入会拿到同一个号；而全局序号会被不相干任务
            # 的写入强行排出先后，暴露写竞争。
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM task_records WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            seq = (row[0] if row is not None else 0) + 1
            record = TaskRecord(
                id=new_id(), task_id=task_id, ts=ts, type=type_, content=content,
                seq=seq, error_kind=error_kind,
            )
            self._conn.execute(
                "INSERT INTO task_records (id, task_id, ts, type, content, seq,"
                " error_kind) VALUES (?,?,?,?,?,?,?)",
                (
                    record.id,
                    record.task_id,
                    record.ts.isoformat(),
                    record.type.value,
                    record.content,
                    record.seq,
                    record.error_kind,
                ),
            )
        return record

    def list_for_task(self, task_id: str) -> list[TaskRecord]:
        # 同刻记录按 seq 定序（12.10.6 / V1.37）：id 是随机的，旧排序
        # `ts ASC, id ASC` 在同一条时间戳上等于掷硬币 —— 撞到
        # dispatched/failed 同微秒落库时，attempt_state 会把执行期失败
        # 整个判反。seq 是每任务单调的，这条排序是全序、确定性。
        rows = self._conn.execute(
            "SELECT * FROM task_records WHERE task_id = ? ORDER BY ts ASC, seq ASC",
            (task_id,),
        )
        return [self._row_to_record(r) for r in rows]

    def recent(self, task_id: str, limit: int = 20) -> tuple[TaskRecord, ...]:
        """最近 N 条，按时间**升序**返回。"""
        rows = self._conn.execute(
            "SELECT * FROM task_records WHERE task_id = ?"
            " ORDER BY ts DESC, seq DESC LIMIT ?",
            (task_id, limit),
        )
        records = [self._row_to_record(r) for r in rows]
        return tuple(reversed(records))

    def list_since(
        self,
        since: datetime,
        *,
        until: datetime | None = None,
        types: Sequence[RecordType] | None = None,
    ) -> list[TaskRecord]:
        """某一段时间里的记录，按时间升序。**跨任务**取（V1.364）。

        为什么要有它：``list_all`` 之后再在 Python 里筛，等于把整库记录
        读进内存换一个 where —— 记录表是只追加的，它只会越来越长。
        而这类查询（「这周做了几次」）天生带窗口，窗口就该下到 SQL。

        ``types`` 为 ``None`` 时取全部类型（与 ``list_all`` 同一语义，
        只是加了窗口）。时间段是**左闭右开**：``until`` 那天的零点归下一天，
        不归这一天。``until`` 为空表示「到现在为止」。
        """
        sql = "SELECT * FROM task_records WHERE ts >= ?"
        params: list[object] = [since.isoformat()]
        if until is not None:
            sql += " AND ts < ?"
            params.append(until.isoformat())
        if types:
            marks = ",".join("?" for _ in types)
            sql += f" AND type IN ({marks})"
            params.extend(t.value for t in types)
        sql += " ORDER BY ts ASC, seq ASC"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_record(r) for r in rows]

    def list_all(self) -> list[TaskRecord]:
        """全量记录，按时间升序。

        个人模型等跨任务聚合视图用——它们要数全部顺延记录，
        而按任务逐条 ``list_for_task`` 是 N 次查询。只读，不改任何状态。
        """
        rows = self._conn.execute(
            "SELECT * FROM task_records ORDER BY ts ASC, seq ASC"
        )
        return [self._row_to_record(r) for r in rows]

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=row["id"],
            task_id=row["task_id"],
            ts=datetime.fromisoformat(row["ts"]),
            type=RecordType(row["type"]),
            content=row["content"],
            # 旧行（迁移前）可能没有该列；列在 ALTER 后必然存在但值可为 NULL。
            seq=row["seq"],
            # 同理：v29 加的列。存量记录是空串（不是引擎错误）。
            error_kind=row["error_kind"] or "",
        )


# --------------------------------------------------------------------------- #
# CapturedRepo
# --------------------------------------------------------------------------- #
class CapturedRepo(_RepoBase):
    """待处理收集器的存取（设计文档 11.18）。

    **只存取，不判定**：什么算「待处理」由服务层
    :class:`~freeagent.services.pending.PendingService` 决定，仓储只认显式
    传入的状态值 —— 与 delegate_progress 那张表同一条分工（投影不判事）。
    """

    def add(
        self,
        *,
        source: str,
        kind: str,
        media_key: str,
        name: str,
        size: int,
        path: str,
        now: datetime,
        item_id: str | None = None,
    ) -> CapturedItem:
        """收下一条捕获，**永远以 pending 落盘**。

        下载失败的调用方传 ``path=""`` 之外还会写一个 ``.meta.json``
        引用文件（见桥接 ``_capture_unsupported``）—— 那条路走得通，
        是因为 ``media_key`` 一直在，凭它还能重新下载。
        """
        item = CapturedItem(
            id=item_id or new_id(),
            source=source,
            kind=kind,
            media_key=media_key,
            name=name,
            size=size,
            path=path,
            status=CapturedStatus.PENDING,
            created_at=now,
        )
        with self._tx():
            self._conn.execute(
                "INSERT INTO captured_items"
                " (id, source, kind, media_key, name, size, path, status, task_id,"
                "  created_at, resolved_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    item.id,
                    item.source,
                    item.kind,
                    item.media_key,
                    item.name,
                    item.size,
                    item.path,
                    item.status.value,
                    item.task_id,
                    item.created_at.isoformat(),
                    None,
                ),
            )
        return item

    def get(self, item_id: str) -> CapturedItem:
        row = self._conn.execute(
            "SELECT * FROM captured_items WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("待处理项", item_id)
        return self._row_to_item(row)

    def list_pending(self) -> list[CapturedItem]:
        """待处理的全部，**先进先出**（创建序升序）。

        收集器的纪律是「越早收下越先摆出来」—— 和邮箱一个道理：按时间
        倒序会让最早收下的那条永远沉底，而它往往已经躺得最久。

        同刻创建的按 ``rowid`` 定序。**不是 ``id``**：``id`` 是
        ``new_id()`` 的随机 hex，拿它兜底只是「碰巧有个确定的顺序」，
        不是「确定的插入顺序」。冻时钟下同刻落库很常见（一次抓一批、
        测试、导入），而这里的序号是 ``/pending N`` 的 N —— 顺序随机
        意味着用户看到的第 1 条和他澄清出来的第 1 条可能不是同一条。
        同一个坑 V1.37 在 task_records 上踩过一次（见 feedback 模块
        文档「同刻记录的顺序前提」），那次是加 seq 列根治；这里表还没
        别的排序依赖，用 SQLite 自带的插入序即可 —— 与 tasks 仓储
        ``ORDER BY ... rowid ASC`` 同一个先例。
        """
        rows = self._conn.execute(
            "SELECT * FROM captured_items WHERE status = ?"
            " ORDER BY created_at ASC, rowid ASC",
            (CapturedStatus.PENDING.value,),
        )
        return [self._row_to_item(r) for r in rows]

    def count_pending(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM captured_items WHERE status = ?",
            (CapturedStatus.PENDING.value,),
        ).fetchone()
        return int(row[0])

    def resolve(
        self,
        item_id: str,
        status: CapturedStatus,
        now: datetime,
        *,
        task_id: str | None = None,
    ) -> CapturedItem:
        """落到终态（clarified / dismissed）。只改状态三列，不碰捕获内容。

        **刻意不在这里拒「重复 resolve」**：那条判定在服务层 —— 它要给不出
        面向用户的话术（「这条已经澄清成事务 X 了」），而仓储的职责是写。
        同 ``TaskRepo.update`` 不判状态机：判定归服务，存取归仓储。
        """
        with self._tx():
            self._conn.execute(
                "UPDATE captured_items SET status = ?, task_id = ?, resolved_at = ?"
                " WHERE id = ?",
                (status.value, task_id, now.isoformat(), item_id),
            )
        return self.get(item_id)

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> CapturedItem:
        return CapturedItem(
            id=row["id"],
            source=row["source"],
            kind=row["kind"],
            media_key=row["media_key"],
            name=row["name"],
            size=int(row["size"]),
            path=row["path"] or "",
            status=CapturedStatus(row["status"]),
            task_id=row["task_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            resolved_at=_dt_in(row["resolved_at"]),
        )


# --------------------------------------------------------------------------- #
# ContactRepo
# --------------------------------------------------------------------------- #
class ContactRepo(_RepoBase):
    """关系对象的存取（设计文档 11.19）。

    **只存取，不判定**：名字重名怎么办、合并要不要级联 ——
    那些判定在 :class:`~freeagent.services.promise.PromiseService`，
    仓储只写。与 ``CapturedRepo`` 同一条分工。
    """

    def add(
        self,
        name: str,
        now: datetime,
        *,
        kind: ContactKind = ContactKind.PERSON,
        contact_id: str | None = None,
        note: str | None = None,
    ) -> Contact:
        contact = Contact(
            id=contact_id or new_id(),
            name=name.strip(),
            kind=kind,
            created_at=now,
            updated_at=now,
            note=note,
        )
        with self._tx():
            self._conn.execute(
                "INSERT INTO contacts (id, name, kind, note, merged_into,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (
                    contact.id,
                    contact.name,
                    contact.kind.value,
                    contact.note,
                    None,
                    contact.created_at.isoformat(),
                    contact.updated_at.isoformat(),
                ),
            )
        return contact

    def get(self, contact_id: str) -> Contact:
        row = self._conn.execute(
            "SELECT * FROM contacts WHERE id = ?", (contact_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("关系对象", contact_id)
        return self._row_to_contact(row)

    def get_by_name(self, name: str) -> Contact | None:
        """按名字找。**找不到返回 None 而不是抛错** —— 「还没这个人」
        是正常状态（服务层据此决定要不要新建）。"""
        row = self._conn.execute(
            "SELECT * FROM contacts WHERE name = ?", (name.strip(),)
        ).fetchone()
        return None if row is None else self._row_to_contact(row)

    def list_all(self) -> list[Contact]:
        """全部关系对象，按**创建序**（最早的先列）。

        刻意不按名字排：用户认识的是「我认识的人」，而那个顺序是
        「认识多久」—— 按字母排会把最常打交道的人排到字母深处。
        同刻创建的按 ``rowid`` 定序（同 ``list_pending`` 的理由：
        随机 id 兜不住「谁先谁后」）。
        """
        rows = self._conn.execute(
            "SELECT * FROM contacts ORDER BY created_at ASC, rowid ASC"
        )
        return [self._row_to_contact(r) for r in rows]

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM contacts").fetchone()
        return int(row[0])

    def set_note(self, contact_id: str, note: str | None, now: datetime) -> Contact:
        with self._tx():
            self._conn.execute(
                "UPDATE contacts SET note = ?, updated_at = ? WHERE id = ?",
                (note, now.isoformat(), contact_id),
            )
        return self.get(contact_id)

    def merge(self, source_id: str, target_id: str, now: datetime) -> Contact:
        """把 ``source_id`` 重定向到 ``target_id``（3.5 同一条纪律）。

        **刻意不做级联改写** ``promises.contact_id``：承诺是**历史**，
        「我跟张总有过一笔账」这件事不该因为张总被合并进「张总（供应商）」
        就消失。读时沿 ``merged_into`` 追到根即可（服务层做）。
        """
        with self._tx():
            self._conn.execute(
                "UPDATE contacts SET merged_into = ?, updated_at = ? WHERE id = ?",
                (target_id, now.isoformat(), source_id),
            )
        return self.get(source_id)

    @staticmethod
    def _row_to_contact(row: sqlite3.Row) -> Contact:
        return Contact(
            id=row["id"],
            name=row["name"],
            kind=ContactKind(row["kind"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            note=row["note"],
            merged_into=row["merged_into"],
        )


# --------------------------------------------------------------------------- #
# PromiseRepo
# --------------------------------------------------------------------------- #
class PromiseRepo(_RepoBase):
    """对外承诺的存取（设计文档 11.19）。

    **只存取，不判定**：「过了承诺日期算不算违约」这种判定**不在这层**
    —— 系统不能替用户判违约（第十五章），所以仓储里连
    「今天有几条逾期承诺」这种查询都不提供，逾期由服务层拿
    ``promised_for`` 与当前时刻现算。
    """

    def add(
        self,
        *,
        task_id: str,
        statement: str,
        now: datetime,
        contact_id: str | None = None,
        promised_for: datetime | None = None,
        note: str | None = None,
        promise_id: str | None = None,
    ) -> Promise:
        """记一条承诺，**永远以 open 落盘**。

        终态（kept / broken / withdrawn）只能由 :meth:`resolve` 产生，
        而那只能由用户显式动作触发。
        """
        promise = Promise(
            id=promise_id or new_id(),
            task_id=task_id,
            contact_id=contact_id,
            statement=statement.strip(),
            promised_for=promised_for,
            status=PromiseStatus.OPEN,
            created_at=now,
            updated_at=now,
            note=note,
        )
        with self._tx():
            self._conn.execute(
                "INSERT INTO promises (id, task_id, contact_id, statement,"
                " promised_for, status, note, created_at, updated_at, resolved_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    promise.id,
                    promise.task_id,
                    promise.contact_id,
                    promise.statement,
                    _dt_out(promise.promised_for),
                    promise.status.value,
                    promise.note,
                    promise.created_at.isoformat(),
                    promise.updated_at.isoformat(),
                    None,
                ),
            )
        return promise

    def get(self, promise_id: str) -> Promise:
        row = self._conn.execute(
            "SELECT * FROM promises WHERE id = ?", (promise_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("承诺", promise_id)
        return self._row_to_promise(row)

    def list_open(self) -> list[Promise]:
        """未兑现的承诺，按**承诺日期升序**（最早到期的前面）。

        刻意按 ``promised_for`` 排而不按创建序：用户问「我答应了什么」，
        要看的是**快到期的那几个**，而不是最早立下的那几条。
        没给日期的（``promised_for IS NULL``）排在最后 ——
        SQLite 的 ASC 把 NULL 排最前，所以显式用
        ``promised_for IS NULL`` 作第一排序键把它们推到后面。
        同期限的按 ``rowid`` 定序（插入序），理由同 ``list_pending``。
        """
        rows = self._conn.execute(
            "SELECT * FROM promises WHERE status = ?"
            " ORDER BY (promised_for IS NULL) ASC, promised_for ASC, rowid ASC",
            (PromiseStatus.OPEN.value,),
        )
        return [self._row_to_promise(r) for r in rows]

    def list_for_task(self, task_id: str) -> list[Promise]:
        """这条事务上的承诺（一条事务最多一条，见 11.19.2）。"""
        rows = self._conn.execute(
            "SELECT * FROM promises WHERE task_id = ?"
            " ORDER BY created_at ASC, rowid ASC",
            (task_id,),
        )
        return [self._row_to_promise(r) for r in rows]

    def list_for_contact(self, contact_id: str) -> list[Promise]:
        """这个关系对象名下的承诺（关系一等化的意义所在，11.19.3）。"""
        rows = self._conn.execute(
            "SELECT * FROM promises WHERE contact_id = ?"
            " ORDER BY (promised_for IS NULL) ASC, promised_for ASC, rowid ASC",
            (contact_id,),
        )
        return [self._row_to_promise(r) for r in rows]

    def count_open(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM promises WHERE status = ?",
            (PromiseStatus.OPEN.value,),
        ).fetchone()
        return int(row[0])

    def resolve(
        self,
        promise_id: str,
        status: PromiseStatus,
        now: datetime,
        *,
        note: str | None = None,
    ) -> Promise:
        """落到终态（kept / broken / withdrawn）。只改状态三列。

        **刻意不在这里拒「重复 resolve」**：判定在服务层 ——
        它要给面向用户的话术（「这条已经兑现了」），仓储的职责是写。
        """
        with self._tx():
            self._conn.execute(
                "UPDATE promises SET status = ?, updated_at = ?, resolved_at = ?,"
                " note = COALESCE(?, note) WHERE id = ?",
                (status.value, now.isoformat(), now.isoformat(), note, promise_id),
            )
        return self.get(promise_id)

    def set_promised_for(
        self, promise_id: str, promised_for: datetime | None, now: datetime
    ) -> Promise:
        """改承诺日期（延期）。**不算违约** —— 延期是用户的正当权利。"""
        with self._tx():
            self._conn.execute(
                "UPDATE promises SET promised_for = ?, updated_at = ? WHERE id = ?",
                (_dt_out(promised_for), now.isoformat(), promise_id),
            )
        return self.get(promise_id)

    @staticmethod
    def _row_to_promise(row: sqlite3.Row) -> Promise:
        return Promise(
            id=row["id"],
            task_id=row["task_id"],
            contact_id=row["contact_id"],
            statement=row["statement"],
            promised_for=_dt_in(row["promised_for"]),
            status=PromiseStatus(row["status"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            resolved_at=_dt_in(row["resolved_at"]),
            note=row["note"],
        )


# --------------------------------------------------------------------------- #
# ArtifactRepo
# --------------------------------------------------------------------------- #
class ArtifactRepo(_RepoBase):
    def add(
        self,
        task_id: str,
        title: str,
        content: str,
        now: datetime,
        *,
        artifact_id: str | None = None,
        supersedes: str | None = None,
        model: str = "",
        tool_calls: str = "",
    ) -> Artifact:
        version = self.next_version(task_id)
        artifact = Artifact(
            id=artifact_id or new_id(),
            task_id=task_id,
            version=version,
            title=title,
            content=content,
            status=ArtifactStatus.DRAFT,
            created_at=now,
            supersedes=supersedes,
            model=model,
            tool_calls=tool_calls,
        )
        with self._tx():
            self._conn.execute(
                "INSERT INTO artifacts (id, task_id, version, title, content, status,"
                " created_at, accepted_at, supersedes, model, tool_calls)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    artifact.id,
                    artifact.task_id,
                    artifact.version,
                    artifact.title,
                    artifact.content,
                    artifact.status.value,
                    artifact.created_at.isoformat(),
                    None,
                    artifact.supersedes,
                    artifact.model,
                    artifact.tool_calls,
                ),
            )
        return artifact

    def get(self, artifact_id: str) -> Artifact:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE id = ?", (artifact_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("产物", artifact_id)
        return self._row_to_artifact(row)

    def find(self, artifact_id: str) -> Artifact | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE id = ?", (artifact_id,)
        ).fetchone()
        return self._row_to_artifact(row) if row is not None else None

    def next_version(self, task_id: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM artifacts WHERE task_id = ?", (task_id,)
        ).fetchone()
        return int(row[0]) + 1

    def get_by_version(self, task_id: str, version: int) -> Artifact | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? AND version = ?", (task_id, version)
        ).fetchone()
        return self._row_to_artifact(row) if row is not None else None

    def set_status(
        self, artifact_id: str, status: ArtifactStatus, now: datetime
    ) -> Artifact:
        accepted_at = now.isoformat() if status is ArtifactStatus.ACCEPTED else None
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE artifacts SET status=?, accepted_at=? WHERE id=?",
                (status.value, accepted_at, artifact_id),
            )
        if cursor.rowcount == 0:
            raise NotFoundError("产物", artifact_id)
        return self.get(artifact_id)

    def current_accepted(self, task_id: str) -> Artifact | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? AND status = ?"
            " ORDER BY version DESC LIMIT 1",
            (task_id, ArtifactStatus.ACCEPTED.value),
        ).fetchone()
        return self._row_to_artifact(row) if row is not None else None

    def latest(self, task_id: str) -> Artifact | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? ORDER BY version DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return self._row_to_artifact(row) if row is not None else None

    def list_for_task(self, task_id: str) -> list[Artifact]:
        rows = self._conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? ORDER BY version ASC", (task_id,)
        )
        return [self._row_to_artifact(r) for r in rows]

    @staticmethod
    def _row_to_artifact(row: sqlite3.Row) -> Artifact:
        return Artifact(
            id=row["id"],
            task_id=row["task_id"],
            version=int(row["version"]),
            title=row["title"],
            content=row["content"],
            status=ArtifactStatus(row["status"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            accepted_at=_dt_in(row["accepted_at"]),
            supersedes=row["supersedes"],
            model=row["model"] or "",
            tool_calls=row["tool_calls"] or "",
        )


def _progress_row_to_dict(row: sqlite3.Row) -> dict[str, object]:
    """一行进度投影 → 字典（12.8）。

    **刻意不建成 dataclass**：这张表没有不变量、没有状态机、没有合法值
    集合 —— 它是一组给人看的字符串与两个计数器。为它定义一个值对象，
    等于把「进度」提升成领域概念，而它在设计上是**展示层投影**（12.8
    明确它不是真源）。真源那份是飞书卡的正文与任务的 append-only 日志。

    计数取 ``int(...)``：SQLite 的 INTEGER 取回来已经是 int，
    而列有 NOT NULL DEFAULT 0 兜底，所以这里不会读到 None ——
    真读到了就是**数据库坏了**，那应该炸出来而不是被静默当成 0。
    """
    return {
        "task_id": row["task_id"],
        "status": row["status"] or "",
        "recent": row["recent"] or "",
        "tool_calls": int(row["tool_calls"]),
        "allowed": int(row["allowed"]),
        "project": row["project"] or "",
        "updated_at": row["updated_at"],
    }


# --------------------------------------------------------------------------- #
_T = TypeVar("_T")




# --------------------------------------------------------------------------- #
# DailyDigestRepo
# --------------------------------------------------------------------------- #
class DailyDigestRepo(_RepoBase):
    """每日「该看总览」的已推去重（V1.60）。

    **只记「哪天推过」，不做任何业务判断。** ``day`` 是 ``YYYY-MM-DD``。
    表与事务级提醒（挂 ``task_records`` 令牌）不同 —— 每日总览没有自然
    事务，去重令牌独立存这里。
    """

    def already_sent(self, day: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM daily_digests WHERE day = ?", (day,)
        ).fetchone()
        return row is not None

    def claim(self, day: str, ts: datetime) -> bool:
        """占坑式落令牌（V1.233）：当天还没人占才落，落上了返回 ``True``。

        ``INSERT OR IGNORE`` 一条语句完成「查 + 落」，**跨进程原子** ——
        这是它和 ``already_sent`` + ``mark_sent`` 两步走的本质区别：两步
        走在两个桥接进程同时轮询时都会过了检查、都没落令牌，同一天推两遍
        （真机 2026-12-09 09:03 实测四条）。谁先 ``claim`` 谁推，另一个
        拿到 ``False`` 直接空手而回。
        """
        with self._tx():
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO daily_digests (day, pushed_at)"
                " VALUES (?, ?)",
                (day, ts.isoformat()),
            )
            return cur.rowcount > 0

    def list_prefix(self, prefix: str) -> list[str]:
        """按用途前缀取已占的键（V1.508：``upfront:`` 的历次开口日期）。

        只读；给「主动上门按回应降频」数连续几次没听到回音用。与
        ``already_sent`` 同一张表，不新增状态。
        """
        rows = self._conn.execute(
            "SELECT day FROM daily_digests WHERE day LIKE ? ORDER BY day",
            (f"{prefix}%",),
        ).fetchall()
        return [str(r[0]) for r in rows]

    def release(self, day: str) -> None:
        """退坑（V1.233）：推送没送达时删掉当天的令牌，下一轮还能再推。

        占坑语义的另一半。只删一行；当天本来就没人占时是空操作。
        """
        with self._tx():
            self._conn.execute("DELETE FROM daily_digests WHERE day = ?", (day,))


@dataclasses.dataclass(frozen=True, slots=True)
class ScorecardDay:
    """一天的秘书自评数字（表 ``scorecard_days``）。

    **只有数字，没有明细。** 明细（哪些件在拖、哪些对子像）当天在
    ``/scorecard`` 与 ``/memory review`` 上看得见；把它抄进来只会得到
    一份会过期的副本，而读到过期副本的人没有理由怀疑它。

    各字段可空：算不出来的那一项落 ``NULL`` 而不是 0。趋势线上
    ``None`` 是断点（画不出来的那天），0 是「确实没有」—— 混在一起的
    后果是「从不知道变成不拖了」看起来像进步。
    """

    day: str
    overdue_wait: int | None = None
    overdue_promise: int | None = None
    due_today: int | None = None
    memory_total: int | None = None
    review_open: int | None = None
    captured: int | None = None
    approvals: int | None = None
    #: 近 7 天**滚动件数**（V1.304）：办成 / 逾期才办成 / 弃掉。
    #: 与上面七格「当下存量」同表不同口径 —— 它们是同一次开机算的同一件事。
    #: 可空：V1.303 那批历史行没有这三格（加列不补 0，补 0 等于说「那几天
    #: 一件也没办成」，而事实是那几天没记）。
    closed_7d: int | None = None
    late_closed_7d: int | None = None
    dropped_7d: int | None = None
    #: 近 7 天被改动次数（V1.314，滚动件数）。可空：V1.303 那批历史行没这一格，
    #: 加列不补 0 —— 补 0 等于说「那几天你一次也没改我」，而事实是没记。
    corrections_7d: int | None = None

    @property
    def overdue(self) -> int | None:
        if self.overdue_wait is None or self.overdue_promise is None:
            return None
        return self.overdue_wait + self.overdue_promise


class ScorecardRepo(_RepoBase):
    """秘书自评的日快照（V1.303，表 ``scorecard_days``）。

    一天一行、主键是日期：同一天开几次工都是**同一行被覆盖**。
    这一点不是顺手写的 —— 「开工时记一笔」意味着一天可能记很多次，
    不做幂等，一个月就是几十行，而趋势图上会出现一堆同一天的尖点。
    """

    def save(
        self,
        day: str,
        *,
        overdue_wait: int | None,
        overdue_promise: int | None,
        due_today: int | None,
        memory_total: int | None,
        review_open: int | None,
        captured: int | None,
        approvals: int | None,
        closed_7d: int | None = None,
        late_closed_7d: int | None = None,
        dropped_7d: int | None = None,
        corrections_7d: int | None = None,
        ts: datetime,
    ) -> None:
        """覆盖当天那一行（没有就插入）。"""
        with self._tx():
            self._conn.execute(
                "INSERT INTO scorecard_days (day, overdue_wait, overdue_promise,"
                " due_today, memory_total, review_open, captured, approvals,"
                " closed_7d, late_closed_7d, dropped_7d, corrections_7d,"
                " taken_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(day) DO UPDATE SET"
                " overdue_wait=excluded.overdue_wait,"
                " overdue_promise=excluded.overdue_promise,"
                " due_today=excluded.due_today,"
                " memory_total=excluded.memory_total,"
                " review_open=excluded.review_open,"
                " captured=excluded.captured,"
                " approvals=excluded.approvals,"
                " closed_7d=excluded.closed_7d,"
                " late_closed_7d=excluded.late_closed_7d,"
                " dropped_7d=excluded.dropped_7d,"
                " corrections_7d=excluded.corrections_7d,"
                " taken_at=excluded.taken_at",
                (
                    day, overdue_wait, overdue_promise, due_today, memory_total,
                    review_open, captured, approvals, closed_7d,
                    late_closed_7d, dropped_7d, corrections_7d, ts.isoformat(),
                ),
            )

    def recent(self, days: int, *, upto: str) -> list[ScorecardDay]:
        """最近 ``days`` 天（含 ``upto`` 当天）的快照，**按日期升序**。

        按日期升序是因为它只服务于「趋势」：调用方要的是从旧到新的一条线，
        自己 reverse 一次没有意义。缺的日子**不补行** —— 补 0 就是编数据。
        """
        rows = self._conn.execute(
            "SELECT * FROM scorecard_days WHERE day <= ?"
            " ORDER BY day DESC LIMIT ?",
            (upto, max(1, int(days))),
        ).fetchall()
        out = [self._from_row(r) for r in rows]
        out.reverse()
        return out

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ScorecardDay:
        return ScorecardDay(
            day=row["day"],
            overdue_wait=row["overdue_wait"],
            overdue_promise=row["overdue_promise"],
            due_today=row["due_today"],
            memory_total=row["memory_total"],
            review_open=row["review_open"],
            captured=row["captured"],
            approvals=row["approvals"],
            closed_7d=row["closed_7d"],
            late_closed_7d=row["late_closed_7d"],
            dropped_7d=row["dropped_7d"],
            corrections_7d=row["corrections_7d"],
        )


class ReminderSendsRepo(_RepoBase):
    """到点提醒的去重令牌（V1.234，表 ``reminder_sends``）。

    与 :class:`DailyDigestRepo` 同一个道理，比它早存在了六个月的坑：
    事务级提醒的去重令牌一直挂在 ``task_records`` 里，而那条路是
    **先查（``_already_sent`` 扫记录）后写（``acknowledge`` 补记录）**
    —— 两个桥接进程同时轮询时都会过了检查、都没落令牌，同一条提醒推两遍。
    V1.233 已经给每日总览铲了这坑（``claim`` 占坑式），这一版把同一类
    问题的最后一个实例一起铲掉。

    分工：这张表**只回答「送没送过」**（且可退坑）；审计留痕仍在
    ``task_records``（append-only，由 ``acknowledge`` 写）—— 历史不因
    发送失败而造假，去重状态不因审计而不可撤销。
    """

    def sent(self, task_id: str, token: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM reminder_sends WHERE task_id = ? AND token = ?",
            (task_id, token),
        ).fetchone()
        return row is not None

    def sent_at(self, task_id: str, token: str) -> datetime | None:
        """占坑时刻；没占过返回 ``None``。供超时退坑（陈旧占坑重占）判断。"""
        row = self._conn.execute(
            "SELECT sent_at FROM reminder_sends WHERE task_id = ? AND token = ?",
            (task_id, token),
        ).fetchone()
        return None if row is None else _dt_in(row[0])

    def claim(self, task_id: str, token: str, ts: datetime) -> bool:
        """占坑式落令牌：还没人占才落，落上了返回 ``True``。

        ``INSERT OR IGNORE`` + 主键 ``(task_id, token)`` —— 一条语句完成
        「查 + 落」，跨进程原子。谁先占谁推；没占上的进程当这条不存在。
        """
        with self._tx():
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO reminder_sends (task_id, token, sent_at)"
                " VALUES (?, ?, ?)",
                (task_id, token, ts.isoformat()),
            )
            return cur.rowcount > 0

    def release(self, task_id: str, token: str) -> None:
        """退坑：推送没送达时删掉令牌，下一轮还能再推。审计记录不碰。"""
        with self._tx():
            self._conn.execute(
                "DELETE FROM reminder_sends WHERE task_id = ? AND token = ?",
                (task_id, token),
            )


class ReminderSnoozeRepo(_RepoBase):
    """「这一次延后到什么时候」（V1.365，表 ``reminder_snoozes``）。

    **只存取，不判断**：什么时候该响、延后算不算过期，全部由
    :class:`~freeagent.services.reminders.ReminderEngine` 拿时钟去判。
    存储层知道「有这么一个时刻」就够了。

    与 ``tasks.reminder_time`` 是两件事，不是一个字段的两种写法：
    ``reminder_time`` 是「下一次」（周期任务响完后已经是明天八点），
    这里存的是「刚才那一次，他想晚点再看」。写在一起就会把明天的排程
    覆盖掉 —— 症状是「延后一次，明天不响了」。
    """

    def set(self, task_id: str, until: datetime, now: datetime) -> None:
        """写/覆盖这一条事务的延后时刻。

        覆盖写而不是「已存在就拒绝」：一天里延后两次很常见
        （「十分钟后」后又「再等半小时」），后一次才是他现在想要的。
        """
        with self._tx():
            self._conn.execute(
                "INSERT INTO reminder_snoozes (task_id, until, set_at)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(task_id) DO UPDATE SET"
                " until = excluded.until, set_at = excluded.set_at",
                (task_id, until.isoformat(), now.isoformat()),
            )

    def until(self, task_id: str) -> datetime | None:
        """这一条事务的延后时刻；没有延后返回 ``None``。"""
        row = self._conn.execute(
            "SELECT until FROM reminder_snoozes WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        return None if row is None else _dt_in(row[0])

    def due(self, now: datetime) -> list[tuple[str, datetime]]:
        """延后时刻已经到了的 ``(task_id, until)`` 列表，按时刻升序。"""
        rows = self._conn.execute(
            "SELECT task_id, until FROM reminder_snoozes WHERE until <= ?"
            " ORDER BY until ASC",
            (now.isoformat(),),
        ).fetchall()
        return [(r["task_id"], _dt_in(r["until"])) for r in rows]

    def clear(self, task_id: str) -> None:
        """延后交付之后销账。没延后过也不报错（幂等）。"""
        with self._tx():
            self._conn.execute(
                "DELETE FROM reminder_snoozes WHERE task_id = ?", (task_id,)
            )


class LeaseRepo(_RepoBase):
    """委派租约（V1.94 / 设计文档 12.11.3）。**只存取，不判断。**

    「这条租约算不算过期」「过期意味着什么」都不在这里 —— 判过期要读方
    的时钟（执行器、REPL、WEB 各有一个 now），把阈值写进存储层就等于让
    存储层知道有谁在读它。这里只给 ``expires_at``。
    """

    def get(self, task_id: str) -> dict[str, str] | None:
        row = self._conn.execute(
            "SELECT task_id, owner, acquired_at, expires_at"
            " FROM dispatch_leases WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def acquire(
        self, task_id: str, *, owner: str, acquired_at: datetime, expires_at: datetime
    ) -> None:
        """占一条。**覆盖写**：同一条事务只允许一个租约，后占的顶掉先占的。

        为什么允许覆盖而不是「已存在就拒绝」：派发前 ``already_dispatched``
        已经把「正在跑」的挡在门外，能走到这里说明判定放行了；而放行的
        正当理由之一恰恰是**上一条租约已过期**（失联）。这时若拒绝写入，
        重启后的派发会永远写不进租约 —— 那正是「一次崩溃 = 一条死事务」
        要修的那个坑。
        """
        with self._tx():
            self._conn.execute(
                "INSERT INTO dispatch_leases"
                " (task_id, owner, acquired_at, expires_at)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT(task_id) DO UPDATE SET"
                " owner=excluded.owner, acquired_at=excluded.acquired_at,"
                " expires_at=excluded.expires_at",
                (task_id, owner, acquired_at.isoformat(), expires_at.isoformat()),
            )

    def release(self, task_id: str) -> None:
        """放掉。**幂等**：正常收口与异常收口都会调一遍。"""
        with self._tx():
            self._conn.execute(
                "DELETE FROM dispatch_leases WHERE task_id = ?", (task_id,)
            )

    def all(self) -> dict[str, dict[str, str]]:
        rows = self._conn.execute(
            "SELECT task_id, owner, acquired_at, expires_at FROM dispatch_leases"
        ).fetchall()
        return {str(r["task_id"]): dict(r) for r in rows}


class CareRepo(_RepoBase):
    """人生角色关注面（V1.68 / 设计文档 11.24）。

    **只做存储，不做业务判断**：``next_due`` 是下次该看的 ISO 日期，
    cadence 怎么解析、到期怎么推，全在 :class:`CareService`。
    ``roll_to_next`` 是唯一的写改动 —— 「看了」之后把 ``next_due``
    推到下个周期（关注面不因看完而消失）。
    """

    def add(
        self,
        role_id: str,
        text: str,
        cadence: str,
        next_due: date,
        now: datetime,
    ) -> CareArea:
        care_id = new_id()
        with self._tx():
            self._conn.execute(
                "INSERT INTO role_cares (id, role_id, text, cadence, next_due, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    care_id,
                    role_id,
                    text,
                    cadence,
                    _d_out(next_due),
                    _dt_out(now),
                ),
            )
        return CareArea(
            id=care_id, role_id=role_id, text=text, cadence=cadence,
            next_due=next_due, created_at=now,
        )

    def list_all(self) -> list[CareArea]:
        """全部关注面，按**创建序**（最早的先列，同 ``list_pending``）。"""
        rows = self._conn.execute(
            "SELECT * FROM role_cares ORDER BY created_at ASC, rowid ASC"
        ).fetchall()
        return [self._row_to_care(r) for r in rows]

    def due_on(self, day: date) -> list[CareArea]:
        """``next_due`` 恰好落在 ``day`` 的关注面。"""
        rows = self._conn.execute(
            "SELECT * FROM role_cares WHERE next_due = ?", (_d_out(day),)
        ).fetchall()
        return [self._row_to_care(r) for r in rows]

    def roll_to_next(self, care_id: str, next_due: date, now: datetime) -> CareArea:
        """「看了」之后把 ``next_due`` 推到下个周期。不校验存在性 ——
        调用方（服务层）已先按序号定位。"""
        with self._tx():
            self._conn.execute(
                "UPDATE role_cares SET next_due = ? WHERE id = ?",
                (_d_out(next_due), care_id),
            )
        row = self._conn.execute(
            "SELECT * FROM role_cares WHERE id = ?", (care_id,)
        ).fetchone()
        return self._row_to_care(row)

    def _row_to_care(self, row: sqlite3.Row) -> CareArea:
        return CareArea(
            id=row["id"],
            role_id=row["role_id"],
            text=row["text"],
            cadence=row["cadence"],
            next_due=_d_in(row["next_due"]),
            created_at=_dt_in(row["created_at"]),
        )


class DecisionLogRepo(_RepoBase):
    """拍板快照的存取（V1.112 / 设计文档 7.6）。

    **只做存储，不做业务判断**：什么时候对峙、冻结哪几行文本，
    全在 :class:`freeagent.services.decision`。
    """

    def add(
        self,
        *,
        chosen_index: int,
        options_json: str,
        reason_text: str,
        conflict_text: str,
        decided_at: datetime,
        confront_on: date,
    ) -> DecisionLog:
        decision_id = new_id()
        with self._tx():
            self._conn.execute(
                "INSERT INTO decision_log (id, chosen_index, options_json,"
                " reason_text, conflict_text, decided_at, confront_on)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    decision_id,
                    chosen_index,
                    options_json,
                    reason_text,
                    conflict_text,
                    _dt_out(decided_at),
                    _d_out(confront_on),
                ),
            )
        return DecisionLog(
            id=decision_id,
            chosen_index=chosen_index,
            options_json=options_json,
            reason_text=reason_text,
            conflict_text=conflict_text,
            decided_at=decided_at,
            confront_on=confront_on,
        )

    def list_all(self) -> list[DecisionLog]:
        """全部拍板快照，按**拍板时刻倒序**（最近的先列）。

        同刻怎么办：**``rowid DESC``** 兜底 —— 与 ``tasks`` / ``contacts``
        / ``promises`` 同一条先例。**不是 ``id``**：``id`` 是随机 hex，
        拿它定序等于随机排序（同刻定序那条纪律）。
        """
        rows = self._conn.execute(
            "SELECT * FROM decision_log"
            " ORDER BY decided_at DESC, rowid DESC"
        ).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def latest_on(self, day: date) -> DecisionLog | None:
        """``decided_at`` 落在 ``day`` 当天的**最后一条**（没有则 ``None``）。

        **按 ``substr(decided_at, 1, 10)`` 取日** —— ISO 串的前 10 位
        就是**本地日历日**。

        **为什么不用 SQLite 的 ``date()``**：它对带时区偏移的串会先折成
        UTC，日期可能整体挪一天。而 ``confront_on`` 是按**本地日 + 7 天**
        算的（``DecisionService.record``），两边必须对得上 —— 差一天，
        「同一天拍的两板」就会被当成两天拍的。
        """
        row = self._conn.execute(
            "SELECT * FROM decision_log WHERE substr(decided_at, 1, 10) = ?"
            " ORDER BY decided_at DESC, rowid DESC LIMIT 1",
            (_d_out(day),),
        ).fetchone()
        return self._row_to_decision(row) if row is not None else None

    def due_on(self, day: date) -> list[DecisionLog]:
        """``confront_on`` 恰好落在 ``day`` 的快照 —— 今天该拉出来对峙的。

        只查**恰好落在**今天，不查「已经过期但没被看过」——
        那属于「错过」，由 :meth:`list_all` 摆出来时一并报，
        不在这里偷偷扩大范围（静默扩大 = 隐瞒）。

        同刻按 ``rowid ASC`` 定序（插入序），理由同 :meth:`list_all`。
        """
        rows = self._conn.execute(
            "SELECT * FROM decision_log WHERE confront_on = ?"
            " ORDER BY decided_at ASC, rowid ASC",
            (_d_out(day),),
        ).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def _row_to_decision(self, row: sqlite3.Row) -> DecisionLog:
        return DecisionLog(
            id=row["id"],
            chosen_index=row["chosen_index"],
            options_json=row["options_json"],
            reason_text=row["reason_text"],
            conflict_text=row["conflict_text"],
            decided_at=_dt_in(row["decided_at"]),
            confront_on=_d_in(row["confront_on"]),
        )


class WorkbenchTurnRepo(_RepoBase):
    """工作台每一轮的存取（V1.115 / 设计文档 21.4）。**只存取，不判断。**

    五态各自什么意思、什么时候算失败、重启后残留的 ``running`` 要不要改，
    全在 :class:`freeagent.services.agent_turn.AgentTurnService` —— 写进
    存储层就等于让存储层知道有谁在读它（与 :class:`LeaseRepo` 同一条理由）。

    ## 写入分两次：先 ``add`` 再 ``finish``
    一轮可能跑十分钟，只在结束时写会让列表里长时间看不见它。代价是进程
    被杀时库里剩一行 ``running`` —— 那是事实，不是脏数据；由 :meth:`reap`
    在下次启动时落成 ``failed`` 并写明原因。
    """

    def add(
        self,
        *,
        turn_id: str,
        brief: str,
        directory: str,
        mode: str,
        started_at: datetime,
        model: str = "",
        agent: str = "",
        variant: str = "",
        status: str = "running",
        context_note: str = "",
        session_id: str = "",
    ) -> None:
        with self._tx():
            self._conn.execute(
                "INSERT INTO workbench_turns (id, brief, directory, model, agent,"
                " variant, mode, status, started_at, context_note, session_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    turn_id, brief, directory, model, agent, variant, mode,
                    status, _dt_out(started_at), context_note, session_id,
                ),
            )

    def finish(
        self,
        turn_id: str,
        *,
        status: str,
        text: str,
        reason: str,
        notes: Sequence[str],
        tools: Sequence[str],
        steps: Sequence[dict[str, str]],
        tool_calls: int,
        elapsed: float,
        finished_at: datetime,
    ) -> None:
        """把这一轮的结局写回去。``ok`` 由 ``status`` 决定，调用方不传 ——
        两个字段表达同一件事时，让它们从同一个来源算，否则必然漂移。"""
        with self._tx():
            self._conn.execute(
                "UPDATE workbench_turns SET status=?, text=?, reason=?,"
                " notes_json=?, tools_json=?, steps_json=?, tool_calls=?,"
                " finished_at=?, elapsed=?, ok=? WHERE id=?",
                (
                    status, text, reason,
                    json.dumps(list(notes), ensure_ascii=False),
                    json.dumps(list(tools), ensure_ascii=False),
                    json.dumps(list(steps), ensure_ascii=False),
                    int(tool_calls), _dt_out(finished_at),
                    float(elapsed), 1 if status == "done" else 0, turn_id,
                ),
            )

    def get(self, turn_id: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM workbench_turns WHERE id = ?", (turn_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def recent(self, limit: int = 20) -> list[dict[str, object]]:
        """最近 ``limit`` 轮，**新的先列**。

        定序用 ``rowid`` 而不是 ``started_at``：连点两次「交给它」会落在
        同一秒，而 ``started_at`` 是秒级 ISO 文本 —— 同刻用它定序等于随机
        （V1.113 修过两处同样的违规）。
        """
        rows = self._conn.execute(
            "SELECT * FROM workbench_turns ORDER BY rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in rows]

    def count_by_directory(self, directory: str) -> int:
        """某个目录上一共跑过几轮（V1.139 左栏用）。

        ## 为什么现算而不在档案里存一列

        轮次表本身就是「跑过几轮」的唯一真源；在 ``workbench_projects`` 上
        再存一个计数列，就得在每次落库时同步加一，而任何一条漏加的路径都会
        让两处说出不同的数字（同 V1.116 不另存 touched_files 的理由）。
        档案删掉也不影响这里 —— 轮次是人的历史，不归档案所有。
        """
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM workbench_turns WHERE directory = ?",
            (directory,),
        ).fetchone()
        return int(row["n"] or 0) if row is not None else 0

    def loose_by_directory(self, directory: str) -> tuple[int, str]:
        """该目录下**没有会话归属**的轮次（数量, 最近一次开始时间）。

        V1.182 的读侧兜底：V1.176 之前（以及派活不建会话的那段时间）落下
        的轮次 ``session_id`` 是空串，会话表里自然没有对应行，左栏就显示
        「这个项目还没有会话」—— 人明明刚派过活。这里**不补写数据**，
        只把「有旧轮次」这个事实读出来，由左栏合成一条历史条目：
        写入归引擎与会话表，读侧永不为了好看去改历史（同 V1.116 / V1.139
        不另存事实的纪律）。

        目录比较用 ``LOWER``：Windows 路径大小写不敏感，而 SQLite 的
        ``=`` 区分大小写 —— 同一目录换一种写法就会把旧轮次说成不存在。
        """
        row = self._conn.execute(
            "SELECT COUNT(*) AS n, MAX(started_at) AS last"
            " FROM workbench_turns"
            " WHERE LOWER(directory) = LOWER(?) AND (session_id = '' OR session_id IS NULL)",
            (directory,),
        ).fetchone()
        if row is None:
            return 0, ""
        return int(row["n"] or 0), str(row["last"] or "")

    def reap(self, now: datetime, *, reason: str) -> int:
        """把上次进程留下的 ``running`` / ``waiting`` 落成 ``failed``。

        返回改了几行（0 表示干净）。**幂等**：条件只命中未收口的行，
        收口过的不会再被改。
        """
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE workbench_turns SET status='failed', reason=?,"
                " finished_at=? WHERE status IN ('running', 'waiting')",
                (reason, _dt_out(now)),
            )
        return int(cursor.rowcount or 0)


class WorkbenchProjectRepo(_RepoBase):
    """工作台项目档案的存取（V1.124 / 设计文档 21.6）。**只存取，不判断。**

    项目 = 命名目录 + 可选备注；目录校验、名称兜底这些判断在端点层，仓储只
    负责把行写对、读对。删项目只删这份档案，不碰磁盘目录与历史轮次。
    """

    def list_all(self) -> list[dict[str, object]]:
        """项目按最近使用倒序。同刻定序用 ``rowid``（同 V1.115 的纪律：
        秒级时间戳会撞车，用它定序等于随机排序）。"""
        rows = self._conn.execute(
            "SELECT * FROM workbench_projects"
            " ORDER BY last_used_at DESC, rowid DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def get(self, project_id: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM workbench_projects WHERE id = ?", (project_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def find_by_directory(self, directory: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM workbench_projects WHERE directory = ?", (directory,)
        ).fetchone()
        return dict(row) if row is not None else None

    def register(
        self,
        *,
        directory: str,
        name: str,
        note: str,
        now: datetime,
    ) -> dict[str, object]:
        """按目录幂等建档：已存在就刷新 ``last_used_at``，不存在才插入。

        重复选用同一个目录不该长出第二行 —— 唯一约束在库里，幂等在这里。
        """
        existing = self.find_by_directory(directory)
        if existing is not None:
            self.touch(str(existing["id"]), now)
            return self.get(str(existing["id"])) or existing
        project_id = new_id()
        with self._tx():
            self._conn.execute(
                "INSERT INTO workbench_projects"
                " (id, name, directory, note, created_at, last_used_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (project_id, name, directory, note,
                 _dt_out(now), _dt_out(now)),
            )
        return self.get(project_id) or {}

    def touch(self, project_id: str, now: datetime) -> None:
        with self._tx():
            self._conn.execute(
                "UPDATE workbench_projects SET last_used_at = ? WHERE id = ?",
                (_dt_out(now), project_id),
            )

    def rename(
        self, project_id: str, name: str, note: str,
    ) -> dict[str, object] | None:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE workbench_projects SET name = ?, note = ?"
                " WHERE id = ?",
                (name, note, project_id),
            )
        if cursor.rowcount == 0:
            return None
        return self.get(project_id)

    def delete(self, project_id: str) -> None:
        with self._tx():
            self._conn.execute(
                "DELETE FROM workbench_projects WHERE id = ?", (project_id,)
            )


class ChatSessionRepo(_RepoBase):
    """对话会话的存取（V1.176 / 多会话）。**只存取，不判断。**

    一个会话 = 一段对话消息（前端 localStorage 按 session id 分 key 存）
    + 该会话的委派轮次（``workbench_turns.session_id``）。切会话换引擎
    session 的判断在 :class:`freeagent.services.engine_host.EngineHost`，
    这里只负责行的增删改查与按目录列举。

    ## 删会话不删轮次

    轮次是「我当时在那个会话里干了什么」的历史，删会话只是不想再看见这段
    对话 —— 轮次行留着，它的 ``session_id`` 成为孤儿，读侧按「历史会话」
    兜底（不把读不出来说成 0）。这与删项目只删档案同一条纪律。
    """

    def list_by_directory(self, directory: str) -> list[dict[str, object]]:
        """某目录下的会话按最近更新倒序；同刻用 ``rowid`` 定序（V1.113
        纪律：秒级时间戳会撞车，拿它单独定序等于随机排序）。"""
        rows = self._conn.execute(
            "SELECT * FROM chat_sessions WHERE directory = ?"
            " ORDER BY updated_at DESC, rowid DESC",
            (directory,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get(self, session_id: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM chat_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def create(
        self,
        *,
        session_id: str,
        directory: str,
        title: str,
        now: datetime,
    ) -> dict[str, object]:
        with self._tx():
            self._conn.execute(
                "INSERT INTO chat_sessions"
                " (id, directory, title, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, directory, title, _dt_out(now), _dt_out(now)),
            )
        return self.get(session_id) or {}

    def ensure(
        self, *, session_id: str, directory: str, title: str, now: datetime,
    ) -> dict[str, object]:
        """有就返回、没有就建 —— **同一引擎会话只允许一行**（V1.182）。

        派活时自动补会话会走到这里：引擎那边的 sid 已经是真的，重复
        建行只会让左栏出现两条同名会话，所以按 id 幂等。已存在时连
        ``directory`` / ``title`` 都不改 —— 人改过的名字不能被自动流程
        覆盖回去（改名是人的动作，写入口只有 ``rename`` 一处）。
        """
        row = self.get(session_id)
        if row is not None:
            return row
        return self.create(
            session_id=session_id, directory=directory, title=title, now=now,
        )

    def touch(self, session_id: str, now: datetime) -> None:
        with self._tx():
            self._conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                (_dt_out(now), session_id),
            )

    def rename(
        self, session_id: str, title: str, now: datetime,
    ) -> dict[str, object] | None:
        with self._tx():
            cursor = self._conn.execute(
                "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (title, _dt_out(now), session_id),
            )
        return self.get(session_id) if cursor.rowcount else None

    def delete(self, session_id: str) -> None:
        with self._tx():
            self._conn.execute(
                "DELETE FROM chat_sessions WHERE id = ?", (session_id,)
            )


class LearningItemRepo(_RepoBase):
    """学习单元的存取（P1 / V1.203 / schema v37）。**只存取，不判断。**

    ## 为什么 SM-2 不在这里

    ``due_at`` 只有一处写（L3）。那一处在 ``services/learning.py`` ——
    仓储要是也顺手算下次复习日，两处写同一个字段，迟早对同一行说两种话。
    这里只提供「整行写回」这一条通道，改什么由调用方算好。

    ## 为什么 ``get`` / ``list_*`` 直接回 dict

    字段是全仓最简单的形状（无嵌套、无枚举转换），再定一个 dataclass
    只是多一层手工映射；表结构变了还得同步两处。同 ``WorkbenchTurnRepo``。
    """

    def add(self, row: Mapping[str, object]) -> dict[str, object]:
        """插一整行。**字段名与列名同名**，缺的列由建表默认值兜。

        不收 ``**kwargs`` 而是收一个 dict：列有十六个，逐个命名参数会让
        调用点变成一个比表还长的调用；而 dict 与 ``_row_to_dict`` 的回读
        形状一致，测试里能直接对着改一份再插回去。
        """
        cols = (
            "id", "kind", "ref", "evidence", "subject", "stage", "ease",
            "interval_days", "due_at", "passes", "lapses", "mature",
            "last_result", "last_seen_at", "created_at", "updated_at",
        )
        values = [row.get(c) for c in cols]
        with self._tx():
            self._conn.execute(
                "INSERT INTO learning_items (" + ", ".join(cols) + ")"
                " VALUES (" + ", ".join("?" for _ in cols) + ")",
                values,
            )
        return self.get(str(row["id"])) or {}

    def get(self, item_id: str) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT * FROM learning_items WHERE id = ?", (item_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def list_due(self, now_iso: str, limit: int = 50) -> list[dict[str, object]]:
        """``due_at`` 到点或更早的行，最早到期在前。

        ``due_at IS NULL`` 的行**不进来** —— NULL 表示「不参与抽测」（independent
        阶段），把它当成「早就到期」会让一条已经独立的事永远挂在队列里。
        同刻定序用 ``rowid``（V1.113 纪律：秒级时间戳会撞车）。
        """
        rows = self._conn.execute(
            "SELECT * FROM learning_items"
            " WHERE due_at IS NOT NULL AND due_at <= ?"
            " ORDER BY due_at ASC, rowid ASC LIMIT ?",
            (now_iso, max(1, int(limit))),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_all(self, limit: int = 200) -> list[dict[str, object]]:
        rows = self._conn.execute(
            "SELECT * FROM learning_items ORDER BY rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in rows]

    def save(self, item_id: str, **fields: object) -> dict[str, object] | None:
        """整字段写回：调用方给出**要改的那几列**，这里只拼 SET。

        不给通用 ``update(**kw)`` 的自由度是有意的：这张表的写入方只有
        ``services/learning.review()`` 一处，多一个入口就多一次漂移机会。
        """
        if not fields:
            return self.get(item_id)
        cols = ", ".join(f"{name} = ?" for name in fields)
        with self._tx():
            cursor = self._conn.execute(
                f"UPDATE learning_items SET {cols} WHERE id = ?",
                (*fields.values(), item_id),
            )
        return self.get(item_id) if cursor.rowcount else None

    def delete(self, item_id: str) -> None:
        with self._tx():
            self._conn.execute(
                "DELETE FROM learning_items WHERE id = ?", (item_id,)
            )


def _replace(obj: _T, **changes: object) -> _T:
    """``dataclasses.replace`` 的薄封装，避免各处重复 import。"""
    return cast(_T, dataclasses.replace(obj, **changes))


class StandingOrderRepo(_RepoBase):
    """常设指令（V1.307，表 ``standing_orders``）。

    三件事刻意做简单：

    * **不删行**：``revoke`` 只落 ``revoked_at``。撤销过的指令还要在
      ``/standing list`` 里看得见「已撤」，否则「我明明撤了怎么还在跑」
      与「我撤了没撤对」分不出来。
    * **周期是字符串**：解析规在 :mod:`freeagent.services.standing`，
      仓储只管存取原文 —— 换周期词表不该动库。
    * **``mark_run`` 单独一个写口**：跑过就落 ``last_period``，
      幂等判断在服务层做，库这层不做。
    """

    def add(self, order: StandingOrder) -> None:
        with self._tx():
            self._conn.execute(
                "INSERT INTO standing_orders (id, title, question, cadence,"
                " quiet_when, created_at, last_run_at, last_period,"
                " last_viewed_at, last_report, revoked_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, '', ?)",
                (
                    order.id,
                    order.title,
                    order.question,
                    order.cadence,
                    order.quiet_when,
                    order.created_at.isoformat(),
                    None if order.last_run_at is None else order.last_run_at.isoformat(),
                    order.last_period,
                    None,
                ),
            )

    def get(self, order_id: str) -> StandingOrder | None:
        row = self._conn.execute(
            "SELECT * FROM standing_orders WHERE id = ?", (order_id,)
        ).fetchone()
        return None if row is None else self._from_row(row)

    def active(self) -> list[StandingOrder]:
        """未撤销的指令，按建的时间升序（先交代的排在前面）。"""
        rows = self._conn.execute(
            "SELECT * FROM standing_orders WHERE revoked_at IS NULL"
            " ORDER BY rowid ASC"
        ).fetchall()
        return [self._from_row(r) for r in rows]

    def all(self) -> list[StandingOrder]:
        rows = self._conn.execute(
            "SELECT * FROM standing_orders ORDER BY rowid ASC"
        ).fetchall()
        return [self._from_row(r) for r in rows]

    def mark_run(
        self,
        order_id: str,
        period: str,
        ts: datetime,
        report: str = "",
        fingerprint: str = "",
        same_streak: int = 0,
    ) -> None:
        """记「这一周期交了」，并把交出去的原文一起落下来（V1.310）。

        **只写，不判** —— 判过没交过在服务层。``report`` 缺省空串：
        调用方没有正文可存时不该被这个字段挡住。
        """
        with self._tx():
            self._conn.execute(
                "UPDATE standing_orders SET last_run_at = ?, last_period = ?,"
                " last_report = ?, last_fingerprint = ?, same_streak = ?"
                " WHERE id = ?",
                (ts.isoformat(), period, report, fingerprint, same_streak, order_id),
            )

    def mark_viewed(self, ts: datetime) -> None:
        """记「有人打开看了」（V1.309）。**整批一起记** —— 打开的是列表，
        不是某一条；按条记会把「我点开了列表」当成「我读了三份报表」。"""
        with self._tx():
            self._conn.execute(
                "UPDATE standing_orders SET last_viewed_at = ?"
                " WHERE revoked_at IS NULL",
                (ts.isoformat(),),
            )

    def revoke(self, order_id: str, ts: datetime) -> None:
        with self._tx():
            self._conn.execute(
                "UPDATE standing_orders SET revoked_at = ? WHERE id = ?",
                (ts.isoformat(), order_id),
            )

    @staticmethod
    def _from_row(row: sqlite3.Row) -> StandingOrder:
        run_at = row["last_run_at"]
        revoked = row["revoked_at"]
        return StandingOrder(
            id=row["id"],
            title=row["title"],
            question=row["question"],
            cadence=row["cadence"],
            created_at=_dt_in(row["created_at"]),
            quiet_when=row["quiet_when"] or "",
            last_run_at=None if run_at is None else _dt_in(run_at),
            last_period=row["last_period"] or "",
            last_viewed_at=None
            if row["last_viewed_at"] is None
            else _dt_in(row["last_viewed_at"]),
            last_report=row["last_report"] or "",
            last_fingerprint=row["last_fingerprint"] or "",
            same_streak=int(row["same_streak"] or 0),
            revoked_at=None if revoked is None else _dt_in(revoked),
        )
