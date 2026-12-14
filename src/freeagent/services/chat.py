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

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
import contextlib
from datetime import datetime, timedelta
from enum import Enum

from ..domain import (
    ArtifactStatus,
    FreeAgentError,
    ScoredTask,
    Task,
    TaskKind,
    TaskState,
)
from typing import TYPE_CHECKING

from ..services.clock import Clock
from ..services.capture import capture_task
from ..services.mutate import (
    DONE,
    DROP,
    RESCHEDULE,
    Mutation,
    apply_mutation,
    pick_target,
    plan_mutation,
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

    # -- 入口 ---------------------------------------------------------------- #
    def respond(
        self,
        text: str,
        *,
        context_ids: Sequence[str] = (),
        context: str = "",
        speaker: str = "",
        uncertain: bool = False,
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
            return reply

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
        return ChatReply(
            ChatReplyKind.CLARIFY,
            f"「{text}」我没把握 —— 你是要记一件事，还是想看点什么？\n"
            f"回一句就行，比如：{options[0]}。\n"
            f"不确定的话直接把那件事说完整些，我记下来。",
            suggestions=options,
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
        return None if reply.inferred else reply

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
        """针对**某一条**的追问：是什么 / 进展 / 为什么排。"""
        if any(w in text for w in _WHY_WORDS):
            return self._answer_why_for(task)
        return self._answer_progress_for(task)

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
            bits.append("下一步：" + "；".join(view.next_actions))
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{view.task.title}」\n" + "\n".join(bits),
            items=(self._detail_item(view.task),),
            suggestions=("今天该做什么", f"/task {view.task.id[:8]}"),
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
    def _record(self, text: str) -> ChatReply:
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
        return ChatReply(
            ChatReplyKind.RECORDED,
            text,
            items=(self._detail_item(task),),
            suggestions=("今天该做什么", f"/draft {task.id[:8]}"),
            task_id=task.id,
        )

    # -- 具体回答 ------------------------------------------------------------ #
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
                when = f"，最早 {view.earliest_future}" if view.earliest_future else ""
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
        else:
            lines = [
                f"{i}. {it.title}" + (f" —— {it.reasons[0]}" if it.reasons else "")
                for i, it in enumerate(items, 1)
            ]
            head = (
                f"{self._day_words(view.day)}有 {len(items)} 件，"
                "按我觉得该先动的顺序：\n" + "\n".join(lines)
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            head + "\n（顺序只是启发式提示，不是评分）",
            items=items,
            suggestions=("我在等什么", "为什么这条排第一", "有什么提醒"),
            generated_at=view.day.isoformat(),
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

    def _answer_all(self) -> ChatReply:
        open_tasks = self._repo.list_open()
        if not open_tasks:
            return ChatReply(
                ChatReplyKind.ANSWER, "没有未结束的事务。",
                suggestions=("今天该做什么",),
            )
        items = tuple(self._detail_item(t) for t in open_tasks)
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"全部 {len(items)} 件未结束：\n"
            + "\n".join(
                f"{i}. {it.title}（{it.state_label}"
                + (f"｜排 {it.scheduled_for}" if it.scheduled_for else "｜没排期")
                + "）"
                for i, it in enumerate(items, 1)
            ),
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
        )
        return ChatReply(
            ChatReplyKind.RECORDED,
            self._mutation_sentence(after, plan, self._clock.today()),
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
    def _mutation_sentence(task: Task, plan: Mutation, today) -> str:
        """改完说什么：**落了哪一条 + 变成了什么样**，两件都要（V1.339）。

        「改好了」不够 —— 用户得能确认动的是不是他那件事；也只有说清
        「还在全部里」，用户才知道 `drop` 不是删除（撤得回来）。
        """
        if plan.action == DROP:
            return (
                f"先放下了：「{task.title}」—— 它还在「全部」里，"
                "想捡回来说一句就行。"
            )
        if plan.action == RESCHEDULE and plan.when is not None:
            words = speak_day(plan.when, today)
            # 「改到今天」不空格，「改到 9 月 30 日」要空格 —— 中文里那是两句话。
            gap = "" if words in ("今天", "明天", "昨天") else " "
            return f"改到{gap}{words}了：「{task.title}」。"
        return f"标完成了：「{task.title}」。"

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
