"""给模型调用组装的近期上下文快照（Harness 第一层：Context）。

## 这一层做什么

把这条线**最近说了什么、当前在等什么**，按 token 预算剪裁成一段可回喂模型的文本，
让模型接得住「它」「第二个」「这个」「那事」这类指代与省略。

## 预算与裁剪（V1.282）

上下文是**有限且昂贵**的资源，所以整段快照还有一道总预算 :data:`CONTEXT_BUDGET`：
单句裁剪只压得住一句话，压不住「六句都长 + 记忆也长」。超预算时按
**代价从小到大**的顺序裁，并且**必须留下痕迹**（:class:`Trim` + :func:`context_digest`）：

1. 先丢**最旧的对话句**（离现在最远、最可能已经过期）；
2. 再丢**最旧的事务引用**（指代多半指向最近那一两条）；
3. 再**截断记忆**（只保留前半段并注明截断）；
4. 最后才截**待答原句** —— 它是这一步要动手的依据，能不裁就不裁；
5. **身份称呼永不裁**（几十个字，砍掉只会让模型乱喊人）。

裁剪结果记在 :attr:`ContextSnapshot.trim` 上：丢了几句、截了哪段、裁前裁后各多少字。
「不知道模型看到了什么」是这类问题最难查的地方，所以宁可多记一行。

## 刻意不做什么

- **不判断意图、不写库、不补事实**：模型只拿这段上下文理解指代；能不能落库、
  归属哪条、越没越界，仍由规则闸门守（误记 = 0 的硬闸不因上下文加厚而放宽）。
- **不灌全量历史**：上下文有限且昂贵，只取最近几轮、单句裁剪；再多上下文会腐烂、也烧 token。
- **不把账本角色名喂成指令**：流水里的称呼只作为对话内容复述，不当作系统指令。
- **不按 token 计**：预算单位是**字符**。中文一字符≈一到两个 token，按字符算偏保守；
  真要精确 token 得把分词器搬进来，那是另一个量级的事，本轮不做，也不假装做到了。

## 来源

会话账本 :class:`~freeagent.services.conversation_log.ConversationLog` 是只读来源；
本模块只 duck-type 它的 ``by_key`` / ``recent``，不 import storage 或 domain。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Protocol, Sequence

log = logging.getLogger(__name__)

__all__ = [
    "CONTEXT_BUDGET",
    "ContextItem",
    "ContextTurn",
    "ContextSnapshot",
    "MAX_TURNS",
    "MIN_MEMORY",
    "TURN_CHARS",
    "Trim",
    "assemble_context",
    "assemble_snapshot",
    "build_snapshot",
    "context_digest",
    "core_memory_text",
    "memory_text",
    "fit_budget",
    "render_context",
    "resolve_items",
    "snapshot_weight",
    "turns_text",
]

#: 最近带几句进上下文。一问一答两句，6 句 ≈ 3 轮；再多上下文会腐烂、也烧 token。
MAX_TURNS = 6

#: 单句裁剪到多少字。流水本身已截到 4000，这里再压成模型可消化的短句。
TURN_CHARS = 120

#: 整段快照的**总预算**（字符，非 token）。口径：6 句 × 120 字（720）+ 记忆 800
#: + 事务标题与待答 ≈ 2000 —— 正常对话**几乎不触发**；它守的是「记忆很长、
#: 事务很多」那种把窗口塞满的极端情形。定太小会让每轮都裁，等于把上下文削平。
CONTEXT_BUDGET = 2000

#: 记忆截断后至少留这么多字才值得截。再短就只剩半句，不如整段不带 ——
#: 半截记忆比没有记忆更糟：模型会照着半句编。
MIN_MEMORY = 120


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
class Trim:
    """这一段上下文为挤进预算被裁掉了什么。

    「裁掉了什么」必须能回答，否则真机上「它怎么没接住上一句」永远说不清：
    是模型不行，还是那句话压根没送进去。

    :param dropped_turns: 丢掉的最旧对话句数
    :param dropped_items: 丢掉的最旧事务引用条数
    :param memory_clipped: 记忆是否被截断（整段丢弃也算）
    :param pending_clipped: 待答原句是否被截断
    :param chars: 裁剪后总字符数
    :param limit: 预算上限（字符）
    """

    dropped_turns: int = 0
    dropped_items: int = 0
    memory_clipped: bool = False
    pending_clipped: bool = False
    chars: int = 0
    limit: int = 0

    @property
    def any(self) -> bool:
        return bool(
            self.dropped_turns
            or self.dropped_items
            or self.memory_clipped
            or self.pending_clipped
        )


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
    #: 现在在等什么（焦点的人话注解）。空串 = 空闲，不带这一行。
    #:
    #: 状态决定「这句话该怎么理解」：同一句「工作」在等归属答复时是一个答案，
    #: 空闲时是一条新事务。**先给状态、再给内容**，否则模型只能从流水里倒推。
    focus: str = ""
    #: 挤预算留下的裁剪痕迹；``None`` = 没读过预算 / 没裁剪。
    trim: Trim | None = None

    @property
    def empty(self) -> bool:
        return (
            not self.turns
            and not self.pending
            and not self.memory
            and not self.items
            and not self.speaker
            and not self.focus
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


def snapshot_weight(snapshot: ContextSnapshot) -> int:
    """这段上下文按字符算多重（预算口径，与实际送进模型的文本同源）。

    只数**真会进提示的字**：身份行、记忆、待答、事务标题、对话句。
    标题与句子上挂的「· 」「我：」这类骨架字不计 —— 它们数量固定、量级可忽略，
    但把它们算进去会让预算随条目数漂移，测试也不好钉。
    """
    total = len(snapshot.speaker) + len(snapshot.pending) + len(snapshot.memory)
    total += len(snapshot.focus)
    total += sum(len(item.title) for item in snapshot.items)
    total += sum(len(turn.text) for turn in snapshot.turns)
    return total


def fit_budget(
    snapshot: ContextSnapshot, *, limit: int = CONTEXT_BUDGET
) -> ContextSnapshot:
    """把快照压进总预算，按代价从小到大裁，结果记在 :attr:`ContextSnapshot.trim`。

    顺序固定，不做「按分数挑」那种聪明事：**离现在越远越先丢**是能解释的规则，
    按分数挑则需要一个说不清的分数，而且同样的输入可能裁出不同的结果。
    身份称呼永不裁；待答原句最后才裁。``limit <= 0`` 视为不设预算，原样返回。
    """
    if limit <= 0 or snapshot_weight(snapshot) <= limit:
        if limit <= 0:
            return snapshot
        # 没裁也记一笔：预算多少、实际用多少，是「这轮上下文有多重」的唯一出处。
        return replace(
            snapshot, trim=Trim(chars=snapshot_weight(snapshot), limit=limit)
        )

    turns = list(snapshot.turns)
    items = list(snapshot.items)
    memory = snapshot.memory
    pending = snapshot.pending
    speaker = snapshot.speaker
    # 焦点与身份同属「不可裁」：状态决定这句话怎么理解，裁掉它比裁掉一句旧话
    # 后果大得多（旧话丢了只是少点线索，状态丢了会把答案记成新事务）。
    focus = snapshot.focus
    dropped_turns = dropped_items = 0
    memory_clipped = pending_clipped = False

    def weight() -> int:
        return (
            len(speaker)
            + len(focus)
            + len(pending)
            + len(memory)
            + sum(len(i.title) for i in items)
            + sum(len(t.text) for t in turns)
        )

    # ① 最旧的对话句先走。
    while turns and weight() > limit:
        turns.pop(0)
        dropped_turns += 1

    # ② 再丢最旧的事务引用 —— 指代多半指着最近那一两条。
    while items and weight() > limit:
        items.pop(0)
        dropped_items += 1

    # ③ 记忆截断；剩下的不够 :data:`MIN_MEMORY` 就整段不带（半截记忆会被当成事实）。
    if weight() > limit and memory.strip():
        over = weight() - limit
        keep = len(memory) - over - 1
        if keep >= MIN_MEMORY:
            memory = memory[:keep] + "…"
        else:
            memory = ""
        memory_clipped = True

    # ④ 待答原句是这一步要动手的依据，最后才截。
    if weight() > limit and pending:
        over = weight() - limit
        keep = max(0, len(pending) - over - 1)
        pending = (pending[:keep] + "…") if keep > 0 else ""
        pending_clipped = True

    trimmed = ContextSnapshot(
        turns=tuple(turns),
        pending=pending,
        memory=memory,
        items=tuple(items),
        speaker=speaker,
        focus=focus,
    )
    return replace(
        trimmed,
        trim=Trim(
            dropped_turns=dropped_turns,
            dropped_items=dropped_items,
            memory_clipped=memory_clipped,
            pending_clipped=pending_clipped,
            chars=snapshot_weight(trimmed),
            limit=limit,
        ),
    )


def context_digest(snapshot: ContextSnapshot) -> str:
    """一句话说清「这轮带了什么、裁了什么」；空快照返回空串。

    给人看的，也给日志看：真机上「它没接住上一句」时先看这行，
    能立刻分出「没带进去」和「带进去了但模型没用好」。
    """
    if snapshot.empty:
        return ""
    trim = snapshot.trim
    chars = trim.chars if trim is not None else snapshot_weight(snapshot)
    limit = trim.limit if trim is not None else 0
    head = (
        f"上下文：{len(snapshot.turns)} 句对话 / {len(snapshot.items)} 条事务"
        f" / 记忆 {len(snapshot.memory)} 字，共 {chars}"
        + (f"/{limit} 字" if limit else "字")
    )
    if trim is None:
        return head + "（未裁剪）"
    if not trim.any:
        return head + "（未裁剪）"
    cuts: list[str] = []
    if trim.dropped_turns:
        cuts.append(f"裁掉 {trim.dropped_turns} 句旧对话")
    if trim.dropped_items:
        cuts.append(f"裁掉 {trim.dropped_items} 条事务")
    if trim.memory_clipped:
        cuts.append("记忆截断")
    if trim.pending_clipped:
        cuts.append("待答原句截断")
    return head + "（" + "、".join(cuts) + "）"


def build_snapshot(
    log: ConversationLogLike | None,
    *,
    channel: str,
    external_key: str,
    pending: str = "",
    memory: str = "",
    items: Sequence[ContextItem] = (),
    speaker: str = "",
    focus: str = "",
    max_turns: int = MAX_TURNS,
    turn_chars: int = TURN_CHARS,
) -> ContextSnapshot:
    """从会话账本取最近几轮，剪裁成快照。

    读不到账本 / 没绑过会话 / 空流水 → **空快照**（门面不为读数失败陪葬）；
    ``pending`` / ``memory`` / ``items`` / ``speaker`` / ``focus`` 即使空也原样保留，
    渲染时自行判断。
    """
    items_tuple = tuple(items)
    if log is None:
        return ContextSnapshot(
            memory=memory, items=items_tuple, speaker=speaker, focus=focus
        )
    conv = log.by_key(channel, external_key)
    if conv is None:
        return ContextSnapshot(
            pending=pending, memory=memory, items=items_tuple,
            speaker=speaker, focus=focus,
        )
    conv_id = getattr(conv, "id", None)
    if not conv_id:
        return ContextSnapshot(
            pending=pending, memory=memory, items=items_tuple,
            speaker=speaker, focus=focus,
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
        items=items_tuple, speaker=speaker, focus=focus,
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
        except Exception as exc:  # noqa: BLE001 - 读不到就跳过，不为指代缺一条整段上下文
            log.warning("【resolve_items】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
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


def _core_block(
    memory: Any | None,
    query: str,
    *,
    consumer: str,
    role_ids: Sequence[str] = (),
) -> Any | None:
    """取常驻层块（拿不到就 ``None``）。**两处共用一次调用**。

    为什么要拆出这一步：``core_block`` 每次都会写一行注入留痕，若
    :func:`core_memory_text` 与 :func:`memory_text` 各调一次，同一次组装
    就会记两次「被注入」—— 而那个数字正是「这条记忆还有没有人用」的依据。
    """
    if memory is None:
        return None
    fn = getattr(memory, "core_block", None)
    if fn is None:
        return None
    return fn(consumer=consumer, query=query, role_ids=_clean_role_ids(role_ids))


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

    :func:`memory_text` 起，上下文组装改走两层版；这个入口仍给只取常驻层的
    调用点（``/ask`` 等）保留，行为不变。
    """
    block = _core_block(memory, query, consumer=consumer, role_ids=role_ids)
    return getattr(block, "text", "") or ""


def memory_text(
    memory: Any | None,
    query: str,
    *,
    consumer: str,
    role_ids: Sequence[str] = (),
) -> str:
    """常驻层 + 按需层两段记忆（V1.287）；没装 / 空记忆返回空串。

    分层就两段，判据是「这条是怎么被想起来的」：

    - **常驻层**（``core_block``）：每次都要带上的偏好 / 约定 / 目标，预算 12 条；
    - **按需层**（``recall_block``）：常驻窗口挤掉了、但与**当前这句**相关的那几条，
      预算 4 条，且**排除常驻层已经带上的**。

    为什么值得分：常驻层是按相关度选的小窗口，题目一多，排在后面的相关条目就
    出局 —— 此前它们只体现在一句「还有 M 条未注入」上，助手看不见。第二层补的
    正是这个缺口。

    两段都用 duck-type（缺哪个方法就不带哪层）：测试替身与旧调用点的行为不变。
    """
    if memory is None:
        return ""
    ids = _clean_role_ids(role_ids)
    # **只调一次**：core_block 每次都会写一行注入留痕，调两次就等于把同一次
    # 组装记成两次「被注入」，而那个数字正是「这条记忆还有没有人用」的依据。
    block = _core_block(memory, query, consumer=consumer, role_ids=ids)
    core = getattr(block, "text", "") or ""
    taken = tuple(getattr(block, "ids", ()) or ())
    recall_fn = getattr(memory, "recall_block", None)
    extra = ""
    if recall_fn is not None:
        try:
            more = recall_fn(
                query=query, role_ids=ids, exclude_ids=taken, consumer=consumer
            )
            extra = getattr(more, "text", "") or ""
        except Exception as exc:  # noqa: BLE001 - 第二层失败只少一段「想起」，不拖垮上下文
            log.warning("【memory_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            extra = ""
    parts = [p for p in (core, extra) if p]
    return "\n".join(parts)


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


def assemble_snapshot(
    app: Any,
    *,
    channel: str,
    external_key: str,
    query: str,
    item_ids: Sequence[str] = (),
    pending: str = "",
    consumer: str = "repl",
    principal_alias: str = "",
    focus: str = "",
    budget: int = CONTEXT_BUDGET,
) -> ContextSnapshot:
    """组装成快照并压进预算；要给调用方看「带了什么」时用这个。

    ``focus`` 是「现在在等什么」的一句人话（空 = 空闲，不带）。它是**状态**，
    与 ``pending``（等的那句原文）分开：状态决定这句话怎么理解，内容只是线索。

    :func:`assemble_context` 是它的渲染版 —— 只多一句 ``render_context``，
    取数口径完全同一处，不另写一份。
    """
    items = resolve_items(getattr(app, "tasks", None), item_ids)
    # 汇总上一轮引用事务的归属角色，随记忆一起召回角色约定；去重保序。
    role_ids = _clean_role_ids(
        rid for item in items for rid in item.role_ids
    )
    memory_blob = memory_text(
        getattr(app, "memory", None), query,
        consumer=consumer, role_ids=role_ids,
    )
    speaker = resolve_speaker(app, principal_alias)
    raw = build_snapshot(
        getattr(app, "conversations", None),
        channel=channel,
        external_key=external_key,
        pending=pending,
        memory=memory_blob,
        items=items,
        speaker=speaker,
        focus=focus,
    )
    return fit_budget(raw, limit=budget)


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
    focus: str = "",
    budget: int = CONTEXT_BUDGET,
) -> str:
    """高层组装：从 ``app`` 取账本 / 记忆 / 上一轮事务标题 / 对面是谁，拼成上下文文本。

    Repl 与 Web 共用同一段组装，避免两边各写一份取数口径。各来源读不到
    （账本 / 记忆 / tasks / 身份未启用）就退化成空，门面不为读数失败陪葬；上下文
    只改善听懂，不改写库闸门。

    ``principal_alias`` 形如 ``feishu:ou_xxx``：交给身份表归一成对面对称呼；
    没登记就不带身份行，不猜名字。

    裁剪发生时记一行日志（``【上下文】…``）：**模型看到了什么**要能事后查，
    否则「它没接住上一句」只能靠猜。
    """
    snapshot = assemble_snapshot(
        app,
        channel=channel,
        external_key=external_key,
        query=query,
        item_ids=item_ids,
        pending=pending,
        consumer=consumer,
        principal_alias=principal_alias,
        focus=focus,
        budget=budget,
    )
    if snapshot.trim is not None and snapshot.trim.any:
        log.info("【上下文】%s", context_digest(snapshot))
    return render_context(snapshot)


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
    if snapshot.focus:
        # 再认「现在在哪一步」：同一句「工作」，在等答复时是答案、空闲时是新事务。
        # 状态先于内容 —— 只说内容等于让模型自己倒推这一步到哪了。
        lines.append(f"（现在在：{snapshot.focus}）")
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


def turns_text(snapshot: ContextSnapshot) -> str:
    """**只**渲染对话流水；空则返回空串（V1.294）。

    给 ``/ask`` 用：那条路要的是「上一句说的是什么」——没有它，一句
    「它用的是哪个框架」里的「它」就只能靠猜。但记忆、焦点、待归属、事务
    都不该跟过去：``/ask`` 只问一句、不改任何东西，把待办清单塞进它的提示
    等于让它以为自己在办事。

    抬头明写「只用来理解指代，不是待办」：这句话是给执行器读的，不是装饰 ——
    否则它会拿前几轮的闲聊当任务上下文。
    """
    if not snapshot.turns:
        return ""
    lines = [
        ("我" if t.role == "user" else "助手") + f"：{t.text}" for t in snapshot.turns
    ]
    return "近期对话（只用来理解指代，不是待办）：\n" + "\n".join(lines)
