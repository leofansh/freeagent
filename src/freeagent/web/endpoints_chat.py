"""端点实现：对话入口（``POST /api/chat`` 的自然语言那条路）。

## 为什么从 ``endpoints_read`` 搬出来

它贴着 250 行上限（``TestWebPackageStaysSmall``），而 V1.331 要给这条路加
「这一问一答进流水 + 指代落盘」两件真事。**为腾地方而腾地方不算理由** ——
但这里的分界本来就在：``endpoints_read`` 其余函数都是「取数 + 拼形状」的
纯只读，而 ``chat`` 是**唯一会写库**的那一个（这句话可能被记成一条事务）。
把会写的那一个单列出来，读的人不必通读 250 行才知道谁动数据。

## 与 ``/api/chat`` 的两条路

``wants_repl`` 判真的话走命令层（``command_payload``），其余走只读问答。
三条判据都写在 :func:`freeagent.web.commands.wants_repl` 里，这里只问一次。
"""

from __future__ import annotations

from ..app import App
from ..cli.app import CHANNEL_WEB
from ..domain import FreeAgentError
from ..services.context import assemble_context
from ..services.repl_state import recall_items, recall_named, remember_items
from .commands import WEB_CHAT_ID, command_payload, is_planning, wants_repl
from . import serialize_api
import logging

log = logging.getLogger(__name__)

__all__ = ["chat"]

MAX_CHAT_TEXT = 500
MAX_CONTEXT_IDS = 20

def chat(app: App, body: dict) -> dict:
    """真的问一句。**可能新建事务**（当这句话是在记事时）。

    ``last_items`` 由客户端回传时优先用它（前端记得最准，也便于测试）；
    **没回传**（刷新页面 / 换设备 / 旧前端）就从这条线的盘上读回 ——
    V1.331 起指代不再是「客户端的一个数组」，而是那条会话的一行状态。
    """
    text = str(body.get("text") or "").strip()
    if len(text) > MAX_CHAT_TEXT:
        raise FreeAgentError(f"太长了（上限 {MAX_CHAT_TEXT} 字）")
    raw_context = body.get("last_items") or []
    if not isinstance(raw_context, list):
        raise FreeAgentError("last_items 必须是数组")
    context = [str(x) for x in raw_context[:MAX_CONTEXT_IDS] if isinstance(x, str)]
    if not context:
        context = [str(x) for x in recall_items(app, CHANNEL_WEB, WEB_CHAT_ID)]
    # 什么该走 Repl、什么该走只读问答，三种情形都写在
    # :func:`.commands.wants_repl` 的 docstring 里（含代价说明）——
    # 三种都在它内部判完了，这里只问一次。重复问同一件事不只是冗余：
    # 两处判据若哪天漂成不一致，命令就会走岔路而没人发现。
    if wants_repl(app, text, is_planning=is_planning(app)):
        return command_payload(app, text)
    # Web 只有一个位置，键就是 WEB_CHAT_ID；组装这条线的近期对话，
    # 帮模型理解指代 / 省略（读不到账本 → 空上下文，行为与从前一致）。
    # 顺带带上 global 相关 core 记忆与上一轮引用的事务标题；空则不注入。
    ctx = assemble_context(
        app,
        channel=CHANNEL_WEB,
        external_key=WEB_CHAT_ID,
        query=text,
        item_ids=context,
        consumer="web",
    )
    reply = app.chat.respond(
        text,
        context_ids=context,
        context=ctx,
        # 「刚才那个」指最近真正提到过的事，与「刚看到的那一屏」分开（V1.351）：
        # 空屏之后话还在，落点也该在。
        named_ids=recall_named(app, CHANNEL_WEB, WEB_CHAT_ID),
        # 「昨天我们说到哪儿了」（V1.406）：这条线最近的流水。读不到时传
        # ``None`` 而不是 ``()`` —— 缺件要能说出来，空手和没接线是两回事。
        turns=_recent_turns(app),
    )
    _remember_turn(app, text, reply)
    return serialize_api.chat_payload(reply)


def _recent_turns(app: App, *, limit: int = 400):
    """这条线最近的聊天流水；**读不到返回 ``None``**（与「空」区分开）。

    为什么是 400 而不是「昨天那些」：按天切在 :meth:`ChatService._answer_retro`
    里做（它知道今天几号），这里只管把足够长的一段端上去。一天说不满 400 句，
    所以这个上限实际是「一周内」的意思。
    """
    store = getattr(app, "conversations", None)
    if store is None:
        return None
    try:
        with app.lock:
            conv = store.by_key(CHANNEL_WEB, WEB_CHAT_ID)
            if conv is None:
                return ()
            return store.recent(conv.id, limit=limit)
    except Exception as exc:  # noqa: BLE001 - 兜住是为了说「读不到」，见下
        # 不静默：这是一次**读**，坏了要留证据；至于答什么，交给上层 ——
        # 缺件时它自己会说「没接上流水」，不会假装「昨天没说话」。
        log.warning("【_recent_turns】读不到流水（%s）：%s", type(exc).__name__, exc, exc_info=True)
        return None


def _remember_turn(app: App, said: str, reply) -> None:
    """把这一问一答记进流水，并把这一轮的事务 id 记到这条线上。

    **为什么要记流水**：``assemble_context`` 读的是 ``conversation_log``，
    而 Web 这条自然语言路此前一条都不写 —— 于是「上下文」永远是空的，
    指代/省略只能靠客户端回传的那个数组。记上之后，刷新页面也接得上，
    与飞书那条路（``ChannelService._note``）看的是同一本账。

    全程静默失败：记账是锦上添花，不该让一句已经答好的话变红。
    """
    store = getattr(app, "conversations", None)
    if store is not None:
        try:
            with app.lock:
                store.exchange(CHANNEL_WEB, WEB_CHAT_ID, said, reply.text)
        except Exception as exc:  # noqa: BLE001 - 见 docstring
            # 这里原先是 ``log = getattr(app, "conversations", None)`` 之后
            # 在 except 里 ``log.warning(...)`` —— 局部名遮蔽了模块 logger，
            # 于是「记账失败」这条路上抛的是 ``AttributeError: 'ConversationLog'
            # object has no attribute 'warning'``：**答好的那一句变 500，
            # 而真正的异常被它自己盖住了**。名字改掉，证据才留得下来。
            log.warning("【_remember_turn】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
    remember_items(
        app, CHANNEL_WEB, WEB_CHAT_ID, [item.task_id for item in reply.items]
    )



