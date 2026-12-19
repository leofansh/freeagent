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
import logging

log = logging.getLogger(__name__)

__all__ = [
    "REPL_STATE_TTL_SECONDS",
    "ReplState",
    "ReplStateStore",
    "recall_items",
    "recall_named",
    "remember_items",
]

#: 待答状态的存活时间。半天足够「说一句、忙完再回来答」，再长就是另一件事。
REPL_STATE_TTL_SECONDS = 12 * 3600


def _pack(last_items: tuple[str, ...], named_items: tuple[str, ...]) -> str:
    """两列指代合存一段 JSON（V1.351）。

    **没有加列**：`last_items` 本来就是一列 JSON，加一个 ``named`` 键比
    v56 迁移便宜得多，而老行（一个裸数组）读的时候照样认得出来 ——
    数据格式的兼容写在 :func:`_unpack` 一处，比两套读写路径安全。
    """
    if not named_items:
        return json.dumps(list(last_items), ensure_ascii=False)
    return json.dumps(
        {"last": list(last_items), "named": list(named_items)}, ensure_ascii=False
    )


def _unpack(raw: object) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """读回 ``(last, named)``；认不出的形状一律当空 —— 不抛。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return (), ()
    if isinstance(raw, list):
        return tuple(str(x) for x in raw), ()
    if isinstance(raw, dict):
        last = raw.get("last") or []
        named = raw.get("named") or []
        if isinstance(last, list) and isinstance(named, list):
            return (
                tuple(str(x) for x in last),
                tuple(str(x) for x in named),
            )
    return (), ()


class ReplState:
    """一条会话的待答状态快照。不可变。"""

    __slots__ = ("session_key", "pending_text", "pending_kind", "last_items",
                 "named_items", "updated_at")

    def __init__(
        self,
        session_key: str,
        pending_text: str,
        pending_kind: str,
        last_items: tuple[str, ...],
        updated_at: str,
        named_items: tuple[str, ...] = (),
    ) -> None:
        self.session_key = session_key
        self.pending_text = pending_text
        self.pending_kind = pending_kind
        self.last_items = last_items
        #: 最近**真正提到过**的事（V1.351）：空屏不清它，因为「话还在」。
        self.named_items = named_items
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
        named_items: tuple[str, ...] = (),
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
                _pack(tuple(last_items), tuple(named_items)),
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
        except (TypeError, ValueError) as exc:
            log.warning("【load】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            return None
        now = now or datetime.datetime.now()
        if (now - updated).total_seconds() > REPL_STATE_TTL_SECONDS:
            return None
        try:
            last, named = _unpack(row["last_items"])
        except (TypeError, ValueError) as exc:
            log.warning("【load】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            return None
        return ReplState(
            row["session_key"],
            row["pending_text"] or "",
            row["pending_kind"] or "",
            last,
            row["updated_at"],
            named_items=named,
        )

    def touch_items(
        self,
        session_key: str,
        last_items: tuple[str, ...],
        named_items: tuple[str, ...] | None = None,
        now: datetime.datetime | None = None,
    ) -> None:
        """只改「指代」这一列，**保留在等的追问**（V1.331）。

        为什么不能直接用 :meth:`save`：``save`` 是整行覆盖，Web 那条路每说
        一句话都会调它 —— 而 Web 上同一条线里还可能有 Repl 留下的 ``pending``
        （「这句归哪条脉络？」）。用 ``save`` 就会把那个悬念清掉，症状是
        「在网页上点了一下别的，回来答那句归属就被记成新事务」。
        """
        stamp = (now or datetime.datetime.now()).isoformat(timespec="seconds")
        if named_items is None:
            # 空屏**不清**「最近提到过的事」（V1.351）：用户问完一句今天
            # 没排事的话，再说「刚才那个改到周五」，话还在，落点也该在。
            row = self._conn.execute(
                "SELECT last_items FROM repl_state WHERE session_key = ?",
                (session_key,),
            ).fetchone()
            _, kept = _unpack(row["last_items"] if row is not None else "[]")
            named_items = tuple(last_items) or kept
        self._conn.execute(
            "INSERT INTO repl_state "
            "(session_key, pending_text, pending_kind, last_items, updated_at) "
            "VALUES (?, '', '', ?, ?) "
            "ON CONFLICT(session_key) DO UPDATE SET "
            "last_items=excluded.last_items, "
            "updated_at=excluded.updated_at",
            (
                session_key,
                _pack(tuple(last_items), tuple(named_items)),
                stamp,
            ),
        )
        self._conn.commit()

    # V1.251 删掉了 `drop(session_key)`：它从 v42 起就没有调用者（docstring
    # 自己写着「留给『这条线彻底不要了』的将来动作」），而那个将来动作
    # V1.249 已经落地 —— `ConversationLog.purge()` 用一条 DELETE 把
    # repl_state / plan_sessions / conversations 一起清掉。
    # 留着它等于留第二个写入口：哪天有人顺手调它，盘上那条线的状态会**先**
    # 消失而会话还在，症状是「切回来接不上」。一条没有调用者的方法不是资产，
    # 是一句会被人读成「这里该这么删」的谎言。

# --------------------------------------------------------------------------- #
# 「这条线上的指代」—— 给不走 Repl 的入口用（V1.331）
# --------------------------------------------------------------------------- #
def _alive_task_ids(app) -> set[str] | None:
    """库里现存事务 id 集合；读不到返回 ``None``（调用方据此不过滤）。"""
    repo = getattr(app, "tasks", None)
    if repo is None:
        return None
    try:
        return {t.id for t in repo.list_all()}
    except Exception as exc:  # noqa: BLE001 - 读不到就别瞎剔
        log.warning("【_alive_task_ids】读现存事务失败，本轮不过滤悬空指代：%s",
                    type(exc).__name__, exc_info=True)
        return None


def _drop_orphans(app, ids: tuple[str, ...]) -> tuple[str, ...]:
    """剔除指向已删除事务的悬空 id；DONE/DROPPED 仍算存在（指代它合理）。

    事务被删后旧指代残留在 repl_state 里，会把记事/视图整句顶崩
    （V1.515 实测）。读回时清掉，脏状态不会跟着一轮轮累积。
    """
    alive = _alive_task_ids(app)
    if alive is None:
        return tuple(ids)
    return tuple(i for i in ids if i in alive)


def recall_items(app, channel: str, external_key: str) -> tuple[str, ...]:
    """读回这个位置上一轮给了哪些事务 id。读不到 / 过期 / 没绑会话 → 空。

    Web 那条自然语言路此前把指代**交给客户端回传** ``last_items``：刷新页面、
    换设备、旧前端都会丢，症状是「第二个」掉回兜底追问。落盘后它就与
    Repl 那条路读同一行 —— 一条线两个使用者，这才是 2.6 要的东西。
    """
    log = getattr(app, "conversations", None)
    if log is None:
        return ()
    try:
        bound = log.by_key(channel, external_key)
        if bound is None:
            return ()
        saved = ReplStateStore(app.conn).load(bound.id)
    except Exception:  # noqa: BLE001 - 读不回就当没在指代
        return ()
    return _drop_orphans(app, saved.last_items) if saved is not None else ()


def recall_named(app, channel: str, external_key: str) -> tuple[str, ...]:
    """读回「最近真正提到过的事」（V1.351）；读不到 → 空。

    与 :func:`recall_items` 的区别只有一条：**空屏不清它**。问一句「今天
    该做什么」（今天没排事）之后再说「刚才那个改到周五」，屏幕空了，话
    还在 —— 上一轮那份 id 正是「刚才」的落点。
    """
    log = getattr(app, "conversations", None)
    if log is None:
        return ()
    try:
        bound = log.by_key(channel, external_key)
        if bound is None:
            return ()
        saved = ReplStateStore(app.conn).load(bound.id)
    except Exception:  # noqa: BLE001 - 读不回就当没提到过
        return ()
    return _drop_orphans(app, saved.named_items) if saved is not None else ()


def remember_items(
    app, channel: str, external_key: str, items: tuple[str, ...] | list[str]
) -> None:
    """把这一轮的事务 id 记到这条线上。**只改指代，不动在等的追问**。

    「最近提到过的事」由 :meth:`ReplStateStore.touch_items` 自己维护：
    这一轮有 id 就更新它，没有就留着上一份（V1.351）—— 所以空屏之后
    「刚才那个」仍指得到东西。

    失败静默：存不上退化成「下一句指代掉回兜底」，那本来就是这条路
    在 V1.331 之前的上限 —— 为存状态报错，会让用户以为自己的话丢了。
    """
    store = getattr(app, "conversations", None)
    if store is None:
        return
    try:
        with app.lock:
            conv = store.open(channel, external_key)
            ReplStateStore(app.conn).touch_items(conv.id, tuple(items))
    except Exception as exc:  # noqa: BLE001 - 见 docstring
        # 这里原先是 ``log = getattr(app, "conversations", None)``，except 里
        # 再 ``log.warning(...)`` —— 局部名把模块 logger 遮蔽了，于是「存不上」
        # 这条路上抛的是 ``AttributeError``：**答好的那句话变 500，真正的
        # 异常被它自己盖住**（与 ``web/endpoints_chat._remember_turn`` 同型，
        # V1.406 修了那处，这处漏了 —— V1.411 补上）。
        log.warning("【remember_items】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        return
