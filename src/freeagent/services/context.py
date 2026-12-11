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
    "ContextTurn",
    "ContextSnapshot",
    "MAX_TURNS",
    "TURN_CHARS",
    "build_snapshot",
    "render_context",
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
class ContextSnapshot:
    """一条线的近期上下文快照。空快照表示「没读到可带的上下文」。"""

    turns: tuple[ContextTurn, ...] = ()
    #: 这条线当前待归属的事（等角色答案的记事原句 / 待定点）。调用方按需填入。
    pending: str = ""
    #: 相关 core 记忆文本（global 作用域，按当前句相关度选）。调用方从
    #: memory 服务取出后传入；本模块不碰存储。空串 = 没带记忆。
    memory: str = ""

    @property
    def empty(self) -> bool:
        return not self.turns and not self.pending and not self.memory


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
    max_turns: int = MAX_TURNS,
    turn_chars: int = TURN_CHARS,
) -> ContextSnapshot:
    """从会话账本取最近几轮，剪裁成快照。

    读不到账本 / 没绑过会话 / 空流水 → **空快照**（门面不为读数失败陪葬）；
    ``pending`` / ``memory`` 即使空也原样保留，渲染时自行判断是否输出。
    """
    if log is None:
        return ContextSnapshot(memory=memory)
    conv = log.by_key(channel, external_key)
    if conv is None:
        return ContextSnapshot(pending=pending, memory=memory)
    conv_id = getattr(conv, "id", None)
    if not conv_id:
        return ContextSnapshot(pending=pending, memory=memory)
    turns_raw = log.recent(conv_id, limit=max(1, int(max_turns)))
    turns: list[ContextTurn] = []
    for t in turns_raw:
        role = str(getattr(t, "role", ""))
        text = _clip(getattr(t, "text", ""), turn_chars)
        if not text:
            continue
        turns.append(ContextTurn(role=role, text=text))
    return ContextSnapshot(turns=tuple(turns), pending=pending, memory=memory)


def core_memory_text(memory: Any | None, query: str, *, consumer: str) -> str:
    """从 memory 服务取 global core 记忆文本；没装 memory / 空记忆返回空串。

    只 duck-type 一个 ``core_block(consumer=, query=)`` 方法，不 import 存储层。
    记忆自带「可能过期，以当前为准」定性，这里原样返回，不另拼。
    """
    if memory is None:
        return ""
    block = memory.core_block(consumer=consumer, query=query)
    return getattr(block, "text", "") or ""


def render_context(snapshot: ContextSnapshot) -> str:
    """把快照拼成给模型的补充上下文文本；空快照返回空串。

    只复述流水里说过的话，不补模型不知道的事实；说话人用「我 / 助手」，
    不把账本角色名原样塞进提示。
    """
    if snapshot.empty:
        return ""
    lines: list[str] = []
    if snapshot.memory.strip():
        # core_block 自带「可能过期，以当前为准」定性，这里只原样带出。
        lines.append(snapshot.memory.strip())
    if snapshot.pending:
        lines.append(f"（还有一条待归属的事：{snapshot.pending}）")
    for t in snapshot.turns:
        who = "我" if t.role == "user" else "助手"
        lines.append(f"{who}：{t.text}")
    return "近期对话：\n" + "\n".join(lines)
