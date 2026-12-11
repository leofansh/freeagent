"""白话入口的意图前置闸（P0）。

## 为什么单独成模块

招呼封闭集此前在 ``services/capability.py`` 与 ``feishu/bridge.py`` 各写一份，
两处词表漂移过一次（同一契约两把尺子，见 V1.229）。本模块是**招呼判定的唯一真源**，
三入口（Web 能力路由、飞书菜单路由、Repl 自然语言）共用，不再各抄一份。

## 边界

- 这里只判「这句话是不是**纯招呼**」，不做开放意图理解；
- 开放说法（委婉、省略、夹带正事）交给后续模型意图路由（P0.3），本模块不硬塞词表；
- 夹带正事的句子（「你好，下周二交周报」）**不是**纯招呼，必须放行到记事 / 委派路径。
"""

from __future__ import annotations

import re

__all__ = ["is_greeting", "GREETING_TRIM", "GREETING_REPLY"]

#: 纯招呼的兜底回话。能力路由接模型措辞时可优先用模型意见，给不出就回这句模板。
GREETING_REPLY = "你好！说一件事我就记下来；问「今天」我给你清单。"

#: 中文纯招呼封闭集。只认「招呼词 + 语气词 / 标点」变体；整句去掉语气词后
#: 必须仍在集合里，夹带正事不算（见 :func:`is_greeting`）。
_GREETING_CJK = frozenset({
    "你好", "您好", "你们好", "大家好", "哈喽", "哈啰", "嗨", "嗨喽",
    "在吗", "在不在", "你好吗", "您们好",
    "早上好", "上午好", "下午好", "晚上好", "早安", "早", "晚安",
    "拜拜", "再见", "bye",
})

#: 英文纯招呼。词边界匹配，``hi`` 不许命中 ``chip`` / ``this`` / ``while``。
_GREETING_EN = frozenset({
    "hi", "hello", "hey", "hiya", "yo", "morning", "afternoon", "evening",
})

#: 招呼句允许尾随的语气词与标点。多一个汉字就等于给「你好好检查一下」开后门。
GREETING_TRIM = " 　，。！？!?~～、,.啊啊呀呢哦吧嘛"

_EN_GREETING_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in sorted(_GREETING_EN)) + r")\b",
    re.IGNORECASE,
)


def is_greeting(text: str) -> bool:
    """这句话是不是**纯粹**在打招呼 / 确认助手在不在。

    判定规则（封闭匹配，没有一处包含匹配）：

    - 中文：整句去掉语气词 / 标点后必须仍在 :data:`_GREETING_CJK`；
      「你好，把 README 改一下」去掉标点还剩一大截，不算招呼。
    - 英文：词边界命中 :data:`_GREETING_EN`；混排也只按词边界判。

    夹带正事一律返回 ``False`` —— 那句话交回上层走理解层，规则层多认一句，
    就多一类「静默吞掉真任务」的坑；少认一句只是多走一次正常理解，代价不对称。
    """
    if not text or not text.strip():
        return False
    stripped = text.strip()
    if stripped.casefold() in _GREETING_EN:
        return True
    # 英文按词边界命中即招呼（沿用飞书侧既有行为）；词边界已经挡住
    # ``chip`` / ``this`` / ``while`` 这类子串误伤，不需要再要求整句只剩招呼词。
    if _EN_GREETING_RE.search(stripped) is not None:
        return True
    cjk = stripped.strip(GREETING_TRIM)
    return cjk in _GREETING_CJK
