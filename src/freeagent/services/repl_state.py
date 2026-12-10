"""一句话的待答状态 —— 落盘存储（设计文档 §〇.10.10 / V1.246）。

存什么、不存什么
----------------
`Repl` 上有十来样状态，看上去都该存，其实只有两样**跨消息活着**：

* `_pending` —— 问过「这句归哪条脉络？」还没答。丢了，用户那句「工作」
  会被当成一条新事务记下来（不报错，只是记错了）；
* `_last_items` —— 「第二个」指的是谁。丢了，指代掉回兜底（会提示，
  但用户得重新问一遍）。

其余（`_last_choices` / `_last_task_action` / `_last_suggestions`）属于
「那一条回复」，见过就过期 —— 存它们等于把库变成一轮轮快照，而快照越多，
「这一轮看到的是哪份」就越容易答错。

为什么键是 `chat_id`
--------------------
与 `plan_sessions`（v24）同一条口径：这是**这个位置上**的状态。换会话时
`Repl.forget_references()` 连这行一起清掉 —— 新线不该继承旧线「在等谁回答」。

过期即丢弃
----------
超过 :data:`REPL_STATE_TTL_SECONDS` 当不存在。一个半天前没答的「归哪条脉络」
几乎肯定对应的是另一件事；拿它去接今天这句，比没有更糟。同理，过期**不抛**，
只当没有 —— 对用户来说「没在等什么」是正常状态，不是错误。
"""

from __future__ import annotations

import datetime
import json
import sqlite3

__all__ = [
    "REPL_STATE_TTL_SECONDS",
    "ReplState",
    "ReplStateStore",
]

#: 待答状态的存活时间。半天足够「说一句、忙完再回来答」，再长就是另一件事。
REPL_STATE_TTL_SECONDS = 12 * 3600


class ReplState:
    """一个位置的待答状态快照。不可变。"""

    __slots__ = ("chat_id", "pending_text", "pending_kind", "last_items", "updated_at")

    def __init__(
        self,
        chat_id: str,
        pending_text: str,
        pending_kind: str,
        last_items: tuple[str, ...],
        updated_at: str,
    ) -> None:
        self.chat_id = chat_id
        self.pending_text = pending_text
        self.pending_kind = pending_kind
        self.last_items = last_items
        self.updated_at = updated_at

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"ReplState(chat_id={self.chat_id!r}, "
            f"pending={bool(self.pending_text)}, "
            f"last_items={len(self.last_items)})"
        )


class ReplStateStore:
    """唯一出入口。形状照 :class:`~freeagent.services.plan_state.PlanStore`。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def save(
        self,
        chat_id: str,
        *,
        pending_text: str = "",
        pending_kind: str = "",
        last_items: tuple[str, ...] = (),
        now: datetime.datetime | None = None,
    ) -> None:
        """写当前状态，**同位置覆盖**。空状态也写（覆盖掉上一份）。"""
        stamp = (now or datetime.datetime.now()).isoformat(timespec="seconds")
        self._conn.execute(
            "INSERT INTO repl_state "
            "(chat_id, pending_text, pending_kind, last_items, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET "
            "pending_text=excluded.pending_text, "
            "pending_kind=excluded.pending_kind, "
            "last_items=excluded.last_items, "
            "updated_at=excluded.updated_at",
            (
                chat_id,
                pending_text or "",
                pending_kind or "",
                json.dumps(list(last_items), ensure_ascii=False),
                stamp,
            ),
        )
        self._conn.commit()

    def load(
        self, chat_id: str, now: datetime.datetime | None = None
    ) -> ReplState | None:
        """读回状态。**没有或已过期都返回 None**，不抛异常。"""
        row = self._conn.execute(
            "SELECT chat_id, pending_text, pending_kind, last_items, updated_at "
            "FROM repl_state WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            updated = datetime.datetime.fromisoformat(row["updated_at"])
        except (TypeError, ValueError):
            return None
        now = now or datetime.datetime.now()
        if (now - updated).total_seconds() > REPL_STATE_TTL_SECONDS:
            return None
        try:
            raw = json.loads(row["last_items"])
        except (TypeError, ValueError):
            return None
        if not isinstance(raw, list):
            return None
        return ReplState(
            row["chat_id"],
            row["pending_text"] or "",
            row["pending_kind"] or "",
            tuple(str(x) for x in raw),
            row["updated_at"],
        )

    def drop(self, chat_id: str) -> None:
        """清掉这个位置的状态（换会话时调）。"""
        self._conn.execute("DELETE FROM repl_state WHERE chat_id = ?", (chat_id,))
        self._conn.commit()