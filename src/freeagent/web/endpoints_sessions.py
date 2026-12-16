"""Web 读口「我们聊过什么」（设计文档 §〇.10.6 / V1.243）。

## 它回答的是什么

「上周在飞书里问过的那个报价单，聊到哪了？」—— 会话是对象（V1.238），
但对象只在库里，用户手上没有一眼看见它的地方，于是「电脑上问一半、
手机上接着看」这件事只有一半：接着看要能**找到**。

## 它与「工作会话」不是一个东西

``/api/agent/sessions`` 列的是**引擎的工作单位**（归属一个工作目录、
按委派轮次分堆，v36 的 ``chat_sessions``）。这里列的是**聊天会话**——
``conversations`` 那张表，键是「通道 + 外部键」。两件事同名不同物，
所以路径也刻意不挨着（``/api/sessions`` 而不是 ``/api/agent/sessions``）。

## 只读

没有任何 POST 入口：删除会话在 Web 做是**以后**的事（判据是「后果能否
撤销」，见 §〇.10.7），而读口先把「看得见」这一步做实。
"""

from __future__ import annotations

from typing import Any

from ..app import App
from ..services.conversation_log import CHANNEL_LABELS
import logging

log = logging.getLogger(__name__)

__all__ = ["sessions"]

#: 一次最多列多少条。50 条以外的会话不是「找不到」，是「得往下翻」——
#: 而这一页的用途是「最近聊过什么」，不是归档检索。
MAX_ITEMS = 50

#: 每条附上最后几句话。三句足够认出「是不是这条」，再多就变成读全文。
TAIL_TURNS = 3

#: 通道中文名与 `/session list` 共用一份（:data:`~freeagent.services.
#: conversation_log.CHANNEL_LABELS`）—— 两处各写一份就有一天一处叫
#: 「网页」、一处叫「Web」。这里只留一个别名，不再自建字典。
_CHANNEL_LABEL = CHANNEL_LABELS


def sessions(app: App, query: dict[str, list[str]]) -> dict[str, Any]:
    """最近活跃的会话，新→旧，每条带最后几句话与「现在」标记。

    ``include_archived`` 默认关（V1.248）：归档的意思是「不在这儿出现」。
    Web 那一页传 ``all=1`` 时连归档的一起取，JS 把它们折进「已归档」一栏 ——
    看不见的东西没法恢复，所以恢复入口必须在同一页上。
    """
    try:
        limit = int((query.get("limit") or ["30"])[0])
    except (TypeError, ValueError) as exc:
        log.warning("【sessions】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        limit = 30
    limit = max(1, min(limit, MAX_ITEMS))
    with_archived = (query.get("all") or [""])[0] in ("1", "all", "true")

    log = app.conversations
    bound = log.bound_ids()
    items = []
    for conv in log.list_recent(limit=limit, include_archived=with_archived):
        tail = log.recent(conv.id, limit=TAIL_TURNS)
        items.append({
            "id": conv.id,
            "channel": conv.channel,
            "channel_label": _CHANNEL_LABEL.get(conv.channel, conv.channel),
            "key": conv.external_key,
            "title": conv.title,
            "updated_at": conv.updated_at,
            # 「现在」= 有某个位置正指着它。没有 `closed_at` 这回事：
            # 一条会话可以既是历史、又是某处的主线（V1.241）。
            "current": conv.id in bound,
            # 归档：页面上折进「已归档」一栏，且只给「恢复」，不给「接着说」
            # —— 收起来的东西再点进去聊，等于归档按钮没生效。
            "archived": bool(conv.archived_at),
            "archived_at": conv.archived_at,
            "turn_count": log.turn_count(conv.id),
            "turns": [
                {"role": t.role, "text": t.text, "at": t.created_at}
                for t in tail
            ],
        })
    return {
        "items": items,
        "limit": limit,
        "note": "会话不会因为「换了一条」而被删掉 —— 这里列的是聊过的全部。",
    }