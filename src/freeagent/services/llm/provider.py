"""``LLMProvider`` 抽象接缝。

**本模块刻意不 import ``freeagent.domain`` 或 ``freeagent.storage``。**
边界类型（``TaskRef`` / ``RoleHint`` / ``SignalRef``）在这里自带定义，
目的是让智能层可以被整体替换成真实模型客户端而不牵动领域层，
同时避免包之间的循环导入。

V1 只提供 :class:`~freeagent.services.llm.rules.RuleBasedProvider`；
真实 LLM 实现是后续阶段的事，但接缝在此已经就位。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, Sequence, runtime_checkable

from ..intent import is_deferred, is_greeting

__all__ = [
    "RoleHint",
    "RoleGuess",
    "TaskRef",
    "SignalRef",
    "ClassificationResult",
    "DelegationIntent",
    "LLMProvider",
    "KIND_ACTION",
    "KIND_WAIT",
    "KIND_REMINDER",
    "InputIntent",
    "IntentKind",
    "IntentGuess",
    "read_intent",
    "query_shaped",
    "is_question_like",
    "reconcile_intent",
    "rule_intent_guess",
    "resolve_intent",
    "guess_to_input",
    "WRITING_INTENT_KINDS",
    "NOT_A_TASK_HINT",
]

KIND_ACTION = "action"
KIND_WAIT = "wait"
KIND_REMINDER = "reminder"


@dataclass(frozen=True, slots=True)
class RoleHint:
    """供角色匹配使用的角色线索。"""

    name: str
    note: str | None = None


@dataclass(frozen=True, slots=True)
class RoleGuess:
    """角色推断结果。``confidence`` 落在 0..1。"""

    role_name: str
    confidence: float


@dataclass(frozen=True, slots=True)
class TaskRef:
    """传给智能层的事务视图（领域对象的窄投影）。"""

    id: str
    title: str
    intent: str | None = None
    kind: str = KIND_ACTION
    definition_of_done: str | None = None


@dataclass(frozen=True, slots=True)
class SignalRef:
    """排序信号的窄投影。"""

    code: str
    weight: int
    reason: str


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    """新事务的分类结果。"""

    kind: str
    role_guesses: tuple[RoleGuess, ...] = ()
    need_clarification: bool = False
    clarifying_question: str | None = None


#: 疑问词。命中即倾向「用户是在问，不是在记事」。
#:
#: 这不是锦上添花 —— 没有它，问一句「周报进展怎么样」会被当成一件要记的事，
#: 追问「这是哪个脉络」之后，**下一句输入就会被当作角色名建出角色**。
#: 角色是整个模型的组织结构，用问话污染它代价很大。
_QUESTION_WORDS = (
    "为什么", "为啥", "怎么", "怎样", "如何", "什么", "啥", "哪", "谁", "多少",
    "是不是", "能不能", "可不可以", "有没有", "该不该", "要不要", "可以吗",
    # 「进展/进度/咋样」也是问-progress 的词。不加的话「周报素材进展」
    # 会被当成一件要记的事 —— 这正是最初那类数据污染。
    "进展", "进度", "咋样", "情况",
)

#: 明确以疑问词**开头** —— 几乎不会误伤。
_QUESTION_PREFIXES = (
    "为什么", "怎么", "怎样", "如何", "什么", "谁", "哪", "多少", "能否",
    "是不是", "有没有", "该不该", "要不要", "什么时",
)

#: 以这些动词**开头**的，是「去做某事」，不是「问什么」。
#:
#: 用来兜住「写清楚需求到底是什么」这类句子 —— 它有疑问词，但整个句子
#: 是在下指令。没有这张表，12 字以内的真任务会被当问句拒绝掉。
_TASK_VERB_PREFIXES = (
    "写", "做", "修", "交", "买", "整理", "打印", "准备", "完成", "联系",
    "确认", "发", "寄", "取", "送", "读", "看", "学", "开发", "设计", "安排",
    "约", "订", "付", "报", "问客户", "催", "起草", "画", "录", "搬",
    "洗", "修好", "搞定", "落实", "跟", "查", "搜", "下载", "安装", "配置",
)

#: 「没做 / 没弄 / 没办」这类**否认**动作的说法（V1.385）。
#:
#: 它们不是命令，是**问进度**的说法。但上面那张动词表是按**子串**比对的
#: （「把今天的会议纪要整理一下」里「整理」在中间，必须挡住），于是
#: 「剩下几件没做」里的「做」把整句判成了「叫我干活」，这句既不走视图、
#: 又不够像命令，最后掉进「我没把握，你是要记一件事还是要看点什么」——
#: 而库里明明有三件。同类的还有「还有几个没弄完」「几条没开始」。
_NEGATED_DONE = (
    "没做", "没弄", "没办", "没干", "没开始", "没动", "没来得及",
    "还没做", "还没弄", "还没办", "还没干", "还没开始",
)

#: 计数疑问（「几件 / 几个 / 多少件」）。只有它同时出现时，才允许剥掉
#: :data:`_NEGATED_DONE` 再做动词判断 —— 把剥离收进这个联合条件里，是因为
#: 「还没做的先别管」也含否认片段，但那是一句**含糊指令**，不该被当成查询
#: 端出一屏清单（答非所问掩盖没听懂）。
_COUNT_ASKS = ("几件", "几个", "几条", "几次", "几天", "多少")

#: 以这些动词开头，是在**要求改动已有事务**。工具目前做不到（只能新建），
#: 所以必须明确拒绝 —— 否则「把周报改到下周三」会变成一条垃圾事务。
_MUTATE_PREFIXES = (
    "改", "换", "挪", "移", "推迟", "提前", "延后", "删", "取消", "撤",
    "重排", "调到", "改成", "换成",
)

#: 会**改状态**的动词。比 _MUTATE_PREFIXES 宽，因为它们常出现在句尾：
#: 「把它标完成」「这条删了」—— 句首那个词是「把它」，不是动词。
_STATE_VERBS = (
    "完成", "做完", "搞定", "放弃", "结束", "删", "取消", "撤销",
    "移到", "挪到", "延后", "延期", "提前", "推迟", "拖到",
    "改", "换", "重排", "改期", "往前挪", "往后推",
)

#: 指代已有对象的开头。后面跟状态动词就是在命令改动，不是在记事。
_REFERENTIAL_HEADS = ("把", "它", "这条", "那条", "这个", "那个", "此", "该")

#: 序数指代（「第一个改个时间」）也算 —— 主体不是动作，是上一轮的某一条。
_ORDINAL_HEAD_RE = re.compile(r"^第\s*[一二三四五六七八九十两0-9]+\s*(?:个|条|项|件)?")


def _looks_like_mutation(text: str) -> bool:
    if text.startswith(_MUTATE_PREFIXES):
        return True
    # 「把 X 标完成」「把它删了」：主体是已有对象 + 状态动词
    if text.startswith(_REFERENTIAL_HEADS) and any(v in text for v in _STATE_VERBS):
        return True
    # 「第一个改个时间」：序数指代 + 状态动词
    if _ORDINAL_HEAD_RE.match(text) and any(v in text for v in _STATE_VERBS):
        return True
    return False


class InputIntent(str, Enum):
    """一句话到底想干什么。

    区分三件事是这次事故的直接教训：把它们混成「是不是任务」一个布尔值，
    就会在「问」和「改」之间漏判，进而造出垃圾数据。
    """

    #: 像是要记一件新的事
    RECORD = "record"
    #: 在问信息
    QUESTION = "question"
    #: 要改动已有事务（目前不支持）
    MUTATE = "mutate"


class IntentKind(str, Enum):
    """开放说法的**粗分类**（P0.3 模型意图路由的闭集）。

    比 :class:`InputIntent` 细：把「招呼」「提问」「记一件新事」「改已有」
    「委派改代码」分开，拿不准落 ``unknown``，不许硬猜。

    模型只挑这些格子，不写库、不补事务字段；落库形状仍由规则层守。
    """

    #: 纯招呼 / 确认在不在，不是一件事（「早上好」「在吗」）
    GREETING = "greeting"
    #: 在问信息（「今天该做什么」「周报进展」）
    QUESTION = "question"
    #: 要记一件新的事（「下周二交周报」）
    RECORD = "record"
    #: 要改动已有事务（目前不支持，如实拒绝）
    UPDATE = "update"
    #: 要求改代码 / 委派执行（「帮我改 OpenMOS 的登录」）
    DELEGATION = "delegation"
    #: 拿不准 / 模型没给意见。上层回落既有规则基线或澄清，不硬落库。
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class IntentGuess:
    """一次意图粗分类的结果。

    :param kind: 闭集类别；``UNKNOWN`` 表示没把握
    :param confidence: 0..1；低置信上层转澄清，不硬落库
    :param source: 意见来源 ``"rule"`` / ``"model"`` / ``"none"``
    :param note: 给人看的备注（如降级原因），可为空
    """

    kind: IntentKind = IntentKind.UNKNOWN
    confidence: float = 0.0
    source: str = "none"
    note: str | None = None


#: 「够长就算有语境」的分界。短命令由动词信号兜住，带日期的长任务由时间信号
#: 兜住，剩下的短句（你好 / ok / 在吗 / 收到）由这条挡掉。
_RECORD_MIN_LEN = 10

#: 时间/紧迫标记。**正向**表：加词只会让更多句子**更愿意被记**，
#: 那是我们要的方向（反之做成负向黑名单，加词会让系统更爱乱记）。
#:
#: 刻意包含「要交」「记得」「务必」这类不带具体时间的紧迫词 ——
#: 「下周二要交的销售周报初稿」既有日期也有「要交」，任一命中即可。
_RECORD_TIME_MARKS = (
    "下周", "下个", "本周", "这周", "明天", "后天", "今天", "昨天",
    "月底", "月初", "早上", "上午", "中午", "下午", "晚上", "今晚", "明早",
    "点", "号", "月", "号前", "之前", "之前要", "别忘", "记得", "务必",
    "要交", "截止", "deadline", "要写", "要做", "要买", "要发",
)
# 注意：不收单字「得」——它会被子串命中「觉得 / 心得 / 得到」，把
# 「你觉得呢」这类反问误判成有时间标记的事务（真机误记成等候事务）。

#: 问句的**句尾**。见 :func:`is_confidently_recordable` 里那条负向判据。
_ASK_TAILS = ("呢", "吗", "么", "？", "?")

#: 只出现在问句里的词（**不是**「进展 / 情况」这类既能问也能当任务名的词）。
_ASK_WORDS = (
    "什么时候", "多久", "多少", "几点", "哪儿", "哪里", "多少钱",
    "是不是", "有没有", "能不能", "要不要", "为什么",
)


def is_confidently_recordable(text: str) -> bool:
    """这句话**像是**一件要记的事吗？**不通过就应当反问，而不是记下。**

    为什么要有这个函数：``read_intent`` 的最后一行是 ``return RECORD``，
    于是**任何没被认出来的句子都变成一条事务**。实测的真实对话里，
    ``你好`` 建了两条事务（真库 ``0277e93d`` / ``0fbbdb13``）——
    而 ``你好`` 既不是问句也不是指令，它只是**没被认出来**。

    判定是「**三个正向信号，任一满足**」，不是「三个都满足才记」：

    1. 以任务动词**开头** —— ``_TASK_VERB_PREFIXES``（复用，不另抄一份）
    2. 含时间/紧迫标记 —— 「下周二」「下午三点」「别忘了」「要交」
    3. **够长**（≥ :data:`_RECORD_MIN_LEN` 字）—— 长句自带语境

    方向是刻意的：**代价不对称**。问错一句 = 多一轮对话；
    记错一条 = 往用户的角色结构里塞脏数据，而角色**反过来驱动分类**，
    污染会自我强化。所以「没把握」必须往「问」的方向失败。

    2 和 3 是**正向**表：往里加词只会让更多句子**更愿意被记**，
    那正是我们要的方向；反之若做成负向黑名单，加词会让系统更爱乱记。

    :data:`_RECORD_MIN_LEN` 的来历：短命令（修窗户 / 交周报）由信号 1 兜住，
    带日期的长任务由信号 2 兜住，剩下的短句（你好 / ok / 在吗）由信号 3 挡掉。
    10 字是量出来的分界，不是拍脑袋。
    """
    stripped = text.strip()
    if not stripped:
        return False
    # 纯招呼不是一件要记的事：时间标记里的「早上/下午/晚上」会误伤
    # 「早上好」，这里先按招呼封闭集排除，不进后续信号判定。
    if is_greeting(stripped):
        return False
    # 纯暂缓表态同样不是要记的事：不进归属追问、不落库（与招呼对称）。
    if is_deferred(stripped):
        return False
    # **问句的形状先否掉**（V1.340）。
    #
    # 真机实测：「这周的周报呢」被记成了一条叫「这周的周报呢」的事务。
    # 它命中的是下面的时间标记（「这周」）—— 而那三个信号都是**正向**的，
    # 正向表天生分不清「这周要交的周报」和「这周的周报呢？」：差别只在
    # **句尾那一个字**，以及有没有一个要他动手的动词。
    #
    # 所以这里加一条**负向**判据，且只在没有任务动词时才生效 ——
    # 「记得问张总什么时候签」以动词开头，照样记；「什么时候签」不记。
    # 负向表的风险是不再记真任务，故判据收得很窄：只看句尾（呢/吗/？）
    # 与几个只出现在问句里的疑问词。
    if not stripped.startswith(_TASK_VERB_PREFIXES):
        if stripped.rstrip("。.，, ").endswith(_ASK_TAILS):
            return False
        if any(word in stripped for word in _ASK_WORDS):
            return False
    if stripped.startswith(_TASK_VERB_PREFIXES):
        return True
    if any(mark in stripped for mark in _RECORD_TIME_MARKS):
        return True
    # 「周五前把周报写完」（V1.488）：周几本身就是时间标记，表里只收了
    # 「下周 / 本周 / 这周」—— 光「周五前」漏了，8 个字又不到长句线，
    # 于是真话落到澄清卡。
    if _WEEKDAY_DEADLINE_RE.search(stripped):
        return True
    return len(stripped) >= _RECORD_MIN_LEN


def read_intent(text: str) -> InputIntent:
    """判断这句话是「记事 / 提问 / 改已有事务」。

    判定刻意**偏向拒绝**：宁可漏判（把问句当任务，行为退化但不毁数据），
    也不误放（造出垃圾事务或垃圾角色）。原因很直接 ——
    问错一句的后果是多一条脏记录，而拒错一句的后果是用户重打一遍。

    三层，从强到弱：

    1. 以动词开头要求改动 → ``MUTATE``
    2. 句尾问号，或以疑问词开头 → ``QUESTION``
    3. 含疑问词、句子够短、且**不是**以动作动词开头 → ``QUESTION``
       （第 3 条的「不是动作动词」很关键，否则「写清楚需求到底是什么」
       这类真任务会被误拒）
    """
    stripped = text.strip()
    if not stripped:
        return InputIntent.RECORD

    if _looks_like_mutation(stripped):
        return InputIntent.MUTATE

    if stripped[-1] in "？?" or stripped.startswith(_QUESTION_PREFIXES):
        return InputIntent.QUESTION

    # 句尾「吗」：「这个方案靠谱吗」不带问号也是 yes/no 问句。问句只读不落库，
    # 判错方向顶多是多答一句，不会造出脏事务 —— 与「把问句记成等候事务」的
    # 污染方向相反，这里可以放宽。「呢」不收：「你觉得呢」这类裸 prompt 仍
    # 回落兜底，交给澄清/模型层，不在规则里硬判。
    core = stripped.rstrip("？?！!。.，, ")
    if (core and core[-1] == "吗"
            and not core.startswith(_TASK_VERB_PREFIXES)):
        return InputIntent.QUESTION

    if (len(stripped) <= 14
            and not stripped.startswith(_TASK_VERB_PREFIXES)
            and any(word in stripped for word in _QUESTION_WORDS)):
        return InputIntent.QUESTION

    return InputIntent.RECORD


def is_question_like(text: str) -> bool:
    """是不是**在问**（兼容旧调用点）。"""
    return read_intent(text) is InputIntent.QUESTION


#: 「把 X …完 / 掉 / 一下」——有补语的在干活（V1.475）。
_HANDWORK_TAIL_RE = re.compile(r"(?:完|完事|掉|一下|一遍)$")
#: 「周五前 / 礼拜三之前 / 这周日前」——周几 + 截止口（V1.488）。
_WEEKDAY_DEADLINE_RE = re.compile(
    r"(?:周|星期|礼拜)[一二三四五六日天]\s*(?:前|之前|以前|为止|截止)"
)
#: 「帮我看看今天 / 给我查一下这周」（V1.484）：是来要一个视图，不是干活。
#: 此前「看」撞上动词表 → query_shaped 判 False → 整句落到「放到哪条脉络？」
_LOOK_AT_TIME_RE = re.compile(
    r"(?:帮我|给我|替我|帮忙)?(?:看|查|翻)(?:看|一下|一眼|下)?(?:今天|明天|后天|这周|本周|下周|本月|这个月|现在|眼下|手头|上午|下午|晚上|早上|中午)"
)


def query_shaped(text: str) -> bool:
    """这句像**在要一个视图**，而不是**在要求做某事**。

    给 :class:`~freeagent.services.chat.ChatService` 的只读优先路由用。
    放在这里而不是 chat 里，是因为词表归意图判定管 —— 抄一份到别处
    就会漂移，而漂移的表现是「这里拦得住、那里拦不住」。

    两条守卫，缺一不可：

    1. 不像要改已有事务（「把周报改到下周三」）—— 那要如实说做不到，
       不能拿一个视图糊过去。
    2. **不含任何动作动词**。判的是**子串**不是前缀：「把今天的会议纪要
       整理一下」里有「今天」，但它是叫你干活。这类句子被视图抢走比
       建错事务更糟 —— 它会**无声无息地没发生**。
    """
    if _looks_like_mutation(text):
        return False
    # 「这周五前把合同条款过完」（V1.475）：**「把」字干活句**。动词表里
    # 没有「过」，12 字以内落进「这周」视图 —— 他交代的事被答成一句
    # 「这周没有排进来的事」，**无声无息地没记上**。凡「把 X …完/掉/
    # 一下」这种补语句尾，算要干活，不是来要视图。
    if "把" in text and _HANDWORK_TAIL_RE.search(text.rstrip("。.！! ")):
        return False
    # 「帮我看看今天」：看的是**哪段日子**，不是在要一份材料（V1.484）。
    # 排在动词表之前 —— 「看」本身在动词表里，不先认就永远到不了下面。
    if _LOOK_AT_TIME_RE.search(text):
        return True
    if any(n in text for n in _NEGATED_DONE) and any(c in text for c in _COUNT_ASKS):
        # 「剩下几件没做」：剥掉「没做」再判 —— 剩下的「剩下几件」里没有动作。
        # 不剥就永远判成 False（「做」是动词表里的子串），这句就没救了。
        cleaned = text
        for frag in _NEGATED_DONE:
            cleaned = cleaned.replace(frag, "")
        return not any(verb in cleaned for verb in _TASK_VERB_PREFIXES)
    return not any(verb in text for verb in _TASK_VERB_PREFIXES)


#: 会动数据的意图格子。后置对账时，招呼 / 提问被模型判进这些格子必须压回。
WRITING_INTENT_KINDS = frozenset(
    {IntentKind.RECORD, IntentKind.UPDATE, IntentKind.DELEGATION}
)


def reconcile_intent(guess: IntentGuess, text: str) -> IntentGuess:
    """模型意图意见过规则后置对账；冲突时保守回落规则基线。

    **规则是已守闸门的事实判断**，模型只在规则不反对时采信。回落方向一律朝
    只读 / 规则基线：宁可漏委派、漏记事，也不把招呼、提问落进会动数据的格子
    （与 ``is_confidently_recordable`` 同一条代价不对称纪律）。

    对账顺序（从强到弱）：

    1. 规则判招呼 → 意见必须是 ``GREETING``，否则压回问候；
    2. 规则判提问 → 意见不得进写格，否则压回 ``QUESTION``（只读不落库）；
    3. 规则判改已有 → 模型新建 / 委派压回 ``UPDATE``；
    4. 规则判记事 → 模型委派误判压回 ``RECORD``，不走委派追问。

    回落时 ``source`` 标 ``"rule"``、置信度归零，并在 ``note`` 写明压回原因；
    模型 ``UNKNOWN`` 原样保留（拿不准不是冲突，交给上层澄清 / 回落基线）。
    """
    if is_greeting(text):
        if guess.kind is not IntentKind.GREETING:
            return IntentGuess(
                kind=IntentKind.GREETING, confidence=0.0, source="rule",
                note="规则后置对账：招呼压回问候",
            )
        return guess

    intent = read_intent(text)

    if intent is InputIntent.QUESTION:
        if guess.kind in WRITING_INTENT_KINDS:
            return IntentGuess(
                kind=IntentKind.QUESTION, confidence=0.0, source="rule",
                note="规则后置对账：提问压回只读",
            )
        return guess

    if intent is InputIntent.MUTATE:
        if guess.kind in (IntentKind.RECORD, IntentKind.DELEGATION):
            return IntentGuess(
                kind=IntentKind.UPDATE, confidence=0.0, source="rule",
                note="规则后置对账：改已有压回",
            )
        return guess

    # 规则记事：模型误判改已有 / 委派，都压回记事（与规则 MUTATE 句压回 UPDATE 对称；
    # 规则已排除明确改已有动词，模型在记事句上的 UPDATE 证据弱，保守回落规则基线）。
    if guess.kind in (IntentKind.DELEGATION, IntentKind.UPDATE):
        return IntentGuess(
            kind=IntentKind.RECORD, confidence=0.0, source="rule",
            note="规则后置对账：记事压回，不走改已有 / 委派",
        )
    return guess


def rule_intent_guess(text: str) -> IntentGuess:
    """规则基线意图意见（与探针 ``rules_intent`` 同源），``source="rule"``。

    模型拿不到意见 / 开关关时，主线回落这一份；它和既有 ``read_intent``
    三分支一一对应，不新增行为。
    """
    if is_greeting(text):
        kind = IntentKind.GREETING
    else:
        base = read_intent(text)
        if base is InputIntent.QUESTION:
            kind = IntentKind.QUESTION
        elif base is InputIntent.MUTATE:
            kind = IntentKind.UPDATE
        else:
            kind = IntentKind.RECORD
    return IntentGuess(kind=kind, confidence=0.0, source="rule")


def resolve_intent(
    text: str, llm, *, enabled: bool, context: str = ""
) -> IntentGuess:
    """主线意图解析的唯一入口。

    - 开关开、且模型给得出**非 unknown** 意见 → 模型意见过规则后置对账；
    - 其余情况（开关关 / 模型无意见 / 模型 unknown / 降级）→ 回落规则基线。

    模型 ``unknown`` 不是冲突，也不该被当成一个写格；按拿不准处理，交回基线。

    :param context: 组装好的近期上下文文本（空串 = 没读到可带的上下文）。
        只用于帮模型理解指代 / 省略；不改变规则闸门的写库判断。
    """
    if enabled and llm is not None and getattr(llm, "can_classify_intent", False):
        try:
            guess = llm.classify_intent(text, context=context)
        except Exception:  # 模型降级 / 传输失败：回落规则基线，主线不崩
            return rule_intent_guess(text)
        if guess.source == "none":
            return rule_intent_guess(text)
        if guess.kind is IntentKind.UNKNOWN:
            # 拿不准不是冲突：原样交回上层转澄清，不压回规则记事 —— 压回记事
            # 会把「我没听懂」伪装成一条事务，失败方向必须是「问」。
            return guess
        return reconcile_intent(guess, text)
    return rule_intent_guess(text)


def guess_to_input(guess: IntentGuess) -> InputIntent:
    """粗分类映射回既有三分支（记事 / 提问 / 改已有）。

    委派在 Repl 里走既有 ``parse_delegation`` 委派流；落到这一步的委派
    意见按记事保守处理，不新造写口。招呼在入口已被 ``is_greeting`` 截走。
    """
    if guess.kind is IntentKind.QUESTION:
        return InputIntent.QUESTION
    if guess.kind is IntentKind.UPDATE:
        return InputIntent.MUTATE
    return InputIntent.RECORD


NOT_A_TASK_HINT = (
    "我只会做两件事：记一件事（说人话）、执行命令（/today、/task 等）。\n"
    "你这条像是问句 —— 查看用命令：/today 今天要动的，/all 全部，"
    "/task <id> 看某一条的上下文。"
)

# V1.339：``CANNOT_MUTATE_HINT`` 已退场 —— 它说的是「我还没学会改已有的一条」，
# 而改（完成 / 放下 / 改期）现在真做了。留着它只有一个作用：让人以为某处还在
# 通往那个死胡同。拒绝文案的真源在 ``services/chat.py::ChatService._cannot_mutate``。


@dataclass(frozen=True, slots=True)
class DelegationIntent:
    """一句自然语言里「要改哪个项目、改什么」的**结构化**抽取结果。

    ## 为什么让模型抽，而不是规则剥

    第一版是「从句子里剥掉动词与项目名，剩下的就是要做的事」。它必然出错：
    「帮我改一下 README」剥出来是空的；「把 greet 函数改成返回你好」剥出来
    是「greet 函数返回你好」而不是「把 greet 函数改成返回你好」——
    **动词本身就是要求的一部分**。

    规则只在写表的人和用户说同一句话时成立。所以这件事交给模型，产出
    **结构**而不是字符串。

    ## 字段都可能为空 —— 那不是失败

    用户常常只说一半（「我要改 XiaoYuan」没说改什么）。空字段由上层**追问**
    补齐，而不是硬猜：猜出来的简报会被发出去让执行器改代码。
    """

    #: 要改的项目名。**必须原样取自**给定清单；抽不出是空串。
    project: str = ""
    #: 要做的事。抽不出是空串。
    brief: str = ""
    #: 这句话**到底是不是**在要求改代码。False 时上面两项无意义。
    is_delegation: bool = False

    def __bool__(self) -> bool:
        return self.is_delegation

@runtime_checkable

class LLMProvider(Protocol):
    """助手智能能力的统一接口。"""

    def classify(
        self, text: str, role_hints: Sequence[RoleHint]
    ) -> ClassificationResult:
        """推断事务形状（动作/等候/提醒）与角色候选。

        置信度不足时必须返回 ``need_clarification=True`` 并带上
        ``clarifying_question``，由上层去问用户 —— 不允许静默猜测。
        """
        ...

    @property
    def can_select_view(self) -> bool:
        """这个实现**是否真的会在** ``select_view`` 上给出意见。

        必须区分两件被 ``None`` 混在一起的事：

        - 「我看了，没匹配上任何视图」（真意见）
        - 「我压根不做选路」（``RuleBasedProvider``）

        混起来的后果很具体：离线路径下每个问句都会被当成「没匹配」，
        于是全部打上「猜的」标记，用户一开口就看到免责声明。

        所以：``RuleBasedProvider`` 为 ``False``，``DeepSeekProvider`` 为
        ``True``；上层据此决定是采信还是继续用关键词表。
        """
        ...

    def parse_delegation(
        self, text: str, known_projects: Sequence[str]
    ) -> DelegationIntent:
        """抽「要改哪个项目、改什么」。**抽不出就说抽不出。**

        ``known_projects`` 是授权清单里的项目名，``project`` **必须原样取自**
        它 —— 自创名字一律丢弃。闭集是这条接口的安全边界，与
        :meth:`select_view` 同一条道理。
        """
        ...

    def select_view(
        self, text: str, views: Sequence[tuple[str, str]], context: str = ""
    ) -> str | None:
        """从**封闭集合** ``views`` 里挑一个最贴切的视图名，挑不出返回 ``None``。

        ``views`` 是 ``(名字, 中文说明)`` 的序列。说明由拥有视图的那一层
        给出 —— 每个视图「到底显示什么」是领域知识，放在视图旁边才不会
        和实现漂移；本方法只负责把选择收窄到这些名字之内。

        这只决定「**读哪张表**」，不产出任何事实 —— 事实仍由规则读库渲染。
        所以它可以交给模型：语义理解是模型的强项，而「答案必须等于数据」
        这条地基并没有被动摇。

        契约（实现必须遵守）：

        - 只能返回 ``views`` 里的名字，**或** ``None``。自创名字一律丢弃
          并当 ``None`` 处理 —— 封闭集是这条接口的安全边界。
        - ``None`` 是**一等公民**，不是失败。用户问「你这周过得咋样」
          就该是 ``None``。若没有这个出口，模型会被迫挑一个，于是
          「不确定」就被渲染成了「自信地答错」。
        - ``context`` 是组装好的近期上下文（空串 = 无），只用于理解指代 / 省略，
          不补充上下文之外的事实。
        """
        ...

    @property
    def can_classify_intent(self) -> bool:
        """这个实现**是否真的会在** ``classify_intent`` 上给出意见。

        与 :attr:`can_select_view` 同一条道理：必须区分「看了没匹配上」
        和「压根不做意图路由」。规则实现为 ``False``，真模型为 ``True``；
        上层据此决定采信还是继续用规则基线。
        """
        ...

    def classify_intent(self, text: str, context: str = "") -> IntentGuess:
        """把一句话粗分类到 :class:`IntentKind` 闭集。

        契约（实现必须遵守）：

        - 只返回闭集里的类别；闭集外一律按 :attr:`IntentKind.UNKNOWN` 处理；
        - 拿不准返回 ``UNKNOWN``（一等公民，不是失败）—— 不确定被渲染成
          自信答错，比承认不知道代价大；
        - 模型只判类别，不写库、不补事务字段，不产出事实；
        - ``context`` 是组装好的近期上下文（空串 = 无），只用于理解指代 / 省略，
          不补充上下文之外的事实；
        - 异常 / 超时 / 离线由上层回落规则基线，行为与规则基线一致。
        """
        ...

    def refine_title(self, text: str) -> str:
        """把一段口语化输入收敛成一句话标题。"""
        ...

    def split_steps(
        self, task: TaskRef, instruction: str | None = None
    ) -> tuple[str, ...]:
        """把大事务拆成几个步骤。

        **只拆，不排序。** 不得产出优先级判断。
        """
        ...

    def draft(self, task: TaskRef, instruction: str) -> str:
        """产出一份可供用户圈改的结构化草稿。"""
        ...

    def suggest_schedule(
        self, task: TaskRef, signals: Sequence[SignalRef]
    ) -> str:
        """把排序信号渲染成一句建议文本。

        只描述信号，**不得给出优先级结论**。
        """
        ...

    def phrase(
        self,
        facts: Sequence[str],
        *,
        tone: str = "",
    ) -> str | None:
        """把规则算好的事实卡片组织成一句自然中文回复。

        这是**表达层**：模型只负责把给定事实说成人话，**不许补
        ``facts`` 之外的经历、承诺、项目或评价**。给不出合格措辞
        （离线、调用失败、输出为空）时返回 ``None``，由上层回退规则
        模板 —— 与 :meth:`select_view` 的 ``None`` 一等公民同一条道理。

        :param facts: 规则从库里算出的事实条目；名称、数字、时间原样保留
        :param tone: 语境提示（如「招呼」），不提供新事实
        """
        ...

    def read_document(
        self,
        *,
        name: str,
        text: str,
        instruction: str,
    ) -> str | None:
        """按用户那句话的要求，回答**刚发来的这份文件**。

        ``text`` 是 :mod:`freeagent.services.doc_text` 抽出来的纯文本
        （已经截断过），``instruction`` 是用户随文件打的那句话。

        为什么这是一个独立方法，而不是复用 :meth:`phrase` 或
        :meth:`draft`：

        - :meth:`phrase` 的契约是「只能复述 facts」，而读文件**必须**允许
          模型对内容做归纳、比较、抽取 —— 那是它的全部价值；
        - :meth:`draft` 的契约是产出带 ``[TODO]`` 的骨架，与「回答一个问题」
          是两种产物。

        混用的后果不是报错，是**两边都变松**：``phrase`` 的「不许补事实」
        一旦为读文件让步，别处的表达层也会跟着敢编。

        三条硬要求（实现必须遵守）：

        - **只许用 ``text`` 里的内容**。文件里没有的事实要说「文件里没提」，
          不许用常识补齐 —— 用户拿这句话当依据做决定。
        - 数字、日期、人名**原样保留**，不做单位换算或四舍五入。
        - 说不出话（离线 / 调用失败 / 返回空）时返回 ``None``。上层据此
          回「读得出字但不能替你读」，而不是回一段编出来的总结。
        """
        ...
