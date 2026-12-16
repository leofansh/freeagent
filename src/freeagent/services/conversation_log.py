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

## 键是 `channel + external_key`，但它只是一条**绑定**

- 飞书主线：`("feishu", "chat:<chat_id>")`；
- 飞书话题：`("feishu", "<root_id>")`（根消息 id，见 V1.241）；
- 终端：`("terminal", "terminal:local")`。

**会话不可变，绑定可变**（V1.241 / 设计文档 §〇.10.2）：外部键只是一个位置，
「这个位置现在指着哪条会话」存在 `conversation_bindings` 里，`/new` 改的是
那一行，会话本身不删不改。所以 `conversations` 上**没有** `(channel,
external_key)` 唯一索引 —— 一个键可以有多条历史会话，只有一条被绑定。

这条代价值得写在这里：谁绕过 :meth:`ConversationLog.open` 直接查
`conversations`，就会看到同一个键的多条行，那是**特性不是脏数据**。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 只给类型用
    from .clock import Clock

__all__ = ["Conversation", "Turn", "ConversationLog", "ROLE_USER", "ROLE_BOT",
           "CHANNEL_LABELS"]

#: 通道的中文名。**只此一份**：`/session list`（飞书/终端）与 Web 的
#: 「我们聊过什么」两处都要写「飞书 / 网页 / 终端」，各写一份就会有一天
#: 一处叫「网页」一处叫「Web」—— 而那不是风格差异，是同一个东西两个名字。
CHANNEL_LABELS = {"feishu": "飞书", "web": "网页", "terminal": "终端"}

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
    #: 归档时间（空串 = 没归档）。**不是 `closed_at`**：那条线还在不在用由
    #: 绑定表回答，这里回答的是「用户不想再看见它」（V1.248 / 〇.10.12）。
    archived_at: str = ""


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
        """拿到这个位置**当前**指着的那条会话；没有就建一条并绑上。**幂等**。

        幂等性由绑定表保证（不是由 `conversations` 的唯一索引 —— 那条在 v41
        去掉了，因为一个键要能有多条历史会话）。`title` 只在**首次**建立时
        写入：它是「这条线是干什么的」的第一印象，后来那句更准的话不该静默
        覆盖它（要改走 :meth:`rename`，显式）。
        """
        bound = self.by_key(channel, external_key)
        if bound is not None:
            return bound
        conv = self._create(channel, external_key, title=title)
        self.bind(channel, external_key, conv.id)
        return conv

    def reopen(self, channel: str, external_key: str, *, title: str = "") -> Conversation:
        """把光标移到一条**新**会话上（`/new` 的服务层动作）。

        旧会话不删、不改：它只是不再被绑定指向。于是「刚才那条还在吗」的
        答案是「在，但不在这个位置了」—— 看历史走 :meth:`list_recent`。
        """
        conv = self._create(channel, external_key, title=title)
        self.bind(channel, external_key, conv.id)
        return conv

    def by_key(self, channel: str, external_key: str) -> Conversation | None:
        """这个位置现在指着哪条会话；没绑过就是 ``None``。

        用它而不是「按 external_key 查 conversations」：后者在一个键有多条
        历史时会返回任意一条，而那个错**不会抛异常**，只会答非所问。
        """
        row = self._conn.execute(
            "SELECT c.id, c.channel, c.external_key, c.title, c.created_at, c.updated_at, c.archived_at"
            " FROM conversation_bindings b"
            " JOIN conversations c ON c.id = b.conversation_id"
            " WHERE b.channel = ? AND b.external_key = ?",
            (channel, external_key),
        ).fetchone()
        return Conversation(*row) if row is not None else None

    def bind(self, channel: str, external_key: str, conversation_id: str) -> None:
        """把某个位置指向某条会话（已有指向就改）。"""
        now = self._clock.now().isoformat(timespec="seconds")
        self._conn.execute(
            "INSERT INTO conversation_bindings"
            " (channel, external_key, conversation_id, updated_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(channel, external_key) DO UPDATE SET"
            " conversation_id = excluded.conversation_id,"
            " updated_at = excluded.updated_at",
            (channel, external_key, conversation_id, now),
        )
        self._conn.commit()

    def bound_ids(self) -> set[str]:
        """此刻**被任何位置指着**的会话 id（V1.243）。

        Web「我们聊过什么」用它画「现在」那个标记。它不是「哪些会话还活着」
        —— 会话没有生死，只有「还指着」与「不指着」（V1.241 去掉了
        `closed_at`，理由见模块 docstring）。
        """
        rows = self._conn.execute(
            "SELECT conversation_id FROM conversation_bindings"
        ).fetchall()
        return {row[0] for row in rows}

    def turn_count(self, conversation_id: str) -> int:
        """这条会话说过几句。列表页只要一个数字，不为此把流水全读出来。"""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM conversation_turns WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def by_id(self, conversation_id: str) -> Conversation | None:
        row = self._conn.execute(
            "SELECT id, channel, external_key, title, created_at, updated_at, archived_at"
            " FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        return Conversation(*row) if row is not None else None

    # -- 守卫：我们发过的根消息 --------------------------------------------- #
    def remember_root(self, message_id: str, conversation_id: str, chat_id: str) -> None:
        """记下「这条消息是我们发的」，以及它属于哪条会话。

        为什么要它（V1.241 / 设计文档 §〇.10.4）：我们每张卡都是
        `reply_in_thread: True` 发出去的，于是**这张卡自己就是一个话题根**。
        用户在卡下面回一句，事件的 `root_id` 正是这张卡的 `message_id` ——
        不认得它，那句话就会被当成「用户新建了一个话题」，落进另一条会话。

        幂等：同一个 `message_id` 重复登记只是覆盖同一行（主键）。
        """
        message_id = (message_id or "").strip()
        if not message_id:
            return
        now = self._clock.now().isoformat(timespec="seconds")
        self._conn.execute(
            "INSERT INTO sent_roots (message_id, conversation_id, chat_id, created_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(message_id) DO UPDATE SET"
            " conversation_id = excluded.conversation_id,"
            " chat_id = excluded.chat_id",
            (message_id, conversation_id, chat_id, now),
        )
        self._conn.commit()

    def owner_of_root(self, message_id: str) -> Conversation | None:
        """这条根消息是我们发的吗？是的话它属于哪条会话。

        返回 `None` 有明确含义：**这是一条用户自己创建的话题**（或者
        我们没登记过的老消息）—— 那时它才算一条新会话。
        """
        message_id = (message_id or "").strip()
        if not message_id:
            return None
        row = self._conn.execute(
            "SELECT c.id, c.channel, c.external_key, c.title, c.created_at, c.updated_at, c.archived_at"
            " FROM sent_roots s JOIN conversations c ON c.id = s.conversation_id"
            " WHERE s.message_id = ?",
            (message_id,),
        ).fetchone()
        return Conversation(*row) if row is not None else None

    def _create(self, channel: str, external_key: str, *, title: str = "") -> Conversation:
        now = self._clock.now().isoformat(timespec="seconds")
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

    def turns_on(
        self, conversation_id: str, day: date, *, limit: int = 400
    ) -> tuple[Turn, ...]:
        """某一天这条线上说过的全部话，**按时间正序**。

        日期按 ``created_at`` 的**前十个字符**比（写入用
        ``timespec="seconds"`` 的本地 ISO，见 :meth:`append`），所以这里是
        「按本地日历日切」，不做 UTC 换算 —— 流水本来就是本地时间记的，
        换到 UTC 反而会把「昨天」切成两半。

        ``limit`` 是保护而不是分页：一天一千句的人也不该让一次提问把整本
        流水读进内存。超出上限时**取最近的**（那才是「说到哪儿」）。
        """
        day_text = day.isoformat()
        rows = self._conn.execute(
            "SELECT seq, conversation_id, role, text, created_at"
            " FROM conversation_turns WHERE conversation_id = ?"
            "   AND substr(created_at, 1, 10) = ?"
            " ORDER BY seq DESC LIMIT ?",
            (conversation_id, day_text, max(1, int(limit))),
        ).fetchall()
        return tuple(Turn(*row) for row in reversed(rows))

    def said_before(
        self, keyword: str, *, days: int = 45, limit: int = 5
    ) -> tuple[Turn, ...]:
        """**我说过哪些带这个词的原话** —— 「上次跟张总说的那件事是什么」（V1.449）。

        与 :meth:`recent` 差在两处：**跨全部会话**读（「上次说的话」不限于
        当前这一条线，换个话题再问也是同一件事），且只取 ``role='user'``
        —— 问她「上次我怎么说的」，答案在自己嘴里，不在她那句回执里。

        ``days`` 是硬边界：本仓的流水会一直长下去，而「上次」在老板嘴里
        从来不是三个月前。窗口之外的**不编、也不假装没有**（调用方把它
        说成「最近 N 天里没有」）。

        按时间倒序返回，``limit`` 取最近的几条：同一件事反复交代过三次时，
        最近那次才是他现在要接的那一句。
        """
        keyword = (keyword or "").strip()
        if not keyword:
            return ()
        since = self._clock.now() - timedelta(days=max(1, int(days)))
        rows = self._conn.execute(
            "SELECT seq, conversation_id, role, text, created_at"
            " FROM conversation_turns"
            " WHERE role = 'user' AND text LIKE ?"
            "   AND created_at >= ?"
            " ORDER BY created_at DESC, seq DESC LIMIT ?",
            (f"%{keyword}%", since.isoformat(timespec="seconds"), max(1, int(limit))),
        ).fetchall()
        return tuple(Turn(*row) for row in rows)

    def list_recent(
        self, *, limit: int = 20, include_archived: bool = False
    ) -> tuple[Conversation, ...]:
        """最近活跃的会话，新的在前 —— 给「我们聊过什么」那一页用。

        ``include_archived`` 默认关：**已归档的不出现在默认视图里**，那正是
        归档的意思。要看它们（为了恢复）显式传 ``True`` —— `/session list all`
        与 Web 的「已归档」折叠区就是这么来的。默认值选 False 而不是 True，
        是因为「忘了传参数」的后果应该是「少看见几条」，不该是「归档按钮
        看起来没生效」。

        次级排序用 ``rowid``：``updated_at`` 只到秒，而同一秒里建两条会话
        完全正常（测试里天天发生）。不加这一级，两条并列的先后由 SQLite
        自己决定 —— 于是「最新的那条在最上面」这句话时真时假，而它不报错。
        """
        where = "" if include_archived else " WHERE archived_at = ''"
        rows = self._conn.execute(
            "SELECT id, channel, external_key, title, created_at, updated_at,"
            " archived_at FROM conversations"
            f"{where} ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return tuple(Conversation(*row) for row in rows)

    # -- 归档（V1.248 / 〇.10.12）-------------------------------------------- #
    def archive(self, conversation_id: str) -> None:
        """把一条线收进抽屉。**不删任何东西**（流水、绑定、状态都在）。

        三个刻意的决定：

        * **不动 `updated_at`**。归档是「收起来」，不是「又聊了一句」；
          跟着动的话它就跳回列表最上面，正好和用户的意图相反。
        * **不动绑定**。「这个位置指着谁」与「用户还想不想看它」是两件事；
          由调用方（`/session archive`）判断要不要先换条线，因为那需要
          位置信息，只有 `Repl` 有。
        * **幂等**。已经归档的不改时间戳 —— 重复归档不该刷新「什么时候
          收起来的」。
        """
        now = self._clock.now().isoformat(timespec="seconds")
        self._conn.execute(
            "UPDATE conversations SET archived_at = ?"
            " WHERE id = ? AND archived_at = ''",
            (now, conversation_id),
        )
        self._conn.commit()

    def unarchive(self, conversation_id: str) -> None:
        """从抽屉里拿出来。时间戳清空 —— 「归档于何时」没有留档价值，
        而留着它会让「现在到底收没收」出现两个答案。"""
        self._conn.execute(
            "UPDATE conversations SET archived_at = '' WHERE id = ?",
            (conversation_id,),
        )
        self._conn.commit()

    # -- 删除（V1.249 / 〇.10.13）-------------------------------------------- #
    def bound_locations(self, conversation_id: str) -> tuple[tuple[str, str], ...]:
        """哪些位置正指着这条线。删除前的闸门要它（绑定删了就没法撤销）。"""
        rows = self._conn.execute(
            "SELECT channel, external_key FROM conversation_bindings"
            " WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()
        return tuple((row[0], row[1]) for row in rows)

    def purge_preview(self, conversation_id: str) -> tuple[int, int]:
        """会删掉什么：``(几句流水, 几条根消息登记)``。

        先说清楚再动手 —— 删除是本仓唯一撤不回来的动作（〇.9.3），
        而「删掉 37 句」与「删掉一条空会话」在按钮上长得一模一样。
        """
        roots = self._conn.execute(
            "SELECT COUNT(*) FROM sent_roots WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        return self.turn_count(conversation_id), int(roots[0]) if roots else 0

    def purge(self, conversation_id: str) -> int:
        """**真删**这条线，返回删掉几句。不可撤销 —— 调用方负责先预览、再确认。

        删的是「这条线的一切」：

        * `conversation_turns` / `conversation_bindings` / `sent_roots` 三张表
          都声明了 ``ON DELETE CASCADE``（v40 / v41），随主行一起走；
        * `repl_state` / `plan_sessions` **没有**外键（它们的键是会话 id 字符串），
          所以显式删 —— 不删会留下永远匹配不到的孤儿行，而「孤儿行」这种账
          本仓在状态文件上吃过亏。

        **调用方必须先确认没有位置指着它**（:meth:`bound_locations`）。这里不
        用「顺手把绑定删掉」来兜底：绑定是「这个位置接着哪条线」，删绑定等于
        悄悄改了一个身份；而删除不可撤销，那一步必须由人显式做（先切走）。
        """
        turns, _roots = self.purge_preview(conversation_id)
        self._conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        self._conn.execute("DELETE FROM repl_state WHERE session_key = ?", (conversation_id,))
        self._conn.execute(
            "DELETE FROM plan_sessions WHERE session_key = ?", (conversation_id,)
        )
        self._conn.commit()
        return turns