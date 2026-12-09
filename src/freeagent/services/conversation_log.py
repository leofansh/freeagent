"""聊天流水：说过的每一句话，按会话归堆（设计文档 §〇.9.4 / V1.238）。

## 它解决的是什么

`ChannelService._repls` 是容量 64 的 LRU，`Repl` 只活在桥接进程里 ——
**重启即丢**。于是「电脑上问到一半、手机上接着看」在结构上就不可能，
而三端像一个东西，靠的正是会话是一个**对象**、不是一个进程里的变量。

## 它不解决什么（如实写在前面）

只存「说了什么」，**不存 Repl 的指代状态**（`_last_items` / `_pending` /
`_plan` / `_mode`）。那三样是**视图状态**：序列化它等于把 Repl 的内部形状
写进库，改一次 Repl 就要迁一次库。代价是重启后流水还在、「它」这类指代
不恢复。

也不是 `chat_sessions`（v36）：那张表是 **Web 派活页的工作单位**，归属一个
工作目录、把委派轮次分堆；这里问的是「刚才聊到哪了」。两件事混在一张表里，
两边都会开始装对方不理解的东西。

## 键是 `channel + external_key`

- 飞书：`("feishu", chat_id)` —— 一个私聊、一个群各一条线；
- 终端：`("terminal", "local")`；
- 话题键（`root_id`）留给下一步：它需要先解决「机器人自己开的卡话题
  不能被当成新会话」，而那要先有一张「我们发过的根消息」表。现在换键，
  用户在进度卡下面回一句就会掉进另一个会话、指代全断 —— 那比不做更坏。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 只给类型用
    from .clock import Clock

__all__ = ["Conversation", "Turn", "ConversationLog", "ROLE_USER", "ROLE_BOT"]

#: 谁说的。两个值，**不设第三个** —— 「系统提示」在这个账本里没有位置：
#: 它属于呈现层，每句话都可能带，存下来只会让流水变得没法读。
ROLE_USER = "user"
ROLE_BOT = "bot"

#: 单条消息最多存多少字。飞书单条上限远小于此，但终端能贴很长的文本，
#: 而这一列不是用来做全文检索的 —— 超长截断并**在末尾写明截断**，
#: 免得以后有人以为当时只说了这么多。
MAX_CHARS = 4000


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    channel: str
    external_key: str
    title: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Turn:
    seq: int
    conversation_id: str
    role: str
    text: str
    created_at: str


def _clip(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= MAX_CHARS:
        return text
    # 截断必须说出来 —— 否则读流水的人会以为这就是全部。
    return text[:MAX_CHARS] + f"…（截断，原 {len(text)} 字）"


class ConversationLog:
    """会话与流水的读写。**只追加，不改写** —— 流水是账本，不是便签。"""

    def __init__(self, conn: Any, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    # -- 会话 --------------------------------------------------------------- #
    def open(self, channel: str, external_key: str, *, title: str = "") -> Conversation:
        """拿到这条会话；没有就建。**幂等** —— 同一个键永远同一个 id。

        `title` 只在**首次**建立时写入：它是「这条线是干什么的」的第一印象，
        后来那句更准的话不该静默覆盖它（要改走 :meth:`rename`，显式）。
        """
        now = self._clock.now().isoformat(timespec="seconds")
        row = self._conn.execute(
            "SELECT id, channel, external_key, title, created_at, updated_at"
            " FROM conversations WHERE channel = ? AND external_key = ?",
            (channel, external_key),
        ).fetchone()
        if row is not None:
            return Conversation(*row)

        conv_id = uuid.uuid4().hex
        self._conn.execute(
            "INSERT INTO conversations"
            " (id, channel, external_key, title, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (conv_id, channel, external_key, title, now, now),
        )
        self._conn.commit()
        return Conversation(conv_id, channel, external_key, title, now, now)

    def rename(self, conversation_id: str, title: str) -> None:
        self._touch(conversation_id, title=title)

    def _touch(self, conversation_id: str, *, title: str | None = None) -> None:
        now = self._clock.now().isoformat(timespec="seconds")
        if title is None:
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        else:
            self._conn.execute(
                "UPDATE conversations SET updated_at = ?, title = ? WHERE id = ?",
                (now, title, conversation_id),
            )
        self._conn.commit()

    # -- 流水 --------------------------------------------------------------- #
    def append(self, conversation_id: str, role: str, text: str) -> None:
        """记一句话。空话不记 —— 「」（比如被拒的空回执）进账本只会制造噪音。"""
        body = _clip(text)
        if not body:
            return
        now = self._clock.now().isoformat(timespec="seconds")
        self._conn.execute(
            "INSERT INTO conversation_turns (conversation_id, role, text, created_at)"
            " VALUES (?, ?, ?, ?)",
            (conversation_id, role, body, now),
        )
        self._touch(conversation_id)

    def exchange(self, channel: str, external_key: str, said: str, reply: str) -> None:
        """一问一答一次写完 —— 调用方只有这一个入口，不用自己管 id。"""
        conv = self.open(channel, external_key)
        self.append(conv.id, ROLE_USER, said)
        self.append(conv.id, ROLE_BOT, reply)

    def recent(self, conversation_id: str, *, limit: int = 20) -> tuple[Turn, ...]:
        """最近 N 句，**按时间正序**返回（读的人从上往下看）。"""
        rows = self._conn.execute(
            "SELECT seq, conversation_id, role, text, created_at"
            " FROM conversation_turns WHERE conversation_id = ?"
            " ORDER BY seq DESC LIMIT ?",
            (conversation_id, max(1, int(limit))),
        ).fetchall()
        return tuple(Turn(*row) for row in reversed(rows))

    def list_recent(self, *, limit: int = 20) -> tuple[Conversation, ...]:
        """最近活跃的会话，新的在前 —— 给「我们聊过什么」那一页用。

        次级排序用 ``rowid``：``updated_at`` 只到秒，而同一秒里建两条会话
        完全正常（测试里天天发生）。不加这一级，两条并列的先后由 SQLite
        自己决定 —— 于是「最新的那条在最上面」这句话时真时假，而它不报错。
        """
        rows = self._conn.execute(
            "SELECT id, channel, external_key, title, created_at, updated_at"
            " FROM conversations ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return tuple(Conversation(*row) for row in rows)