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

__all__ = [
    "is_greeting",
    "GREETING_TRIM",
    "GREETING_REPLY",
    "is_deferred",
    "DEFER_REPLY",
    "is_undo",
    "UNDO_EMPTY_REPLY",
    "UNDO_AMBIGUOUS_REPLY",
    "pleasantry_reply",
    "THANKS_REPLY",
    "ACK_REPLY",
    "SIGNOFF_REPLY",
    "CLARIFY_OPTIONS",
    "clarify_option_reply",
    "clarify_write_selected",
    "CLARIFY_WRITE_REPLY",
    "CLARIFY_NONE_REPLY",
]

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


#: 纯致谢的回话。**一句就够** —— 对一句「谢谢」回一段能力清单，
#: 像自助机而不像秘书（得体，2.7）。
THANKS_REPLY = "不客气。"

#: 纯应答（好的 / 收到 / 明白）的回话。同样一句：
#: 老板点了个头，秘书点头回去就行，不追着确认「你要不要我记下来」。
ACK_REPLY = "好。"

#: 收尾语的回话（V1.367）。**收工也要一句话** —— 实测「行，先这样」被交到
#: 模型手里，回来是「好，供应商合同那条还挂着，明天十点跟张总碰头、17 号
#: 预算给数这两件我盯着。有事随时叫我。」老板在收电脑，秘书还在念清单。
SIGNOFF_REPLY = "好，有事叫我。"

#: 收尾语封闭集（剥掉标点与语气词后**整句**比对）。只认「结束这一轮」的说法，
#: 带任何对象或时间的句子（「就这样定了吧」「先这样发给张总」）一律放行。
_SIGNOFFS = frozenset({
    "先这样", "行先这样", "行，先这样", "就先这样", "那就先这样", "这样吧",
    "就这样", "行就这样", "先这么着", "先到这儿", "先到这", "没事了",
    "没别的事", "先这样吧行", "好先这样", "好，先这样", "那先这样",
})

#: 纯致谢封闭集。**整句比对**，夹带正事一律不算（「谢谢，另外明天提醒我交表」
#: 去掉标点后还剩一大截，不在集合里 → 放行到理解层）。
_THANKS = frozenset({
    "谢谢", "谢谢你", "谢谢您", "多谢", "谢了", "谢啦", "感谢", "感谢你",
    "辛苦", "辛苦了", "辛苦啦", "辛苦你了", "thx", "thanks", "thank you", "tks", "ty",
})

#: 纯应答封闭集（点头 / 收到 / 认可）。这些句子**没有任何一件事**可记，
#: 而此前它们会被当成「要记的话」去追问「放到哪个脉络」—— 对着「好的」
#: 追问归属，是最不像秘书的一种失败。
_ACKS = frozenset({
    "好", "好的", "好嘞", "好哒", "行的", "行", "可以", "没问题", "没事",
    "收到", "收到了", "明白", "明白了", "知道了", "了解", "了解啦",
    "嗯", "嗯嗯", "恩", "恩恩", "哦", "噢", "ok", "okay", "嗯好",
    "不客气", "哈哈", "哈哈哈", "嘿嘿", "呵呵", "👌", "🙏",
})

#: 允许剥掉的尾部语气词与标点。**不剥「哈」** —— 剥了会把「哈哈」剥成空串。
_PLEASANTRY_TRIM = " 　，。！？!?~～、,.…啦了啊呀呢哦吧嘛"

#: 超过这个长度不再当润滑剂：一句话长到十几个字，多半夹带了正事。
_PLEASANTRY_MAX = 12


def pleasantry_reply(text: str) -> str | None:
    """整句只是致谢 / 应答时给一句回话，否则 ``None``（V1.321）。

    为什么单独立一道闸，而不是交给理解层：这两类句子**没有任何可记的内容**，
    交给分类器只会得到两种坏结果 —— 建一条垃圾事务，或者（更常见的）
    追问「放到哪个脉络」。对着「好的」追问归属，比记错更不像秘书。

    判定是**整句封闭比对**（剥掉语气词与标点后必须仍在集合里），
    与 :func:`is_greeting` 同一条纪律：**夹带正事一律放行**。
    多认一句就多一类「静默吞掉真任务」的坑；少认一句只是多走一次正常理解。
    """
    if not text or not text.strip():
        return None
    raw = text.strip()
    if len(raw) > _PLEASANTRY_MAX:
        return None
    core = raw.casefold().strip(_PLEASANTRY_TRIM)
    if core in _THANKS:
        return THANKS_REPLY
    if core in _ACKS:
        return ACK_REPLY
    if core in _SIGNOFFS:
        # 收尾语排在应答之后：两者都是「一句话回完」，但收尾要留个门（有事叫我），
        # 而「好」只是点了个头。
        return SIGNOFF_REPLY
    return None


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


#: 撤不到东西时的回话。**不说「已删除」** —— 没有可撤的，就不假装撤过。
UNDO_EMPTY_REPLY = "刚才我没记下什么，没有可撤的。"

#: 上一轮给的不止一条时，**不猜**是哪一条 —— 猜错就是把别人没见过的那条删了。
UNDO_AMBIGUOUS_REPLY = "上一轮我给了好几条，我不确定你指哪一条。说一句原话里记得的部分，我去找。"

#: 冷启动后靠「最近多久内新建的」来找那条（V1.323）。十分钟：
#: 短到不会误伤更早的事，长到中间重启一次也还认得。
UNDO_RECENT_MINUTES = 10

#: 十分钟内记了好几条时的回话。**不猜是哪一条** —— 猜错就是删掉
#: 用户没见过的那条（与 V1.317 的多条口径一致）。
UNDO_RECENT_AMBIGUOUS_REPLY = (
    "最近十分钟记了好几条，我不确定你指哪一条。"
    "先用 /task list 看一眼，或用 /task del <id> 精确删。"
)

#: 撤回句允许剥掉的前导指代（「刚才那条」「上一条」）。与暂缓共用一套思路。
_UNDO_HEADS = (
    "刚才那条", "刚才那句", "刚才那个", "刚才那", "刚才", "上一条", "上一句",
    "这条", "这句", "这个", "那条", "那句", "那个", "它", "我", "你",
)

_UNDO_TRIM = " 　，。！？!?~～、,."

#: 短句结尾匹配时允许剥掉的尾部语气词（「记错了啊」「撤掉吧」）。
_UNDO_TAIL = "吧啊呀呢哦嘛了"

#: 纯撤回短语：整句（剥过前导指代后）命中即算。
_UNDO_PHRASES = frozenset({
    "记错了", "记错", "我记错", "记岔了", "白记了", "别记", "别记了", "不用记",
    "撤回", "撤掉", "撤销", "作废",
})

#: 短句以这些词**结尾**也算撤回。比整句比对松一点，但只对短句生效。
_UNDO_TAILS = ("记错了", "别记", "别记了", "撤掉", "撤回", "撤销", "作废", "白记了")

#: 句中出现这些词就说明用户是在**改**而不是在**撤**（「记错了，应该周五交」），
#: 一律放行到理解层 —— 把它当撤回，等于把用户刚说的更正内容一起丢掉。
_UNDO_EDIT_CUES = (
    "改成", "改到", "改为", "改一下", "换成", "换到", "应该是", "其实", "而是",
    "重新记", "补充", "再加", "还要", "另外", "别忘了",
)

#: 超过这个长度且带更正线索，一定不是在纯撤回。
_UNDO_SHORT_MAX = 12


def is_undo(text: str) -> bool:
    """这句话是不是在**撤回刚才记下的那一条**（「记错了」「刚才那条别记」）。

    与招呼 / 暂缓同一条纪律：封闭短语优先，夹带更正内容一律返回 ``False``。
    界线很具体 —— 「记错了」是在撤，「记错了，应该周五交」是在改：后者若被
    当成撤回，用户刚说的那句更正就跟着一起没了，比不撤更糟。
    """
    if not text or not text.strip():
        return False
    stripped = text.strip().strip(_UNDO_TRIM)
    if not stripped:
        return False
    if any(cue in stripped for cue in _UNDO_EDIT_CUES):
        return False
    # 指代可能在前面（「刚才那条别记」）也可能在后面（「撤回上一条」），
    # 所以是**整句剔除**而不是只剥前缀 —— 只剥前缀会把后者判成「不是在撤」。
    core = stripped
    for head in _UNDO_HEADS:
        core = core.replace(head, "")
    core = core.strip(_UNDO_TRIM)
    if core in _UNDO_PHRASES:
        return True
    if len(stripped) <= _UNDO_SHORT_MAX:
        tail = stripped.rstrip(_UNDO_TAIL)
        return any(t in (stripped, tail) or stripped.endswith(t) or tail.endswith(t) for t in _UNDO_TAILS)
    return False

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


# --------------------------------------------------------------------------- #
# 澄清卡的选项（V1.330）
# --------------------------------------------------------------------------- #
#: 澄清卡的四个选项。**这是唯一真源** —— 文案与判定必须来自同一处，否则
#: 「按钮上写着 A、系统认不出 A」就会出现下面那条症状。
CLARIFY_OPTIONS = ("记一件事", "今天该做什么", "全部未结束的事", "都不是")

#: 点了「记一件事」之后该说什么。他点的是**方向**，不是内容 —— 这里不该
#: 再问一遍「你是要记一件事吗」，那是把同一句话问第二遍。
CLARIFY_WRITE_REPLY = (
    "好。把这件事说一句就行 —— 给谁、做什么、什么时候，"
    "缺的我会再问。"
)

#: 点了「都不是」。**明确承认没写任何东西**，否则他会以为已经记下了。
CLARIFY_NONE_REPLY = "那就不动它 —— 我什么都没往库里写。想换个说法，或者告诉我你想看什么。"

#: 四个选项里**读类**的三个由视图层原样接住（`try_view` 已认），这里只处理
#: 另外两个：点了却没反应的按钮，比没有按钮更糟。
_NON_VIEW_OPTIONS = {
    CLARIFY_OPTIONS[0]: CLARIFY_WRITE_REPLY,
    CLARIFY_OPTIONS[3]: CLARIFY_NONE_REPLY,
}


def clarify_write_selected(text: str) -> bool:
    """这句话是不是**点了「记一件事」**（V1.333）。

    与 :func:`clarify_option_reply` 同一张表：判成「点了写类」才许「下一句
    就是那件事」的一次性许可。散着写字符串比较，改文案时会漏一处而另一处
    照旧 —— 症状是「点了按钮，下一句又被问一遍要不要记」。
    """
    return text.strip().rstrip("。.!！") == CLARIFY_OPTIONS[0]


def clarify_option_reply(text: str) -> str | None:
    """这句是不是**在点澄清卡上的按钮**？是就回一句话，不是返回 ``None``。

    真机症状（V1.330 之前）：飞书那张澄清卡上点「都不是」，句子落进记事
    路径 —— 建出一条叫「都不是」的事务，还挂上「放到哪个脉络」的追问；
    点「记一件事」则得到**同一张澄清卡**（死循环）。两个都源于同一个盲点：
    按钮的文案是给人看的，系统当成了自由输入。

    **整句封闭匹配**，不做包含匹配 ——「记一件事：买牛奶」是真句子，得放行
    去记事（V1.229 的老坑：含「菜单」的简报被当成来要菜单）。
    """
    if not text:
        return None
    return _NON_VIEW_OPTIONS.get(text.strip().strip(" 　，。！？!?~～、,."))
