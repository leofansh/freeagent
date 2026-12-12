"""给模型调用组装的近期上下文快照（Harness 第一层：Context）。

## 这一层做什么

把这条线**最近说了什么、当前在等什么**，按 token 预算剪裁成一段可回喂模型的文本，
让模型接得住「它」「第二个」「这个」「那事」这类指代与省略。

## 刻意不做什么

- **不判断意图、不写库、不补事实**：模型只拿这段上下文理解指代；能不能落库、
  归属哪条、越没越界，仍由规则闸门守（误记 = 0 的硬闸不因上下文加厚而放宽）。
- **不灌全量历史**：上下文有限且昂贵，只取最近几轮、单句裁剪；再多上下文会腐烂、也烧 token。
- **不把账本角色名喂成指令**：流水里的称呼只作为对话内容复述，不当作系统指令。

## 来源

会话账本 :class:`~freeagent.services.conversation_log.ConversationLog` 是只读来源；
本模块只 duck-type 它的 ``by_key`` / ``recent``，不 import storage 或 domain。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

__all__ = [
    "ContextItem",
    "ContextTurn",
    "ContextSnapshot",
    "MAX_TURNS",
    "TURN_CHARS",
    "assemble_context",
    "build_snapshot",
    "core_memory_text",
    "render_context",
    "resolve_items",
]

#: 最近带几句进上下文。一问一答两句，6 句 ≈ 3 轮；再多上下文会腐烂、也烧 token。
MAX_TURNS = 6

#: 单句裁剪到多少字。流水本身已截到 4000，这里再压成模型可消化的短句。
TURN_CHARS = 120


@dataclass(frozen=True, slots=True)
class ContextTurn:
    """一轮对话里的一句话。

    :param role: ``"user"`` / ``"bot"``（账本原角色，不翻译）
    :param text: 已裁剪到 :data:`TURN_CHARS` 内的短句
    """

    role: str
    text: str


@dataclass(frozen=True, slots=True)
class ContextItem:
    """上一轮答复引用到的一条事务（``id`` + 短标题 + 归属角色）。

    用来让模型接住「第二个」「那个会议」这类指代：它知道上一条在说什么事，
    而不是只看到一串 id。标题已裁剪到 :data:`TURN_CHARS` 内。

    ``role_ids`` 是这条事务归属的角色：汇总起来回喂给记忆层，把 global
    之外的角色约定一起召回。空元组 = 这条事务没挂角色。
    """

    id: str
    title: str
    role_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContextSnapshot:
    """一条线的近期上下文快照。空快照表示「没读到可带的上下文」。"""

    turns: tuple[ContextTurn, ...] = ()
    #: 这条线当前待归属的事（等角色答案的记事原句 / 待定点）。调用方按需填入。
    pending: str = ""
    #: 相关 core 记忆文本（global 作用域，按当前句相关度选）。调用方从
    #: memory 服务取出后传入；本模块不碰存储。空串 = 没带记忆。
    memory: str = ""
    #: 上一轮答复引用到的事务（id + 标题），按答复顺序。空 = 上一轮没引用事务。
    items: tuple[ContextItem, ...] = ()
    #: 对面是谁（principal 归一后的称呼）。空串 = 没认出来 / 无身份表，
    #: 不编名字；模型据此贴合口吻，了解不足就走通用秘书口吻。
    speaker: str = ""

    @property
    def empty(self) -> bool:
        return (
            not self.turns
            and not self.pending
            and not self.memory
            and not self.items
            and not self.speaker
        )


class ConversationLogLike(Protocol):
    """账本 duck-type：只认组装快照用到的两个读方法。"""

    def by_key(self, channel: str, external_key: str) -> object | None: ...

    def recent(self, conversation_id: str, *, limit: int = ...) -> tuple[object, ...]: ...


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def build_snapshot(
    log: ConversationLogLike | None,
    *,
    channel: str,
    external_key: str,
    pending: str = "",
    memory: str = "",
    items: Sequence[ContextItem] = (),
    speaker: str = "",
    max_turns: int = MAX_TURNS,
    turn_chars: int = TURN_CHARS,
) -> ContextSnapshot:
    """从会话账本取最近几轮，剪裁成快照。

    读不到账本 / 没绑过会话 / 空流水 → **空快照**（门面不为读数失败陪葬）；
    ``pending`` / ``memory`` / ``items`` / ``speaker`` 即使空也原样保留，渲染时自行判断。
    """
    items_tuple = tuple(items)
    if log is None:
        return ContextSnapshot(memory=memory, items=items_tuple, speaker=speaker)
    conv = log.by_key(channel, external_key)
    if conv is None:
        return ContextSnapshot(
            pending=pending, memory=memory, items=items_tuple, speaker=speaker
        )
    conv_id = getattr(conv, "id", None)
    if not conv_id:
        return ContextSnapshot(
            pending=pending, memory=memory, items=items_tuple, speaker=speaker
        )
    turns_raw = log.recent(conv_id, limit=max(1, int(max_turns)))
    turns: list[ContextTurn] = []
    for t in turns_raw:
        role = str(getattr(t, "role", ""))
        text = _clip(getattr(t, "text", ""), turn_chars)
        if not text:
            continue
        turns.append(ContextTurn(role=role, text=text))
    return ContextSnapshot(
        turns=tuple(turns), pending=pending, memory=memory,
        items=items_tuple, speaker=speaker,
    )


def resolve_items(
    tasks: Any | None, item_ids: Sequence[str]
) -> tuple[ContextItem, ...]:
    """按上一轮引用的事务 id 取短标题，拼成 :class:`ContextItem` 序列。

    只 duck-type 一个 ``get(task_id)`` 方法，不 import 服务层；读不到（已删 /
    找不到）就**跳过**那条，不抛、不编标题。空 ids / 没装 tasks 返回空序列。
    """
    if tasks is None or not item_ids:
        return ()
    items: list[ContextItem] = []
    seen: set[str] = set()
    for raw in item_ids:
        item_id = str(raw or "").strip()
        if not item_id or item_id in seen:
            continue
        try:
            task = tasks.get(item_id)
        except Exception:  # noqa: BLE001 - 读不到就跳过，不为指代缺一条整段上下文
            continue
        title = _clip(getattr(task, "title", ""), TURN_CHARS)
        if not title:
            continue
        role_ids = _clean_role_ids(getattr(task, "role_ids", ()))
        seen.add(item_id)
        items.append(ContextItem(id=item_id, title=title, role_ids=role_ids))
    return tuple(items)


def _clean_role_ids(raw: Any) -> tuple[str, ...]:
    """归一化角色 id：去空串、保序去重；不是序列就退化成空。"""
    if not raw:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for rid in raw:
        rid = str(rid or "").strip()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        out.append(rid)
    return tuple(out)


def core_memory_text(
    memory: Any | None,
    query: str,
    *,
    consumer: str,
    role_ids: Sequence[str] = (),
) -> str:
    """从 memory 服务取 global + 角色作用域的 core 记忆文本；没装 / 空记忆返回空串。

    只 duck-type 一个 ``core_block(consumer=, query=, role_ids=)`` 方法，不 import
    存储层。``role_ids`` 汇总自上一轮引用事务的归属角色，把角色约定一并召回；
    记忆自带「可能过期，以当前为准」定性，这里原样返回，不另拼。
    """
    if memory is None:
        return ""
    block = memory.core_block(
        consumer=consumer, query=query, role_ids=_clean_role_ids(role_ids)
    )
    return getattr(block, "text", "") or ""


def resolve_speaker(app: Any, alias: str) -> str:
    """把一张脸归一成对面上的称呼；认不出 / 无身份表 / 异常一律返回空串。

    只 duck-type 一个 ``resolve(alias) -> user`` 方法（``user.display_name``），
    不 import principal 层。空串表示「没认出来」——**不编名字**，模型据此走
    通用秘书口吻，不装作很熟。
    """
    alias = (alias or "").strip()
    if not alias:
        return ""
    principal = getattr(app, "principal", None)
    if principal is None:
        return ""
    resolve = getattr(principal, "resolve", None)
    if resolve is None:
        return ""
    try:
        user = resolve(alias)
    except Exception:  # noqa: BLE001 - 认不出人只是少一段身份注解
        return ""
    if user is None:
        return ""
    name = str(getattr(user, "display_name", "") or "").strip()
    return name


def assemble_context(
    app: Any,
    *,
    channel: str,
    external_key: str,
    query: str,
    item_ids: Sequence[str] = (),
    pending: str = "",
    consumer: str = "repl",
    principal_alias: str = "",
) -> str:
    """高层组装：从 ``app`` 取账本 / 记忆 / 上一轮事务标题 / 对面是谁，拼成上下文文本。

    Repl 与 Web 共用同一段组装，避免两边各写一份取数口径。各来源读不到
    （账本 / 记忆 / tasks / 身份未启用）就退化成空，门面不为读数失败陪葬；上下文
    只改善听懂，不改写库闸门。

    ``principal_alias`` 形如 ``feishu:ou_xxx``：交给身份表归一成对面对称呼；
    没登记就不带身份行，不猜名字。
    """
    items = resolve_items(getattr(app, "tasks", None), item_ids)
    # 汇总上一轮引用事务的归属角色，随记忆一起召回角色约定；去重保序。
    role_ids = _clean_role_ids(
        rid for item in items for rid in item.role_ids
    )
    memory_text = core_memory_text(
        getattr(app, "memory", None), query,
        consumer=consumer, role_ids=role_ids,
    )
    speaker = resolve_speaker(app, principal_alias)
    return render_context(
        build_snapshot(
            getattr(app, "conversations", None),
            channel=channel,
            external_key=external_key,
            pending=pending,
            memory=memory_text,
            items=items,
            speaker=speaker,
        )
    )


def render_context(snapshot: ContextSnapshot) -> str:
    """把快照拼成给模型的补充上下文文本；空快照返回空串。

    只复述流水里说过的话，不补模型不知道的事实；说话人用「我 / 助手」，
    不把账本角色名原样塞进提示。
    """
    if snapshot.empty:
        return ""
    lines: list[str] = []
    if snapshot.speaker:
        # 先认清对面是谁，再谈口吻；称呼只作身份锚点，不当指令。
        lines.append(f"（对方：{snapshot.speaker}）")
    if snapshot.memory.strip():
        # core_block 自带「可能过期，以当前为准」定性，这里只原样带出。
        lines.append(snapshot.memory.strip())
    if snapshot.pending:
        lines.append(f"（还有一条待归属的事：{snapshot.pending}）")
    if snapshot.items:
        lines.append("（上一条提到的事：）")
        for item in snapshot.items:
            lines.append(f"· {item.title}")
    for t in snapshot.turns:
        who = "我" if t.role == "user" else "助手"
        lines.append(f"{who}：{t.text}")
    return "近期对话：\n" + "\n".join(lines)
