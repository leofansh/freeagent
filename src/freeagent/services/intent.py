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

__all__ = ["is_greeting", "GREETING_TRIM", "GREETING_REPLY", "is_deferred", "DEFER_REPLY"]

#: 纯招呼的兜底回话。能力路由接模型措辞时可优先用模型意见，给不出就回这句模板。
#: 秘书开场只接住、留口子，不堆功能清单 / 命令说明（像真人秘书接起，不是自助机提示语）。
GREETING_REPLY = "在的。有要我记下来、跟进的，说一声就行。"

#: 暂缓表态的兜底回话。老板说「先放一放」时，秘书不追着记、也不逼归属，
#: 先接住这个态度；等他定了再招呼一句，照常记。
DEFER_REPLY = "好，先不急；你定了招呼我，我再记下来。"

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


#: 暂缓表态句允许剥掉的前导指代 / 人称（「这个再说吧」「我先想想」）。
_DEFER_HEADS = ("这个", "那个", "这事", "那事", "它", "我", "我们", "咱们")

#: 窄剥集：只去空白与标点，**不剥语气词** —— 复用 GREETING_TRIM 会把
#: 「再说吧」尾部的「吧」剥成「再说」，表态短语就对不上了。
_DEFER_TRIM = " 　，。！？!?~～、,."

#: 短句结尾匹配时允许剥掉的尾部语气词；仅用于「以短语结尾」这条路，
#: 整句比对仍不剥（避免把「再说吧」剥成「再说」而漏掉封闭短语）。
_DEFER_TAIL = "吧啊呀呢哦嘛"

#: 纯暂缓表态短语。只认「先不推进 / 还没想好」的态度；夹带动作、对象或时间
#: 的句子（「想想下周怎么交周报」「看情况再联系」）不在此列，必须放行到理解层。
_DEFER_PHRASES = frozenset({
    "再说吧", "回头说", "回头再说", "以后再说", "看情况", "先想想", "我先想想",
    "再想想", "想想再说", "先放放", "放一放", "先放着", "不急", "缓缓", "待定",
    "到时候再说", "过段时间", "等等看", "先不弄", "先不做", "先不弄了", "先不做了",
})

#: 短句以表态短语结尾才认；超过这个长度，句子大概率夹带了正事，放行到理解层。
_DEFER_SHORT_MAX = 7


def is_deferred(text: str) -> bool:
    """这句话是不是**纯粹**在暂缓表态（先放一放 / 还没想好）。

    判定与招呼同一条纪律：封闭优先，夹带正事一律返回 ``False``，交回上层走
    理解层。暂缓表态不是一件要办的事，不该进分类、归属追问或落库 —— 此前
    「这个再说吧」「看情况」「我先想想」被当成记事挂起归属追问，秘书追着老板
    要脉络，正是这道闸缺失的症状。

    两步：先剥前导指代 / 人称再整句比对；短句（≤ :data:`_DEFER_SHORT_MAX`）
    以表态短语结尾也算。长句一律放行，宁可多走一次理解，不把表态误记成事务。
    """
    if not text or not text.strip():
        return False
    stripped = text.strip().strip(_DEFER_TRIM)
    if not stripped:
        return False
    core = stripped
    for head in _DEFER_HEADS:
        if core.startswith(head):
            core = core[len(head):].strip(_DEFER_TRIM)
            break
    if core in _DEFER_PHRASES:
        return True
    if len(stripped) <= _DEFER_SHORT_MAX:
        tail = stripped.rstrip(_DEFER_TAIL)
        return any(
            stripped.endswith(phrase) or tail.endswith(phrase)
            for phrase in _DEFER_PHRASES
        )
    return False
