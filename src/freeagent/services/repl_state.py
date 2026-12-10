"""一句话的待答状态 —— 落盘存储（设计文档 §〇.10.10 / V1.246，键改 v43）。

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

键是「会话 id」，不是「位置」
----------------------------
V1.246 用的是位置（`chat_id`），于是换会话要删行、跨端则各读各的行 ——
两件事都是把**线**的状态记成了**位置**的状态。v43 起键是会话 id：

* 换会话（`/session new`）不清状态：旧线那一行还在，`/session use` 切回来
  就接得上（「切回来也接不上」是位置口径的必然结果，不是 bug）；
* Web 与飞书看同一条线时读到的是**同一行** —— 这就是「跨端续聊」的全部
  机制，不需要搬运，也不需要同步协议。

代价写明：两端同时活跃时是**最后说话的那一端赢**（每次写都是整行覆盖）。
这与「跨设备接力」的真实用法一致 —— 人会离开一个屏幕再换另一个；真同时
打字时，谁后写谁赢，另一端的下一句会再把它盖回去，不会互相删数据。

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
    """一条会话的待答状态快照。不可变。"""

    __slots__ = ("session_key", "pending_text", "pending_kind", "last_items",
                 "updated_at")

    def __init__(
        self,
        session_key: str,
        pending_text: str,
        pending_kind: str,
        last_items: tuple[str, ...],
        updated_at: str,
    ) -> None:
        self.session_key = session_key
        self.pending_text = pending_text
        self.pending_kind = pending_kind
        self.last_items = last_items
        self.updated_at = updated_at

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"ReplState(session_key={self.session_key!r}, "
            f"pending={bool(self.pending_text)}, "
            f"last_items={len(self.last_items)})"
        )


class ReplStateStore:
    """唯一出入口。形状照 :class:`~freeagent.services.plan_state.PlanStore`。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def save(
        self,
        session_key: str,
        *,
        pending_text: str = "",
        pending_kind: str = "",
        last_items: tuple[str, ...] = (),
        now: datetime.datetime | None = None,
    ) -> None:
        """写当前状态，**同一条会话覆盖**。空状态也写（覆盖掉上一份）。"""
        stamp = (now or datetime.datetime.now()).isoformat(timespec="seconds")
        self._conn.execute(
            "INSERT INTO repl_state "
            "(session_key, pending_text, pending_kind, last_items, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(session_key) DO UPDATE SET "
            "pending_text=excluded.pending_text, "
            "pending_kind=excluded.pending_kind, "
            "last_items=excluded.last_items, "
            "updated_at=excluded.updated_at",
            (
                session_key,
                pending_text or "",
                pending_kind or "",
                json.dumps(list(last_items), ensure_ascii=False),
                stamp,
            ),
        )
        self._conn.commit()

    def load(
        self, session_key: str, now: datetime.datetime | None = None
    ) -> ReplState | None:
        """读回状态。**没有或已过期都返回 None**，不抛异常。"""
        row = self._conn.execute(
            "SELECT session_key, pending_text, pending_kind, last_items, updated_at "
            "FROM repl_state WHERE session_key = ?",
            (session_key,),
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
            row["session_key"],
            row["pending_text"] or "",
            row["pending_kind"] or "",
            tuple(str(x) for x in raw),
            row["updated_at"],
        )

    def drop(self, session_key: str) -> None:
        """清掉这条会话的状态。

        **谁会调它**：现在没有调用者 —— 切会话不该删别人的状态（那是位置
        口径留下的动作）。留给「这条线彻底不要了」的将来动作，也就是说
        它的无人调用本身就是一句诚实的提示：删除会话还没做（〇.10.7）。
        """
        self._conn.execute(
            "DELETE FROM repl_state WHERE session_key = ?", (session_key,))
        self._conn.commit()