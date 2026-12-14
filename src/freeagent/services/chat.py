"""对话入口：把一句白话变成「一次对你数据的回答」或「一次记录」。

为什么有这个模块
----------------
上一轮修 bug 时撞上两件冲突的事：

1. 问一句「周报进展怎么样」会被当成一件要记的事，造出垃圾角色；
2. 但如果一律拒答，「用了才知道好不好用」就落空了 —— 用户要能**问**，
   才能判断这工具值不值得用。

所以这里的职责很窄，也刻意窄：

* **只读地回答**关于你自己数据的问题（今天做什么 / 进展如何 / 为什么排第一）
* **只新建**事务
* **不改动**任何已有事务

最后一条是刻意的。上一轮刚花力气堵住「一句话改错数据」，
这轮如果顺手加一堆自然语言改操作，等于把刚修的坑重新挖开。
所以要改已有事务时，这里会如实说「做不到，请用 X」，而不是猜一个动作去改。

路由是**纯规则**的：不调模型也能用，且完全确定、可测。
配了 Key 也不走模型路由 —— 会改数据的入口，路由层必须可预测。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
import contextlib
from datetime import date, datetime, timedelta
from enum import Enum

from ..domain import (
    ArtifactStatus,
    FreeAgentError,
    ScoredTask,
    Task,
    TaskKind,
    TaskState,
)

log = logging.getLogger(__name__)
from typing import TYPE_CHECKING

from ..services.clock import Clock
from ..services.capture import capture_task
from ..services.mutate import (
    DONE,
    DROP,
    RESCHEDULE,
    Mutation,
    apply_mutation,
    delete_target_hint,
    is_delete_request,
    pick_target,
    plan_mutation,
)
from ..services.dialogue import (
    VIEW_PHRASE,
    TurnPlan,
    build_messages,
    build_speak_messages,
    parse_plan,
)
from ..services.receipt import receipt_line, speak_day
from ..services.intent import (
    CLARIFY_OPTIONS,
    DEFER_REPLY,
    GREETING_REPLY,
    UNDO_AMBIGUOUS_REPLY,
    UNDO_EMPTY_REPLY,
    clarify_option_reply,
    clarify_write_selected,
    is_deferred,
    is_greeting,
    is_undo,
    pleasantry_reply,
    UNDO_RECENT_AMBIGUOUS_REPLY,
    UNDO_RECENT_MINUTES,
)

if TYPE_CHECKING:  # 环：capability 要 ChatReply，这里只出现在标注里
    from .capability import CapabilityRouter, CapabilityView
from ..services.llm.provider import (
    InputIntent,
    IntentKind,
    RoleHint,
    guess_to_input,
    is_confidently_recordable,
    query_shaped,
    read_intent,
    resolve_intent,
)
from ..services.roles import RoleService
from ..services.restore import RestoreService
from ..services.sorting import score_and_sort
from ..services.tasks import TaskService
from ..storage.repos import TaskRepo

__all__ = [
    "ChatReplyKind",
    "ChatItem",
    "ChatReply",
    "ChatService",
    "CAN_DO",
    "TASK_DRAFTS",
    "TASK_DRAFTS_NOTE",
]


class ChatReplyKind(str, Enum):
    """回复类型。界面靠它决定怎么渲染。"""

    ANSWER = "answer"      # 回答了一个只读问题
    RECORDED = "recorded"  # 记下了一件事
    CLARIFY = "clarify"    # 需要用户补一个选择
    CANNOT = "cannot"      # 做不到（如实说，不猜一个动作糊过去）
    HELP = "help"          # 在问「你能做什么」


@dataclass(frozen=True, slots=True)
class ChatItem:
    """回复里带的一条事务。结构化数据交给界面渲染，不塞进 text 里。"""

    task_id: str
    short_id: str
    title: str
    roles: tuple[str, ...]
    kind_label: str
    state_label: str
    total_weight: int = 0
    reasons: tuple[str, ...] = ()
    detail: str = ""
    scheduled_for: str | None = None


@dataclass(frozen=True, slots=True)
class ChatReply:
    kind: ChatReplyKind
    text: str
    items: tuple[ChatItem, ...] = ()
    #: 可点的后续问题。让用户不用每次都打字。
    suggestions: tuple[str, ...] = ()
    task_id: str | None = None
    #: 命中了哪条路由（``"today"`` / ``"waiting"`` / ``"role"`` …）。
    #:
    #: **纯观测字段，不参与任何判断。** 加它是因为原先没法回答一个
    #: 基础问题：「它到底选了哪个视图？」—— 只能从 text 里反推，而
    #: 兵底兵到「今天」时输出和真问「今天」**一模一样**，于是「路由错了」
    #: 这件事在测试里根本不可见。一个把所有问题都路由到今天的实现，
    #: 能通过当时全部测试。
    route: str = ""
    #: True = 没匹配上任何路由，这是**兵底猜的**。
    #:
    #: 它和 ``route`` 是一对：光看 ``route`` 分不清「用户真问今天」和
    #: 「问了个别的、我猜成今天」。这两种必须能被区分，否则用户会把
    #: 猜测当成答案 —— 那比明说「我不知道」危险得多。
    inferred: bool = False
    #: 这条答复里若含「今天」这个绝对日期，记下它生成于哪天（YYYY-MM-DD）。
    #:
    #: 客户端回放历史时据此把过期日期刷新成当天 —— 服务端不落地任何历史。
    #: 只有 today 这条路会填（文本里的 ``{view.day}`` 是生成时冻进去的），
    #: 其余答复保持空串。
    generated_at: str = ""
    #: **结构化事实**：``(标签, 值)`` 的列表，专门喂给措辞层（V1.347）。
    #:
    #: 为什么不只给 ``text``：把一整句模板递给模型，它得自己从「排在明天，
    #: 截止 12 月 18 日，明天提醒你」里反解出哪个字是日期、哪个是提醒 ——
    #: 而实测的错正是「把哪天吞掉」。给成表之后日期是**一个字段的值**，
    #: 它照抄就行，服务端校验也从「数字在不在句子里」升级到「日子在不在
    #: 表里」（见 ``_invents_a_day``）。
    #:
    #: 空 = 这一屏还没转成表（老路径），措辞层退回用 ``text`` 当原料。
    facts: tuple[tuple[str, str], ...] = ()


#: 开头就告诉用户能问什么 —— 猜谜语式的助手没人会用第二次。
CAN_DO: tuple[str, ...] = (
    "今天该做什么",
    "我在等什么",
    "有什么提醒",
    "我上周完成了什么",
    "家庭那边有什么",
    "周报进展怎么样",
    "为什么这条排第一",
)

_TODAY_WORDS = ("今天", "现在", "先做", "先干", "优先", "安排", "做什么", "干什么")

#: 「这周」必须排在 ``_TODAY_WORDS`` **之前**判（V1.346）。
#: 「我这周有什么安排」里的「安排」会把它拽去 today —— 问的是七天，
#: 答的是一天，而屏幕上完全没有迹象说明答错了。
_WEEK_WORDS = ("这周", "本周", "这礼拜", "这星期", "本周内", "接下来几天", "未来七天")

#: 「让它做」的**任务稿**（V1.194）。
#:
#: 和 ``CAN_DO`` 的差别不是长短，而是**这句子发出去以后谁来干**：
#: ``CAN_DO`` 是问句，进了 ``ChatService`` 由规则层答（读已经记下的事）；
#: 这里是**交给引擎的活**，稿子要写满对象 / 动作 / 输出 / 边界 —— 人点一下
#: 把它整段填进输入框，改两个词再点「派活」，不必自己会写 brief。
#:
#: 定稿的两条规矩（照 Today AI 的做法抄的是这两条，不是抄它的文案）：
#:
#: 1. **每条都带边界**（「不要改任何文件」「拿不准先停下问我」「没有依据
#:    不要写」）。护栏写在稿子里，比写在旁边的小字有用：旁边的小字会被
#:    略过，稿子里那句会被一起发出去。
#: 2. **只写引擎真能做的**。稿子里出现「邮件」「日历」「微信」这类本仓没有
#:    通道的东西，就是把人骗进一次注定失败的派活 —— ``test_web_chat_start``
#:    里有一条反向守卫盯这几个词。
#:
#: 每项四个字段，各自有明确归宿：
#:
#: * ``emoji`` —— 一列的扫读锚点。四张同形白卡并排时，人先认符号再看字。
#: * ``title`` —— 一行，动词开头（它在回答「我能让它干什么」）。
#: * ``subtitle`` —— 一行，说清**交付什么**。卡片上人只读这一行；写长了两行
#:   就被 ``-webkit-line-clamp`` 截掉，等于没写。
#: * ``draft`` —— 整段进输入框的那份活：对象 / 动作 / **交付形态与篇幅** /
#:   边界 / **交付后追问一句**。
#:
#: V1.197 补的是后两段（交付形态 + 交付后追问）。照 Today AI 的灵感卡看明白
#: 一件事：它每张卡把「做成什么样」（HTML、400–600 字、两分钟读完）和
#: 「做完要问什么」都写进了提示词本身。缺这两段，模型交回来的东西**形状
#: 每次都不一样**，人还得再说一遍要什么 —— 那一步本来可以省掉。
TASK_DRAFTS: tuple[dict[str, str], ...] = (
    {
        "emoji": "🗺️",
        "title": "把项目过一遍",
        "subtitle": "只读代码与文档，说清做到哪一步、哪里没收尾",
        "draft": "读这个项目里的代码与文档，说清现在做到哪一步、哪里明显没收尾"
        "（指到文件与位置）。交付一份 500 字以内的清单，按「已完成 / 半成品 / "
        "没开始」分三段。不要改任何文件，也不要跑会写盘的命令。做完后问我在哪一条上最想接着做。",
    },
    {
        "emoji": "🔧",
        "title": "修一个问题",
        "subtitle": "只改必要处，跑测试并把命令与结果贴出来",
        "draft": "复现并修掉这个问题：____。只改必要的地方，改完跑相关测试，"
        "把命令与结果贴出来。拿不准就先停下问我，不要顺手重构。"
        "做完后告诉我这次改动可能牵连到哪些位置，由我决定要不要一起改。",
    },
    {
        "emoji": "📄",
        "title": "写一份简报",
        "subtitle": "500 字以内，每条结论标来源（文件 + 位置）",
        "draft": "读这个目录里的资料，写一份 500 字以内的简报，每条结论后面标来源"
        "（文件 + 位置）。没有依据的地方不要写，宁可不写。交付前先列你看过哪几个文件。"
        "做完后问我要不要换个角度再来一版。",
    },
    {
        "emoji": "🔍",
        "title": "按规矩自查",
        "subtitle": "逐条给依据，只报不改",
        "draft": "按这个目录的 AGENTS.md 自查当前改动：文件行数上限、不许新增依赖、"
        "改动是否同步了相关文档。逐条给依据（文件 + 行号），不要动手改。"
        "做完后把「必须改」与「可以不改」分开列，由我决定动哪一条。",
    },
)

#: 第二组顶上那行「凭什么摆这四条」。
#:
#: 灵感卡最该学的一处不是卡片，是**推荐要说得清依据**：Today 那条推送前面
#: 先写「你的算力散热这条线正需要材料、工艺、零件连成一张地图」，再给卡。
#: 说不出来历的推荐就是广告，人点两次就会当它随机。
#:
#: 这句必须是**真的**（``test_web_chat_start`` 钉着）：这四件都只碰本地目录
#: 与测试，本仓确实没有邮件 / 日历 / 微信这些通道 —— 写假依据比不写更坏。
TASK_DRAFTS_NOTE = "这四件只用你本地目录里的文件与测试，不碰邮件、日历 —— 本仓没有那些通道。"

#: 问「**有哪些**脉络 / 角色」的词。
#:
#: 这一组**不是**为了「某条脉络名下的事」——那个由 ``_match_role``
#: （真名匹配）负责，不需要词表。这里管的是**列举**：句子里一个具体
#: 脉络名都没有，只在问「一共有哪几条」。
#:
#: 踩过的坑：原先 ``role`` 这条路上是 ``if role is None: return None``，
#: 而「没点名」被当成了「没有这条信息」—— 于是问脉络拿到今天视图。
#: **漏了还不报错**，只是悄悄退回兜底，用户看到自信的错误答案。
#:
#: 刻意只用「脉络 / 角色」这两个词，不用「有哪些」这种壳子：「有哪些」
#: 太泛，会把「有哪些提醒」也拽进来（那是 reminders）。
_ROLE_LIST_WORDS = (
    "脉络", "角色",
    "有哪些角色", "哪些角色", "什么角色",
    "角色列表", "脉络列表",
)
_WAITING_WORDS = ("等谁", "在等", "等什么", "卡住", "等候")
_REMINDER_WORDS = ("提醒", "会不会忘", "别忘")
_DONE_WORDS = ("完成", "做完", "搞定", "结束", "交付了")
_WHY_WORDS = ("为什么", "凭什么", "排第", "排最前", "原因")

#: 「什么时候到期」这一类**只要那一天**的问句（V1.340）。
#: 与 ``_WHY_WORDS`` 一样是先行判据：判错了顶多答得浅一点，不会动库。
#: 「排」不收 —— 「排第几」是 why，不是 due。
_DUE_WORDS = ("什么时候", "到期", "截止", "哪天", "几号", "什么时候到", "due")
_PROGRESS_WORDS = ("进展", "进度", "到哪", "怎么样了", "什么情况", "咋样", "怎么样")
_ALL_WORDS = ("全部", "所有", "清单", "一览", "有什么事务", "未结束")

#: 只读优先路由的长度上限。
#:
#: 「你能做什么」的结构。**不是词表** —— 词表被下一种说法击穿
#: （实测：词表里有「能做什么」，真人说「可以做什么」，差一个字就 miss）。
#:
#: 两个形态，都要覆盖：
#: 1. ``能|可以|会|可`` + 可选人称 + 可选动词 + 疑问词
#:    —— 人称与动词**各可缺席**：「能帮我做啥」里两个都在，
#:    而「能做什么」里两个都不在。所以是两个独立的可选组，不是一个。
#: 2. ``有什么|有哪些`` + 能力名词 —— 「有什么功能」不含「能」字。
#:
#: 末尾的疑问词含 ``嘛``，覆盖「能做嘛？」这类口语。
#:
#: ⚠️ 能力名词**只列这四个**：加「提醒」会把「有什么提醒」误判成求助，
#: 而那是个真问题（答案该是数据）。宁可少认求助，也不能把问题当求助。
_HELP_STRUCTURE_RE = re.compile(
    r"(能|可以|会|能够|可)\s*(帮我|帮忙|替我|给我)?\s*(做|干|搞|办)?\s*"
    r"(什么|啥|哪些|哪个|嘛)"
    r"|有什么\s*(功能|用法|能力|命令)"
    r"|有哪些\s*(功能|用法|能力|命令)"
)

#: 「全部未结束的事」7 个字就该当查询；「下周二要交的销售周报初稿」14 个字
#: 是在记事。查询是**短语**，指令是**句子** —— 用长度把它们粗略分开，
#: 比再加一堆词表可靠（词表会被下一种说法击穿，而长度不会）。
#: 「未结束」的**闭集**。
#:
#: 刻意写成闭集而不是取反（``not in (DONE, DROPPED)``）：新增一个状态时
#: 闭集不会被自动算错，而取反会 —— 新状态会悄悄被当成「未结束」。
#:
#: 踩过的坑：这里原先写 ``not t.state.is_terminal``，而 ``TaskState``
#: **没有** ``is_terminal`` 这个属性（真跑才炸：属性名是照记忆写的，
#: 不是查的）。凡是自己编的属性名，先查。
_OPEN_STATES: frozenset[TaskState] = frozenset(
    {TaskState.INBOX, TaskState.ACTIVE, TaskState.BLOCKED}
)

_VIEW_QUERY_MAX_LEN = 12

#: 「记一件事」点过之后，这一句要**多长**才敢直接落库（V1.333）。
#:
#: 他点过按钮，意愿已经明确，`is_confidently_recordable` 那三个启发式信号
#: （动词开头 / 时间标记 / ≥10 字）就不该再拦一遍 —— 那是**用猜测否定他
#: 说过的话**。真机复现：「周五前给张总报价」9 个字，三条信号一条不中，
#: 于是点了「记一件事」还是被问第二遍。
#:
#: 但仍留一个下限：4 个字的「那个东西」落成任务就是一条脏数据，而且这类
#: 短指代多半是**接着上一个问题**说的，不是新的一件。8 字是这一档的分界
#: （「周五前给张总报价」9 字过、「那个东西」4 字不过）。
_EXPECT_WRITE_MIN_LEN = 8

#: **封闭**视图集：``(名字, 中文说明)``。
#:
#: 说明在这里而不在 LLM 那一侧，因为「这个视图到底显示什么」是领域知识 ——
#: 放在视图旁边才不会和渲染逻辑漂移。LLM 只能从这些名字里**选**，
#: 自创的名字一律丢弃（封闭集就是这条接口的安全边界）。
#:
#: 注意说明是给**模型**读的，必须把易混的区分写清楚 —— 下面 ``closed`` 与
#: ``today`` 的区别就是评测里那条「我这周有什么安排」的直接成因。
_VIEWS: tuple[tuple[str, str], ...] = (
    ("today", "今天要动的事（已把逾期的顺延进来，再按提示信号排序）"),
    ("week", "从今天起七天内排着的事 —— 「这周我得盯哪几件」"),
    ("waiting", "卡住的：正在等别人、等回复、被别的事挡住的事"),
    ("reminders", "设了提醒但还没到点的事"),
    ("why", "某一条为什么排在这个位置、为什么它该先做"),
    ("progress", "某一条现在到哪一步了"),
    ("all", "全部还没结束的事，不限日期"),
    ("closed", "某个**时间段**内已经做完的事（本周/上周/最近N天）"),
    ("role", "某个脉络（角色）名下的事；**也包括**「我有哪些脉络/角色」这类**列举全部**的问题 —— 后者不需要点名任何一条"),
)

_RANGE_TOKEN_RE = re.compile(r"最近\s*(\d+)\s*(天|周|个月)")
_LAST_WEEK_RE = re.compile(r"上上周|上周|上星期|上个星期")
_THIS_WEEK_RE = re.compile(r"这周|本周|这星期")
_TODAY_ONLY_RE = re.compile(r"今天|今日")
_YESTERDAY_RE = re.compile(r"昨天|昨日")

#: 提问时把疑问词剥掉，剩下的才可能是事务名。
_QUESTION_NOISE = (
    "为什么", "凭什么", "排第几", "排最前", "原因", "进展", "进度", "怎么样了",
    "怎么样", "什么情况", "到哪", "咋样", "什么", "哪", "怎么", "如何", "吗",
    "呢", "？", "?", "我", "现在", "一下", "那条", "这条", "它的", "了",
)

#: ``ArtifactStatus`` 是纯字符串枚举，没有 ``.label``（不像 ``TaskState``），
#: 所以中文标签得自己给。之前漏了这条，演示库里一有草稿就 500 ——
#: 而当时的测试数据恰好没有草稿，所以那条分支从没被执行过。
_ARTIFACT_STATUS_LABEL = {
    ArtifactStatus.DRAFT: "草稿",
    ArtifactStatus.ACCEPTED: "已采纳",
    ArtifactStatus.SUPERSEDED: "被取代",
}

def _strip_also(text: str, also: Sequence[str]) -> str:
    """主句里去掉「另外那几件」的原话（V1.352）。

    只认**原话是子串**这一种情况：模型把第二件改写过一个字，这里就什么都不做 ——
    留一条长标题是可恢复的小瑕疵，把它没说的字删掉则是在改用户的话。
    """
    out = text
    for piece in also:
        if piece and piece in out:
            out = out.replace(piece, "", 1)
    cleaned = out.strip(" \t，,、；;。：:")
    return cleaned or text


def _follow_up_sentence(title: str) -> str:
    """「这条接下来怎么安排」——按钮上的句子，用标题点名（V1.342）。

    为什么不用「它」：按钮会留在屏幕上很久，用户隔十几分钟再点它时，
    「它」早已不知道指谁；标题是稳定的把手，模型按标题认、服务端按标题
    找，两条路都接得住。为什么不留命令：按钮上印 ``/task <id>`` 是让
    用户替我记语法（V1.231 同一条），而且他要自己抄 id。
    """
    short = title.strip() or "这件事"
    if len(short) > 14:
        short = short[:14] + "…"
    return f"「{short}」接下来怎么安排"


def _invents_numbers(spoken: str, facts: str) -> bool:
    """模型说出的数字是否**全都出现在事实里**（V1.343）。

    只查阿拉伯数字（``3``、``15:00``、``12``）。中文数字刻意不查：中文里
    「一两句」「一会儿」是修辞而不是数据，查它会把好句子误杀。宁可漏查
    一个中文数字，也不要让秘书不敢说「今天两件」—— 而阿拉伯数字正是
    「明天 15:00」这类硬事实的写法，那才是错的代价最大的一类。

    中文数字那半边由 :func:`_promises_a_reminder` 兜住：**承诺提醒**是
    用户会当真的一件事，事实里没有提醒就不许说。
    """
    allowed = set(re.findall(r"\d+", facts))
    return any(tok not in allowed for tok in re.findall(r"\d+", spoken))


#: 这些「下一步」是**给系统的动作**，不是给用户的一句话（V1.345）。
#: Web 实测里模型原样念了出来：「建议先把这件事想做到什么程度说清楚」——
#: 一个秘书不会这样跟你说话，他会说「要不要我先出一版提纲」。
_META_HINTS = ("说清楚", "先说明", "补一句", "补齐")


def _is_meta_hint(hint: str) -> bool:
    return any(w in hint for w in _META_HINTS)


def _promises_a_reminder(spoken: str, facts: str) -> bool:
    """它是不是承诺了一件**不会发生**的提醒（V1.343）。

    真机同类的错不是数字写歪，而是**多承诺一个动作**：「记下了，九点半
    提醒你」——事实里根本没有提醒（这一条只排了日期）。数字查不到它
    （中文写法），用户却会等到九点半，然后发现没人叫他。

    **判的是承诺，不是这个词**（V1.350 实测）：第一版写成「出现『提醒』就
    算承诺」，于是「提醒没设，要的话我再补上」这种**如实说明**也被判成
    编造，整句退回模板 —— 用户看到的就是那口模板腔。否定的说法先放行，
    剩下才算承诺。
    """
    if "提醒" in facts:
        return False
    if any(no in spoken for no in _NO_REMINDER_WORDS):
        return False
    return any(promise in spoken for promise in _REMINDER_PROMISES)


#: 用户一句话里表示「问时间」的词。命中它们时，回答**必须**带一个时间。
_WHEN_WORDS = ("什么时候", "到期", "哪天", "几号", "几点", "多久", "截止")

#: 记事事实表里「没有提醒」那一行的值（V1.347）。单独成常量是因为它同时
#: 出现在两处判断里：念不念「提醒」（``_maybe_voice``）与那一行写什么。
_NO_REMINDER = "没设"

#: 这些话是在说「**没有**提醒」，不是承诺 —— 先放行再谈承诺（V1.350）。
_NO_REMINDER_WORDS = (
    "提醒没设",
    "没设提醒",
    "没有提醒",
    "不提醒",
    "提醒没开",
    "没开提醒",
)

#: 承诺一个提醒的说法。只认这几种：光有「提醒」二字不算承诺（「提醒功能
#: 还没设」也是「提醒」），而「一会儿提醒你」又必须抓到。
_REMINDER_PROMISES = (
    "提醒你",
    "提醒您",
    "到点提醒",
    "会提醒",
    "提前提醒",
    "定时提醒",
)

#: 事实里出现这些词时，说明这一屏本来就有时间，转述不许把它吞掉。
_TIME_IN_FACTS = ("今天", "明天", "后天", "上午", "下午", "晚上", "点", "月", "周")


def _leaks_iso_date(spoken: str) -> bool:
    """转述里冒出 ``2026-12-16`` 这种库里的写法（V1.345）。

    用户不会用 ISO 日期说话，也不会想读它。事实那一侧已经全部换成
    「明天 / 12 月 16 日」，它还写出 ISO，只可能是从上下文里抄的。
    """
    return bool(re.search(r"\d{4}-\d{2}-\d{2}", spoken))


def _drops_the_day(asked: str, spoken: str, facts: str) -> bool:
    """问的是「什么时候」，答里却没有时间（V1.345）。

    Web 实测原话：问「第一个什么时候到期」，它答「明天上午十点跟张总对预算，
    到点提醒你。」—— 把「哪天」整个吞掉了。这类回答最像没在听人说话。
    """
    if not any(w in asked for w in _WHEN_WORDS):
        return False
    if not any(w in facts for w in _TIME_IN_FACTS):
        return False
    return not any(w in spoken for w in _TIME_IN_FACTS)


#: 日子说法一枚一枚地数（V1.347）。刻意**只收日子与钟点**，不收阿拉伯
#: 数字：`_invents_numbers` 已经管了数字，而中文的「一两件」「一会儿」是
#: 修辞，把它当数据查会把好句子误杀。
_DAY_TOKEN_RE = re.compile(
    r"\d{1,2}月\d{1,2}[日号]|\d{1,2}[:：]\d{2}|\d{1,2}点(?:半)?"
    r"|大后天|后天|明天|今天|昨天|前天"
    r"|(?:周|星期|礼拜)[一二三四五六日天末]"
    r"|上午|下午|中午|晚上|凌晨|早上"
)


def _invents_a_day(spoken: str, facts: str) -> bool:
    """它说的每个日子，都得在事实里出现过（V1.347）。

    这一条补的是 V1.343 那个已知漏洞：``_invents_numbers`` 只查阿拉伯数字，
    于是「明天」被说成「后天」**一路无阻** —— 中文日期过不了那道闸。
    而「哪天」恰恰是用户最容易当真、也最不会回头核对的一类事实。

    只查词表里的日子说法，不查裸数字：好句子不该因为「一会儿」被退回模板。
    """
    allowed = set(_DAY_TOKEN_RE.findall(facts))
    return any(tok not in allowed for tok in _DAY_TOKEN_RE.findall(spoken))


#: 相对日子 → 相对今天的天数偏移。
_RELATIVE_DAYS = (("大后天", 3), ("后天", 2), ("明天", 1), ("今天", 0), ("昨天", -1), ("前天", -2))

#: 「12 月 18 日」这类绝对日期（允许中间的空格）。
_FULL_DATE_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")

#: 「周三 / 星期三 / 礼拜天」。
_WEEKDAY_IN_TEXT_RE = re.compile(r"(?:周|星期|礼拜)([一二三四五六日天末])")

_WEEKDAY_NUMBERS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6, "末": 5}

#: 两个日子说法挨得多近才算「说的是同一天」。太长了会把两句不相干的话
#: 拼在一起判，太短了漏判「12 月 18 日，也就是明天」。
_DAY_PAIR_WINDOW = 8


def _contradicts_itself(
    spoken: str, today: date, coexist: Sequence[date] = ()
) -> bool:
    """同一句里两个日子说法互相矛盾（V1.350 Web 实测）。

    实测原话：「另一件是 **12 月 18 日明天** 上午十点跟张总对预算」——
    12 月 18 日是周五，明天是 15 号。两个片段都出现在事实里，所以
    :func:`_invents_a_day` 一条都抓不到；它查的是「这个词在不在表里」，
    而这类错是**把两个对的说法拼成了一个错的**。

    判据：挨着的两个日子说法解析到不同的一天。放行条件写在前面 ——
    只要有一个解析结果等于那个绝对日期，就是同一天的两种说法
    （「12 月 16 日，也就是周三」）。

    ``coexist`` 是调用方声明的「这一句本来就该有两个日子」（V1.353）：
    「原来周三，改到 12 月 18 日」不是矛盾，是改期的全部信息。落在
    ``coexist`` 里的日子一律放行，之外的照样打回。
    """
    dates = [
        date(today.year, int(m.group(1)), int(m.group(2)))
        for m in _FULL_DATE_RE.finditer(spoken)
    ]
    if not dates:
        return False
    allowed = set(coexist)
    for match in _FULL_DATE_RE.finditer(spoken):
        try:
            exact = date(today.year, int(match.group(1)), int(match.group(2)))
        except ValueError:  # 模型编了个 13 月 —— 交给别的闸，不在这判
            continue
        window = spoken[
            max(0, match.start() - _DAY_PAIR_WINDOW) : match.end() + _DAY_PAIR_WINDOW
        ]
        for word, offset in _RELATIVE_DAYS:
            other = today + timedelta(days=offset)
            if word in window and other != exact and other not in allowed:
                return True
        for match_weekday in _WEEKDAY_IN_TEXT_RE.finditer(window):
            number = _WEEKDAY_NUMBERS[match_weekday.group(1)]
            # 「周三」在一个 7 天窗口里指哪天本来就含糊，所以只判「这一天
            # 有没有可能是个周三」—— 是就不算矛盾。
            if (exact - today).days % 7 != (number - today.weekday()) % 7:
                if not any(d.weekday() == number for d in allowed):
                    return True
    return False


#: 「原来」那半句里有这些标记之一，就算回收了旧日子（V1.353）。
_OLD_DAY_MARKERS = ("原来", "原本", "本来", "之前", "改前", "原先")


def _drops_the_old_day(
    spoken: str, old_words: Sequence[str], new_words: str = ""
) -> bool:
    """改期只说新日子、把「原来哪天」整块吞掉了（V1.353 Web 实测）。

    ``old_words`` 为空表示这句不是在改期，不归这里管。判「说了」有两路：
    出现「原来 / 本来 / 之前」这类标记，或者原来那天的说法落在**新日子
    之前**（「原来是明天，改到 12 月 18 日」）。

    位置这一条是必须的 —— 实测那句是「改到 12 月 18 日了，明天 15:00
    到点提醒你」：旧日子确实出现了，可它出现在后半句，说的是提醒没挪，
    前半句照样只有新日子。只查「在不在」会把它放过去。
    """
    words = [w for w in old_words if w and w not in ("还没排期", "没排期")]
    if not words:
        return False
    if any(marker in spoken for marker in _OLD_DAY_MARKERS):
        return False
    end = spoken.find(new_words) if new_words else -1
    if end < 0:
        end = len(spoken)
    return not any(w in spoken[:end] for w in words)


def gap_for(words: str) -> str:
    """「改到周三」不空格，「改到 12 月 18 日」要空格 —— 中文里那是两句话。"""
    return "" if words in ("今天", "明天", "昨天") else " "


#: 声称「动过」的说法。事实里明写「还是那天」时，这些一个都不能出现。
_MOVE_WORDS = ("原来", "改成", "改到", "挪到", "调到")


def _claims_a_move(spoken: str) -> bool:
    """那天本来就没变，模型却说成「原来…改到…」（V1.353）。

    实测：「改到周五那天」时这条已经排在 12 月 18 日，事实里只有「还是
    12 月 18 日」；模型照着标题里那个「明天」写出「原来是明天下午三点，
    改到 12 月 18 日了」—— 一件没动过的事被说成挪了一天。
    """
    return any(word in spoken for word in _MOVE_WORDS)


def _reschedule_line(before: Task, after: Task, today: date) -> str:
    """改期那一句：**从哪天挪到哪天**（V1.353）。

    只报新日子的毛病不在于短，在于**用户没法判断**：他记得那件事本来
    安排在别处，可具体哪天得回去翻 —— 于是每一次改期都变成一次核对。
    """
    old = before.scheduled_for
    new_words = speak_day(after.scheduled_for, today) if after.scheduled_for else "没排期"
    if old is None:
        return f"「{after.title}」原来没排期，改到{gap_for(new_words)}{new_words}了。"
    old_words = speak_day(old, today)
    if old == after.scheduled_for:
        return f"「{after.title}」本来就排在{gap_for(old_words)}{old_words}，还是那天。"
    return (
        f"「{after.title}」原来是{gap_for(old_words)}{old_words}，"
        f"改到{gap_for(new_words)}{new_words}了。"
    )


#: 一屏里有几条时，模型爱把答复写成「1. … 2. …」。提示词里写着不许用列表
#: 符号，实测它照样写 —— 那就由这里退回去（V1.350）。
_LIST_LINE_RE = re.compile(r"^\s*(?:\d{1,2}\s*[.、)]|[•·▪\-*]\s)", re.MULTILINE)


def _is_a_list(spoken: str) -> bool:
    """答复写成了列表（V1.350 Web 实测）。

    「这周有 2 件：1. … 2. …」—— 用户要的是**秘书说一句**，不是一屏目录。
    条目本来就在气泡下面以卡片形式摆着，再说一遍就是两份清单。
    """
    return bool(_LIST_LINE_RE.search(spoken))


#: 「到期 / 截止」这类问句。
_DEADLINE_WORDS = ("到期", "截止", "什么时候要", "哪天要")


def _dodges_the_question(asked: str, spoken: str, no_deadline: bool) -> bool:
    """问的是到期，答的是别的（V1.350 Web 实测）。

    实测原话：问「第一个什么时候到期」，答「明天上午十点跟张总对预算，
    到点我会提醒你。」—— 提醒不是一个截止日。而这一条**确实没有截止**
    （只排了明天十点），所以正确答案是「没设截止」。

    判据窄到不会误伤：只有（① 他问的到期 ② 这一条确实没有截止
    ③ 答里一个「没」都没出现）三条同时成立才退回。
    """
    if not any(word in asked for word in _DEADLINE_WORDS):
        return False
    if not no_deadline:
        return False
    return not any(neg in spoken for neg in ("没", "未", "暂无", "还没有"))


#: 指代：「第二个」「第三条」→ 上一轮结果里的第 N 项。
_ORDINAL_RE = re.compile(r"第\s*([一二三四五六七八九十两0-9]+)\s*(?:个|条|项|件)?")
_ORDINAL_DIGITS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

#: 代词/指示词：单独出现时指「上一轮说的那条」。
#: 刻意**只认在有上下文时**才算指代 —— 没有上文时说「它」是胡说。
_PRONOUNS = ("它", "这条", "那条", "这个", "那个", "此", "该")

#: 只由指代/疑问组成、极短的输入（「第二个」「它呢」）—— 走专门路由。
_TAIL_ONLY_RE = re.compile(
    r"^(?:第\s*[一二三四五六七八九十两0-9]+\s*(?:个|条|项|件)?|"
    r"它|这条|那条|这个|那个|此|该)"
    r"\s*(?:是啥|是什么|呢|呢[?？]?|怎么说|如何|怎么样|的)?$"
)


#: 没注入锁时的退路 —— **只有直接构造 ChatService 的测试会走到**。
#: 生产路径由 ``build_app`` 把 ``App.lock``（同一把 RLock）注入进来，
#: 因为「找角色 + 建事务」是三步写入，需要与终端/飞书同一把锁（V1.237）。
_NULL_LOCK = contextlib.nullcontext()


class ChatService:
    """把白话变成对用户数据的回答。**不改动已有事务。**"""

    def __init__(
        self,
        tasks: TaskService,
        task_repo: TaskRepo,
        roles: RoleService,
        restore: RestoreService,
        today,
        clock: Clock,
        llm,
        *,
        view_routing: bool = False,
        intent_routing: bool = False,
        capabilities: CapabilityView | None = None,
        capability_router: CapabilityRouter | None = None,
        lock=None,
    ) -> None:
        self._view_routing = view_routing
        self._intent_routing = intent_routing
        self._tasks = tasks
        self._repo = task_repo
        self._roles = roles
        self._restore = restore
        self._today = today
        self._clock = clock
        self._llm = llm

        #: 助手**自己**的能力（有哪些项目 / 接了什么执行器）。
        #:
        #: 由组装层注入，而不是自己 import ``config`` —— 见
        #: :class:`~freeagent.services.capability.CapabilityView` 的说明。
        #: 默认 ``None`` 时能力通道一律闭嘴，所以**每个既有测试都照旧
        #: 通过**：没注入就不该有这类回答。
        self._capabilities = capabilities

        #: 能力问题的路由器（LLM 裁决）。没注入时 :mod:`capability`
        #: 一律闭嘴 —— 既有的每个测试因此照旧通过。
        self._capability_router = capability_router

        #: 写库用的锁（与 ``Repl`` / 飞书共用同一把）。见 :data:`_NULL_LOCK`。
        self._lock = lock

        #: 「我刚问过他这句是不是要记的事，他说了『记一件事』/『说完整些』」
        #: 的一次性许可（V1.333）。见 :meth:`_ask_for_the_thing_itself`。
        self._expect_write = False

        #: **模型主导**（V1.341）：有真模型时先让它裁决这一句话。
        #:
        #: 默认开，但它生效的前提是 provider 有 ``plan_turn`` —— 规则 provider
        #: 与测试替身没有，于是它们照旧走下面的规则链。**这不是两套实现**：
        #: 模型说话时规则链不参与；模型不说话（离线 / 超时 / 返回不合规）时
        #: 规则链是唯一的路。
        self.plan_mode = True

        #: 低于这个置信度就不许动手（读视图也转澄清）—— 「拿不准就问」。
        self.plan_min_confidence = 0.35

        #: **话也交给模型说**（V1.343）：事实已经算好，让它转述成一句人话。
        #:
        #: 与 ``plan_mode`` 同一个开关思路：provider 没有 ``can_speak`` 时
        #: （规则 provider、测试替身）一律走模板，行为与从前逐字一致。
        #: 关掉它只影响「怎么说」，不影响「说什么」「做什么」。
        self.voice_mode = True

    # -- 入口 ---------------------------------------------------------------- #
    def _maybe_voice(
        self,
        reply: ChatReply,
        asked: str = "",
        hint: str = "",
        clarify: bool = False,
        coexist: Sequence[date] = (),
        old_words: Sequence[str] = (),
        new_words: str = "",
    ) -> ChatReply:
        """把一屏**算好的事实**交给模型说成人话（V1.343）。

        三条硬边界，写在这里而不是只写在提示词里：

        1. **只换说法，不换内容。** 事实原样留在 ``reply.items`` 里，用户看到
           的条目、日期、状态与模板版完全一致 —— 说错了会当场露馅。
        2. **它写的数字必须出现在事实里。** 事实里没有的阿拉伯数字一律判为
           编造，整句退回模板。「明天」写成「后天」是最贵的错误：用户不会
           发现，而秘书的信用直接归零。
        3. **拿不到就用模板。** 超时、没 key、空串、太长，一律原样返回。

        ``hint`` 是「可以提的一句建议」——只给一句。V1.343 之前这一屏印的是
        「下一步：先说清楚…；先说清楚…；先说清楚…」，那是把内部检查清单
        印给用户看，模型可以选择一句都不提。

        ``coexist`` 是**这一句里可以同时出现**的几个日子（V1.353）：改期
        那句天然含「原来哪天」和「改到哪天」，不先声明就会被
        :func:`_contradicts_itself` 当自相矛盾打回。``old_words`` 是原来
        那天的说法，用来查模型有没有把「原来」那半句吞掉。
        """
        if not self.voice_mode or not reply.text:
            return reply
        if reply.kind not in (
            ChatReplyKind.ANSWER,
            ChatReplyKind.RECORDED,
            ChatReplyKind.CLARIFY,
        ):
            return reply
        # 长清单不改说法（V1.351）。一屏七八条时，模型会把它们**编成一段话**：
        # 读起来顺了，条目却漏了 —— 而「全部未结束」这一屏的全部价值就是
        # 一条不少。三条以内它记得住，超过就用模板（模板已经是人话）。
        if reply.route == "all" and len(reply.items) > 3:
            return reply
        llm = self._llm
        if llm is None or not getattr(llm, "speak", None):
            return reply
        try:
            if not llm.can_speak():
                return reply
        except Exception:  # noqa: BLE001 —— 探能力而已，它有毛病也只当没有
            return reply
        # 原料优先给**表**（V1.347）：一句话要它自己反解出哪个字是日期，
        # 一张表则是「什么时候 = 明天上午十点」，照抄就行。
        source = reply.facts if reply.facts else reply.text
        no_change = any(label == "还是" for label, _ in reply.facts)
        source_text = (
            "\n".join(v for _, v in reply.facts) if reply.facts else reply.text
        )
        # 承诺提醒那一道要**另一份文本**（V1.349 实测）：记事表里有一行
        # 「提醒：没设」，它的值里没有「提醒」二字，于是模型顺口说一句
        # 「10:00 提醒你」会被误判成编造 —— 回执整句退回模板。反过来，
        # 有提醒的那一行必须让「提醒」出现在这份文本里，否则也说不出话。
        reminder_text = (
            "\n".join(
                f"{label}：{value}"
                for label, value in reply.facts
                if not (label == "提醒" and value == _NO_REMINDER)
            )
            if reply.facts
            else reply.text
        )
        system, user = build_speak_messages(
            source, asked=asked, hint=hint, clarify=clarify
        )
        try:
            spoken = llm.speak(system, user)
        except Exception:  # noqa: BLE001
            return reply
        spoken = (spoken or "").strip()
        if not spoken or len(spoken) > 400:
            return reply
        if (
            _invents_numbers(spoken, source_text)
            or _promises_a_reminder(spoken, reminder_text)
            or _leaks_iso_date(spoken)
            or _invents_a_day(spoken, source_text)
            or _contradicts_itself(spoken, self._clock.today(), coexist)
            or _drops_the_old_day(spoken, old_words, new_words)
            or (no_change and _claims_a_move(spoken))
            or _drops_the_day(asked, spoken, source_text)
            or _is_a_list(spoken)
            or _dodges_the_question(
                asked,
                spoken,
                any(
                    label == "截止" and value == _NO_REMINDER
                    for label, value in reply.facts
                ),
            )
        ):
            log.debug("voice 说了事实里没有/漏了的事，退回模板：%r", spoken)
            return reply
        if spoken == reply.text:
            return reply
        return replace(reply, text=spoken)

    def _plan_turn(
        self,
        text: str,
        *,
        context: str,
        speaker: str,
        context_ids: Sequence[str] = (),
        named_ids: Sequence[str] = (),
    ) -> TurnPlan | None:
        """问模型这一句要干什么。拿不到就返回 ``None``（交回规则链）。

        **不让它抛到外面**：模型超时、没 key、返回坏 JSON 都是常态，而
        「这一句没人接」比「这一句答得糙」严重得多 —— 所以任何异常都折成
        ``None``，由规则链兜住。
        """
        if not self.plan_mode or not text:
            return None
        llm = self._llm
        if llm is None or not getattr(llm, "can_plan_turn", None):
            return None
        try:
            if not llm.can_plan_turn():
                return None
        except Exception:  # noqa: BLE001 —— 探一下能力，它有毛病也只当没有
            return None

        open_tasks = list(self._tasks.list_open())
        try:
            role_names = [r.name for r in self._roles.list_all()]
        except Exception:  # noqa: BLE001
            role_names = []
        on_screen = [t for t in (self._repo.get(i) for i in context_ids) if t is not None]
        # 「最近提到过的事」与「刚看到的那一屏」是两份（V1.351）。前者跨过
        # 一屏空白仍然有效：问一句「今天该做什么」（今天没排事）之后再说
        # 「刚才那个改到周五」，屏幕空了而话还在 —— 共用一份 id 就会指空。
        #
        # **不去重**：两处都列同一条是正常的（刚记下的事既在屏上、也在话里），
        # 而按「已在屏上就剔掉」去重的写法会让这一块整块消失 —— 于是模型读到
        # 的是「最近没提到过别的事」，反而答不上「刚才那条是哪天」（实测）。
        named = [t for t in (self._repo.get(i) for i in named_ids) if t is not None]
        if not on_screen and named:
            # 屏幕是空的，但话里有东西 —— 「第二个」这时只能指刚才说过的那些
            # （V1.352）。否则会掉进澄清：用户刚记完两件，问「第二个什么时候
            # 到期」，得到的是一句「我没把握」（实测），而他屏幕上明明还有
            # 那两张卡。有屏时**不用**它顶替：屏幕才是用户此刻看到的那份。
            on_screen = list(named)
        system, user = build_messages(
            text,
            today=self._clock.today(),
            open_tasks=open_tasks,
            roles=role_names,
            context=context,
            speaker=speaker,
            on_screen=on_screen,
            named=named,
        )
        try:
            payload = llm.plan_turn(system, user)
        except Exception:  # noqa: BLE001
            return None
        plan = parse_plan(payload, open_tasks=open_tasks)
        if log.isEnabledFor(logging.DEBUG):
            log.debug("plan %r -> %r (raw=%r)", text, plan, payload)
        return plan

    def _run_plan(
        self,
        plan: TurnPlan,
        text: str,
        context_ids: Sequence[str],
        speaker: str,
    ) -> ChatReply | None:
        """按模型裁决执行。**事实一律从库里取，模型的 reply 只用于非事实场合。**

        返回 ``None`` = 这一格不归我管（能力通道），让调用方继续走规则链。
        """
        move = plan.move
        if move == "capability":
            return None  # 能力通道有它自己的事实与措辞，交给下面
        if move == "clarify":
            # 模型自己写了问句就用它的 —— 它比我更清楚自己为什么没听懂。
            return self._clarify_with(plan.reply, text)
        if move == "reply":
            if plan.reply:
                return ChatReply(
                    ChatReplyKind.ANSWER, plan.reply, suggestions=CAN_DO
                )
            return self._clarify(text)

        # **读**不问置信度（V1.341）。代价不对称：读错一次顶多重看一遍，
        # 而在这个口子上逼着模型「够自信才许答」的症状是 —— 「今天有什么
        # 安排」被回一句「我没把握」。真机第一跑就是这样：模型明明选了
        # today，只因 confidence 打了 0.3，用户看到的是问句。
        if move in VIEW_PHRASE:
            # 直接渲染，**不走 try_view**：那道口子有一层 ``query_shaped``
            # 守卫（「含动作动词的不是查询」），而标准问法「今天该做什么」
            # 自带「做」字 —— 拿它去过那道闸必然被挡回来，症状就是
            # 模型明明选了 today、用户看到的却是「我没把握」。
            # 这里已经由模型判过「这是查询」，不需要再猜一次。
            reply = self._answer(VIEW_PHRASE[move], "")
            if not reply.inferred:
                # 事实由 ``_answer`` 算好，说法交给模型（V1.343）。
                return self._maybe_voice(reply, asked=text)
            return self._clarify(text)

        # 「记一条」**不过置信度闸**（V1.350 实测）：模型已经认出「这是件事」，
        # 剩下的不确定只可能是「归哪条脉络」，而那是 ``_record`` 内部自己的
        # 追问。反过来在这里反问「你是想记还是想查」——用户明明交代得很清楚，
        # 得到的却是一句反问，这正是「像工具不像秘书」的那种时刻。
        # 记错的代价是**可逆的**（放下就撤），比丢掉一件真事小得多。
        if move == "record":
            return self._record(text, plan.also)

        # 以下是**改已有的一条**。这里才用置信度兜底：改错一条比多问一句贵得多。
        if plan.confidence < self.plan_min_confidence:
            return self._clarify(text)

        # 以下都要指名道姓。指不清就问 —— 猜错是改坏别人的数据。
        task = self._task_for_plan(plan)
        if task is None:
            return self._clarify(text)
        if move == "delete":
            return self._refuse_delete(text, context_ids)
        if move == "due":
            return self._maybe_voice(self._answer_due_for(task), asked=text)
        if move == "progress":
            return self._maybe_voice(
                self._answer_progress_for(task), asked=text, hint=self._first_hint(task)
            )
        if move == "why":
            return self._maybe_voice(self._answer_why_for(task), asked=text)
        if move == "complete":
            change = Mutation(DONE, source=text)
        elif move == "drop":
            change = Mutation(DROP, source=text)
        elif move == "reschedule":
            if plan.when is None:
                return ChatReply(
                    ChatReplyKind.CLARIFY,
                    f"「{task.title}」改到哪天？说个日子就行（比如「下周三」）。",
                    items=(self._detail_item(task),),
                    suggestions=("改到明天", "改到下周一"),
                )
            change = Mutation(RESCHEDULE, when=plan.when, source=text)
        else:  # pragma: no cover - MOVES 是闭集，走到这里说明两处不同步
            return self._clarify(text)
        after = apply_mutation(
            self._tasks, task, change,
            self._lock if self._lock is not None else _NULL_LOCK,
            self._clock.today(),
        )
        if change.action == RESCHEDULE:
            return self._moved_reply(task, after, text)
        return ChatReply(
            ChatReplyKind.ANSWER,
            self._mutation_sentence(task, after, change, self._clock.today()),
            items=(self._detail_item(after),),
            suggestions=("今天该做什么",),
            task_id=after.id,
        )

    def _moved_reply(self, before: Task, after: Task, text: str) -> ChatReply:
        """改期说完新日子，还得回收**原来哪天**（V1.353 Web 实测）。

        实测原话：「改到 12 月 18 日了：「跟张总对预算」。」—— 新日子对，
        但老板要判断的是**这一挪是不是他想要的挪动**，而这就得同时看见
        「原来哪天」。少了一半，他只能自己翻回去核，等于没改。

        另一处：这句天然含两个日子，:func:`_contradicts_itself` 会把它当
        「自相矛盾」打回，所以下面把这两天作为 ``coexist`` 明确放行。
        """
        today = self._clock.today()
        old, new = before.scheduled_for, after.scheduled_for
        old_words = speak_day(old, today) if old is not None else "还没排期"
        new_words = speak_day(new, today) if new is not None else "没排期"
        same = old is not None and old == new
        if same:
            # 改到的那天就是它本来那天：没有「原来」可说。塞两格一模一样的
            # 日子进去，实测模型会说成「原来是 12 月 18 日，改到 12 月 18 日」。
            facts = [
                ("这一件", after.title),
                ("还是", new_words),
            ]
        else:
            facts = [
                ("这一件", after.title),
                ("原来", old_words),
                ("改到", new_words),
            ]
        if after.reminder_time is None:
            facts.append(("提醒", _NO_REMINDER))
        else:
            facts.append(("提醒", self._stamp(after.reminder_time)))
        reply = ChatReply(
            ChatReplyKind.ANSWER,
            _reschedule_line(before, after, today),
            items=(self._detail_item(after),),
            suggestions=("今天该做什么",),
            task_id=after.id,
            facts=tuple(facts),
        )
        return self._maybe_voice(
            reply,
            asked=text,
            coexist=tuple(d for d in (old, new) if d is not None),
            old_words=() if same else (old_words,),
            new_words=new_words,
        )

    def _first_hint(self, task: Task) -> str:
        """这一条**唯一**值得提的一句建议（V1.343）。

        模型的提示词里写着「事实里有建议时最多提一句，用你自己的话」——
        传来的就是这一句，而不是三条并列的检查清单。
        """
        try:
            view = self._restore.open_task(task.id)
        except Exception:  # noqa: BLE001 —— 建议是锦上添花，读不到就不提
            return ""
        if not view.next_actions:
            return ""
        hint = view.next_actions[0]
        if _is_meta_hint(hint):
            return ""
        return hint

    def _task_for_plan(self, plan: TurnPlan) -> Task | None:
        """把模型给的 id 换成那条未结束的事务；对不上就 ``None``（→ 澄清）。"""
        if not plan.target:
            return None
        for task in self._tasks.list_open():
            if task.id == plan.target or task.id.startswith(plan.target):
                return task
        return None

    def plan_reply(
        self,
        text: str,
        *,
        context_ids: Sequence[str] = (),
        context: str = "",
        speaker: str = "",
        named_ids: Sequence[str] = (),
    ) -> ChatReply | None:
        """**模型先说话**（V1.341 / V1.342）：返回它的答复，没裁决就 ``None``。

        单独成一个口子，是为了让三个入口（Web 的 ``respond``、终端与飞书的
        ``Repl._natural``）**用同一个顺序**。此前 ``respond`` 先问模型、而
        ``Repl`` 先走 ``try_view`` 的规则，于是「帮我把所有事务清空」在 Web
        上得到「删除我不做」、在飞书里得到一串清单 —— 同一句话两个结果，
        而两边都不报错。

        ``None`` = 模型没说话（没配模型 / 超时 / 坏 JSON / 这一格是能力通道）。
        调用方的处理永远一样：继续走自己那条规则链，它是兜底而不是第二套实现。

        **删除闸在模型之前**：模型可以认出「他是在删」，但它不该有权决定
        「删不删」——真机第一跑里它就回了「清空属于删除操作，确认范围后我
        逐条处理」，那是在**承诺**一件本仓永不执行的动作。
        """
        stripped = text.strip()
        if not stripped:
            return None
        if is_delete_request(stripped):
            return self._refuse_delete(stripped, context_ids)
        # **寒暄闸在模型之前**（V1.349）。这不是「规则抢模型的活」：这一闸
        # 判的是「整句有没有正事」，而它要的答案只取决于这句话本身 ——
        # 模型对「早上好」给出 clarify（实测，还念了「我没把握」）不是理解力
        # 问题，是**这句话压根没有可裁决的东西**。封闭集 + 夹带正事一律放行
        # 的纪律不变（V1.229 / V1.321）。
        pleasantry = pleasantry_reply(stripped)
        if pleasantry is not None:
            # 致谢 / 应答**不给建议清单**（V1.321 定的口径，这里照抄）：
            # 对「谢谢」推一串功能，像自助机 —— 而这条网关现在也在模型之前，
            # 所以这份口径必须与 ``respond`` 里那处逐字一致。
            return ChatReply(ChatReplyKind.ANSWER, pleasantry)
        if is_greeting(stripped):
            return ChatReply(ChatReplyKind.ANSWER, GREETING_REPLY, suggestions=CAN_DO)
        planned = self._plan_turn(
            stripped,
            context=context,
            speaker=speaker,
            context_ids=context_ids,
            named_ids=named_ids,
        )
        if planned is None:
            return None
        return self._run_plan(planned, stripped, context_ids, speaker)

    def respond(
        self,
        text: str,
        *,
        context_ids: Sequence[str] = (),
        context: str = "",
        speaker: str = "",
        uncertain: bool = False,
        named_ids: Sequence[str] = (),
    ) -> ChatReply:
        """回一句话。

        ``context_ids`` 是**上一轮**答复里的事务 id（按答复顺序）。
        ``context`` 是组装好的近期对话文本（空串 = 无），只用于模型理解
        指代 / 省略；服务本身不存状态 —— 这样多轮能接上，同时服务端仍无状态、
        可测、重启不丢。上下文只改善「听懂」，不改写库闸门。

        ``uncertain=True`` 表示**上游已经问过模型、模型说拿不准**（V1.329）。
        这时这里不再自己重分一遍类：重分就是让规则层推翻模型意见，那条
        ``unknown`` 等于从未发生，最终仍可能把一句话记成事务。留着精确的
        规则闸（招呼 / 致谢 / 撤回 / 帮助 / 指代）先走，其余一律转中性澄清 ——
        失败方向必须是「问」，不是「记」。
        """
        # 能力类问题（「有哪些项目」「你能做什么」「在吗」）**在这里**接，
        # 而不是在 :meth:`Repl._natural`。
        #
        # 踩过的坑（真机复现）：原先接在 ``Repl._natural`` 里，而
        # ``/api/chat`` 走的是 ``app.chat.respond(...)`` —— **压根不经过
        # Repl**。于是飞书那条路修好了、Web 这条原地不动，而 Web 才是
        # 主要入口。
        #
        # 教训：**问「谁调用了我」而不是「我以为谁调用我」。** 三个入口
        # （终端 / 飞书 / Web）里，只有一个走 Repl。
        # **模型先说话**（V1.341）。
        #
        # 这一段在能力路由之前，也在所有规则闸之前 —— 它就是要抢在规则前面：
        # 规则只能认已经想到的说法，而用户下一句永远可能是新的。
        # _run_plan 返回 None 表示「这一格是能力通道」或「模型没说话」，
        # 那就照旧往下走规则链（兜底，不是第二套实现）。
        # 两个闸（这里与 :meth:`plan_reply`）是同一份判据、同一个函数。
        # 删除闸在 ``plan_reply`` 里，且排在模型之前，这里不重复一遍 ——
        # 下面规则链里那道仍留着（模型没说话时也要拦住）。
        planned = self.plan_reply(
            text,
            context_ids=context_ids,
            context=context,
            speaker=speaker,
            named_ids=named_ids,
        )
        if planned is not None:
            return planned

        router = self._capability_router
        # 事务查询让路（V1.170）：「了解项目开发进度」这类含进度词的话是
        # 查事务，不是问能力。能力路由若先接走就答成项目清单（答非所问）。
        # 负向排除——只把含进度词的句子让给事务层，不正向匹配能力话题
        # （正向匹配=本仓反对的「自信错误答案」）。这道判断只决定「谁答」，
        # 不碰数据写入 / 白名单 / 授权；read_intent 对这类句子判 QUESTION
        # （_QUESTION_WORDS 含「进度」），不会建垃圾事务。
        progress_query = any(w in text for w in _PROGRESS_WORDS)
        if router is not None and not progress_query:
            cap = router.try_route(text, self._capabilities, speaker=speaker)
            if cap is not None:
                return cap
        stripped = text.strip()
        if not stripped:
            return ChatReply(ChatReplyKind.HELP, "说点什么吧。", suggestions=CAN_DO)
        # 纯招呼兜底闸：能力路由没接（未注入 router）时，这里也不许把
        # 寒暄滑进分类 / 落库。招呼唯一真源在 services.intent，三入口共用。
        if is_greeting(stripped):
            return ChatReply(
                ChatReplyKind.ANSWER, GREETING_REPLY, suggestions=CAN_DO
            )
        # 纯致谢 / 纯应答（「谢谢」「好的」「收到」）同样不进分类 / 落库（V1.321）。
        # 回一句就够，且**不给建议清单** —— 对「谢谢」推一串功能，像自助机。
        pleasantry = pleasantry_reply(stripped)
        if pleasantry is not None:
            return ChatReply(ChatReplyKind.ANSWER, pleasantry)
        # 删除：**说出来也不做**（V1.340）。
        #
        # 排在这里的理由：它在所有「会动库」的判断之前，也在模型分类之前。
        # 真机里「删掉这条事务」被 ``plan_mutation`` 认成「放下」，安静地
        # 执行了；「帮我把所有事务清空」被只读视图接走，回了 9 条清单 ——
        # 两个都不是「做不到」，是**把他的话改成了我能做的事**。
        # 删除撤不回来（〇.9.3），所以这条路只有一种走向：说清不做、给去处，
        # 并在他指得清是哪条时，把「放下」这个撤得回来的替代动作摆出来。
        if is_delete_request(stripped):
            return self._refuse_delete(stripped, context_ids)

        # 改已有的一条（V1.339）：**规则先于模型，也先于暂缓表态闸**。
        #
        # 这里认的是封闭集（完成 / 放下 / 改期），而模型对这类句子常常返回
        # UNKNOWN —— 真机里「把它标完成」被判成拿不准、转去问「你是要记
        # 一件事，还是想看点什么」。规则认得比模型准的地方就让规则先走；
        # :func:`plan_mutation` 内部有疑问闸，问句不会被当成动手。
        #
        # 为什么要排在「先不急」那道闸前面：「这条先放放」既是暂缓表态、
        # 也是「把这条放下」。区别只在**有没有指得出那一条的把手** ——
        # 说得清（「这条」「第2条」「周报」）就动手，说不清（「这个先放放」）
        # 仍回「先不急」。所以判据是 ``has_strong_target``，不是动词。
        mutation = plan_mutation(stripped, self._clock.today())
        if mutation is not None and mutation.has_strong_target:
            return self.mutate(stripped, context_ids=context_ids)

        # 纯暂缓表态同样不进分类 / 落库：先接住态度，回执与 Repl 主线同一道闸。
        if is_deferred(stripped):
            return ChatReply(
                ChatReplyKind.ANSWER, DEFER_REPLY, suggestions=CAN_DO
            )

        # 弱指代那一半（「把它标完成」）：过了暂缓表态闸就可以动手了。
        if mutation is not None:
            return self.mutate(stripped, context_ids=context_ids)
        # 撤刚刚记下的那一条（V1.317，与 Repl 同一条闸、同一句回话）。
        #
        # 服务本身不存状态，所以「刚刚那一条」只能来自**客户端回传的**
        # ``context_ids``：上一轮答复里的事务 id。规矩只有一条 ——
        # 恰好一条时才撤；好几条时**不猜**（猜错等于删掉一条用户没在
        # 说的东西，而删除不可撤销）。
        if is_undo(stripped):
            return self._undo_last_capture(context_ids)

        if self._is_help_request(stripped):
            return ChatReply(ChatReplyKind.HELP, self._help_text(), suggestions=CAN_DO)

        # 改已有的一条（V1.339）：**规则先于模型**。
        #
        # 这里认的是封闭集（完成 / 放下 / 改期），而模型对这类句子常常返回
        # UNKNOWN —— 真机里「把它标完成」就被判成拿不准、转去问「你是要记
        # 一件事，还是想看点什么」。规则认得比模型准的地方就让规则先走；
        # :func:`plan_mutation` 内部有疑问道闸，问句不会被当成动手。
        #
        # 弱指代（「它」「这个」）的那一路留在模型判完 MUTATE 之后再走 ——
        # 「这个先放放」得先过暂缓表态闸，不能在这里抢成一次改动。
        mutation = plan_mutation(stripped, self._clock.today())
        if mutation is not None and mutation.has_strong_target:
            return self.mutate(stripped, context_ids=context_ids)

        # 澄清卡上的按钮被点了（V1.330）。这一步必须在**所有分类之前**：
        # 「都不是」若落进记事路径，会建出一条叫「都不是」的事务；
        # 「记一件事」则会被再问一遍同一句 —— 点了却回到同一张卡。
        option_reply = clarify_option_reply(stripped)
        if option_reply is not None:
            # 点了「记一件事」= 他给了**方向**，下一句才是内容（V1.333）。
            # 不记住这次许可，下一句照样可能被判 UNKNOWN，于是又发同一张
            # 卡 —— 用户看到的是「我说了要记，它还在问我要不要记」。
            if clarify_write_selected(stripped):
                self._expect_write = True
            return ChatReply(ChatReplyKind.ANSWER, option_reply)

        # 指代优先于意图：上一轮给了 7 条，现在问「第二个」不该被当成
        # 一个新任务（`read_intent` 只会说它不是问句）—— 先试着接上下文。
        referred = self._resolve_reference(stripped, context_ids)
        if referred is not None:
            return self._answer_about(stripped, referred)

        # 上一句是我在问「你是要记一件事，还是想看点什么？」/「说完整些」，
        # 他这一句就是**那件事本身**（V1.333）。这是一次性许可，读完即清：
        # 只在**这句话不像提问**时兑现 —— 「那个报价到底多少钱」不是让我
        # 记一条。许可来自 :meth:`_clarify` 与「记一件事」那个选项，
        # 指代 / 撤回的追问**不给**这个许可（那边下一句该是「第二个」，
        # 强行落库就是往库里塞一条叫「第二个」的事务）。
        expect_write = self._take_expect_write(stripped)

        # 模型已说拿不准（V1.329）：到这儿就不再猜了。上面的招呼 / 致谢 /
        # 暂缓 / 撤回 / 帮助 / 指代都是**精确规则**（命中就确定），照走；
        # 从这里开始的「只读视图先试」与「RECORD 需要正向信号」都是**猜**，
        # 拿不准时连猜都不该猜 —— 直接问一句，两个方向都摆出来。
        #
        # 例外只有一条（V1.333）：问过一次、他也答了「记一件事」，这句话
        # 就是答案本身 —— 再问一遍同一句是把同一句话问第二遍。
        if uncertain and not expect_write:
            return self._clarify(stripped)

        # **只读视图先试**，然后才谈写。
        #
        # 顺序是这里的核心，不是风格问题。理由：``read_intent`` 判不出
        # 「全部未结束的事」这类句子 —— 它没有疑问词、没有问号，落到
        # RECORD。而 RECORD 是**默认分支**，于是它真的建出了一条垃圾事务。
        # （见 tests/test_routing_eval.py::test_noun_phrase_query_is_not_recorded）
        #
        # 两条能力按**后果不对称**排序：只读视图答错只是读错一次，
        # 写错是往用户的组织结构里塞脏数据。所以先把便宜的、不后果的
        # 那条路走掉，剩下的才允许落到写。
        view = self.try_view(stripped, context=context)
        if view is not None:
            return view

        guess = resolve_intent(
            stripped, self._llm, enabled=self._intent_routing, context=context
        )
        if guess.kind is IntentKind.UNKNOWN and not expect_write:
            # 模型拿不准：不替他决定记不记，给中性澄清（失败方向是「问」）。
            return self._clarify(stripped)
        if guess.kind is IntentKind.UNKNOWN:
            # 他已经答过「记一件事」：这句按记事走，但**仍过正向信号那道闸**
            # （见下）—— 许可只是让他那一句话不被再问一遍，不是给他一把
            # 谁都能开的后门。
            intent = InputIntent.RECORD
        else:
            intent = guess_to_input(guess)
        if intent is InputIntent.MUTATE:
            # V1.339：不再一律答「还不会」—— 完成 / 放下 / 改期**真做**。
            # 认不出是哪种改动时才落到 ``_cannot_mutate``。
            return self.mutate(stripped, context_ids=context_ids)

        if intent is InputIntent.QUESTION:
            reply = self._answer(stripped, context)
            # 与 :meth:`try_view` 同一把尺子：``inferred`` 代表「没命中、兜底
            # 猜的」。这里若把猜出来的今日空视图当答案回出去，就等于用答非
            # 所问掩盖「没听懂」（真机复现：入口卡后回一句「然后呢?」被答成
            # 今日空清单）。判不出就回落中性追问，不替他决定要看什么。
            if reply.inferred:
                return self._clarify(stripped)
            return self._maybe_voice(reply, asked=stripped, hint="")

        # **到这儿是 RECORD，但 RECORD 需要一个正向信号才成立。**
        #
        # 踩过的坑（真实对话实测，2026-09-29）：`你好` 被记成了事务，
        # 真库里因此有**两条**「你好」（0277e93d / 0fbbdb13）—— 不是偶发。
        # 根因是 ``read_intent`` 的最后一行 ``return RECORD``：
        # **没被认出来 = 当成要记的事**。
        #
        # 修法不是「把 RECORD 从兜底里拿掉」（那会误伤真任务），而是
        # **要求一个正向信号**（见 :func:`is_confidently_recordable`）。
        # 代价不对称：多问一句 vs 往角色结构里塞脏数据（角色还会反过来驱动
        # 分类，污染自我强化）。所以失败方向必须是「问」。
        if not is_confidently_recordable(stripped):
            # 他点过「记一件事」、这句也够长：意愿是**他说的**，比三个
            # 启发式信号更硬（V1.333）。否则仍按老规矩问一句。
            if not (expect_write and len(stripped) >= _EXPECT_WRITE_MIN_LEN):
                return self._clarify(stripped)
        return self._record(stripped)

    def _undo_last_capture(self, context_ids: Sequence[str]) -> ChatReply:
        """撤掉上一轮答复里的**那一条**（V1.317）。撤不到就说为什么。"""
        ids = [str(i) for i in context_ids if str(i)]
        if not ids:
            # 客户端没回传（刷新过页面 / 换了设备 / 首轮）时回库找（V1.324）：
            # 与终端 V1.323 同一口径 —— 十分钟窗口、恰好一条才动手。
            return self._undo_recent_capture()
        if len(ids) > 1:
            return ChatReply(
                ChatReplyKind.CLARIFY, UNDO_AMBIGUOUS_REPLY, suggestions=CAN_DO
            )
        task_id = ids[0]
        try:
            gone = self._tasks.delete_task(task_id)
        except FreeAgentError as exc:
            return ChatReply(ChatReplyKind.CANNOT, f"这条现在撤不掉：{exc}")
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"撤掉了：{gone.title}\n（刚才记的那条已经删了；要重新记，把原话再说一遍就行。）",
            suggestions=CAN_DO,
        )

    def _undo_recent_capture(self) -> ChatReply:
        """上一轮 id 丢了也认「记错了」（V1.324）：回库找最近十分钟那条。

        与终端 ``Repl._undo_recent_capture`` 同一条口径：十分钟窗口、
        **恰好一条才动手**、多了拒绝猜。Web 与飞书都走这里，所以
        「刷新一下页面就不能撤了」这个洞在这里补，而不是在页面里补。
        """
        since = self._clock.now() - timedelta(minutes=UNDO_RECENT_MINUTES)
        try:
            candidates = self._tasks.created_since(since)
        except Exception as exc:  # noqa: BLE001 —— 查不出来就如实说
            return ChatReply(ChatReplyKind.CANNOT, f"刚才记了什么：现在查不出来（{exc}）。")
        if not candidates:
            return ChatReply(ChatReplyKind.ANSWER, UNDO_EMPTY_REPLY, suggestions=CAN_DO)
        if len(candidates) > 1:
            return ChatReply(
                ChatReplyKind.CLARIFY, UNDO_RECENT_AMBIGUOUS_REPLY, suggestions=CAN_DO
            )
        task = candidates[0]
        try:
            gone = self._tasks.delete_task(task.id)
        except FreeAgentError as exc:
            return ChatReply(ChatReplyKind.CANNOT, f"这条现在撤不掉：{exc}")
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"撤掉了：{gone.title}\n"
            f"（{UNDO_RECENT_MINUTES} 分钟内刚记的那条已经删了；要重新记，把原话再说一遍就行。）",
            suggestions=CAN_DO,
        )

    def expect_next_as_write(self) -> None:
        """许一次「下一句就是他要记的那件事」（V1.333）。

        给入口用：``Repl`` 自己回了「好。把这件事说一句就行」时句话不经过
        :meth:`respond`，服务这边就不知道已经许过 —— 于是下一句照样可能
        被再问一遍同一张卡。
        """
        self._expect_write = True

    def _take_expect_write(self, text: str) -> bool:
        """上一轮我请他「把那件事说一句」，这一句还算不算数（V1.333）。

        **一次性**：读完即清，不管这句最后有没有落库 —— 许可只覆盖紧接
        着的那一句。问句不算（他改口问别的了），其余都算。

        为什么许可不存盘：它是「这句话在回哪一问」，跨进程没有意义 ——
        重启后那句原话早已不在，硬把它翻出来只会把不相干的一句记成事务。
        """
        armed = self._expect_write
        self._expect_write = False
        if not armed:
            return False
        return read_intent(text) is not InputIntent.QUESTION

    def _clarify_with(self, reply: str, text: str) -> ChatReply:
        """模型自己写了问句时用它，但**选项仍由服务端给**（V1.341）。

        为什么选项不交给模型：选项就是下一步能点的东西，点下去要能被认出来。
        让模型自由写选项，就会出现「点了一条它自己不认得的按钮」——那比没有
        按钮更糟（V1.330 踩过：点了「都不是」被记成一条叫「都不是」的事务）。
        """
        self._expect_write = True
        if reply:
            return ChatReply(
                ChatReplyKind.CLARIFY, reply, suggestions=CLARIFY_OPTIONS
            )
        return self._clarify(text)

    def _clarify(self, text: str) -> ChatReply:
        """没把握时不猜，给选项。**这是 A+B 方案的 B**（文字版）。

        为什么不给「今天」视图：那是**只读**兜底，而这里的输入既不像查询
        也不像指令。答一个不相干的视图，等于**用答非所问掩盖我没听懂**。
        设计文档 12.1.1 原话：「未标注的兜底会把『我不知道』伪装成答案」。

        选项里既有读类也有写类 —— 因为此刻**我分不清**他要读还是要记，
        那就两个都给，让他点/回一句即可。**分不清就别替他决定。**
        """
        options = CLARIFY_OPTIONS
        # 问出口就算许了一次（V1.333）：他下一句可能是「记一件事」，也可能
        # 直接说那件事 —— 两种都不该再被同一张卡拦一次。
        self._expect_write = True
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.CLARIFY,
                f"「{text}」我没把握 —— 你是要记一件事，还是想看点什么？\n"
                f"回一句就行，比如：{options[0]}。\n"
                f"不确定的话直接把那件事说完整些，我记下来。",
                suggestions=options,
            ),
            asked=text,
            clarify=True,
        )

    def try_view(self, text: str, context: str = "") -> ChatReply | None:
        """这句是不是在**要一个视图**？是就答，不是返回 ``None``。

        **公开接口，且必须由每个入口都问一遍。** 这不是内部实现细节，
        而是一条防线：入口若自己先调 :func:`read_intent` 再决定要不要
        问它，防线就被绕过了 —— 那正是实测出来的那个 bug。
        「全部未结束的事」没有疑问词，``read_intent`` 判成 RECORD，
        而 Repl 自己判完就直接建事务，从不调用 :meth:`respond`。
        于是在 :meth:`respond` 里加的只读优先，对终端和飞书**完全无效**。

        只接受**查询形状**的短句：没有动作动词、不是改动既有事务。
        这两条守卫缺一不可：

        - 含动作动词 → 那是**指令**。「把今天的会议纪要整理一下」里有
          「今天」，可它是叫你干活，不是问今天干什么。这类句子绝不能被
          视图抢走，否则真任务会被当成查询丢掉 —— 那比建错事务更糟，
          因为它**无声无息地没发生**。
        - 像改动 → 如实说做不到。

        ``context`` 是组装好的近期对话（空串 = 无），只用于理解指代 / 省略。
        """
        if len(text) > _VIEW_QUERY_MAX_LEN:
            return None
        if not query_shaped(text):
            return None
        # 复用同一个路由器。它对没命中的会兜底成「今天」并标
        # ``inferred``，所以这里用**这个标记**区分「命中」与「没命中」——
        # 不必把路由表再抄一份（抄一份就会漂移）。
        reply = self._answer(text, context)
        if reply.inferred:
            return None
        # 规则兜底这条路也让它说人话（V1.343）——断网/没模型时才走模板。
        return self._maybe_voice(reply, asked=text)

    # -- 指代 ---------------------------------------------------------------- #
    def _resolve_reference(
        self, text: str, context_ids: Sequence[str]
    ) -> Task | None:
        """把「第二个」「它」接到上一轮的具体事务上。

        没有上下文时返回 ``None`` —— 「它」在没有上文时是胡说，
        这时应当走正常路由，而不是硬指一条。
        """
        if not context_ids:
            return None
        by_id = {t.id: t for t in self._repo.list_all()}

        found = _ORDINAL_RE.search(text)
        if found:
            raw = found.group(1)
            index = int(raw) if raw.isdigit() else _ORDINAL_DIGITS.get(raw, 0)
            if 1 <= index <= len(context_ids):
                return by_id.get(context_ids[index - 1])
            return None

        if any(p in text for p in _PRONOUNS) and _TAIL_ONLY_RE.match(text):
            return by_id.get(context_ids[0]) if context_ids else None
        return None

    def _answer_about(self, text: str, task: Task) -> ChatReply:
        """针对**某一条**的追问：什么时候到期 / 进展 / 为什么排。"""
        if any(w in text for w in _DUE_WORDS):
            return self._answer_due_for(task)
        if any(w in text for w in _WHY_WORDS):
            return self._answer_why_for(task)
        return self._answer_progress_for(task)

    def _answer_due_for(self, task: Task) -> ChatReply:
        """「第二个什么时候到期」：**只说那一天**（V1.340）。

        以前这类问句落到 :meth:`_answer_progress_for`，回一屏「状态 / 进度 /
        下一步」—— 问的是哪天，答的是过程，读起来像查了报表没找到那一栏。

        日期一律经 :func:`speak_day` 说（「12 月 18 日（周五）」），
        不在这里另造一种写法：同一个日子在两个答复里长得不一样，
        用户会以为在说两件事。
        """
        today = self._clock.today()
        bits: list[str] = []
        if task.scheduled_for is not None:
            bits.append(f"排在{speak_day(task.scheduled_for, today)}")
        if task.due_time is not None:
            bits.append(f"截止{speak_day(task.due_time.date(), today)}")
        elif task.scheduled_for is not None:
            # 问「什么时候到期」而这一条根本没有截止（V1.350 实测）：
            # 只说排期，读起来就像在回避问题 —— 用户问的是截止，得到的却是
            # 「到点提醒你」。模板也要如实说「没设截止」，模型才有话可说。
            bits.append("截止没设")
        if task.reminder_time is not None:
            bits.append(f"{speak_day(task.reminder_time.date(), today)}提醒你")
        if not bits:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"「{task.title}」还没排期 —— 想做的时候说一声，我把它排到那天。",
                items=(self._detail_item(task),),
                suggestions=(f"把{task.title}排到明天", "今天该做什么"),
                facts=(
                    ("这一件", task.title),
                    ("什么时候", "还没排期，也没有截止"),
                ),
            )
        # 事实表按**字段**给（V1.347）：三个日子各是一格，模型不会把它们
        # 搅在一起 —— 「排在明天、截止 12 月 18 日」被合成一句时最容易出事。
        #
        # 「没有那一格」也要写成一行（V1.350 实测）：问「什么时候到期」时，
        # 这一条只有排期、没有截止，模型手里没有「截止」这一格，就去念
        # 「到点提醒你」—— 它没撒谎，只是没回答被问的那件事。写明「没设」
        # 之后，它会如实说「没设截止，只排在明天十点」。
        rows: list[tuple[str, str]] = [("这一件", task.title)]
        rows.append(
            (
                "排期",
                speak_day(task.scheduled_for, today) if task.scheduled_for else "没排期",
            )
        )
        rows.append(
            (
                "截止",
                speak_day(task.due_time.date(), today)
                if task.due_time is not None
                else "没设",
            )
        )
        rows.append(
            (
                "提醒",
                speak_day(task.reminder_time.date(), today)
                if task.reminder_time is not None
                else _NO_REMINDER,
            )
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{task.title}」" + "，".join(bits) + "。",
            items=(self._detail_item(task),),
            suggestions=("今天该做什么",),
            facts=tuple(rows),
        )

    def _human_stamps(self, text: str) -> str:
        """把「12-14 08:30」这类库里格式的时戳说成人话（V1.337）。

        ``progress_note`` 是**派生缓存**，时戳在写库时就冻成 ``%m-%d %H:%M``；
        改它的格式要迁库、还要动 Web 与终端两处读者。所以在这里做**呈现层**
        的改写：只换给人看的那一句，不动存下来的那份。
        """
        def repl(m: re.Match) -> str:
            month, day, clock = m.group(1), m.group(2), m.group(3)
            return f"{int(month)} 月 {int(day)} 日 {clock}"

        return re.sub(r"\b(\d{2})-(\d{2}) (\d{2}:\d{2})\b", repl, text)

    def _answer_progress_for(self, task: Task) -> ChatReply:
        view = self._restore.open_task(task.id)
        bits: list[str] = []
        if view.task.intent:
            bits.append(f"意图：{view.task.intent}")
        # V1.337：「｜形状 动作」是领域模型的字段名，用户读它得不到任何东西 ——
        # 状态本身（待办/进行中/等待中）已经把话说完了。
        bits.append(f"状态：{view.task.state.label}")
        if view.effective_definition_of_done:
            bits.append(f"完成标准：{view.effective_definition_of_done}")
        if view.progress_note:
            bits.append(f"进度：{self._human_stamps(view.progress_note)}")
        if view.waiting_on is not None:
            bits.append(f"在等：{view.waiting_on.who_or_what}")
        if view.current_artifact is not None:
            art = view.current_artifact
            bits.append(
                f"当前稿 v{art.version}（{_ARTIFACT_STATUS_LABEL[art.status]}）："
                f"{art.title}"
            )
        if view.next_actions:
            # 只给一句，且**跳过元指令**（V1.343/345）。此前这里把三条并列
            # 印出来，而它们常常是「先说清楚这件事想做到什么程度；先说清楚
            # 做到什么程度算完」这类同一件事的三种说法 —— 内部检查清单
            # 直接印在用户脸上。
            usable = [a for a in view.next_actions if not _is_meta_hint(a)]
            if usable:
                bits.append("下一步：" + usable[0])
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{view.task.title}」\n" + "\n".join(bits),
            items=(self._detail_item(view.task),),
            # 按钮要能点得回去（V1.342）：原先第二个按钮是 ``/task <id>``——
            # 把命令挂成按钮，等于让用户替我记语法；而点下去它就回一个
            # 「我不会」的形状，比没有按钮更糟。用标题点名的自然问句，
            # 模型认标题、服务端认指代，两条路都接得住。
            suggestions=(_follow_up_sentence(view.task.title), "今天该做什么"),
        )

    def _why_text(self, item) -> str:
        """「这条为什么排在这儿」的**唯一**说法（V1.335 合并两处副本）。

        原来有两份几乎一样的实现（:meth:`_answer_why_for` 与
        :meth:`_answer_why`），一处改了另一处不知道 —— 用户点「为什么这条
        排第一」看到的仍是「15 分，来自：」。**两处都从评分说起**正是
        「像个工具」的来源：分数是排序器的内部输出，用户要的是理由。
        """
        body = (
            "\n".join(f"· {r}" for r in item.reasons)
            if item.reasons else "· 没命中任何信号，只是排进了今天"
        )
        return (
            f"「{item.title}」排在这儿，是因为：\n{body}\n"
            "（这些是启发式提示，不是评分 —— 你可以反驳它）"
        )

    def _answer_why_for(self, task: Task) -> ChatReply:
        scored = self._scored_for(task)
        item = self._item(scored) if scored is not None else self._detail_item(task)
        return ChatReply(
            ChatReplyKind.ANSWER,
            self._why_text(item),
            items=(item,),
            suggestions=("今天该做什么",),
        )

    # -- 路由 ---------------------------------------------------------------- #
    def _answer(self, text: str, context: str = "") -> ChatReply:
        # 先问模型「你要看哪张表」（真模型时）。它只**选名字**，
        # 事实仍旧由下面的规则读库渲染 —— 「答案必须等于数据」这条地基
        # 没有被动摇，动摇的只是「怎么听懂这句话」。
        #
        # 为什么排在关键词表**前面**：关键词表是「命中即认」，于是
        # 「我这周有什么安排」里的「安排」把它拽去 today 且不自报 ——
        # **误命中比没命中更坏**，因为连承认的机会都没有。
        picked = self._llm_route(text, context)
        if picked is not None:
            rendered = self._dispatch_route(picked, text)
            if rendered is not None:
                return rendered
            # 模型选了一个当前这句满足不了的视图（如「closed」但句子里
            # 没有时间范围）→ 落回关键词表，而不是硬渲染一个空窗口。

        window = self._time_window(text)
        if window is not None:
            return self._tag(self._answer_closed(text, *window), "closed")
        role = self._match_role(text)
        if role is not None:
            return self._tag(self._answer_role(role), "role")
        # 「有哪些脉络」：先点名后列举。顺序反过来会坏 ——
        # 「有哪些角色」里没有真名，_match_role 本来就返回 None，
        # 所以先查名单不影响点名的那条路。
        if any(w in text for w in _ROLE_LIST_WORDS):
            return self._tag(self._answer_roles(text), "role")
        if any(w in text for w in _WAITING_WORDS):
            return self._tag(self._answer_waiting(), "waiting")
        if any(w in text for w in _REMINDER_WORDS):
            return self._tag(self._answer_reminders(), "reminders")
        if any(w in text for w in _WHY_WORDS):
            return self._tag(self._answer_why(text), "why")
        if any(w in text for w in _PROGRESS_WORDS):
            return self._tag(self._answer_progress(text), "progress")
        if any(w in text for w in _WEEK_WORDS):
            return self._tag(self._answer_week(), "week")
        if any(w in text for w in _TODAY_WORDS):
            return self._tag(self._answer_today(), "today")
        if any(w in text for w in _ALL_WORDS):
            return self._tag(self._answer_all(), "all")
        # 兜底给「今天」：永远有答案，比「我不知道」好用。
        #
        # 但**必须自报家门**（``inferred=True``，见 ChatReply）。原先这里
        # 悄悄返回今天视图，于是问「我这周有什么安排」会拿到今天的清单，
        # 而输出与真问「今天」逐字相同 —— 用户无从分辨自己被猜了。
        # 不报家门等于把「我不知道」伪装成答案，比直接答错更坏。
        return self._tag(self._answer_today(), "today", inferred=True)

    def _llm_route(self, text: str, context: str = "") -> str | None:
        """问模型选视图。**没有真意见就返回 ``None``**（含离线/降级/未启用）。

        三道门，任何一道不过都直接回落到关键词表：

        1. ``view_routing`` 开关（默认关）。实测没赢，理由见
           :attr:`freeagent.config.Config.llm_view_routing`。
        2. ``can_select_view`` 能力位 —— ``RuleBasedProvider`` 恒为 ``False``，
           于是离线时一次网络调用都不会发生，行为与从前逐字一致。
        3. 异常兜底。选路是锦上添花，没有资格掀翻主流程。

        ``context`` 是组装好的近期对话（空串 = 无），只用于理解指代 / 省略。
        """
        if not self._view_routing:
            return None
        if not getattr(self._llm, "can_select_view", False):
            return None
        try:
            picked = self._llm.select_view(text, _VIEWS, context=context)
            # 类型必须**先**判，再做成员检查。
            #
            # 踩过的坑（接缝测试当场抓到的）：``picked in allowed`` 拿 set
            # 做成员检查时，模型若返回 list 会抛 ``TypeError: unhashable``
            # —— 而上面的 try 只包住了调用本身，**没包住这行**，于是整个
            # 问答路径被掀翻。选路是锦上添花，它没有资格弄坏主流程。
            if not isinstance(picked, str):
                return None
        except Exception:      # 选路是锦上添花，绝不能因此掀翻问答
            return None
        allowed = {name for name, _ in _VIEWS}
        return picked if picked in allowed else None

    def _dispatch_route(self, name: str, text: str) -> ChatReply | None:
        """按名字渲染一个视图。**满足不了就返回 ``None``**，不硬来。"""
        if name == "today":
            return self._tag(self._answer_today(), "today")
        if name == "week":
            return self._tag(self._answer_week(), "week")
        if name == "waiting":
            return self._tag(self._answer_waiting(), "waiting")
        if name == "reminders":
            return self._tag(self._answer_reminders(), "reminders")
        if name == "why":
            return self._tag(self._answer_why(text), "why")
        if name == "progress":
            return self._tag(self._answer_progress(text), "progress")
        if name == "all":
            return self._tag(self._answer_all(), "all")
        if name == "closed":
            window = self._time_window(text)
            if window is None:
                return None            # 句子里没有时间范围，别编一个
            return self._tag(self._answer_closed(text, *window), "closed")
        if name == "role":
            role = self._match_role(text)
            if role is None:
                # 没点名，**不等于没有这个信息** —— 脉络列表明明查得到。
                #
                # 原先这里 ``return None``，于是「我有哪些角色脉络?」一路
                # 落到硬编码的 today 兜底：用户问脉络，拿到今天清单。实测
                # （真实投诉截图）。把「没点名」当成「没有这条信息」——
                # 这跟今天我在别处犯的错是同一个。
                return self._answer_roles(text)
            return self._tag(self._answer_role(role), "role")
        return None

    @property
    def capability_router(self) -> CapabilityRouter | None:
        """能力问题的路由器；没注入就是 ``None``（那条路闭嘴）。"""
        return self._capability_router

    @property
    def capabilities(self) -> CapabilityView | None:
        """助手自己有哪些能力（供 :mod:`capability` 通道读取）。"""
        return self._capabilities

    #: 兵底时插在答复最前面的自报家门。
    #:
    #: 刻意说「**按今天理解了你这句**」而不是「没听懂」：这句已经给了
    #: 可能有用的东西，否认它反而是撒谎。关键是让用户知道**这是我的
    #: 猜测**，好让他自己判断该信几分。
    #: 兜底时插在答复最前面的自报家门。
    #:
    #: 列出的候选**必须是真的能问到的**。原来的三选一
    #: （在等什么 / 提醒 / 全部）漏掉了脉络、项目、能力这些
    #: 同样存在的路 —— 于是它把用户往一条不存在的路上引。
    _INFERRED_NOTICE: str = (
        "（没听懂你问的是哪一类，先按「今天」答 —— "
        "不对就问：在等什么 / 有什么提醒 / 全部 / "
        "我有哪些脉络 / 有哪些项目 / 你能做什么）\n"
    )

    @staticmethod
    def _tag(reply: ChatReply, route: str, *, inferred: bool = False) -> ChatReply:
        """给答复盖上「走了哪条路 / 是不是猜的」两个观测戳。

        ``inferred=True`` 时**同时改写 text** —— 光在数据上留个标记没用，
        用户看到的是 text。数据标记是给测试和排障看的，那行提示才是给
        用户看的，两者都要有。
        """
        if inferred and not reply.text.startswith(ChatService._INFERRED_NOTICE):
            reply = replace(reply, text=ChatService._INFERRED_NOTICE + reply.text)
        return replace(reply, route=route, inferred=inferred)

    # -- 记事 ---------------------------------------------------------------- #
    def _record(self, text: str, also: Sequence[str] = ()) -> ChatReply:
        """记一件事。``also`` 是**同一句话里的另外几件**（V1.352）。"""
        if also:
            # 主句只留**第一件**：模型把第二件的原话给了，可主句仍是整句，
            # 于是第一件的标题变成「…，下午三点把材料发给财务」—— 两件都记了，
            # 却有一条长着两件事的标题（实测）。切法只认「原话是子串」，
            # 模型改写过就不猜，宁可留长标题也不删掉它没说的东西。
            text = _strip_also(text, also)
        # 解析与落库都在 ``capture_task`` 里 —— 这里不再自己 parse 日期，
        # 否则又是「两份时间规则」（V1.237）。
        existing = self._roles.list_roles()
        if not existing:
            from ..domain import DEFAULT_ROLE_NAME

            role = self._roles.create(DEFAULT_ROLE_NAME)
            role_ids = [role.id]
        else:
            result = self._llm.classify(
                text, [RoleHint(r.name, r.note) for r in existing]
            )
            if result.need_clarification:
                names = [g.role_name for g in result.role_guesses]
                options = tuple(names) or tuple(r.name for r in existing)
                question = (
                    f"「{text}」放到「{names[0]}」里吗？" if len(names) == 1
                    else f"「{text}」放到哪条脉络？"
                )
                return ChatReply(
                    ChatReplyKind.CLARIFY, question, suggestions=options
                )
            role = self._match_role(result.role_guesses[0].role_name) if result.role_guesses else None
            if role is None:
                return ChatReply(
                    ChatReplyKind.CANNOT,
                    "没定归属，我先不记 —— 我只从已有脉络里选，不替你新建。",
                    suggestions=tuple(r.name for r in existing),
                )
            role_ids = [role.id]

        today = self._clock.today()
        # classify 给的是字符串枚举，create 要 TaskKind —— 这里显式转换，
        # 不让类型不匹配溜到仓储层才炸
        kind = TaskKind(self._llm.classify(text, []).kind)
        # 落库与终端/飞书**同一个**函数（V1.237）：同一句话在哪个入口说，
        # 都该落成同一条事务 —— 此前这里只填 reminder_time，而 ``Repl._create``
        # 会填 due_time / intent / waiting_on，两边回执却都说「已记下」。
        captured = capture_task(
            text,
            kind=kind,
            resolve_roles=lambda: list(role_ids),
            tasks=self._tasks,
            clock=self._clock,
            llm=self._llm,
            lock=self._lock if self._lock is not None else _NULL_LOCK,
        )
        task = captured.task
        scheduled = captured.scheduled
        reminder = captured.reminder
        if also:
            return self._record_more(
                text, captured, kind, role_ids, also
            )
        # V1.336：回执原先是
        #   ``已记下 —— 形状 动作，角色 工作，排到 2026-12-18。id bfac9ce1``
        # V1.338：这一句话搬进 ``services/receipt.py`` —— 飞书那条路
        # （``Repl._create``）是**第二份实现**，它一直在念「形状 / 状态 /
        # id= / /contact」这些用户用不上的东西。一句话只该有一份实现。
        text = receipt_line(
            title=task.title or text.strip(),
            today=self._clock.today(),
            role_names="、".join(self._role_names(task)),
            waiting_on=captured.waiting_on,
            scheduled=scheduled,
            due=captured.due,
            reminder=reminder,
        )
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.RECORDED,
                text,
                items=(self._detail_item(task),),
                # 同上（V1.342）：按钮说人话，不挂命令。记完一件之后最像人
                # 会问的一句是「这条接下来怎么安排」，而它落到 progress/due 上。
                suggestions=(_follow_up_sentence(task.title), "今天该做什么"),
                task_id=task.id,
                # 记事的四五个字段各给一格（V1.347）。此前它拿到的是一整句
                # 回执，要自己从里面挑出「哪天」——「到点提醒你」那句承诺
                # 就是从这个缺口漏出来的。
                facts=self._record_facts(
                    task, captured, scheduled, reminder
                ),
            ),
            # **记事是发生最多的一句话**（V1.343）。原先这一句没接 voice，
            # 于是用户最常看到的那条回执一直是模板腔：「已记下：… —— 工作，
            # 排到 12 月 18 日。」而事实（标题 / 脉络 / 哪天 / 几点提醒）
            # 一个字都不能由模型改 —— 它只负责把这几样说顺。
            asked=text,
        )

    # -- 具体回答 ------------------------------------------------------------ #
    def _record_more(
        self,
        text: str,
        first,
        kind: TaskKind,
        role_ids: Sequence[str],
        also: Sequence[str],
    ) -> ChatReply:
        """把同一句话里**其余的几件**也记下，回执合成一条（V1.352）。

        为什么值得单开一段：一句话交代两件事是**老板说话的常态**，而此前的
        行为是把它整句记成一条长标题 —— 更糟的是提醒只按第一个时间设，
        「下午三点把材料发给财务」那半句**永远不会响**。用户不会发现，
        直到那个下午过去。

        日期**承上一句**（``default_day``）：「明天上午十点…，下午三点…」
        第二段里没有「明天」，不继承就会落成今天下午三点 —— 比不记更坏。

        其余几条的形状沿用主句的 ``kind``：一句话里的两件事极少一件是提醒、
        一件是任务。猜形状的收益小于猜错的代价。
        """
        captures = [first]
        base_day = first.scheduled
        for piece in also:
            try:
                captures.append(
                    capture_task(
                        piece,
                        kind=kind,
                        resolve_roles=lambda: list(role_ids),
                        tasks=self._tasks,
                        clock=self._clock,
                        llm=self._llm,
                        lock=self._lock if self._lock is not None else _NULL_LOCK,
                        default_day=base_day,
                    )
                )
            except Exception:  # noqa: BLE001 —— 第二件记不上，不能连累第一件
                continue
        today = self._clock.today()
        lines, facts = [], []
        for index, one in enumerate(captures, 1):
            when = self._when_words(one, today)
            lines.append(f"· {when}　{one.task.title}")
            facts.append((f"第 {index} 件", f"{one.task.title}｜{when}"))
        roles = "、".join(self._role_names(captures[0].task))
        if roles:
            facts.append(("归到", roles))
        head = f"记下了 {len(captures)} 件："
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.RECORDED,
                head + "\n" + "\n".join(lines),
                items=tuple(self._detail_item(c.task) for c in captures),
                suggestions=(
                    _follow_up_sentence(captures[0].task.title),
                    "今天该做什么",
                ),
                task_id=captures[0].task.id,
                facts=tuple(facts),
            ),
            asked=text,
        )

    def _when_words(self, captured, today: date) -> str:
        """一条事务「什么时候」的人话：``明天 15:00 提醒`` / ``周三前截止``。"""
        day = captured.scheduled or (
            captured.reminder.date() if captured.reminder is not None else None
        )
        words = speak_day(day, today) if day is not None else "还没排期"
        if captured.reminder is not None:
            return f"{words} {captured.reminder:%H:%M} 提醒"
        if captured.due is not None:
            return f"{words} {captured.due:%H:%M} 截止"
        return words

    def _record_facts(
        self, task: Task, captured, scheduled, reminder
    ) -> tuple[tuple[str, str], ...]:
        """记事回执的**事实表**（V1.347）：一格一个字段，日子不混在一起。"""
        today = self._clock.today()
        facts: list[tuple[str, str]] = [("记下的", task.title or "（没标题）")]
        roles = "、".join(self._role_names(task))
        if roles:
            facts.append(("归到", roles))
        facts.append(
            ("排到", self._day_words(scheduled) if scheduled else "还没排期")
        )
        if captured.due is not None:
            facts.append(("截止", self._stamp(captured.due)))
        if reminder is not None:
            facts.append(("提醒", self._stamp(reminder)))
        else:
            # 明写「没有提醒」：不写的话模型会顺着「排到明天」补一句
            # 「到点提醒你」—— 这条在 V1.344 实测里真的发生过。
            facts.append(("提醒", _NO_REMINDER))
        if captured.waiting_on is not None:
            facts.append(("在等", str(captured.waiting_on)))
        return tuple(facts)

    def _day_words(self, when) -> str:
        """把日期说成人话（V1.335）：「今天 / 明天 / 昨天 / 12 月 15 日」。

        **原先这里是 ``2026-12-14 今天没有…``** —— 一句话里既有 ISO 日期
        又有「今天」，读起来像报表抬头。人问「今天有什么安排」时，答案
        开头该是「今天」，不是一串数字。

        V1.338 起真正的实现在 ``services/receipt.speak_day`` —— 飞书的回执
        也要说同样的话，一份实现放两处就必然漂移。
        """
        return speak_day(when, self._clock.today())

    def _answer_today(self) -> ChatReply:
        view = self._today.view()        # 顺延仍在这里触发
        if not view.items:
            # 「没有排进来的」不等于「没有事」。没排期的那些按设计不进
            # 今天视图，但**必须报出来** —— 否则用户刚记的事凭空消失，
            # 而回答还斩钉截铁地说「没有」。V1.84 把**排在未来**的也算上
            # （排到哪天就该哪天看，但空态得让用户知道它们在排队）。
            extras = []
            if view.unscheduled_count:
                extras.append(f"{view.unscheduled_count} 条没排期")
            if view.future_count:
                # ``speak_day`` 而不是直接插日期（V1.345）：这里原先拼的是
                # ``view.earliest_future``，它是个 date，一插就是 ``2026-12-16``
                # —— Web 实测原话「最早一件在 2026-12-16」，读起来像库里导出。
                when = (
                    f"，最早 {self._day_words(view.earliest_future)}"
                    if view.earliest_future else ""
                )
                extras.append(f"{view.future_count} 条排在后面{when}")
            extra = (
                f"（另有 {'、'.join(extras)}，它们都不在今天视图里）"
                if extras
                else ""
            )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{self._day_words(view.day)}没有排进来的事务。{extra}",
                suggestions=("我上周完成了什么", "有什么提醒"),
                generated_at=view.day.isoformat(),
            )
        items = tuple(self._item(s) for s in view.items)
        # V1.335：这一屏原来长这样 ——
        #   ``2026-12-14 有 1 件事，按信号排：``
        #   ``1. 明天下午三点给张总回电话（23 分）—— 排在今天``
        #   ``（启发式提示，不是评分）``
        # 三处都像**查询结果**而不是人在说话：ISO 日期、「按信号排」这种
        # 内部口径名、给用户看的「23 分」。分数是排序的内部信号，用户要的
        # 是「哪件先动、为什么」。所以：日期说人话、一件时不分条、不报分。
        # **免责标记保留**（12.x 契约：排序必须自报「不是评分」），但落成
        # 一句人话放在最后，不再夹在列表里。
        if len(items) == 1:
            one = items[0]
            why = f" —— {one.reasons[0]}" if one.reasons else ""
            head = f"{self._day_words(view.day)}就一件：{one.title}{why}。"
            facts = (
                ("今天", self._day_words(view.day)),
                ("几件事", "就一件"),
                ("这一件", one.title + (f"（{one.state_label}）" if one.state_label else "")),
                ("为什么排这儿", one.reasons[0] if one.reasons else "没有特别理由"),
            )
        else:
            lines = [
                f"{i}. {it.title}" + (f" —— {it.reasons[0]}" if it.reasons else "")
                for i, it in enumerate(items, 1)
            ]
            head = (
                f"{self._day_words(view.day)}有 {len(items)} 件，"
                "按我觉得该先动的顺序：\n" + "\n".join(lines)
            )
            facts = (
                ("今天", self._day_words(view.day)),
                ("几件事", f"{len(items)} 件"),
                ("第一件", items[0].title),
                ("第一件为什么在前", items[0].reasons[0] if items[0].reasons else ""),
                ("其余", "、".join(it.title for it in items[1:]) or "没有"),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            head + "\n（顺序只是启发式提示，不是评分）",
            items=items,
            suggestions=("我在等什么", "为什么这条排第一", "有什么提醒"),
            generated_at=view.day.isoformat(),
            facts=facts,
        )

    def _answer_waiting(self) -> ChatReply:
        waiting = [t for t in self._repo.list_all() if t.state.value == "blocked"]
        if not waiting:
            return ChatReply(
                ChatReplyKind.ANSWER, "现在没有卡住的事。",
                suggestions=("今天该做什么",),
            )
        items = tuple(self._detail_item(t, self._waiting_text(t)) for t in waiting)
        # V1.337：原话是「1 件在等别人/别的东西：」—— 那个斜杠是**代码里的
        # 二选一**（等人 or 等系统），人不这么说话。
        head = "现在有 1 件在等回话：\n" if len(items) == 1 else f"现在有 {len(items)} 件在等回话：\n"
        return ChatReply(
            ChatReplyKind.ANSWER,
            head + "\n".join(f"{i}. {it.title} —— {it.detail}"
                             for i, it in enumerate(items, 1)),
            items=items,
            suggestions=("今天该做什么",),
        )

    def _stamp(self, when: datetime) -> str:
        """一个时刻说人话：「12 月 8 日 12:00」。"""
        return f"{self._day_words(when.date())} {when:%H:%M}"

    def _waiting_text(self, task: Task) -> str:
        if task.waiting_on is None:
            return "在等，但没说清等谁"
        text = f"在等 {task.waiting_on.who_or_what}"
        due = task.waiting_on.follow_up_at
        if due is None:
            return text + "（还没设跟进时间，可以催一下）"
        if due < self._clock.now():
            return text + "（跟进日已过，该催了）"
        return text + f"（跟进 {self._stamp(due)}）"

    def _answer_reminders(self) -> ChatReply:
        now = self._clock.now()
        soon = sorted(
            (t for t in self._repo.list_open()
             if t.reminder_time is not None and t.reminder_time >= now),
            key=lambda t: t.reminder_time or now,
        )
        if not soon:
            return ChatReply(
                ChatReplyKind.ANSWER, "接下来没有到点的提醒。",
                suggestions=("今天该做什么",),
            )
        items = tuple(
            self._detail_item(t, f"{self._stamp(t.reminder_time)} 提醒你")
            for t in soon
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            ("接下来有 1 条提醒：\n" if len(items) == 1 else f"接下来有 {len(items)} 条提醒：\n")
            + "\n".join(f"{i}. {it.title} —— {it.detail}"
                        for i, it in enumerate(items, 1)),
            items=items,
            suggestions=("今天该做什么",),
        )

    def _answer_closed(
        self, _text: str, start: datetime, end: datetime, label: str
    ) -> ChatReply:
        done = self._repo.list_closed_between(start, end)
        if not done:
            return ChatReply(
                ChatReplyKind.ANSWER, f"{label}没有已结束的事务。",
                suggestions=("今天该做什么",),
            )
        items = tuple(
            self._detail_item(
                t,
                t.state.label
                + (f"（{self._stamp(t.completed_at)}）" if t.completed_at else ""),
            )
            for t in done
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}完成 {len(items)} 件：\n"
            + "\n".join(f"{i}. {it.title} —— {it.detail}"
                        for i, it in enumerate(items, 1)),
            items=items,
            suggestions=("今天该做什么", "有什么提醒"),
        )

    def _answer_roles(self, text: str) -> ChatReply:
        """"我有哪些脉络 / 有哪些角色" —— 列出全部，不用点名。

        与 :meth:`_answer_role` 的分工：那个答**某一条**名下的事，这个答
        **有哪些条**。原先只有后者，且它要求先点名 —— 于是列表类问题
        无路可走。
        """
        roles = self._roles.list_roles()
        if not roles:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "你还没有任何脉络 —— 说一件事我就给你建第一条。",
            )
        lines = [f"你有 {len(roles)} 条脉络："]
        # 只数**未结束**的事：脉络的价值就在这儿，而「0 件」也是有用
        # 信息（说明这条脉络该收了）。
        #
        # 用 ``_OPEN_STATES`` 闭集 —— 见它的定义处。
        open_tasks = [t for t in self._repo.list_all() if t.state in _OPEN_STATES]
        for r in roles:
            n = sum(1 for t in open_tasks if r.id in t.role_ids)
            lines.append(f"  {r.name} —— {n} 件未结束")
        return ChatReply(
            ChatReplyKind.ANSWER,
            "\n".join(lines),
            suggestions=("今天该做什么",),
        )

    def _answer_role(self, role) -> ChatReply:
        tasks = [t for t in self._repo.list_by_role(role.id) if t.is_open]
        if not tasks:
            return ChatReply(
                ChatReplyKind.ANSWER, f"「{role.name}」下没有未结束的事务。",
                suggestions=("今天该做什么",),
            )
        items = tuple(
            self._detail_item(t, t.state.label) for t in tasks
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{role.name}」下 {len(items)} 件未结束：\n"
            + "\n".join(
                f"{i}. {it.title}（{it.state_label}"
                + (f"｜排 {it.scheduled_for}" if it.scheduled_for else "｜没排期")
                + "）"
                for i, it in enumerate(items, 1)
            ),
            items=items,
            suggestions=("今天该做什么",),
        )

    def _answer_why(self, text: str) -> ChatReply:
        view = self._today.view()
        if not view.items:
            return ChatReply(
                ChatReplyKind.ANSWER, "今天没有排进来的事务，没什么可解释的。",
                suggestions=("今天该做什么",),
            )
        target = self._resolve_task(text)
        scored = None
        if target is not None:
            scored = next((s for s in view.items if s.task.id == target.id), None)
            if scored is None:
                scored = self._scored_for(target)
        if scored is None:
            scored = view.items[0]
        item = self._item(scored)
        return ChatReply(
            ChatReplyKind.ANSWER,
            self._why_text(item),
            items=(item,),
            suggestions=("今天该做什么",),
        )

    def _answer_progress(self, text: str) -> ChatReply:
        target = self._resolve_task(text)
        if target is None:
            return self._cannot_identify(text)
        return self._answer_progress_for(target)

    def _answer_week(self) -> ChatReply:
        """这周（今天起七天）要盯的几件（V1.346）。

        不重排、不算分：这一屏回答的是「这周都有什么」，按天读最顺。
        分数与排序属于「今天先动哪件」，混进来就变成第二份今天视图。
        """
        today = self._clock.today()
        end = today + timedelta(days=6)
        tasks = self._repo.list_open_between(today, end)
        # 「到 12 月 20 日」要在「到」后面留空格：中文里那是两个词，
        # 挤成「到12 月 20 日」读起来像手滑（Web 实测抓到的）。
        day_words = self._day_words(end)
        span = f"从今天到{' ' if day_words[:1].isdigit() else ''}{day_words}"
        if not tasks:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"这周（{span}）没有排进来的事。要不要我先替你排几件？",
                suggestions=("全部未结束的事", "今天该做什么"),
            )
        lines = []
        for i, task in enumerate(tasks, 1):
            line = f"{i}. {self._day_words(task.scheduled_for)}　{task.title}"
            if task.due_time is not None and task.due_time.date() != task.scheduled_for:
                line += f"（截止{self._day_words(task.due_time.date())}）"
            lines.append(line)
        facts: list[tuple[str, str]] = [
            ("这周", f"{self._day_words(today)} 到 {self._day_words(end)}"),
            ("几件", f"{len(tasks)} 件"),
        ]
        for i, task in enumerate(tasks, 1):
            when = self._day_words(task.scheduled_for)
            if task.due_time is not None and task.due_time.date() != task.scheduled_for:
                when += f"，截止{self._day_words(task.due_time.date())}"
            facts.append((f"第 {i} 件", f"{when}　{task.title}"))
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"这周（{span}）有 {len(tasks)} 件：\n" + "\n".join(lines),
            items=tuple(self._detail_item(t) for t in tasks),
            suggestions=("今天该做什么", "哪条最该先做"),
            facts=tuple(facts),
        )

    def _answer_all(self) -> ChatReply:
        """全部未结束的：**逐条报，但不念库里的字段**（V1.351）。

        原先这里拼的是 ``1. 标题（待办｜排 2026-12-18）``：序号 + 状态标签 +
        ISO 日期，三样都是库的形状。用户读到的不是「还有什么没做完」，
        而是一张被打印出来的表。金标里那条「两件以上别写成目录」就是它
        一直在红着 —— 今天屏 V1.335 改过一遍，这一屏漏了。
        """
        open_tasks = self._repo.list_open()
        if not open_tasks:
            return ChatReply(
                ChatReplyKind.ANSWER, "没有未结束的事务。",
                suggestions=("今天该做什么",),
            )
        today = self._clock.today()
        items = tuple(self._detail_item(t) for t in open_tasks)
        lines = []
        for task in open_tasks:
            day = (
                speak_day(task.scheduled_for, today)
                if task.scheduled_for
                else "还没排期"
            )
            lines.append(f"· {day}　{task.title}")
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"还没结束的有 {len(items)} 件：\n" + "\n".join(lines),
            items=items,
            suggestions=("今天该做什么", "我在等什么"),
        )

    def _cannot_identify(self, text: str) -> ChatReply:
        view = self._today.view()
        if not view.items:
            return ChatReply(
                ChatReplyKind.ANSWER, "没找到你说的是哪一条。现在也没排进来的事务。",
                suggestions=("今天该做什么",),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            "你说的是哪一条？猜错对象比不答更糟，所以我不猜。"
            "今天排着的是：\n"
            + "\n".join(f"· {s.task.title}" for s in view.items),
            items=tuple(self._item(s) for s in view.items),
            suggestions=tuple(s.task.title for s in view.items[:3]),
        )

    # -- 时间范围 ------------------------------------------------------------ #
    def _time_window(self, text: str) -> tuple[datetime, datetime, str] | None:
        """「上周」「最近3天」→ (起, 止, 人话标签)。只对回顾类提问生效。"""
        if not any(w in text for w in _DONE_WORDS):
            return None
        today = self._clock.today()
        now = self._clock.now()
        midnight = datetime.combine(today, datetime.min.time())
        monday = today - timedelta(days=today.weekday())

        if _YESTERDAY_RE.search(text):
            y = today - timedelta(days=1)
            return (datetime.combine(y, datetime.min.time()), midnight, "昨天")
        if _LAST_WEEK_RE.search(text):
            return (datetime.combine(monday - timedelta(days=7), datetime.min.time()),
                    datetime.combine(monday, datetime.min.time()), "上周")
        if _THIS_WEEK_RE.search(text):
            return (datetime.combine(monday, datetime.min.time()),
                    midnight + timedelta(days=1), "本周")
        if _TODAY_ONLY_RE.search(text):
            return (midnight, now + timedelta(seconds=1), "今天")
        found = _RANGE_TOKEN_RE.search(text)
        if found:
            amount, unit = int(found.group(1)), found.group(2)
            days = amount * {"天": 1, "周": 7, "个月": 30}[unit]
            return (now - timedelta(days=days), now, f"最近 {amount} {unit}")
        return None

    # -- 解析与匹配 ---------------------------------------------------------- #
    def _match_role(self, text: str):
        for role in self._roles.list_roles(include_inactive=True):
            if role.name and role.name in text:
                return role
        return None

    def _resolve_task(self, text: str) -> Task | None:
        """从提问里认出「说的是哪一条事务」。

        只接受**足够明确**的匹配；认不准返回 ``None`` 让上层反问。
        答错对象比不答更糟。
        """
        cleaned = text
        for noise in _QUESTION_NOISE:
            cleaned = cleaned.replace(noise, " ")
        needle = cleaned.strip()
        if not needle:
            return None

        tasks = self._repo.list_all()
        for task in tasks:                       # id 前缀
            if len(needle) >= 4 and (
                needle.startswith(task.id[:4]) or task.id.startswith(needle)
            ):
                return task
        containing = [t for t in tasks if needle in t.title]
        if len(containing) == 1:
            return containing[0]
        if containing:                           # 多条同名 → 不猜
            return None
        partial = [t for t in tasks if t.title and t.title in needle]
        return partial[0] if len(partial) == 1 else None

    def _scored_for(self, task: Task) -> ScoredTask | None:
        scored = score_and_sort([task], self._clock.now(), self._clock.today())
        return scored[0] if scored else None

    # -- 杂项 ---------------------------------------------------------------- #
    def _is_help_request(self, text: str) -> bool:
        """这句是在问「**你能做什么**」吗？

        踩过的坑（真实对话实测，2026-09-29）：原来是一张词表
        ``("你能做什么", "能做什么", "会什么", "帮助", "怎么用", "help")``，
        而真人说的是「你**可以**做什么？」—— **差一个字，miss**，
        于是被当成查询、答了「今天没有排进来的事务」。

        结论：**词表是无底洞**。补了「可以」还会有「能干嘛」「有啥功能」
        「能帮我做啥」。所以改成判**结构**：

            (能|可以|会|能够) (做|干|搞|办|帮我)? (什么|啥|哪些|哪个|嘛)

        外加「帮助 / 怎么用 / help」三个不含上述结构的整词 ——
        它们单独出现时确实是求助。

        保留原有的**排除**守卫：含「提醒 / 在等 / 等谁 / 周报 / 进展 / 完成」
        的一律不算求助 —— 「等周报进展如何」是真问题，答案该是数据
        而不是使用说明。
        """
        if any(w in text for w in ("提醒", "在等", "等谁", "周报", "进展", "完成")):
            return False
        lowered = text.lower()
        if _HELP_STRUCTURE_RE.search(lowered):
            return True
        return any(w in lowered for w in ("帮助", "怎么用", "help", "help?"))

    def _help_text(self) -> str:
        # 刻意不用 markdown 记号：气泡是纯文本渲染的，「**」会原样显示出来。
        # 强调靠换行，不靠星号。
        return (
            "我能读你已记的事，也能记新的；已记的可以标完成、放下或改期"
            "（「把它标完成」），但不会替你删掉。\n"
            "可以问我：\n"
            + "\n".join(f"· {s}" for s in CAN_DO)
            + "\n\n直接说一件事（「下周二交周报」）我就记下。"
        )

    def _refuse_delete(
        self, text: str, context_ids: Sequence[str]
    ) -> ChatReply:
        """「删掉这条」「全部清空」：说清不做、给去处、给一个撤得回来的替代。

        三个决定，每个都有代价：

        * **不执行**。删除撤不回来，而这句话可能只是气话；本仓对不可撤销的
          动作只有一个入口（Web 的事务页，带二次确认）。在聊天里执行它，
          等于给最危险的动作用了最轻的手势。
        * **不说「我还不会」**。「会」，但**不在这里做**——这两件事对用户
          的意义完全不同：前者是能力缺口（他会等我升级），后者是边界
          （他该去哪儿做，现在就能做）。
        * **指得清就把「放下」摆出来**。这是替代动作，不是同一个动作：
          放下还在「全部」里、能捡回来。所以回执里必须写明这一点，
          不能让它看起来像删掉了。
        """
        plan = delete_target_hint(text)
        target, _candidates = pick_target(
            plan, context_ids=tuple(context_ids), open_tasks=self._tasks.list_open()
        )
        if target is None:
            return ChatReply(
                ChatReplyKind.CANNOT,
                "删除这件事我不做 —— 这个动作撤不回来，一句话不该有这么重的后果。\n"
                "想让它从眼前消失，就说「把<哪一条>放下」：放下还在「全部」里，"
                "随时能捡回来。\n"
                "真要清掉，到 Web 的事务页里删，那儿会让你再确认一次。",
                suggestions=CAN_DO,
            )
        return ChatReply(
            ChatReplyKind.CANNOT,
            f"「{target.title}」我不删 —— 删掉就找不回来了。\n"
            # 不用 ``**``：飞书与终端都按纯文本渲染，星号会原样露出来（V1.343 探针里看到）。
            f"要它先退出视线，我可以把它放下：还在「全部」里，说一句就能捡回来。\n"
            f"真要清掉，到 Web 的事务页里删，那儿会让你再确认一次。",
            suggestions=(f"把{target.title}放下", "全部未结束的事"),
        )

    def mutate(self, text: str, *, context_ids: Sequence[str] = ()) -> ChatReply:
        """「把它标完成」这类话：**直接做**，不再答「我还不会」（V1.339）。

        三个入口的判据是同一份（``services/mutate.py`` 的纯规则），
        所以终端、飞书、Web 不会各认一套动词。做了什么就说什么，并且
        **说清落了哪一条** —— 用户要能一眼确认动的是不是他那件事。
        """
        plan = plan_mutation(text, self._clock.today())
        if plan is None:
            # 认不出是哪种改动：如实说，且**别教命令**（推送通道没有命令行）。
            return self._cannot_mutate(text)
        if plan.needs_when:
            return ChatReply(
                ChatReplyKind.CLARIFY,
                "改到哪天？说个日子就行（明天 / 下周三 / 12 月 18 日）。",
                suggestions=("明天", "下周"),
            )
        open_tasks = self._tasks.list_open()
        target, candidates = pick_target(
            plan, context_ids=tuple(context_ids), open_tasks=open_tasks
        )
        if target is None:
            return self._which_one(candidates, plan)
        after = apply_mutation(
            self._tasks, target, plan,
            self._lock if self._lock is not None else _NULL_LOCK,
            self._clock.today(),
        )
        return ChatReply(
            ChatReplyKind.RECORDED,
            self._mutation_sentence(target, after, plan, self._clock.today()),
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _which_one(self, candidates: Sequence[Task], plan: Mutation) -> ChatReply:
        """挑不唯一就问一句 —— **绝不猜**（猜错是改坏数据，且不会立刻被发现）。

        给出的按钮是**整句话**（「把第2条标完成」），不是序号：点下去要能直接
        被 :func:`plan_mutation` 认出来。只回一个「第2条」的话，那句话里没有
        动词，服务端也不知道他指的是哪件事该做什么 —— 而服务端**不存状态**，
        这是刻意的（重启不丢、多端可测）。
        """
        if not candidates:
            return ChatReply(
                ChatReplyKind.CANNOT,
                "没找到你说的那一条 —— 现在没有未结束的事，"
                "或者这句里认不出是哪件。换个说法点明是哪件"
                "（「把周报标完成」），或者问我「今天该做什么」看一眼。",
                suggestions=("今天该做什么",),
            )
        words = {DONE: "标完成", DROP: "先放放"}.get(plan.action, "")
        if plan.action == RESCHEDULE and plan.when is not None:
            words = f"改到{plan.when.month}月{plan.when.day}日"
        shown = candidates[:8]
        lines = "\n".join(f"{i}. {t.title}" for i, t in enumerate(shown, start=1))
        return ChatReply(
            ChatReplyKind.CLARIFY,
            f"你说的是哪一条？\n{lines}\n点一下就行，或者说「把第几条{words or '改掉'}」。",
            # items 要带上：下一句的序号靠这一屏才对得上（指代就是这一屏）。
            items=tuple(self._detail_item(t) for t in shown),
            suggestions=tuple(
                f"把第{i}条{words}" for i in range(1, len(shown) + 1)
            ) if words else (),
        )

    @staticmethod
    def _mutation_sentence(before: Task, after: Task, plan: Mutation, today) -> str:
        """改完说什么：**落了哪一条 + 变成了什么样**，两件都要（V1.339）。

        「改好了」不够 —— 用户得能确认动的是不是他那件事；也只有说清
        「还在全部里」，用户才知道 `drop` 不是删除（撤得回来）。

        V1.353 起签名收成 ``before``/``after`` 两个任务：改期要把**原来
        哪天**说出来，而哪天原来是只有改之前那条才知道的事。
        """
        if plan.action == DROP:
            return (
                f"先放下了：「{after.title}」—— 它还在「全部」里，"
                "想捡回来说一句就行。"
            )
        if plan.action == RESCHEDULE:
            return _reschedule_line(before, after, today)
        return f"标完成了：「{after.title}」。"

    def _cannot_mutate(self, _text: str) -> ChatReply:
        # V1.339：这段话此前是「改排期 /today-pin <id> <日期>｜放弃 /drop <id>」
        # —— 在飞书里那三行是**读不懂的噪声**（推送通道没有命令行）。
        # 现在能改的都直接做了（完成 / 放下 / 改期），轮到这里只剩「认不出
        # 是哪种改动」，那就如实说，并把能说的话教给他。
        return ChatReply(
            ChatReplyKind.CANNOT,
            "这句我拿不准要改哪一件 —— 直接说一句「把它标完成」"
            "「这条先放放」「改到周四」，我就动手了；"
            "说不清的话问我「今天该做什么」，我摆出来你挑。",
            suggestions=("今天该做什么", "你能做什么"),
        )

    # -- 渲染辅助 ------------------------------------------------------------ #
    def _role_names(self, task: Task) -> tuple[str, ...]:
        return tuple(
            r.name for r in self._roles.list_roles(include_inactive=True)
            if r.id in task.role_ids
        )

    def _item(self, scored: ScoredTask) -> ChatItem:
        task = scored.task
        return ChatItem(
            task_id=task.id,
            short_id=task.id[:8],
            title=task.title,
            roles=self._role_names(task),
            kind_label=task.kind.label,
            state_label=task.state.label,
            total_weight=scored.total_weight,
            reasons=tuple(s.reason for s in scored.signals),
            scheduled_for=(
                task.scheduled_for.isoformat() if task.scheduled_for else None
            ),
        )

    def _detail_item(self, task: Task, detail: str = "") -> ChatItem:
        return ChatItem(
            task_id=task.id,
            short_id=task.id[:8],
            title=task.title,
            roles=self._role_names(task),
            kind_label=task.kind.label,
            state_label=task.state.label,
            detail=detail,
            scheduled_for=(
                task.scheduled_for.isoformat() if task.scheduled_for else None
            ),
        )
