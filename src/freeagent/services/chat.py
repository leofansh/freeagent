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
    RecordType,
    ScoredTask,
    Task,
    TaskKind,
    TaskState,
)

log = logging.getLogger(__name__)
from typing import TYPE_CHECKING

from ..services.clock import Clock
from ..services.capture import capture_task, deadline_moment, is_deadline_only, same_slot
from ..services.conversation_log import ROLE_BOT, ROLE_USER
from ..services.mutate import (
    DONE,
    DROP,
    RESCHEDULE,
    RESUME,
    UNREMIND,
    WAIT,
    Mutation,
    move_only_the_clock,
    apply_mutation,
    delete_target_hint,
    is_delete_request,
    pick_target,
    plan_mutation,
    plan_progress,
)
from ..services.away import (
    parse_away,
    parse_away_broad as _parse_away_broad,
    parse_away_clear as _parse_away_clear,
    parse_away_clear_span as _parse_away_clear_span,
    parse_away_span as _parse_away_span,
)
from ..services.dialogue import (
    VIEW_PHRASE,
    TurnPlan,
    build_messages,
    build_speak_messages,
    parse_plan,
)
from ..services.receipt import already_had_line, receipt_line, speak_day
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
from ..services.selfcheck import MAX_SPEAKINGS, Check, run_checks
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

#: 「现在」**刻意不在这里**（V1.383）。它在口语里大半是「眼下」而不是
#: 「今天」：「现在还剩几件要我自己动」问的是总量，原先被它拽进今天
#: 视图，答「就一件」—— 而库里还挂着七八件，读起来通顺、范围全错。
#: 真问「现在做什么」靠「做什么 / 先做 / 优先」照样落这里；什么都没有
#: 时也仍兜底到今天（只是会自报家门）。
_TODAY_WORDS = ("今天", "先做", "先干", "优先", "安排", "做什么", "干什么")

#: 「帮我看看下午」（V1.491）—— 没写哪天，看的是今天那半天。
_LOOK_AT_PART_RE = re.compile(
    r"(?:帮我|给我|替我|帮忙)?(?:看|查|翻)(?:看|一下|一眼|下)?"
    r"(?:今天)?(?:上午|下午|晚上|早上|中午)"
)

#: 「这周」必须排在 ``_TODAY_WORDS`` **之前**判（V1.346）。
#: 「我这周有什么安排」里的「安排」会把它拽去 today —— 问的是七天，
#: 答的是一天，而屏幕上完全没有迹象说明答错了。
_WEEK_WORDS = ("这周", "本周", "这礼拜", "这星期", "本周内", "接下来几天", "未来七天")

#: 「明天」是**另一天**，不能落到今天兜底（V1.393）。
#:
#: 原先词表里只有「今天」，于是「明天上午有什么」一路掉进
#: ``_route`` 末尾那个 ``inferred=True`` 的兜底 —— 答的是**今天**，而
#: 用户问的是明天。空库时更刺眼：问「明天上午有什么」，回「今天没有
#: 排进来的事务」，一句话里两个日子，用户却只会记住「没有」。
#:
#: 必须排在 ``_TODAY_WORDS`` **之前**判：「明天有什么安排」里的「安排」
#: 会被 today 抢走（与 V1.346 的「这周」同一个坑）。
_TOMORROW_WORDS = ("明天", "明日", "明早", "明晚", "明儿")
#: 光有「明天」不算提问 —— 「明天上午十点跟张总对预算」是在记事。
_TOMORROW_ASKS = (
    "有什么", "什么事", "哪些", "安排", "空", "忙", "几件", "都有", "几号",
    "先做", "做什么", "干什么", "吗", "呢", "吧",
)

#: 「下周」是**另一段日子**，不能落到 week 那七天里（V1.377）。
#:
#: 原先没有这一格，于是问「下周有什么安排」要么被「这周」附近的词拉走、
#: 要么掉进今天兜底：读起来通顺，范围全错。这里还要求句子里有查询味
#: （安排 / 有什么 / 空 / 忙 / 几件 / 都 / 吗），因为「下周三改到周五」
#: 里也有「下周」—— 那是改期，不该被答成一屏清单。
_NEXT_WEEK_WORDS = ("下周", "下星期", "下礼拜")
_NEXT_WEEK_ASKS = ("安排", "有什么", "空", "忙", "几件", "都有", "吗", "呢", "吧")
#: 「这个月 / 下个月」（V1.478）：月粒度不能拿今天视图去糊。
_MONTH_SCOPE_RE = re.compile(r"这个月|本月|下个月|下月")

#: 「总结一下这周」要的是**一段话**，不是又一张清单（V1.378）。
#:
#: 探针里这句被 week 视图答成「这周有三件，先办今天上午十点看日报」——
#: 内容都对，答的是「接下来做什么」，而用户要的是「这周过得怎么样」：
#: 做成了什么、还卡在哪、下周接手什么。问总结答排序，是答错题。
_REVIEW_WORDS = ("总结", "小结", "复盘一下", "回顾一下", "整体怎么样", "怎么样")


def _is_review_ask(text: str) -> bool:
    """这句是在要「这周过得怎么样」，而不是「这周都有什么」（V1.378）。

    两个条件同时成立：有总结词 + 有周词。少一个都不接 —— 「总结一下这份
    材料」不该被答成一屏事务，「这周有什么安排」问的是清单不是总结。
    """
    return any(w in text for w in _REVIEW_WORDS) and any(
        w in text for w in _WEEK_WORDS + _NEXT_WEEK_WORDS + ("这周", "本周")
    )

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
_WAITING_WORDS = ("等谁", "在等", "等什么", "卡住", "等候", "谁欠我", "欠我东西", "还欠我")
#: 「这周还几天」「本月还剩几天」（V1.482）。此前被周视图吞成清点清单。
_DAYS_LEFT_RE = re.compile(
    r"(?:这周|本周|这星期|这个星期|这个月|本月).{0,3}(?:还剩|还|剩|有).{0,2}(?:几|多少)天"
)
#: 「这周五是几号」「下周三是哪天」（V1.485）。
_WEEKDAY_DATE_RE = re.compile(
    r"^(?:请问)?(?P<scope>这|本|下|上)?(?:周|星期|礼拜)(?P<day>[一二三四五六日天])(?:是)?(?:几号|哪天|几月几号|几月几日|哪一天)[？?。]?\s*$"
)
_REMINDER_WORDS = ("提醒", "会不会忘", "别忘")
#: 那条提醒响过之后、用户什么都没做（V1.368）。这个字符串**同时是判据**
#: （见 ``_answer_fired`` 数「还没动」的条数），所以只在这里定义一次。
_NOT_TOUCHED = "还没动"
_DONE_WORDS = ("完成", "做完", "搞定", "结束", "交付了")

#: 「这周我做了什么」这类**问过去做过什么**的说法（V1.373）。它与
#: ``_DONE_WORDS`` 是一件事的两种说法：一个描述结果（「完成了什么」），
#: 一个描述行为（「做了什么」）。只认前者时，后者会被当成「这周要盯什么」，
#: 答出一串还没做的事 —— 问过去答未来。
_DID_WORDS = ("做了什么", "干了什么", "做了哪些", "干了哪些", "做了些啥", "干了些啥")
_WHY_WORDS = ("为什么", "凭什么", "排第", "排最前", "原因")

#: 「什么时候到期」这一类**只要那一天**的问句（V1.340）。
#: 与 ``_WHY_WORDS`` 一样是先行判据：判错了顶多答得浅一点，不会动库。
#: 「排」不收 —— 「排第几」是 why，不是 due。
_DUE_WORDS = ("什么时候", "到期", "截止", "哪天", "几号", "什么时候到", "due")
_PROGRESS_WORDS = ("进展", "进度", "到哪", "怎么样了", "什么情况", "咋样", "怎么样")
#: 「XX 回话了」—— 对方给了回音（V1.439）。前面那截是**谁**，最多四个字
#: （张总 / 财务 / 李经理）；抽不出人名时走「只有一条在等」那条路。
_HEARD_RE = re.compile(
    r"([\u4e00-\u9fff]{2,4}?)(?:那边|这边)?\s*"
    r"(?:回话了|回信了|回复了|答复了|给回音了|有回音了|有回复了)"
)
#: 这几个「谁」其实是代词或时间词，当成名字去比标题只会比错。
_NOT_A_PERSON = frozenset(
    {"他们", "对方", "那边", "刚才", "今天", "明天", "已经", "刚刚", "这个", "那个"}
)
#: 「催一下 X / 追一下 X」—— 催的是**已经在等的那件事**（V1.440）。
_NUDGE_RE = re.compile(
    r"(?:催|追|问)(?:一下|一催|问)?\s*([\u4e00-\u9fff]{2,4}?)(?:那边|他们|一下)?\s*"
    r"(?:吧|呀|啊)?\s*$"
)
#: 「还没回音 / 还没消息」—— 跟进时刻到了，他答的是「对方还没动」（V1.442）。
#:
#: 与 :data:`_HEARD_RE` 是**一对反面**：一个说「回音到了」，一个说「还没到」。
#: 两句都绝对不能落成一条新事务 —— 前者会把等候收掉，后者会把「再问一次」
#: 记成一件新事，而真正夹在中间的那条等候永远停在过期状态、天天来问。
_STILL_WAITING_RE = re.compile(
    r"(?:还|仍然|一直)?(?:没|未)(?:有)?(?:回|回复|回话|答复|消息|音信|动静|下文)"
    r"|还(?:在)?等(?:着)?(?:他|她|对方|他们)?"
)
#: 「不用等 X 了 / X 那边不用跟了」—— 他要撤掉这条等候（V1.443）。
#:
#: **整句锚定、且必须收在「了/吧/啦/哦」上**：用包含匹配会把「不等人齐了
#: 再开会」这种记事也吞进来（有等候时它照样命中，然后悄悄撤掉一条等候）。
#: 少认一句只是多走一次正常理解，多认一句就是静默改库 —— 代价不对称。
_LET_GO_RE = re.compile(
    r"^(?:算了[，,]?)?(?:这事|这件事|那条|这个|那个)?"
    r"[\u4e00-\u9fff]{0,6}?(?:那边)?"
    r"(?:就)?(?:不用|不必|不需要|不再|不|别)(?:再)?(?:等|跟)(?:着)?"
    r"[\u4e00-\u9fff]{0,6}?(?:了|吧|啦|哦)$"
)
#: 「把今天的会都往后推半小时」—— 一天里的一批一起挪（V1.445）。
#:
#: 「都 / 全部 / 全都」必须紧挨着推后动词（「都是我在做」不是改动），而且
#: 还得配一个能解析的时长 —— 三样缺一既不动手（「都推到下周」没量，归改期
#: 那条路）。
_BULK_SHIFT_RE = re.compile(
    r"(?:都|全部|全都|统统)[^。！？，,]{0,8}?"
    r"(?:往后推|往后挪|往后顺延|推后|推迟|延后|往后|推(?![进给卸开翻销动]))"
    r"|(?:往后推|往后挪|往后顺延|推后|推迟|延后)(?:一下)?[^。！？，,]{0,3}(?:都|全部)"
)
#: 剥掉日子与「前/截止」这类壳之后，一句话还剩几个实在的字（V1.439）。
#: 用来分开「他周五前给」（复述回音，只有一个动词）与「他周五前把合同
#: 寄过来」（一件新的事，得记）。
_DAY_WORDS_RE = re.compile(
    r"(?:\d{1,2}\s*月\s*\d{1,2}\s*[日号]|下+(?:个)?(?:周|星期)[一二三四五六日天]"
    r"|(?:这|本|上|下)?(?:周|星期)[一二三四五六日天]|明天|后天|今天|今早|今晚"
    r"|明早|明晚|大后天|之前|以前|截止|为止|前)"
)


def _content_chars(text: str) -> int:
    """剥掉日子与标点后还剩几个字。"""
    left = _DAY_WORDS_RE.sub("", text or "")
    return len(re.sub(r"[\s，,。:：!！?？、]", "", left))
_ALL_WORDS = (
    "全部", "所有", "清单", "一览", "有什么事务", "未结束",
    # 「还剩 / 剩下」问的是**总量**，不是今天（V1.383）。这四句原先全靠
    # 「现在」被今天接住，而「现在」本身不是日期词。
    "还剩", "剩下", "攒了", "总共", "一共",
    # 计数疑问（「几件 / 几个 / 几条」）就是问**总量**（V1.387）。
    # 为什么敢放在这张表里：`_view` 的判定顺序是 week → today → all，
    # 而「张总那边有几件」更早被 `_answer_mention` 接走 —— 每一格更具体的
    # 视图都排在它前面，所以这几句不会被抢。
    #
    # 为什么要加：「还有几个没弄完」原先全靠模型判意图，而真模型上它**两次
    # 两个结果**（一次答对三件，一次判成问等候、答「没有卡住的事」）。范围
    # 由规则兜住比交给偶发判对可靠 —— 模型该管的是措辞，不是「问的是哪个范围」。
    # 刻意不收「几天」：那是问空档（「这周还剩几天能安排事」），另有路径。
    "几件", "几个", "几条",
    # 「手头」要配着「还有/有什么/哪些」才算总数（V1.383）：「手头这周的
    # 事」问的是范围，成对判断才不会把它也拉进全部视图。
    "手头还有", "手头有什么", "手头有哪些",
)

#: 「张总那边有什么」「合同的事到哪一步了」（V1.372）。老板问事，最自然的
#: 轴是**人或那件事**，不是「全部」。此前这一句落到 all 视图：问「张总那边
#: 有什么要跟的」，回的是库里全部四条，连「看日报」都在里面 —— 答得不假，
#: 但没回答问题。
_MENTION_RE = re.compile(r"^(.{2,10}?)(那边|的事|这个事|那件事)")

#: 「我下周哪天不在」「下周什么时候出差」（V1.456）。问的是**日子**，答案
#: 在 `away_days` 里 —— 此前落进澄清卡，等于把库里那一格当成不存在。
_AWAY_ASK_RE = re.compile(
    r"(?:哪天|哪几天|什么时候|哪天要)(?:我)?(?:不在|出差|在外面|在外地)"
    r"|(?:我)?(?:下周|这周|本周).{0,4}(?:哪天|哪几天)(?:我)?不在"
)

#: 「把周报改成等张总回话」（V1.457）：带改口框架的才算**显式改状态**，
#: 其余「等 X 回话」都是新交代一件在等的事。
_WAIT_REFRAME_RE = re.compile(
    r"把|改成|改到|标成|标记|设为|设成|放下|放着|搁下|挂起|暂停|先放"
)

#: 「合同那事现在什么情况」「报价单到哪一步了」（V1.458）。问的是**那一格**，
#: 不是要记一件新事 —— 此前一句落库、一句答「没找到…现在也没排进来的事务」。
_CASE_ASK_RE = re.compile(
    r"什么情况|什么进展|怎么个情况|怎么样了|怎么样|到什么程度|到哪一步|"
    r"进展(?:如何|怎么样|呢)|如何了"
)

#: 从问句里切掉「问」的那半截，剩下的就是主语。
_CASE_SUBJECT_RE = re.compile(
    r"(?:现在|目前|最近)?(?:什么情况|什么进展|怎么个情况|怎么样了|怎么样|"
    r"到什么程度|到哪一步(?:了)?|进展(?:如何|怎么样|呢)|如何了)"
)

#: 「有什么我忘了交代的」「有没有漏掉的」（V1.461）。判据两头都要有：
#: 一头是疑问词（什么/哪些/啥），一头是「漏了」类说法 —— 「我忘了交代张总
#: 改期」只有后者，那是在**交代一件真事**，抢过来就等于没记。
_FORGOT_RE = re.compile(
    r"(?:什么|哪些|啥)[^。！？!?]{0,8}忘了(?:交代|交办|嘱咐|安排|说|提)"
    r"|忘了(?:交代|交办|嘱咐)?(?:什么|哪些|啥)"
)

#: 主语是**时间范围**时不是「那件事怎么样了」（「这周怎么样了」是周回顾）。
_CASE_STOP_SUBJECTS = frozenset(
    {"这周", "本周", "上周", "下周", "今天", "明天", "这个月", "本月", "最近", "这"}
)

#: 主语是**纯指代**时不接：该问「你说的是哪一条」，而不是断言「没有对得上的」。
_CASE_POINTER_RE = re.compile(r"^(?:那个|这个|那|这|它|他们|对方)")

#: 「这周还剩什么事没做完」（V1.457）。真机把它答成「本周没有已结束的事务」
#: —— 「剩」与「做了」是两个相反的格子，答反了不报错。
_REMAIN_RE = re.compile(
    r"(?:还剩|剩下|还有|剩)(?:哪些|什么|几)?(?:事|活|件)"
    r"|(?:没做完|没办完|没干完|未完成|没结束)(?:的|哪些|什么)?"
)

#: 「还剩几件」「总共还有几条」= **问总量**，不按窗口切（V1.387 已有一条
#: 路在答它）。V1.457 的 `_answer_remaining` 必须跳过这一类 —— 否则一句问
#: 总数的话被答成「未来七天还剩 2 件」。
_REMAIN_COUNT_RE = re.compile(r"(?:几|多少)(?:件|条|样|个|桩)")

#: 说清了哪段日子才算「剩」的范围；没窗口的那一类（「手头还有哪些事」）
#: 问的是总量，交给既有那条（V1.387）。
_REMAIN_WINDOW_RE = re.compile(
    r"这周|本周|下周|下个星期|这个星期|这礼拜|今天|明天|昨天|上周|这个月|本月"
)

#: 「没做完」这半截本身就带范围暗示（手上还没结束的），不必再要窗口词。
_REMAIN_UNDONE_RE = re.compile(r"没做完|没办完|没干完|未完成|没结束")

#: 「出差这几天有什么事要我跟进」（V1.456）：窗口是**出差那几天**，
#: 不是「未来七天」—— 他问的是那趟差。
_TRIP_ASK_RE = re.compile(
    r"(?:出差|在外地?|在外面).{0,6}(?:这|那)几天.{0,8}(?:有|要|跟进|安排|盯)"
)

#: 「帮我把下周的行程列一下」（V1.456）。要的是**看**，不是记一条待办。
_ITINERARY_RE = re.compile(
    r"(?:行程|日程).{0,8}(?:列|理|排|看|说|过|啥|什么|怎么安排)"
    r"|(?:列|理|看|说|排).{0,4}(?:行程|日程)"
)

#: 「这件事什么时候到期」「几号截止」（V1.454）。同 V1.451 一类：问的是
#: 库里那一格的日期，模型看不见，只能反问「你要记什么」。
_DUE_WHEN_RE = re.compile(
    r"(?:什么时候|几号|哪天|什么时候要)(?:到期|截止|交|办完)"
    r"|(?:到期|截止)(?:是)?(?:什么时候|几号|哪天)"
)

#: 「有哪些事拖太久了」「有没有该催的人」（V1.452）。
#:
#: 两句都是**看库的老账**，模型看不见：前者数「记下来几天了」，后者数「等
#: 了几天」。真机里都落到澄清卡（「我没把握 —— 你是要记一件事，还是想看
#: 点什么？」）—— 一个秘书被问「有什么拖着」，答「你想记什么」，等于承认
#: 自己不看账。
_STUCK_RE = re.compile(r"(?:拖太久|拖很久|拖到现在|压了|压着|挂太久|挂了好几天|一直没动|迟迟没动)")
_CHASE_LIST_RE = re.compile(
    r"(?:该催|要催|催谁|谁该催|有没有.*催|有谁.*催"
    # 「最近有什么要跟进的」（V1.467）：问的是**挂在别人手上那几件**，与
    # 「有没有该催的人」同一份账。此前落澄清卡 —— 与 V1.452 同一个病：
    # 被问「手上还挂着什么」，答「你想记什么」。判据只收**问句**：
    # 「跟进一下张总那件事」是让我去做，不是问，不能抢（反面测试钉住）。
    r"|(?:有什么|有哪些|有啥|还有啥|哪些|什么).{0,4}(?:要|得|需要|该)?跟进"
    r"|跟进(?:的|事项).{0,5}(?:有哪些|有什么|是哪些|的呢|吗)"
    r")"
)

#: 「王总那边催得紧，先办他那件」（V1.450）。
#:
#: 这句里没有「记」，却也不是新的一件事 —— 它在说「那件该往前提」。此前
#: 它落到「放到哪条脉络？」，等于问一个刚交代过正事的人「这是什么事」。
#: 判据要**同时**有「催/急/紧」的口气和「先办他那件」的指向，缺一条就
#: 交回别的路由：单有「催得紧」可能只是抱怨，单有「先办」可能是在记事。
_CHASE_RE = re.compile(
    r"(?:催得紧|催得急|催着|着急|急得很|要得急).{0,6}?"
    r"(?:先|优先)(?:办|做|弄|处理|推)(?:他|她|对方|那边)?(?:那|这)件"
)

#: 从「王总那边催得紧」里取人（V1.450）。**带「那边」才算点名** ——
#: 裸「催得紧」后面紧跟的字常常是口气词，取出来是空名或错名。
_CHASE_WHO_RE = re.compile(r"([\u4e00-\u9fff]{2,4}?)那边")

#: 「这个合同签了没有」—— 问的是**已在办的那一条现在到哪儿了**（V1.451）。
#:
#: 真机里这句被**当成一件事记了下来**（库里多出一条叫「这个合同签了没有」
#: 的待办）。问句落库是最坏的一种错：他没交代任何事，明天那一屏却多出一条
#: 谁的不知道的活，而真那条（合同）一个字没动。
_STATE_ASK_RE = re.compile(
    r"(.{2,12}?)("
    r"签了没有|签了吗|签没签|"
    r"批了没有|批了吗|批没批|"
    r"定了没有|定了吗|定了没|"
    r"做完了没有|做完了吗|做完没|"
    r"弄完了没有|弄完了吗|弄完没|"
    r"办好了没有|办好了吗|办好没|"
    r"搞定了没有|搞定了吗|搞定没|"
    r"完成了没有|完成了吗|"
    r"回话了没有|回话了吗|回复了没有|回复了吗"
    r")\s*[？?]?$"
)

#: 「我今天做了几件事」—— 数**标过完成的事务**（V1.451）。
#: 与「做了几次」（``_answer_done_count``）不是一件事：那是次数（周期件
#: 一天做三回算三回），这是件数。
_DONE_TASKS_RE = re.compile(r"(?:做了|干了|完成|办完|搞定)(?:几件|几)件?事")

#: 「明天上午有空吗」这类问空档的说法（V1.373）。判的是「哪天 + 空不空」，
#: 而不是「有什么」—— 后者的答案是清单，前者的答案是「有没有」。
_FREE_MARKS = ("有空", "有安排", "有没有安排", "忙不忙", "排满", "有没有事", "闲着", "得空")

#: 改期是**动手**，不是问（V1.398）。
#:
#: 「换成周四呢」真机实测被答成「周四这边我手上没有排定的事……要挪的话你
#: 说一声」—— 周四明明压着两件。它含「周四」又含「呢」，于是被当成查询
#: 日期；把改期动词先排掉，这句话才回到「改期」那条路上。
_RESCHEDULE_WORDS = ("改成", "换成", "改到", "挪到", "推到", "改期", "往后挪", "提前到")

#: 两种记忆会被当成「他定过的规矩」注入每一轮（V1.399）。
#:
#: 只取这两类：``约定``（「报价单一律发给财务」）与 ``偏好``（「张总的事先看」）。
#: ``修正`` 是纠错台账、``目标`` 是成长线 —— 它们不是「怎么办事」的规矩，
#: 每一轮都念一遍会让模型把我的人生规划当成操作指令。
_RULE_KINDS = ("约定", "偏好")

#: 「以后…」这类**交代规矩**的说法（V1.399）。
#:
#: 判据收得很紧，因为紧邻着三条会动库的路：记事（「记一下：明天…」）、
#: 周期提醒（「以后每天三点提醒我」）、改期。误把前两者当规矩存下来，
#: 症状是「说了一件事，得到一句『记下了』，第二天它没提醒你」。
_STANDING_LEADS = ("记住", "记个规矩", "记一下这个规矩", "以后", "往后", "今后")
#: 含这些词就是**周期提醒**，不是规矩 —— 交给 capture / recurring 那条路。
_STANDING_NOT = ("提醒", "叫我", "通知我", "每天", "每周", "每月", "每天早上", "每天下午")
#: 「你记住了什么」的几种问法。
_STANDING_ASKS = ("记住了什么", "记得什么", "记住了哪些", "记了哪些", "有哪些规矩",
                  "什么规矩", "定过什么")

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
    ("tomorrow", "明天排着的事 —— 「明天有什么」"),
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
#: 「最近三天 / 接下来两周 / 未来一个月有什么安排」（V1.480）。口语里数字
#: 多半写成汉字 —— `_RANGE_TOKEN_RE` 只认阿拉伯数字，所以另起一条。
_PLAN_SPAN_RE = re.compile(r"(?:最近|接下来|未来|后面)\s*(\d+|[一二两三四五六七八九十]+)\s*(天|周|个?月)")
_CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_num(token: str) -> int:
    """「3」「三」「十二」→ 整数。只认 1–99，认不出返回 0（调用方按 0 判空）。"""
    if token.isdigit():
        return int(token)
    if "十" in token:
        head, _, tail = token.partition("十")
        tens = _CN_DIGITS.get(head, 1) if head else 1
        ones = _CN_DIGITS.get(tail, 0) if tail else 0
        return tens * 10 + ones
    return _CN_DIGITS.get(token, 0)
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

#: 时间线里**不念**的事件（V1.401）。提醒响过与顺延每天都在发生，
#: 念出来就是一串噪音；恢复（RESUME）在「进展」一屏里等于没说。
_TIMELINE_SKIP = (
    RecordType.REMINDER_FIRED,
    RecordType.ROLLOVER,
    RecordType.RESUME,
    RecordType.DELEGATION_DISPATCHED,
)

#: 事件 → 一句人话。**只说发生了什么，不搬库里的字段名**。
_TIMELINE_WORDS = {
    RecordType.CREATED: "记下",
    RecordType.PAUSE: "先放下",
    RecordType.KIND_CHANGE: "改了性质",
    RecordType.ROLE_CHANGE: "换了归属",
    RecordType.OCCURRENCE_DONE: "这一轮做完",
    RecordType.ARTIFACT_CREATED: "出了一稿",
    RecordType.ARTIFACT_ACCEPTED: "稿子定稿",
    RecordType.ARTIFACT_SUPERSEDED: "被新稿顶掉",
}

_ISO_DAY_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")

#: 记一笔时带的分拣标签 → 一句动作（标签是给我认的，念出来像双冒号）。
_NOTE_LABELS = {
    "完成标准": "定了算完的标准：",
    "意图": "记下这件事想达到什么：",
    "在等": "记下在等什么：",
    "进度": "记下进展：",
}

#: 「到哪一步算完」的收尾词（V1.402）。只有带上其中一个，才当他在说
#: **完成标准** —— 「做到」这个词本身太常见（「做到一半就下班了」）。
_STANDARD_TAILS = ("为止", "算完", "算完成", "才算完", "就算完", "算做完")

#: 提取标准时要从前面切掉的引导语（从长到短，先切长的）。
_STANDARD_LEADS = (
    "这件事我想做到",
    "这个我想做到",
    "这条我想做到",
    "我想做到",
    "我要做到",
    "我想把它做到",
    "要做到",
    "做到",
    "完成标准是",
    "算完的标准是",
    "目标是",
)


def _standard_head(text: str) -> str:
    """标准之前那半句：``把报价单发给财务我想做到财务签收为止`` → ``把报价单发给财务``。

    只用来**定位是哪一条**（标题通常就出现在这半句里），不参与提取标准。
    """
    body = text.strip()
    cut = len(body)
    for lead in _STANDARD_LEADS:
        idx = body.find(lead)
        if 0 <= idx < cut:
            cut = idx
    head = body[:cut]
    for word in ("这件事", "这一件", "这条", "这个", "它"):
        head = head.replace(word, "")
    return head.strip(" ，,、。的")


def _standard_from(text: str) -> str:
    """从原话里取出**标准本身**：``这件事我想做到财务签收为止`` → ``财务签收``。

    只切引导语与收尾词，**不改写**：标准是他定的，改一遍就可能是另一件事。
    """
    body = text.strip().rstrip("。！!，,、 ")
    for lead in _STANDARD_LEADS:
        idx = body.find(lead)
        if idx >= 0:
            body = body[idx + len(lead):]
            break
    # 先试长的收尾词：「才算完」比「算完」长，先撞「算完」会留下一个「才」。
    for tail in sorted(_STANDARD_TAILS, key=len, reverse=True):
        idx = body.find(tail)
        if idx >= 0:
            body = body[:idx]
            break
    for word in ("这件事", "这一件", "这条", "这个", "它"):
        body = body.replace(word, "")
    return body.strip(" ，,、。才就")


#: 「昨天我们说到哪儿了」的**日子词**（V1.406）。只认昨天，不认「前天」——
#: 前天那两个字的歧义比它值钱（「前天那件做完没」是查事务，不是复盘对话）。
_RETRO_DAYS = ("昨天", "昨晚", "昨天上午", "昨天下午", "昨天夜里")

#: 复盘对话要有的**说话词**。没有这些词就是别的意思：光一句「昨天」什么
#: 都不是（可能是「昨天那个报价单」）。
_RETRO_VERBS = (
    "说到", "聊到", "谈到", "说哪", "聊哪", "谈哪",
    "说了", "聊了", "谈了", "干啥", "干了", "干什么",
)

#: 出现这些词就说明问的是**事情**不是**对话**：「昨天该做什么」「昨天要交的」。
#: 让给清单层 —— 那两件都答得比复盘准。判据只有**否定式**，不做正向匹配。
_RETRO_NOT = ("该做", "要做", "要交", "得交", "安排", "排了", "排进", "有空", "空闲")

#: 引用一句原话最多念这么多字。再长就不是「说到哪儿」而是「读一遍」。
_RETRO_QUOTE = 30


def _looks_like_retro(text: str) -> bool:
    """问的是「昨天我们说到哪儿了」这类**复盘对话**（不是查事、不是记事）。"""
    t = text.strip()
    if not any(w in t for w in _RETRO_DAYS):
        return False
    if any(w in t for w in _RETRO_NOT):
        return False
    return any(w in t for w in _RETRO_VERBS)


def _quote_said(text: str) -> str:
    """把一句原话压成一句能念的引文：空白收成一个空格，超长截断并说出来。

    句末标点剥掉：引文外面已经有一对「」和一个句号，真机第一次跑出来是
    「我回「记下了。」。」—— 两个句号。剥的只是**末尾**那一个，中间不动。
    """
    body = " ".join((text or "").split()).rstrip("。！!？?，,；;：:、 ")
    if len(body) <= _RETRO_QUOTE:
        return body
    return body[:_RETRO_QUOTE] + "…"


def _span_words(start: date, end: date, today: date) -> str:
    """「下周三到周五」—— 同一周里第二头只说星期，不重复「下周」（V1.424）。

    ``speak_day`` 是按「离今天几天」说话的，两头各说一遍就成了
    「下周三**到下周五**」：那是两个星期，不是一段。
    """
    from .receipt import speak_day

    if start == end:
        return speak_day(start, today)
    head = speak_day(start, today)
    if start.isocalendar()[:2] == end.isocalendar()[:2]:
        return f"{head}到周{'一二三四五六日'[end.weekday()]}"
    tail = speak_day(end, today)
    # 月日那一头要留空格：「到 1 月 31 日」，挤成「到1 月」像手滑。
    gap = " " if tail[:1].isdigit() else ""
    return f"{head}到{gap}{tail}"


_CASE_TALK_TYPES = frozenset(
    {RecordType.NOTE, RecordType.STATUS_CHANGE, RecordType.SCHEDULE_CHANGE}
)


def _timeline_phrase(record: Any) -> str:
    """一条记录说一句人话；说不出来就空串（调用方跳过）。"""
    if record.type is RecordType.STATUS_CHANGE:
        return _status_phrase(record.content or "")
    if record.type is RecordType.SCHEDULE_CHANGE:
        return _schedule_phrase(record.content or "")
    if record.type is RecordType.NOTE:
        raw = (record.content or "").strip()
        # 「完成标准：财务签收」这类是**带标签的记一笔**，标签是给我认的
        # 分拣键，念出来就是「记了一笔：完成标准：财务签收」（双冒号，
        # 真机逮到的）。有标签就换成一句动作，没有就照念。
        label, sep, rest = raw.partition("：")
        if sep and label in _NOTE_LABELS:
            return _NOTE_LABELS[label] + (f"「{rest}」" if rest else "")
        said = _despeak_iso(raw)
        if not said:
            return "记了一笔"
        if len(said) > 40:
            said = said[:40] + "…"
        return f"记了一笔：{said}"
    return _TIMELINE_WORDS.get(record.type, "")


def _despeak_iso(text: str) -> str:
    """把 ``2026-12-22`` 换成 ``12 月 22 日``（V1.401）。

    库里存 ISO 是为了排序，用户读到它只会想「这是什么格式」。
    """

    def _swap(m: Any) -> str:
        return f"{int(m.group(2))} 月 {int(m.group(3))} 日"

    return _ISO_DAY_RE.sub(_swap, text)


def _drop_routine(note: str) -> str:
    """从进度摘要里剔掉每轮例行动作（V1.401）。

    摘要是在拼的时候写坏的：``open_task`` 每轮追加一条「恢复上下文」，
    旧库里的缓存已经全是它。源头（``_NOTE_WORTHY``）已修，这里照顾**已经
    写脏的那些行** —— 用户不该为一条历史缓存翻库。
    """
    keep = [
        part
        for part in note.split("；")
        if part.strip() and "恢复上下文" not in part
    ]
    return "；".join(keep)


def _schedule_phrase(content: str) -> str:
    """``排期：未排 → 2026-12-22`` → ``排到 12 月 22 日``；``移出排期（原 …）`` → ``从排期上撤下来``。"""
    if content.startswith("移出排期"):
        return "从排期上撤下来"
    body = content.partition("：")[2] or content
    _, _, after = body.partition("→")
    after = after.strip()
    if not after or after == "未排":
        return "从排期上撤下来"
    return f"排到 {_despeak_iso(after)}"


def _status_phrase(content: str) -> str:
    """``待办 → 等待中：等张总回复`` → ``从「待办」变成「等待中」（等张总回复）``。"""
    body, _, reason = content.partition("：")
    before, arrow, after = body.partition("→")
    if not arrow:
        return "状态变了"
    said = f"从「{before.strip()}」变成「{after.strip()}」"
    tail = reason.strip()
    if tail:
        said += f"（{tail}）"
    return said


def _pick_by_share(text: str, candidates: Sequence[Any]) -> Any:
    """在**刚摆出来的那几条**里照着说挑一条（V1.399）。

    与 :func:`_shares_enough` 判的不是同一件事：那个问「够不够指名道姓」
    （用在「随便一句话里提到哪条」），这里的前提是**用户正在回答「哪一条」**
    —— 候选就是刚才反问里那几条，所以该问的是「共享得最多的是谁」。

    真机踩到的正是这个差：标题带壳（「每天八点半提醒看日报」）时
    ``_shares_enough`` 要求「共享 ≥ 一半标题」或「连续 4 字」，而用户
    只会说「看日报那条」（3 字）—— 于是明明只剩两条可选，还是认不出，
    这一句就落到模型手里，被当成一句新的改期。

    仍然要求**唯一最大**、且至少两个字相同；否则宁可再问一次。
    """
    best = 0
    winners: list[Any] = []
    for task in candidates:
        run = _longest_shared_run(getattr(task, "title", "") or "", text)
        if run > best:
            best, winners = run, [task]
        elif run == best and run > 0:
            winners.append(task)
    if best < 2 or len(winners) != 1:
        return None
    return winners[0]


def _recurring_phrase(spec: Any) -> str:
    """把 ``RecurringSpec`` 说成人话（V1.399）：「每周二早上九点」。

    只在**反问**里用（「改成…是哪一条」），不参与落库 —— 落库仍走
    ``_change_ruled`` 里那一份 ``RecurrenceRule``。说不出来时不造词。
    """
    from .recurrence import RecurrenceRule, local_zone_name
    from .receipt import recurring_words

    try:
        rule = RecurrenceRule(
            kind=spec.kind,
            time=spec.time,
            timezone=local_zone_name(),
            weekdays=spec.weekdays,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("【换周期】这句话里的节奏说不出来：%s", exc, exc_info=True)
        return "那个节奏"
    return recurring_words(rule)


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

#: 「每天 / 每周」这一族（V1.358）。事实里说了周期，转述就不能说成一次性的。
_RECURRING_WORDS = ("每天", "每日", "天天", "每周", "每星期")

#: 「它 / 这条」这一族（V1.359）：只有说了指代，才允许回头看上一屏。
_REFER_WORDS = ("它", "这条", "那条", "这件", "那件", "这个", "刚才", "刚刚")
#: 指代词里**带名词位**的那几个（V1.391）：「把设计**那个**改到十点半」
#: 里的「那个」指的是一件具体的事，不是「随便哪一条」。单候选兜底时要用它
#: 判「用户点的到底是不是这一条」，所以与 ``_REFER_WORDS`` 分开列。
_DEMONSTRATIVES = ("那个", "这个", "那条", "这条", "那件", "这件", "它")


def _longest_shared_run(a: str, b: str) -> int:
    """a、b 的最长公共子串长度（标题都很短，平方就够）。"""
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, start=1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


#: 「有没有漏下的」（V1.375）。判据是**两段同时成立**：「漏 / 落下」
#: 这类词 + 一个疑问词。只认「漏了什么」这种做法在实测里立刻不够用 ——
#: 用户说的是「有什么漏了的吗」。带「提醒」的一律不算：「今天有提醒
#: 漏了吗」问的是那张账（``reminder_fired``），不是排期。
_MISSED_WORDS = ("漏", "落下")
_MISSED_ASKS = ("什么", "哪", "吗", "没", "吧", "嘛")

#: 「我该先做哪件」（V1.376）。仍是封闭集：这句要的答案是**顺序**，
#: 而顺序只在参谋层手里；猜它是不是在问顺序的成本（答错题）比漏认高。
_FIRST_WORDS = (
    "先做哪",
    "先干哪",
    "该先做",
    "该先干",
    "最该做",
    "最该干",
    "先从哪",
    "从哪里开始",
    "从哪件开始",
    # 「这两天哪件最急」也是问顺序（V1.381 探针）：它原先不在这一格里，
    # 落到今天视图 —— 今天空着，就答成「今天没有排进来的事，最急的也要
    # 到明天才排上」。人被问「哪件最急」，等的是一件，不是一句没有。
    "最急",
    "最要紧",
    "哪件急",
    "哪个急",
    "先办哪",
    # V1.448：「这两件事哪件更急」也是同一句 —— 只是问的时候带了「更」。
    # 此前它落到澄清卡（「我没把握 —— 你是要记一件事，还是想看点什么？」），
    # 而库里明明排得出先后。判据一律带「更」，裸「急」不收：「这事更急了」
    # 是交代状态，不是来问顺序。
    "哪件更急",
    "哪个更急",
    "谁更急",
    "更急一些",
    "更要紧",
    "先动哪",
)

#: 「上次跟张总说的那件事是什么」—— 回指 + 说/聊/提 + 问「什么」（V1.449）。
#: 三件必须同时满足，缺一条就交回别的路由：多认一句就会把「上次说的那件
#: 事我办完了」这类**交代状态**吞成一次查询。
_RECALL_STARTS = ("上次", "上回", "之前", "那天", "那次", "前几天", "昨天", "刚才")
#: 问在**句尾**（「…说了什么」「…说什么了」「…聊的啥」）。带不带那个
#: 「了」都要认 —— 真机上人嘴里说的就是「那天跟张总说什么了」。
_RECALL_ASK_RE = re.compile(r"(?:什么|啥|哪些|哪件|哪几件|哪几樣)了?[？?]?$")
_RECALL_WHO_RE = re.compile(r"(?:跟|和|对|与)([\u4e00-\u9fff]{1,6}?)(?:说|聊|提)")

#: 「帮我准备 / 替我写 / 给我订」—— 这类话要的是**她去做**（V1.381）。
#:
#: 只能拦住说清，不能默默记成老板自己的待办：那是把「有人办了」和
#: 「我得自己办」搅成了同一行字。判据是请求框 + 动手动词；带「记」
#: 「提醒」的是记事，一律放行。
_DO_IT_FRAMES = ("帮我", "替我", "给我", "帮忙")
_DO_IT_VERBS = (
    "准备",
    "整理",
    "起草",
    "翻译",
    "打印",
    "填写",
    "拟",
    "订",
    "买",
    "写",
    "做一份",
    "做个",
    "发一份",
    "发个",
    "算",
    # V1.447：「帮我回一下」「帮我给张总打个电话」此前落到澄清卡
    # ——「我没把握 —— 你是要记一件事，还是想看点什么？」。这两件本仓
    # 确实做不了，说不出来的只会让人以为「它没听懂」，于是换个说法再试。
    "回",
    "打",
    "联系",
    "预约",
    "发邮件",
    "发消息",
    "发微信",
)


#: 「把报价单和时间捋一遍」（V1.462）：没有「帮我」四个字的请求框，却也是在
#: 让我**动手整理** —— 此前被安安静静记成一条待办，回执还写「今天不用惦记
#: 它」。判据要窄：动词必须是「捋/理/对/过/盘/排 + 一遍/一下」，且对象里
#: 有「和/、/跟」（两样东西才叫「捋一遍」）——「把周报理一下」仍照旧记事，
#: 那句话更像「记一条：整理周报」。
_TIDY_RE = re.compile(
    r"把(?P<obj>[^，,。；;！!？?]{2,24}?)(?:都|一起|挨个)?"
    r"(?:捋|理|对|过|盘|排)(?:一|1)?(?:遍|下)"
)

#: 「我下午要见客户，准备点什么」（V1.463）：问的是**那件事之前该带什么/该
#: 定什么**。此前落澄清卡（「你是要记一件事，还是想看点什么」），等于把一句
#: 秘书该答的话交回给老板自己。
_PREPARE_RE = re.compile(
    r"(?:准备|带|备)(?:点|些|一下)?(?:什么|啥|哪些)|要准备什么|准备些什么"
)

#: 主语切干净：开头的「我/今天/下午/要/去」与句尾标点都摘掉，剩下的才是
#: 那件事的名字（「我下午要见客户」→「见客户」→「客户」）。
_PREPARE_LEAD_RE = re.compile(
    r"^(?:我|我们)?(?:今天|明天|后天|大后天|上午|下午|中午|晚上|这周|下周)?"
    r"(?:要|得|还)?(?:去|来)?"
)
_PREPARE_VERB_RE = re.compile(r"^(?:见|看|参加|开|拜访|约|陪)")

_VAGUE_NOUN_RE = re.compile(r"(?:刚才说的|刚才那个|那个|这个)([\u4e00-\u9fff]{1,5})")


def _is_remind_instruction(text: str) -> bool:
    """「提醒我 X」是在交代一件事，不是来要提醒清单（V1.432）。

    判据刻意窄，两个条件都要满足：
    ① 说了「提醒我 / 叫我 / 喊我」——「有什么提醒」没有这三个词；
    ② **不是问法**（没有「什么 / 哪些 / 几点 / 什么时候 / 吗 / 问号」）。
    「接下来有什么提醒」因此照旧走清单；「明早八点提醒我带合同」走记事。
    """
    if not any(w in text for w in ("提醒我", "叫我", "喊我")):
        return False
    if any(
        w in text
        for w in ("什么", "哪些", "有没有", "几点", "什么时候", "哪件", "哪几", "吗", "？", "?")
    ):
        return False
    return len(text.strip()) >= 4


def _vague_noun_conflicts(text: str, title: str) -> bool:
    """「那个会」这种含糊指称，和标题一个字都不沾吗（V1.374）。

    只在改期上问这件事：用户说「那个会改到四点」，模型把「会」当成了
    「给张总打电话聊合同」那条。答一句「这个没动」听着像办妥，动的却是
    另一件 —— 改期是动库，猜错比多问一句贵。

    判据必须窄：「改到周五」「把周报改到周四」里**没有**这种指称，
    照旧直接改。这里只认「那个/这个 + 名词」，且那名词与标题零共享
    （「那个报价单」对「周五前把报价单发给张总」共享「报」→ 不算冲突）。
    """
    saw_noun = False
    for match in _VAGUE_NOUN_RE.finditer(text):
        noun = match.group(1)
        # 名词后面常直接跟着动词（「那个会**改到**四点」「那个**改到**周五」）——
        # 不截掉的话「改到周」会被当成名词，于是「把给张总回电话那个改到
        # 周五」这样的正常说法也被判成冲突（金标实测，V1.376 抓到）。
        cut = [
            noun.index(ch)
            for ch in ("改", "挪", "调", "推", "提", "放", "标", "换", "到", "至", "成")
            if ch in noun
        ]
        if cut:
            noun = noun[: min(cut)]
        if not noun:
            continue
        saw_noun = True
        if any(ch in title for ch in noun):
            return False
    # 只有「指称后面真跟了个名词、且那名词一个字都不沾」才算冲突。
    # 只匹配到「那个 + 动词」的（「那个改到周五」）不算 —— 那不是名词冲突，
    # 只是用户把指称放在了句尾。
    return saw_noun


def _shares_enough(title: str, text: str) -> bool:
    """标题在这句话里算被点到了：连续对上 ≥2 字，且不少于标题的一半。

    用户不会逐字复述自己的标题 —— 库里的「写日报」会被说成「看日报」。
    但也不能见字就算：两个字是下限（「喝水」这种短标题只能靠「库里唯一
    一条带规则」兜底），并且对上的一半以上，否则「写日报」和「写周报」
    会被同一句话同时命中 —— 那就该问，而不是挑一个。

    长标题补一条出口（V1.362）：连续对上 4 个字也算。标题一旦带着壳
    （「工作日早上九点提醒给张总回电话」），一半的阈值就永远够不着，
    而「给张总回电话」这 6 个字连在一起已经足够指名道姓。
    """
    run = _longest_shared_run(title, text)
    if run < 2:
        return False
    return run * 2 >= len(title) or run >= 4


#: 「报不在」那半句后面挂的「帮我干点什么」（V1.455）。
_DO_IT_TAIL_RE = re.compile(r"(?:帮|给)(?:我|忙)?(?:把)?[^，,。；;]{2,20}$")

#: 「别给我排事」不是要我动手，是**别动手**（V1.455 真机抓到的反例：
#: 它被读成「排事这种事我做不了」）。
_DO_IT_NEGATED_RE = re.compile(r"(?:别|不要|不用|不必|甭)\s*(?:再)?(?:给|帮)")


def _do_it_tail(text: str) -> str | None:
    """从「明天出差，帮我把行程理一下」里取出「把行程理一下」。

    只认句尾那一截，且必须带「帮我/给我」：这句是**用户要我动手**，不是
    报不在 —— 回执里得说明白哪一半我做不到，否则他以为行程已经理过了。
    """
    raw = (text or "").strip().rstrip("。.!！…")
    if _DO_IT_NEGATED_RE.search(raw) is not None:
        return None
    match = _DO_IT_TAIL_RE.search(raw)
    if match is None:
        return None
    what = re.sub(r"[。.!！…]+$", "", match.group(0)).strip()
    if not what or any(p in what for p in ("出差", "请假", "休假", "不在", "排事")):
        return None
    return what


def _day_then_title(day: str, title: str) -> str:
    """清单一行：日期 + 标题。**标题里已经有这个日期说法时不再重复**（V1.388）。

    真机原话：

        · 明天　明天上午十点与张总碰头聊合同和报价

    同一个日子说两遍，读起来像机器抄库。用户原话的标题本身常带「明天」
    （标题是照着他的说法留的，这是对的），而前面那一列是给人扫时间用的
    —— 重复一遍不增加信息，只增加噪声。日期**不在**标题里时照旧前置。
    """
    if day and day in title:
        return f"· {title}"
    return f"· {day}　{title}"


def _drops_the_recurrence(spoken: str, facts) -> bool:
    """事实说「每天 08:00」，转述里却没有「每天」（V1.358）。

    Web 实测原话：「记下了，每天早上八点提醒你看日报，归到默认脉络，
    排到今天，**到点会提醒你**。」—— 事实表里明明白白一行「提醒 每天
    08:00」，说出来的却是一次性的口气。用户第二天没被叫醒才会发现，
    而那时他多半以为是系统坏了。
    """
    if not facts:
        return False
    periodic = any(
        label == "提醒" and any(w in value for w in _RECURRING_WORDS)
        for label, value in facts
    )
    if not periodic:
        return False
    return not any(w in spoken for w in _RECURRING_WORDS)


#: 「我把它记下了」这一族说法（V1.358）。**只有真的写库那一格**才许说。
_CAPTURE_CLAIMS = ("记下了", "已记下", "已经记下", "已记录", "记好了", "记上了")


def _drops_the_time(spoken: str, facts) -> bool:
    """记事回执把「哪天几点叫」说丢了（V1.390）。

    真机原话：「记下了，下周一上午九点过一遍明年预算，放到默认脉络那边，
    **到点提醒你**。」—— 事实里写着「提醒 下周一 09:00」，说出来只剩
    「到点」。用户记一件事时最想确认的就是这一格，而「到点」等于没说。

    判据比 ``_drops_the_day`` 宽一档：后者只在**用户问「什么时候」**时才查，
    这里查的是**回执本身**——事实里有提醒时刻，转述里就必须出现一个日子
    或钟点的说法（``_DAY_TOKEN_RE``）。宽一档的代价（好句子被退回模板）
    可以接受：模板那句本来就把日子钟点说全了。
    """
    if not facts:
        return False
    timed = any(
        label == "提醒" and value and value != _NO_REMINDER
        for label, value in facts
    )
    if not timed:
        return False
    return _DAY_TOKEN_RE.search(spoken) is None and _HOUR_RE.search(spoken) is None


#: 「哪天之前得完」的说法（V1.412）。回执里缺一个这样的词，交期就是没说。
_DEADLINE_SPOKEN_WORDS = ("前", "截止", "为止", "最晚", "截至", "之前")


def _drops_the_deadline(spoken: str, facts) -> bool:
    """回执把**交期**说丢了（V1.412 真机）。

    真机原话：「后天下午三点把材料发给财务，周五前必须给到」→ 回执
    「后天下午三点把材料发给财务，到点提醒你」。库里的交期（周五 23:59）
    是真的落了，可转述只剩「到点」—— 他专门交代的那半句，秘书一个字没回。
    ``_drops_the_time`` 抓不到这一格：那句话里日子钟点都有，只是那个日子是
    **叫他的时刻**，不是**得办完的那天**。
    """
    if not facts:
        return False
    dated = any(
        label == "截止" or "前得完" in (value or "") or "截止" in (value or "")
        for label, value in facts
    )
    if not dated:
        return False
    return not any(w in spoken for w in _DEADLINE_SPOKEN_WORDS)


#: 「这条之前就记过」的说法（V1.412）。只有去重那条路才许说。
_ALREADY_HAD_SPOKEN = ("已经在册上", "已在册上", "早就在册", "本来就在册", "不用再记")


#: 「这条已经记下了」的说法（V1.416）。记事回执里必须有这样一句 ——
#: 真机（第九批复跑）「后天下午三点把材料发给财务，周五前必须给到」的
#: 回执是「…到点我会提醒你，后天前得弄完。这条我放到默认脉络里了。」：
#: 话都不错，但**没有一句在确认已经记下**，老板扫一眼只会以为在复述。
_RECORDED_SPOKEN = ("记下", "记好", "记上", "记住", "记一笔", "已经记")


def _says_recorded(spoken: str) -> bool:
    return any(w in spoken for w in _RECORDED_SPOKEN)


def _is_a_record_receipt(facts) -> bool:
    """事实表里有没有「记下的」那一格（= 这是记事回执，不是改期/查询）。"""
    return any(label == "记下的" for label, _ in facts or ())


#: 「今天到这儿」这一族收工语（V1.414）。秘书听到这句话该**小结今天、
#: 说一句明天的头一件** —— 而不是只回「好」。判据收窄：带问号/吗/呢的
#: 是问句（「现在能收工吗」是在问手上还剩什么），交给规则链别的闸。
_SIGNOFF_WORDS = (
    "今天就这样",
    "今天就到这儿",
    "今天就到这",
    "今天先到这",
    "今天先这样",
    "今天就收",
    "我先走了",
    "我先撤",
    "收工",
    "下班了",
    "明天再说",
)
_SIGNOFF_ASKING = ("？", "?", "吗", "呢")


def _looks_like_signoff(text: str) -> bool:
    if not text or any(w in text for w in _SIGNOFF_ASKING):
        return False
    return any(w in text for w in _SIGNOFF_WORDS)


#: 「我回来了」这一族（V1.417）。秘书听这句该报**他不在的这段时间发生了什么**，
#: 而不是回一句「欢迎回来」再问「您有什么吩咐」。
#: 判据是**封闭集**：只认整句（去掉标点与语气词后）等于或紧接这些说法 ——
#: 「我到了公司就把材料发给你」不是回来语，它是一件要记的事。
_RETURN_WORDS = (
    "我回来了",
    "我回来啦",
    "我回来了啊",
    "刚回来",
    "我刚回来",
    "刚从外面回来",
    "开完会了",
    "会开完了",
    "会议结束了",
    "我到了",
    "到公司了",
)
_RETURN_ASKING = ("？", "?", "吗", "呢", "什么", "几")


def _looks_like_return(text: str) -> bool:
    if not text or any(w in text for w in _RETURN_ASKING):
        return False
    bare = text.strip().strip("，。！!…~ ")
    return bare in _RETURN_WORDS


def _claims_already_had(spoken: str) -> bool:
    return any(w in spoken for w in _ALREADY_HAD_SPOKEN)


def _claims_a_capture(spoken: str) -> bool:
    """这句话在宣称「已经记下来了」。

    「记不下来」不算 —— 否定的说法不构成承诺。判据窄，宁可放过也不误杀
    正常的转述。
    """
    return any(w in spoken for w in _CAPTURE_CLAIMS)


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
)

#: 时段词（V1.396 从 ``_DAY_TOKEN_RE`` 里拆出来）：它修饰的是「哪一天里的
#: 哪一段」，本身**不是**一个日子。真机踩过 —— 用户问「明天上午有什么」，
#: 答「明天上午没有排进来的事务」，事实表里只有「明天」，于是「上午」被判成
#: 编造的日子，**正确的一句话被退回模板，还白烧一次模型调用**。换日子的错
#: （把「明天」说成「后天」）由 ``_DAY_TOKEN_RE`` 里的真日子词抓，不受影响。
_HOUR_WORDS = ("上午", "下午", "中午", "晚上", "凌晨", "早上")
_HOUR_RE = re.compile("|".join(_HOUR_WORDS))


#: 「你帮我盯着点」这类托付（V1.396）。**只认这几种说法**：一个「盯」字不算
#: —— 「这周我得盯哪几件」是问清单，被这条抢走就答非所问了（同 V1.229 那条
#: 「含『菜单』的简报被当成来要菜单」）。
_WATCH_PHRASES = (
    "帮我盯着",
    "帮我看着",
    "帮我留意",
    "帮我关注",
    "你盯着",
    "盯着点",
    "看着点",
    "留意一下",
)


def _day_token_date(tok: str, today: date) -> date | None:
    """把一个日子说法落到具体某天；钟点 / 认不出的返回 ``None``（V1.488）。"""
    if tok in ("今天", "明天", "后天", "大后天", "昨天", "前天"):
        offset = {"大后天": 3, "后天": 2, "明天": 1, "今天": 0, "昨天": -1, "前天": -2}
        return today + timedelta(days=offset[tok])
    full = _FULL_DATE_RE.fullmatch(tok)
    if full:
        try:
            return date(today.year, int(full.group(1)), int(full.group(2)))
        except ValueError:  # 模型编了个 13 月 —— 交给别的闸，不在这判
            log.debug("模型写了个不存在的日期 %r，这一处不算", tok)
            return None
    week = _WEEKDAY_IN_TEXT_RE.fullmatch(tok)
    if week:
        number = _WEEKDAY_NUMBERS[week.group(1)]
        return today + timedelta(days=(number - today.weekday()) % 7)
    return None


def _invents_a_day(
    spoken: str, facts: str, asked: str = "", today: date | None = None
) -> bool:
    """它说的每个日子，都得在事实里出现过（V1.347）。

    这一条补的是 V1.343 那个已知漏洞：``_invents_numbers`` 只查阿拉伯数字，
    于是「明天」被说成「后天」**一路无阻** —— 中文日期过不了那道闸。
    而「哪天」恰恰是用户最容易当真、也最不会回头核对的一类事实。

    只查词表里的日子说法，不查裸数字：好句子不该因为「一会儿」被退回模板。

    ``asked``（V1.396）：**他问的那句话里的日子也算数**。问「明天上午有什么」，
    答「明天上午空着」是顺着问法回答，不是编了一个新日子；只比事实表会把
    这种正确回答判成编造。时段词不进日子词表（见 ``_HOUR_WORDS``），同一个
    真机问题上两个毛病叠在一起，症状一模一样。

    ``today``（V1.488）：同日不同说法算数。事实表写「排到 后天」，模型说
    「周三前把周报发你」—— 后天就是周三，此前按字面判成「编了一个日子」，
    整句退回模板；而标题一剥掉「周三前」这个交叉证据就露出来了。
    """
    allowed = set(_DAY_TOKEN_RE.findall(facts))
    allowed |= set(_DAY_TOKEN_RE.findall(asked or ""))
    allowed_dates = (
        {d for tok in allowed if (d := _day_token_date(tok, today)) is not None}
        if today is not None
        else set()
    )
    for tok in _DAY_TOKEN_RE.findall(spoken):
        if tok in allowed:
            continue
        if today is not None:
            resolved = _day_token_date(tok, today)
            if resolved is not None and resolved in allowed_dates:
                continue
        return True
    return False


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
            log.debug("模型写了个不存在的日期 %r，这一处不算", match.group(0))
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
    """「改到周三」不空格，「改到 12 月 18 日」要空格 —— 中文里那是两句话。

    判据在 ``services.receipt.space_before``：回执那边同样要问这个问题，
    两处各写一份词表，新增「后天 / 下周一」时就会漏一处（V1.389 实测
    「改到 下周一了」）。
    """
    from .receipt import space_before

    return space_before(words)


#: 「明天有没有撞车」（V1.477）—— 问句 + 撞车/冲突。
_CLASH_ASK_RE = re.compile(
    r"(?:有没有|有|是否|会不会|存在)[^，。？?]{0,6}(?:撞车|冲突|撞了|撞上|撞时间)"
    r"|(?:撞车|冲突)了?(?:吗|没有|没|么)"
)
#: 「哪些事已经过期了」（V1.473）—— 问句 + 过期/逾期/超时。
_OVERDUE_LIST_RE = re.compile(
    r"(?:哪些|哪几件|什么|有啥|还有啥|几件).{0,4}(?:过期|逾期|超时)"
    r"|(?:过期|逾期|超时)的(?:有哪些|有什么|是哪几件|是哪些|呢|吗)"
)
#: 「明天几点开会」（V1.472）—— 整句：day 词（可省）+ 几点 + 开会/有事/有会。
#: 问的是**那一天排着什么**，落在 `_answer_on_day` 里，别让它掉澄清。
_DAY_CLOCK_ASK_RE = re.compile(
    r"^(?:请问|问一下)?\s*"
    r"(?P<day>今天|明天|后天|大后天|下周[一二三四五六日天]?|本周[一二三四五六日天]?"
    r"|这周|周[一二三四五六日天])?\s*"
    r"几点\s*(?:开会|有会|有事|有安排|出发)?\s*(?:啊|呀|呢)?\s*[?？。!！]*$"
)

#: 「帮我排一下明天」（V1.471）—— **整句**匹配：动词 + 一下 + 只有时间词，
#: 后面不再跟具体事由（跟了就是一项真差事，交给记事的路线）。
_PLAN_ASK_RE = re.compile(
    r"^(?:请|麻烦)?\s*(?:帮我|替我|给我)?\s*(?:排|安排|规划|计划|排排)"
    r"\s*(?:一下|一?下|个|个一下)?\s*"
    r"(?:(?:今天|明天|后天|这周|本周|下周|下个?周|这周末|下周的|明天的|这周的)?"
    r"(?:的)?\s*(?:日程|安排|时间|计划)?)?"
    r"\s*(?:吧|呗|好吗|好不好)?\s*[?？。!！]*$"
)

#: 「我最近有什么要交的」（V1.470）—— 问的是**截止日**那本账。
#: 判据要两头：疑问词（有什么/有哪些/有啥/哪些）+ 「要交/要交付/得交」。
#: 「下周要交什么」不算（「什么」在后，这是问某一天的事，交给别的路）。
_DUE_LIST_RE = re.compile(
    r"(?:有什么|有哪些|有啥|哪些|有没有).{0,5}(?:要交|得交|该交|要交付|要截止|要到期)"
)
#: 「哪些事没有截止时间」「还有什么事没安排时间」（V1.486）。此前落澄清卡。
_NO_DUE_RE = re.compile(
    r"(?:哪些|哪几件|什么|有啥|还有啥|几件).{0,6}(?:没有|还没|没)(?:定|设)?(?:截止|deadline)"
    r"|(?:没有|还没|没)(?:定|设)?(?:截止|deadline)(?:时间|日期|日)?的"
)
_NO_SLOT_RE = re.compile(
    r"(?:哪些|哪几件|什么|有啥|还有啥|几件).{0,6}(?:没有|还没|没)(?:安排|排)(?:时间|日子|上|进)"
    r"|(?:没有|还没|没)排(?:时间|日子)的"
)
#: 「周末有什么安排」「下周末呢」（V1.487）。
_WEEKEND_RE = re.compile(r"(?P<which>下下|下|上|这|本)?(?:个)?周末")

#: 声称「动过」的说法。事实里明写「还是那天」时，这些一个都不能出现。
_MOVE_WORDS = ("原来", "改成", "改到", "挪到", "调到")

#: 「今天几号」「现在几点」（V1.469）—— 整句匹配，不认夹带别的东西的句子。
_CLOCK_ASK_DATE_RE = re.compile(
    r"^(?:请问|问一下)?\s*(?P<day>今天|今日|明天|明日|后天|大后天)?\s*(?:是)?\s*"
    r"(?:几月几(?:号|日)|几号|星期几|周几|礼拜几)(?:了|啊|呀|呢)?\s*[?？。!！]*$"
)
_CLOCK_ASK_TIME_RE = re.compile(
    r"^(?:请问|问一下)?\s*(?:现在|这会儿|当前|目前)?\s*(?:是)?\s*"
    r"(?:几点|几点了|什么时间|什么时刻|啥时间)(?:了|啊|呀|呢)?\s*[?？。!！]*$"
)

#: 只说了半天、没给钟点（V1.468）：「把跟张总的会挪到下午」。按半天的
#: **起始钟点**落下去，并在回执里写明是按几点算的 —— 不猜一个像样的钟点
#: 冒充他说过的话。判据看「改期动词之后」那一段（「把下午的会挪到明天」里
#: 的「下午」说的是原来那条，不是新时间）。
_PERIOD_WORDS = (
    ("凌晨", 5),
    ("早上", 9),
    ("早晨", 9),
    ("上午", 9),
    ("中午", 12),
    ("下午", 14),
    ("傍晚", 18),
    ("晚上", 19),
    ("夜里", 21),
)
_MOVE_TAIL_RE = re.compile(
    r"(?:改到|改在|推迟到|推到|挪到|延到|顺延到|改期到|放到|排到|调到)"
)


def _period_word(text: str) -> tuple[str, int] | None:
    """这句话里有没有「上午/下午/晚上」这类半天词（V1.468）。"""
    for word, hour in _PERIOD_WORDS:
        if word in text:
            return word, hour
    return None


def _after_move_period(text: str) -> tuple[str, int] | None:
    """改期动词**之后**那段里的半天词（V1.468）。"""
    cut = -1
    for m in _MOVE_TAIL_RE.finditer(text):
        cut = max(cut, m.end())
    if cut < 0:
        return None
    return _period_word(text[cut:])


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
    # 同一天但钟点变了（V1.374）：「改到明天四点」原先只比日子，答「本来就
    # 排在明天，还是那天」—— 用户以为改好了，四点不会响。
    old_at, new_at = before.reminder_time, after.reminder_time
    if old == after.scheduled_for:
        if (
            old_at is not None
            and new_at is not None
            and old_at.time() != new_at.time()
        ):
            return (
                f"「{after.title}」{gap_for(old_words)}{old_words}没变，"
                f"{old_at:%H:%M} 改到 {new_at:%H:%M} 了。"
            )
        # 日子不动、只把钟点说上了（V1.391）：「把设计那个改到十点半」。
        # 此前这里只看提醒那一格，于是真改了 ``due_time``、回执还写「还是
        # 那天」—— 用户以为没动过，十点半不会有人记着。
        old_due, new_due = before.due_time, after.due_time
        if new_due is not None and (
            old_due is None or old_due.time() != new_due.time()
        ):
            # 原来几点也要说（V1.431）：只说「改成 16:00 前办完」，他读不出
            # 这一句动没动过、动的是哪一格，而改期回执的全部价值就是让他
            # 一次核对完。
            was = f"（原来是 {old_due:%H:%M}）" if old_due is not None else ""
            line = f"「{after.title}」{gap_for(old_words)}{old_words}不动{was}"
            return f"{line}，改成 {new_due:%H:%M} 前办完。"
        return f"「{after.title}」本来就排在{gap_for(old_words)}{old_words}，还是那天。"
    return (
        f"「{after.title}」原来是{gap_for(old_words)}{old_words}，"
        f"改到{gap_for(new_words)}{new_words}了。"
    )


#: 「刚才我说了什么」这一族（V1.390）。判据收得窄：要**既有回指**（刚才 /
#: 刚刚），又有**问数量或内容**（什么 / 几件 / 哪些）。三样不齐的一律不接：
#: 「刚才说的那个改到四点」是改期（V1.374）、「刚才说的事还有几件没做」问的是
#: 未完成（V1.385），两条各有专门出口，被这里截走就会答成一份「今天交代了什么」。
#: 「刚才我交代了什么」与「昨天我交代了什么」是**同一个问题**，只是窗口
#: 不同（V1.393）。原先把「刚才/刚刚」写死在指针里，于是「昨天我交代了
#: 什么」掉到 ``_ALL_WORDS`` 那条兜底 —— 第五批探针实测答的是「还没结束
#: 的有 1 件」，把今天刚建的周会算成了昨天的交代：**答的是今天的事，用的
#: 是别的问句的说法**，用户不会回头核。
_RECAP_POINTERS = ("刚才", "刚刚", "昨天", "昨日", "前天")
_RECAP_VERBS = ("说", "讲", "交代", "记", "提")
_RECAP_ASKS = ("什么", "哪些", "哪几", "几件", "几个", "几条", "多少")
_RECAP_NOT_ASKED = ("提醒", "没做", "没弄", "没办", "还没", "没完成")


def _asks_recap(text: str) -> bool:
    """问的是「刚才交代了什么」吗（V1.390）。"""
    if not any(word in text for word in _RECAP_POINTERS):
        return False
    if any(word in text for word in _RECAP_NOT_ASKED):
        return False
    if not any(word in text for word in _RECAP_VERBS):
        return False
    return any(word in text for word in _RECAP_ASKS)


def _recap_window(text: str, today: date) -> tuple[str, datetime, datetime]:
    """「交代了什么」问的是哪一段（V1.393）。返回 ``(标签, 起点, 终点)``。

    只有三个窗口，且都由**词**决定、不做模糊推断：说「昨天」就是昨天那
    一天，不像 ``_count_window`` 那样按周兜底 —— 「刚才我说了什么」与
    「昨天我交代了什么」都是指名道姓的问法，猜错日子比不给还糟。
    """
    if "前天" in text:
        start = datetime.combine(today - timedelta(days=2), datetime.min.time())
        return ("前天", start, start + timedelta(days=1))
    if _YESTERDAY_RE.search(text):
        start = datetime.combine(today - timedelta(days=1), datetime.min.time())
        return ("昨天", start, start + timedelta(days=1))
    start = datetime.combine(today, datetime.min.time())
    return ("今天", start, datetime.combine(today + timedelta(days=1), datetime.min.time()))


#: 一屏里有几条时，模型爱把答复写成「1. … 2. …」。提示词里写着不许用列表
#: 符号，实测它照样写 —— 那就由这里退回去（V1.350）。
_LIST_LINE_RE = re.compile(r"^\s*(?:\d{1,2}\s*[.、)]|[•·▪\-*]\s)", re.MULTILINE)


def _is_a_list(spoken: str) -> bool:
    """答复写成了列表（V1.350 Web 实测）。

    「这周有 2 件：1. … 2. …」—— 用户要的是**秘书说一句**，不是一屏目录。
    条目本来就在气泡下面以卡片形式摆着，再说一遍就是两份清单。
    """
    return bool(_LIST_LINE_RE.search(spoken))


#: 「问一句」的说法（V1.356）。
_ASKING_WORDS = ("确认吗", "确认一下", "确认要", "要不要", "是否要", "对不对")


def _said_as_a_question(spoken: str) -> bool:
    """这句被说成了**问句**吗（V1.356）。

    实测（2026-12-14，Web）模型对一句「改到昨天」给出的裁决是
    ``reschedule(when=12-13)``，``reply`` 却写着「…确认吗？」—— 然后照做
    了。回执若也跟着说成问句，用户看到的是「确认吗」，实际库里已经改了，
    他会以为没事发生。

    所以：**已经做过的事，回执必须是陈述句**。谁说的都一样 —— 模型说不成
    陈述句，就用模板（模板本来就是陈述句）。
    """
    text = spoken.strip().rstrip("。！!.,，…~～ ")
    if not text:
        return False
    if text.endswith("？") or text.endswith("?"):
        return True
    if text.endswith("吗") or text.endswith("呢"):
        return True
    return any(word in text for word in _ASKING_WORDS)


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
        advisor=None,
        memory=None,
        away=None,
        conversations=None,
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
        #: 对话流水（V1.449）—— 只为「上次跟张总说的那件事是什么」这类
        #: **翻自己原话**的问题。没注入时那条路一律闭嘴（既有测试照旧）。
        self._conversations = conversations

        #: 综合参谋（V1.376）：「我该先做哪件」要的不只是今天那一条，还要
        #: 我欠出去的承诺有没有逾期。没注入时退回到今天视图的第一条 ——
        #: 每个既有测试因此照旧通过（不注入就没有那条更准的顺序）。
        self._advisor = advisor

        #: 记忆（V1.399）：「以后报价单一律发给财务」这类他**定过的规矩**。
        #:
        #: 此前记忆只挂在 ``/ask`` 那条路上（``core_block``），而对话主路
        #: （Web / 飞书 / 终端）一个字都读不到 —— 于是「记住」这件事在
        #: 产品里等于不存在。默认 ``None`` = 不注入，既有测试照旧通过。
        self._memory = memory

        #: 「哪天不在」（V1.421）：出差 / 请假那几天。不注入就当作「哪天都在」，
        #: 既有测试照旧通过 —— 但生产装配一定有它（见 ``app.build_app``）。
        self._away = away

        #: 上一句问了「改成…哪一条」，这一句该把**那个改**补上（V1.399）。
        #:
        #: 真机实测：库里有「喝水」「看日报」两条周期，用户说「改成每周二早上
        #: 九点」，规则层两条都像，于是反问「哪一条」；他答「看日报那条」——
        #: 那句里没有任何时间词，可模型把它当成一句新的改期，把 ``scheduled_for``
        #: 挪到了下周二，而周期规则一个字没动。回执说「改到下周二」，库里的
        #: 节奏仍是每天 08:30 —— 半截改，两边都不报错。
        #:
        #: 所以「改哪条周期」这个意图得留在**规则层**：它看得见库，也看得见
        #: 自己刚才问的是什么。只在**紧接的下一句**有效，用过即清。
        self._rule_spec_pending: Any = None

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
            # **不静默**（V1.394）：退回模板是允许的，但「为什么退回」必须留痕。
            # 静默退模板的症状是「模型挂了三天，用户只看到一屏模板，没人知道」。
            log.warning("探「能不能说话」时出错，措辞退回模板", exc_info=True)
            return reply
        # 原料优先给**表**（V1.347）：一句话要它自己反解出哪个字是日期，
        # 一张表则是「什么时候 = 明天上午十点」，照抄就行。
        source = reply.facts if reply.facts else reply.text
        # 「日子没变」与「什么都没变」是两件事（V1.431）。改期回执在**同一天
        # 只挪钟点**时，事实里既有「还是 明天」也有「时间原本 15:00 / 改成
        # 16:00」；只看第一格的话，模型说「时间从 15:00 改到 16:00」会被判成
        # 「没变化却说挪了」，连说两遍都过不了、退回模板 —— 自检把正确的话
        # 判成错话，用户看到的是模板腔（真机日志就是这样）。
        moved_clock = any(
            label in ("时间原本", "改成", "截止改成") for label, _ in reply.facts
        )
        no_change = (not moved_clock) and any(
            label == "还是" for label, _ in reply.facts
        )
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
        # 一回合内的有限步（V1.396）：说一遍 → 自己核一遍 → 不过就**带着问题
        # 说第二遍** → 还不过才退回模板。上限 ``MAX_SPEAKINGS`` 由
        # :mod:`selfcheck` 定义，写成常量是为了「有人想加第三遍」时先撞到它。
        #
        # 为什么不直接退回模板（V1.395 之前的行为）：13 条判据里几条很窄
        # （把做过的事说成问句、答非所问），一条不过就废掉整段话，代价比错
        # 本身还大 —— 用户看到的是模板腔，而模板腔正是「不像秘书」的来源。
        again = ""
        for attempt in range(1, MAX_SPEAKINGS + 1):
            system, user = build_speak_messages(
                source, asked=asked, hint=hint, clarify=clarify, again=again
            )
            try:
                spoken = llm.speak(system, user)
            except Exception:  # noqa: BLE001
                log.warning("模型措辞失败（第 %d 遍），退回模板", attempt, exc_info=True)
                return reply
            spoken = (spoken or "").strip()
            if not spoken or len(spoken) > 400:
                log.info("第 %d 遍措辞是空的或太长（%d 字），不再重说", attempt, len(spoken))
                return reply
            # ⚠️ 这些谓词的名字是「发现了什么问题」，返回 ``True`` = **有问题**；
            # 而 ``Check.ok`` 问的是「这条**过了**吗」。所以每条都要取反 ——
            # 不取反的话全库都「没过」，看日志会发现 13 条同时红，那不是模型
            # 犯了 13 个错，是我们把判据接反了。
            verdict = run_checks(
                (
                    Check("编了事实里没有的数字", not _invents_numbers(spoken, source_text)),
                    Check(
                        "承诺了事实里没有的提醒",
                        not _promises_a_reminder(spoken, reminder_text),
                    ),
                    Check("念了机器日期", not _leaks_iso_date(spoken)),
                    Check(
                        "编了一个事实里没有的日子",
                        not _invents_a_day(
                            spoken, source_text, asked, today=self._clock.today()
                        ),
                    ),
                    Check(
                        "前后自相矛盾",
                        not _contradicts_itself(spoken, self._clock.today(), coexist),
                    ),
                    Check(
                        "改期那句吞了原来那天",
                        not _drops_the_old_day(spoken, old_words, new_words),
                    ),
                    Check("没变化却说挪了", not (no_change and _claims_a_move(spoken))),
                    Check("吞了被问的那天", not _drops_the_day(asked, spoken, source_text)),
                    Check("吞了重复规则", not _drops_the_recurrence(spoken, reply.facts)),
                    Check("吞了钟点", not _drops_the_time(spoken, reply.facts)),
                    Check("吞了交期", not _drops_the_deadline(spoken, reply.facts)),
                    # 记事回执必须有一句在确认「记下了」（V1.416）。第九批
                    # 真机里那句「这条我放到默认脉络里了」读起来像在复述，
                    # 老板扫一眼不知道到底记没记 —— 这是回执唯一不能省的半句。
                    Check(
                        "没说已经记下",
                        not (
                            _is_a_record_receipt(reply.facts)
                            and not _says_recorded(spoken)
                        ),
                    ),
                    # 真机（V1.412）：「明天上午十点跟张总对预算」刚记下，回执
                    # 却说「跟张总对预算已经在册上了」—— 那是去重那条路的说法，
                    # 被模型顺着语气借过来了。他听到这话会以为**这次没记**。
                    Check(
                        "把刚记下的说成早就在册上",
                        not (
                            _claims_already_had(spoken)
                            and not any(label == "在册上" for label, _ in reply.facts or ())
                        ),
                    ),
                    # 同刻没有先后（V1.398 真机）：「后天两件，先把报价单发给财务」
                    # —— 两件都在 15:00，「先」是凭空排出来的顺序。
                    # 判据只认事实表里的「都在」那一格（= **全部**件同刻）：
                    # 「09:00 一件 + 10:00 两件」是有先后的，那种日子说
                    # 「头一件」完全正确 —— 拿「同刻还有」当判据会把对的打回。
                    Check(
                        "同刻却排了先后",
                        not (
                            any(label == "都在" for label, _ in (reply.facts or ()))
                            and any(w in spoken for w in ("先", "头一件", "第一件", "优先"))
                        ),
                    ),
                    Check("把一句话排成了列表", not _is_a_list(spoken)),
                    Check(
                        "把做过的事说成问句",
                        not (
                            reply.kind is not ChatReplyKind.CLARIFY
                            and _said_as_a_question(spoken)
                        ),
                    ),
                    Check(
                        "答非所问（绕开了他问的那件事）",
                        not _dodges_the_question(
                            asked,
                            spoken,
                            any(
                                label == "截止" and value == _NO_REMINDER
                                for label, value in reply.facts
                            ),
                        ),
                    ),
                )
            )
            if verdict.passed:
                if attempt > 1:
                    log.info("第 %d 遍措辞过了自检，采用它", attempt)
                if spoken == reply.text:
                    return reply
                return replace(reply, text=spoken)
            # **不许静默**：没过要说出来，而且要说清是哪几条 —— 只留一句
            # 「退回模板」的话，永远查不出模型最常犯哪个错。
            if attempt >= MAX_SPEAKINGS:
                log.warning(
                    "自检第 %d 遍仍没过（%s），退回模板。话是：%r",
                    attempt,
                    verdict.retry_note(),
                    spoken,
                )
                return reply
            log.warning(
                "自检第 %d 遍没过（%s），带问题重说一次",
                attempt,
                verdict.retry_note(),
            )
            again = verdict.retry_note()
        return reply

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
            log.warning("探「能不能裁决这一轮」时出错，交给规则链", exc_info=True)
            return None

        open_tasks = list(self._tasks.list_open())
        try:
            # 方法名是 ``list_roles``（V1.398 真机抓到：这里写着 ``list_all``，
            # 于是每一轮都 AttributeError 被下面那条 log 接住 —— 日志里堆满
            # 「读角色清单失败」，而模型侧从此一个角色名都看不到，两边都不报错）。
            role_names = [r.name for r in self._roles.list_roles()]
        except Exception:  # noqa: BLE001
            log.warning("读角色清单失败，这一轮不给它角色名", exc_info=True)
            role_names = []
        # 他定过的规矩（V1.399）。读不出来也**要留下痕迹**：规矩读不到时
        # 模型会按自己的理解办事，而用户以为它记着 —— 这正是「静默」的形状。
        rules: list[str] = []
        # 最近五条（新的更相关）；限条数是为了别让十年的规矩吃掉上下文。
        rules = [entry.content for entry in self._rules()][-5:]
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
            rules=rules,
        )
        try:
            payload = llm.plan_turn(system, user)
        except Exception:  # noqa: BLE001
            log.warning("模型裁决这一轮失败，交给规则链", exc_info=True)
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
        # 「昨天我交代了什么」（V1.393）：答案在库里（那天新建的事务），模型
        # 看不见。第五批探针实测它把这一句判成 ``show scope=all``，答「还没
        # 结束的有 1 件」—— 把今天刚建的周会算成了昨天的交代，日期与内容
        # 两处都错，而句子读起来完全正常。
        # **放在 clarify 与「过去的日子」之前**：这两条都是纯读，模型判成
        # 什么（clarify / reschedule）都不改变用户问的是哪天的账。
        recap = self._recap_today(text)
        if recap is not None:
            return recap
        # 过去的日子先说话（V1.355）。**必须在 clarify 之前**：模型对
        # 「改到昨天」的裁决在两次运行里是两种（reschedule 0.7 / clarify
        # 0.55），而在 clarify 分支里它写的问句会原样放行 —— 于是同一句话
        # 有时说「那天已经过了」，有时只说「您是指哪一条」。
        # ``record`` 除外：记一件「昨天做过的」是合法的。
        if move != "record":
            past_when = self._past_day_when(plan, text)
            if past_when is not None:
                return self._past_day_reply(
                    self._task_for_plan(plan), past_when, text
                )
        if move == "clarify":
            # 模型自己写了问句就用它的 —— 它比我更清楚自己为什么没听懂。
            return self._clarify_with(plan.reply, text)
        if move == "reply":
            # 说「记下了」而**什么都没写**（V1.358）。Web 实测「我每天都在
            # 写周报」得到的是「收到，这条我记下了。要不要我把它记成一条
            # 事务？」—— 前半句是假的，后半句自己也知道没记。这种句子用户
            # 不会去核，第二天以为有一条、其实没有。
            if plan.reply and _claims_a_capture(plan.reply):
                return self._clarify(text)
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
            # 改期被模型判成了「看清单」（V1.398 真机：「换成周四呢」→
            # 答成「明天三件」）。改期是动手，可这句话里既没说是哪一条、
            # 也没说要挪到哪天，所以不硬做 —— 问一句，并把手上还开着的
            # 前几条摆成按钮，他点一下就能接着说。
            if any(w in text for w in _RESCHEDULE_WORDS):
                return self._reschedule_ask(text)
            # 「每天X点提醒我…」不是查提醒列表（V1.358）。实测：「每天提醒我
            # 喝水」被裁决成 ``view=reminders``，回答是「接下来没有到点的
            # 提醒」—— 用户交代了一件事，得到的却是一句「没有」。这句型的
            # 特征很硬：既有重复词，又说了「提醒我」，那就只可能是记事。
            if self._is_recurring_capture(text):
                return self._record(text)
            # 直接渲染，**不走 try_view**：那道口子有一层 ``query_shaped``
            # 守卫（「含动作动词的不是查询」），而标准问法「今天该做什么」
            # 自带「做」字 —— 拿它去过那道闸必然被挡回来，症状就是
            # 模型明明选了 today、用户看到的却是「我没把握」。
            # 这里已经由模型判过「这是查询」，不需要再猜一次。
            # **句子里点了具体哪一天，就不许按模型挑的那张粗表渲染**（V1.430）。
            # 真机：「明天有什么安排」—— 模型把这一句判成 today，于是渲染
            # 走的是今天那张表，答出「今天没有排进来的事务（另有 2 条排在
            # 后面）」；他问的是明天，看到的却是今天的空屏，而且**看不出
            # 答错了**（空屏也合语法）。判据：模型挑的是日粒度的表
            # （today / tomorrow / all），而原话里有个解析得出来的日子 ——
            # 那个日子说了算。``_answer_named_day`` 自己会推掉改期句与
            # 「今天」，所以「把周报改到周四」「今天该做什么」照旧走原路。
            if move in ("today", "all", "tomorrow"):
                named_day = self._answer_named_day(text)
                if named_day is not None:
                    return self._maybe_voice(named_day, asked=text)
            # 用**用户原话**渲染，不用 ``VIEW_PHRASE[move]``（V1.398）。
            # 那一句套话把限定词全丢了：真机问「明天下午有什么」，模型
            # 判对 tomorrow，渲染却按「明天有什么安排」算 —— 上午三件被
            # 说成「下午三件」。模型选的是**哪张表**，限定词在句子里。
            reply = (
                self._answer_review()
                if move == "week" and _is_review_ask(text)
                else (
                    self._dispatch_route(move, text)
                    or self._answer(VIEW_PHRASE[move], "")
                )
            )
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
            # 模型判成「记一件新事」，可原话是**报某件已经办完**（V1.436）。
            # 真机：先记「周五前把预算表发财务」，接着说「预算表发出去了」，
            # 库里于是多出一条「预算表已发出（在等对方回话）」，而原任务
            # 还挂在清单上、明早九点照响 —— 秘书把已经做完的事又催了一遍，
            # 而两句话读起来都对。判据用规则层那一份完成族，且**真挑得中**
            # 才切过去：挑不中就走记事（那是「这句话我确实没对上是哪条」，
            # 记下来比丢了好）。
            done = plan_mutation(text, self._clock.today())
            if (
                done is not None
                and done.action == DONE
                and not done.bulk
                and pick_target(
                    done,
                    context_ids=context_ids,
                    open_tasks=self._tasks.list_open(),
                )[0]
                is not None
            ):
                return self.mutate(text, context_ids=context_ids)
            return self._record(text, plan.also)

        # 以下是**改已有的一条**。这里才用置信度兜底：改错一条比多问一句贵得多。
        if plan.confidence < self.plan_min_confidence:
            return self._clarify(text)

        # 以下都要指名道姓。指不清就问 —— 猜错是改坏别人的数据。
        task = self._task_for_plan(plan)
        if task is None:
            # 它要改的那条**已经结束了**（放下过、做完了）（V1.410）：模型
            # 从上一屏挑不到，只能自己措辞成「你是想让我先记下来，还是想
            # 看看它现在排在哪儿？」—— 用户明明点得出是哪件，得到的是一句
            # 反问。结束掉的件不在 ``list_open`` 里，所以这里单独去那边找。
            ended = self._finished_matching(text)
            if ended is not None:
                return self._already_finished(ended)
            return self._clarify(text)
        if move == "delete":
            return self._refuse_delete(text, context_ids)
        if move == "due":
            return self._maybe_voice(self._answer_due_for(task), asked=text)
        if move == "progress":
            # **有账本就不交模型改写**（V1.401）。真机实测：整段「状态 + 经历」
            # 交给它说，它压成「还没动，是周五前要办完的」—— 状态说了，
            # 三条经历一条不剩，而「昨天动了没」正是这句话的问点。
            # 措辞可以交给模型，**账本不行**：它不是措辞，是条目。
            # 反过来说，只有一条「记下」时没有账本可丢（那一屏是
            # 「状态：待办」这种干巴巴的标签），照旧交给它说成人话。
            reply = self._tag(self._answer_progress_for(task), "progress")
            if "经历：" in reply.text:
                return reply
            return self._maybe_voice(reply, asked=text, hint=self._first_hint(task))
        if move == "why":
            return self._maybe_voice(self._answer_why_for(task), asked=text)
        if move == "complete":
            # 原话里**一个完成词都没有**就不许标完成（V1.410）：真机里一句
            # 「把报价单发给财务」（重复交代）被模型判成 complete，回执写着
            # 「标完成了」。模型判错的方向是**动库**，而用户不会立刻发现。
            # 宁可记下来（回执会说「记下了」，他一看就知道判错了、再纠正）。
            ruled = plan_mutation(text, self._clock.today())
            if ruled is not None and ruled.bulk:
                # 「都做完了」是一批（V1.411）：动几条按上一屏判，见 _finish_all。
                return self._finish_all(
                    ruled, context_ids, explicit=self._bulk_is_explicit(text)
                )
            if ruled is None:
                return self._record(text)
            change = Mutation(DONE, source=text)
            clock = None
        elif move == "drop":
            # 「先不提醒了」被模型判成放下（V1.410）：模型只看「取消/不」，
            # 而放下是把事挪出清单 —— 后果差一个量级。规则层认得出时以规则
            # 为准（两个入口认两种意思，等于产品在骗人）。
            ruled = plan_mutation(text, self._clock.today())
            change = (
                ruled
                if ruled is not None and ruled.action == UNREMIND
                else Mutation(DROP, source=text)
            )
            clock = None
        elif move == "reschedule":
            # 规则层认出「都挪到明天」是一批时以规则为准（V1.418）：模型
            # 只会挑一条改（真机就这样，回执只报了一件，另一件留在原地），
            # 而用户说的是「今天没做完的**都**」。与 V1.410 那条 UNREMIND
            # 覆盖同一个形状：规则认得出、模型认不全时，规则说了算。
            rule = plan_mutation(text, self._clock.today())
            if rule is not None and rule.action == RESCHEDULE and rule.bulk:
                return self._move_all(rule, text)
            if self._names_no_day(text):
                # **原话一个日子都没点，模型说「今天」也不算**（V1.434）。
                # 真机「下周三下午三点评审…」→「把评审提前到两点」，模型把
                # 「提前」读成「挪到今天」，回执于是自相矛盾：「评审原来是
                # 下周三，改到今天了。下周三 14:00 到点提醒你。」——日子挪了、
                # 提醒留在原地，两句话各自都对、合起来是假的。
                #
                # 判据看**原话**不看模型：``parse_date_expr`` 抽不出日子就是
                # 没点日子，此时「两点」只能是他原定那天的两点。这与 V1.430
                # 是同一条纪律的两面（原话点了日子，模型的粗表说了不算；
                # 原话没点日子，模型的猜测同样不算）。
                hour_minute = self._clock_in_text(text, task.scheduled_for, task)
                if hour_minute is None:
                    # 「推迟半小时」给的是**量**，不是日子（V1.437）：
                    # 这条明明有钟点，往后挪半小时就是答案。
                    hour_minute = self._relative_clock(text, task)
                if hour_minute is None:
                    return ChatReply(
                        ChatReplyKind.CLARIFY,
                        f"「{task.title}」改到哪天？说个日子就行（比如「下周三」）。",
                        items=(self._detail_item(task),),
                        suggestions=("改到明天", "改到下周一"),
                    )
                after = move_only_the_clock(
                    self._tasks, task, hour_minute, self._clock.today()
                )
                return ChatReply(
                    ChatReplyKind.RECORDED,
                    _reschedule_line(task, after, self._clock.today()),
                    items=(self._detail_item(after),),
                    task_id=after.id,
                )
            if plan.when is None:
                # 只说了钟点也算说了时间（V1.391）：「把设计那个改到十点半」
                # 指的是这条本来就排着的那天改成 10:30。此前一律回「改到
                # 哪天？」，等于把他刚说的时间丢回给他。
                hour_minute = self._clock_in_text(text, task.scheduled_for, task)
                if hour_minute is None:
                    return ChatReply(
                        ChatReplyKind.CLARIFY,
                        f"「{task.title}」改到哪天？说个日子就行（比如「下周三」）。",
                        items=(self._detail_item(task),),
                        suggestions=("改到明天", "改到下周一"),
                    )
                after = move_only_the_clock(
                    self._tasks, task, hour_minute, self._clock.today()
                )
                return ChatReply(
                    ChatReplyKind.RECORDED,
                    _reschedule_line(task, after, self._clock.today()),
                    items=(self._detail_item(after),),
                    task_id=after.id,
                )
            # 模型点了名，可**原话里那个指称对不上那条**（V1.374）：
            # 「刚才说的那个会改到四点」—— 它从上一屏挑了唯一一条，答成
            # 「这个没动；提醒设在明天 16:00」。用户说的是「会」，动的是
            # 「打电话」，而他不该为此去核对。改期是动库，猜错比多问一句贵。
            #
            # 判据要窄：**只有「那个/这个 + 名词」这种含糊指称、且那名词与
            # 标题一个字都不沾**才问。「改到周五」「把周报改到周四」没有
            # 这种指称，照旧直接改 —— 那才是用户最常说的话。
            if _vague_noun_conflicts(text, task.title):
                return self._vague_reschedule_reply(task, text)
            change = Mutation(RESCHEDULE, when=plan.when, source=text)
            clock = self._clock_in_text(text, plan.when, task)
        else:  # pragma: no cover - MOVES 是闭集，走到这里说明两处不同步
            return self._clarify(text)
        after = apply_mutation(
            self._tasks, task, change,
            self._lock if self._lock is not None else _NULL_LOCK,
            self._clock.today(),
            at_time=clock if change.action == RESCHEDULE else None,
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

    def _past_day_when(self, plan: TurnPlan, text: str) -> date | None:
        """这一轮说的是不是一个**已经过去**的日子？是则返回那一天（V1.355）。

        两个来源都要认。模型有时把日子放在结构化字段里（``when``），有时
        只写在 ``reply`` 的文字里（「改到昨天（12 月 13 日）吗」）—— 后者
        在字段上是空的，只看 ``when`` 就会漏掉实测那一句。

        补解析**只在原话确实是改期句式时**做（``plan_mutation`` 认「改到 /
        挪到 / 推迟到」这一族）。否则「上周那件事怎么样了」会被判成过去
        日子，得到的答复变成「那天已经过了」—— 答非所问。
        """
        when = plan.when
        if when is None:
            rule = plan_mutation(text, self._clock.today())
            if rule is None or rule.action != RESCHEDULE:
                return None
            when = rule.when
        if when is None:
            return None
        return when if when < self._clock.today() else None

    def _past_day_reply(self, task: Task | None, when: date, text: str) -> ChatReply:
        """「改到昨天」不写库，先把那天已经过去这件事说清楚（V1.355）。

        Web 实测（2026-12-14）：一句「改到昨天」模型的裁决在两次运行里
        自相矛盾 —— 一次反问「您是想改到昨天（12 月 13 日）吗」，一次
        **直接落库**，回执还写着「改到昨天了，提醒设在昨天 15:00」。

        后者是真的坏：提醒设在过去就**永远不响**，而回执读起来像办妥了，
        老板不会回头核 —— 这条事务从此静默消失。而「改到昨天」这三种
        可能里，真正要「把排期设成昨天」的几乎没有，多数是「这事昨天
        就该办完」（那要标完成）。

        所以这里不猜、也不只是拒绝：**不落库**，把三个出口摆出来。
        措辞仍交给模型（``clarify=True``），事实表里给足它需要的两件事
         —— 哪天、以及为什么不能就这么改。
        """
        today = self._clock.today()
        words = speak_day(when, today)
        # 说「昨天」时要补上具体是几号（老板不一定记得今天几号）；已经是
        # 「12 月 9 日」这种就不必再补一遍 —— 实测会印成「12 月 9 日（12 月 9 日）」。
        if "月" in words:
            day_words = words
        else:
            day_words = f"{words}（{when.month} 月 {when.day} 日）"
        gap = gap_for(words)
        title = task.title if task is not None else ""
        facts = []
        if title:
            facts.append(("这一件", title))
        facts.append(("你说的那天", day_words))
        facts.append(("为什么没动", "那天已经过去，提醒设在过去就永远不会响"))
        subject = f"「{title}」改到" if title else "改到"
        reply = ChatReply(
            ChatReplyKind.CLARIFY,
            f"{subject}{gap}{words}不行 —— 那天已经过去了，提醒设在过去"
            "就永远不会响。要是这事早就该办完了，我直接把它标完成；"
            "想挪到今天也行。",
            items=(self._detail_item(task),) if task is not None else (),
            suggestions=("把它标完成", "改到今天", "改到明天"),
            facts=tuple(facts),
        )
        return self._maybe_voice(
            reply,
            asked=text,
            hint="提醒一句那天已经过了，再给一个能立刻用上的出口（标完成或挪到今天）",
            clarify=True,
        )

    def _vague_reschedule_reply(self, task: Task, text: str) -> ChatReply:
        """「那个会改到四点」对不上这一条：问一句，别动库（V1.374 / V1.391）。

        ``_run_plan`` 与 ``mutate`` 两条路共用这份话 —— 两处各写一份，必然
        一处改了另一处还是旧的（V1.391 就是这样漏的：模型那条路拦着，规则
        那条路照改）。
        """
        return ChatReply(
            ChatReplyKind.CLARIFY,
            f"这句像要改时间，但「{text.strip()}」我对不上是哪一条。"
            f"你说的是「{task.title}」吗？说是，我就改。",
            items=(self._detail_item(task),),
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
            # **日子没变不等于什么都没变**（V1.431）。真机：「把跟张总对预算
            # 改到四点」→ 库里的提醒从 15:00 真挪到了 16:00，回执却说「还是
            # 明天，到点提醒你」—— 事实表里只写着「提醒 16:00」，模型没有
            # 「原来是几点」这一格，于是它只能说「还是」，听起来像没动过。
            # 老板据此以为四点不会响，而它会响 —— 这是改期回执最难发现的那种
            # 错（照句子的意思去做核对，核的是另一个结论）。
            old_at, new_at = before.reminder_time, after.reminder_time
            if old_at is not None and new_at is not None and old_at.time() != new_at.time():
                facts.extend(
                    [
                        ("时间原本", f"{old_at:%H:%M}"),
                        ("改成", f"{new_at:%H:%M}"),
                    ]
                )
            old_due, new_due = before.due_time, after.due_time
            if new_due is not None and (old_due is None or old_due.time() != new_due.time()):
                facts.append(("截止改成", f"{new_due:%H:%M}"))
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
            log.warning("读那件事的下一步建议失败，这一条不提建议", exc_info=True)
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

    def _is_recurring_capture(self, text: str) -> bool:
        """这句是「按周期叫我」的记事，而不是在问提醒安排（V1.358）。

        判据刻意窄：要有重复词（``parse_recurrence`` 认「每天 / 每周X」），
        要说了「提醒我」，且不能是问法（「每天几点提醒我？」是在问，不是交代）。
        """
        from ..cli.parse import parse_recurrence

        if parse_recurrence(text, self._clock.today()) is None:
            return False
        compact = text.strip().rstrip("。！!？?")
        if not compact.endswith("吗") and "提醒我" not in text:
            return False
        return not any(w in text for w in ("几点", "什么时候", "哪些", "有没有"))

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
        # 停用 / 换周期也在模型之前（V1.359）：模型的视野里没有库里那条
        # 规则，它可以回得很像，却没有任何地方能落到 ``reminder_rule`` 上。
        moved = self.recurring_move(stripped, context_ids=context_ids)
        if moved is not None:
            return moved
        # 延后（V1.365）：与上面那道同一个理由 —— 要落库，模型看不见表。
        # 排在 recurring_move 之后：带「改成」的是换周期，带时长的是延后，
        # 两句不会同时成立（延后句没有周期词，换周期句没有时长）。
        delayed = self.snooze_move(stripped, context_ids=context_ids)
        if delayed is not None:
            return delayed
        # 习惯陈述不是待办（V1.361 实测返修）：「我每天都在写周报」原先会一路
        # 滑到记事，被记成一条事务，标题就叫「每天都在写周报」。模型也判
        # record —— 所以这道闸要在模型之前，判据只看这句话本身。
        from ..cli.parse import is_habit_statement

        if is_habit_statement(stripped):
            return ChatReply(
                ChatReplyKind.ANSWER,
                "这句更像你在说情况，我没记成任务。要记成一条就说「记一下：每天写周报」。",
                suggestions=("记一件事",),
            )
        # 「这周做了几次」（V1.364）也是同一类：记录表在库里，模型看不见，
        # 而它很容易把这句话判成 record —— 一条叫「这周看日报做了几次」的
        # 事务就是那一下的产物。
        if self.counts_occurrences(stripped):
            return self._answer_done_count(stripped)
        # 「刚才提醒我什么」（V1.368）：这张账（``reminder_fired``）在库里，
        # 模型看不见 —— 让它答，它会照着「接下来有什么」说一句像样的话
        # （实测：「刚才提醒你的是十分钟后看日报，这条还没排上具体时间」）。
        from ..cli.parse import is_fired_question

        # 「有什么漏了的吗」（V1.375）：问的是**过了点还没动的**，与「刚才
        # 提醒过什么」是两件事 —— 前者要看起来没响的那几条（从前面顺延来
        # 的、钟点已经过了的），后者要响过的账。探针里这句话被答成「今天
        # 到点还没提醒过什么」，等于说「没有漏的」而库里有：不是诚实，
        # 是答错题。带「提醒」两个字的仍归上面那张账（「提醒漏了吗」）。
        # 「我该先做哪件」（V1.376）：顺序在参谋层手里（承诺逾期 > 等候超时 >
        # 今天排期），模型看不见库、排不了这个序 —— 它只会把今天第一条端出来。
        if any(w in stripped for w in _FIRST_WORDS):
            first = self._answer_first(stripped)
            if first is not None:
                return first
        if (
            any(w in stripped for w in _MISSED_WORDS)
            and any(w in stripped for w in _MISSED_ASKS)
            and "提醒" not in stripped
        ):
            missed = self._answer_missed()
            if missed is not None:
                return missed
        if is_fired_question(stripped):
            return self._answer_fired(stripped)
        # 「刚才我说了几件事」（V1.390）：答案在库里（今天新建的事务），不在
        # 最近三条对话里 —— 放在**模型之前**，理由与上面四道相同。实测：
        # 交给模型时它答「刚才您只说了「你帮我盯着点」，没提新的事」，
        # 而库里那三件就是老板刚才交代的。
        recap = self._recap_today(stripped)
        if recap is not None:
            return recap
        # 「张总那边有什么要跟的」（V1.372）也在模型之前：要答这句必须**看库**
        # —— 谁是张总、他名下挂着几件，模型两样都看不见。实测它被交到模型
        # 手里时回的是「我没把握 —— 你是要记一件事，还是想看点什么？」，
        # 而库里明明白白有两条。同 V1.364 / V1.368 那两刀的理由。
        # 「张总那边我等他回复」（V1.381）：这句里有人名，很容易被下面那道
        # 「按人问」抢去念清单。可它是在**交代状态** —— 球在对方手里。
        # 只要 `plan_mutation` 认出这是等待句，就先交给改动那条路。
        wait_plan = plan_mutation(stripped, self._clock.today())
        if wait_plan is not None and wait_plan.action in (WAIT, RESUME):
            waited = self.mutate(stripped, context_ids=context_ids)
            if waited.kind is not ChatReplyKind.CANNOT:
                return waited
            if wait_plan.action == WAIT and not self._tasks.list_open():
                # 空库里说「等他们回话」**不是在改哪一条，是在交代一件新事**
                # （V1.441）。此前这句得到的是「没找到你说的那一条 —— 现在
                # 没有未结束的事」：他刚说完一件事，回答却是「没有事」。
                #
                # 修正放在**这里**而不是 ``mutate`` 内部：``mutate`` 的契约是
                # 「改已有的一条」，让它自己长出一条新事务，就等于同一句话
                # 在「有没有可指的那条」上有两个写入口。记事仍只有 ``_record``
                # 一处。判据只放开 WAIT —— 「把周报标完成」在空库上还该说
                # 「没找到」，那是对已有工作的声称，不能凭空落一条已完成的事。
                return self._record(stripped, kind=TaskKind.WAIT)
            if wait_plan.action == WAIT:
                # 库里有别的事、但**挑不出这一条**（V1.444）：「把合同发给张总，
                # 等张总回话」此前落到「没找到你说的那一条 —— 现在没有未结束的
                # 事」，而清单里明明躺着两条。判据不是「库是空的」，是「这句话
                # 没有可指的那一条」—— 挑得出来就不许另记一条（那会让同一件
                # 事在库里分成两行）。
                guess, _ = pick_target(
                    wait_plan,
                    context_ids=tuple(context_ids),
                    open_tasks=self._tasks.list_open(),
                )
                if guess is None:
                    return self._record(stripped, kind=TaskKind.WAIT)
        # 「王总那边催得紧，先办他那件」（V1.450）：这句在说「那一件往前提」，
        # 不是新记一件 —— 此前落到「放到哪条脉络？」。**排在按人问之前**：
        # 那一闸认「X 那边…」就答清单，答得不错但漏掉了「先办」这一半。
        # 本闸只接「催得紧 + 先办他那件」这种双条件句，其余照旧走清单。
        chase = self._answer_chase_his(stripped)
        if chase is not None:
            return chase
        # 「这个合同签了没有」「我今天做了几件事」（V1.451）：两句话都在**问**，
        # 此前都被当成一件事记进库 —— 问句落库是最坏的一种错（他没交代什么，
        # 库里多出一条不知道是谁的活，而真那条一个字没动）。排在记事之前。
        state_ask = self._answer_state_ask(stripped)
        if state_ask is not None:
            return state_ask
        done_tasks = self._answer_done_tasks(stripped)
        if done_tasks is not None:
            return done_tasks
        # 「有哪些事拖太久了」「有没有该催的人」（V1.452）：两句都是看库的
        # 老账（挂了几天 / 等了几天），模型看不见，只能反问「你要记什么」。
        stuck = self._answer_stuck(stripped)
        if stuck is not None:
            return stuck
        # 「这件事什么时候到期」（V1.454）：指法有三条（上一屏 / 点名 / 只剩
        # 一条），三条都不成立才说「你问的是哪一件」—— 一句「我没把握」把
        # 能答的和答不上的混成一句，用户没法判断。
        due_when = self._answer_due_when(stripped, context_ids)
        if due_when is not None:
            return due_when
        # 「我下周哪天不在」「帮我把下周的行程列一下」（V1.456）：两句问的
        # 都是库里已有的日子，此前一句落澄清、一句被记成待办。
        away_when = self._answer_away_when(stripped)
        if away_when is not None:
            return away_when
        itinerary = self._answer_itinerary(stripped)
        if itinerary is not None:
            return itinerary
        trip = self._answer_trip(stripped)
        if trip is not None:
            return trip
        # 「这周还剩什么事没做完」（V1.457）：真机答成「本周没有已结束的事务」
        # —— 答的是相反的格子。排在「做了什么」那条之前。
        remain = self._answer_remaining(stripped)
        if remain is not None:
            return remain
        # 「合同那事现在什么情况」（V1.458）：问的是那一格 —— 此前一句落库、
        # 一句答「没找到…现在也没排进来的事务」。
        case_ask = self._answer_case_ask(stripped)
        if case_ask is not None:
            return case_ask
        # 「有什么我忘了交代的」（V1.461）：问的是**我欠着的那些**。此前落
        # 澄清卡，等于把一句秘书该答的话变成让他再解释一遍。
        forgot = self._answer_forgot(stripped)
        if forgot is not None:
            return forgot
        chase_list = self._answer_chase_list(stripped)
        if chase_list is not None:
            return chase_list
        # 「我最近有什么要交的」（V1.470）：问的是**deadline 那本账**，此前落
        # 澄清卡。放在澄清那一路之前；只收问句（「下周要交什么」另说，不收）。
        due_list = self._answer_due_list(stripped)
        if due_list is not None:
            return due_list
        # 「哪些事已经过期了」（V1.473）：**按全库**念过了截止还没动的，不只今天。
        overdue_list = self._answer_overdue_list(stripped)
        if overdue_list is not None:
            return overdue_list
        # 「哪些事没有截止时间 / 没安排时间」（V1.486）：此前落澄清卡。
        _no_deadline = self._answer_no_deadline(stripped)
        if _no_deadline is not None:
            return _no_deadline
        # 「明天有没有撞车」（V1.477）：同刻压着两件的那几格，直接答有没有。
        clash_ask = self._answer_clash_ask(stripped)
        if clash_ask is not None:
            return clash_ask
        mentioned = self._answer_mention(stripped)
        if mentioned is not None:
            return mentioned
        # 「上次跟张总说的那件事是什么」（V1.449）：答案在流水里，不在印象里
        # —— 交给模型，它会编一句像那么回事的话。放在 ``_answer_mention``
        # 之后：那句里有「张总」，先让「按人问清单」那一路有机会（它认的是
        # 「X 那边…」，与本句不重），本句排在它后面只补它答不了的那一类。
        said = self._answer_what_said(stripped)
        if said is not None:
            return said
        # 「明天上午有空吗」（V1.373）：问的是**那一天排着什么**，而排期在库里。
        free = self._answer_free(stripped)
        if free is not None:
            return free
        # 「帮我把明天要带的东西准备好」（V1.381）：这不是一件能记的事。
        # 排在记事之前 —— 让它滑进 capture，就会变成老板自己的一条待办。
        do_it = self._answer_do_it(stripped)
        if do_it is not None:
            return do_it
        # 「把报价单和时间捋一遍」（V1.462）：没有「帮我」也在让我动手理。
        tidy = self._answer_tidy(stripped)
        if tidy is not None:
            return tidy
        # 「帮我排一下明天」（V1.471）：这是一句**让我排日子**的请求，不是一条
        # 待办。此前落到「放到哪条脉络？」—— 用户答一句「工作」，库里就多一条
        # 叫「帮我排一下明天」的事务，而他一件事都没被排过。
        plan_ask = self._answer_plan_ask(stripped)
        if plan_ask is not None:
            return plan_ask
        # 「我下午要见客户，准备点什么」（V1.463）：问的是那件事之前该带什么。
        prepare = self._answer_prepare(stripped)
        if prepare is not None:
            return prepare
        # 「你帮我盯着点」（V1.396 真机）：模型会答「好，我盯着……有变动我提醒
        # 您」—— 那是**承诺一件本仓不会做的事**（没有后台巡检、没有变更订阅）。
        # 秘书的信用就毁在这种顺口的承诺上，而且用户不会回来核对，他会等。
        # 这一条排在模型之前，理由与上面几道相同：答案取决于「我到底能做什么」，
        # 而那件事只有代码知道。
        watch = self._answer_watch(stripped)
        if watch is not None:
            return watch
        # 「标完成」碰到一条带周期的，也不进模型（V1.363）：模型看不见那条
        # 规则，它会回「标完成了：看日报」—— 而用户要的是「这次算完、
        # 明天照叫」。这类句子的裁决同样只依赖规则。
        mut = plan_mutation(stripped, self._clock.today())
        if mut is not None and mut.action is DONE and mut.has_strong_target:
            target, _ = pick_target(
                mut,
                context_ids=tuple(context_ids),
                open_tasks=self._tasks.list_open(),
            )
            if target is not None and self._rule_words(target):
                return self.mutate(stripped, context_ids=context_ids)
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
        turns: Sequence[Any] | None = None,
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

        ``turns`` 是这条线**最近的聊天流水**（``conversation_log.Turn``，新在
        前旧在后都行，这里按 ``created_at`` 自己切天）。只为「昨天我们说到
        哪儿了」那一类复盘对话服务；``None`` 表示**这一路没把流水接进来**，
        与空元组（接上了、但确实没说过话）是**两个不同结论**，不许混。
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
        # 交代规矩（V1.399）：**排在模型之前**。它是一次写库，而模型面对
        # 「以后报价单一律发给财务」很可能选 record —— 那会记成一条永远不
        # 完成的待办，而用户以为定下了规矩。读规矩（「你记住了什么」）与
        # 删规矩排在写规矩前面：先说「忘掉第 2 条」是列举之后的动作，
        # 判据里也有「忘/删/去掉」，不能让「记住」那条先吃掉。
        # 「昨天我们说到哪儿了」（V1.406）：排在**所有**闸前面。
        # 它问的是对话本身，而后面每一道闸都会把它当成「一件事」去处理 ——
        # 模型会记成一条叫「昨天我们说到哪儿了」的待办，规则层会当查清单。
        retro = self.retro(text, turns)
        if retro is not None:
            return retro
        # 「今天几号」「现在几点」（V1.469）：排在「今天该做什么」那一族
        # 视图词之前 —— 否则「今天几号」会撞上 ``今天`` 答出一屏事务。
        clock_ask = self._answer_clock_ask(text)
        if clock_ask is not None:
            return clock_ask
        # 「明天几点开会」（V1.472）：day 词 + 几点，问的是那一天的排期。
        day_clock = self._answer_day_clock_ask(text)
        if day_clock is not None:
            return day_clock
        # 「今天就这样，我先走了」（V1.414）：排在模型之前。模型面对收工语
        # 会挑一个视图作答（真机里被答成「手上没有未结束的」），而一句收工
        # 该拿到的是**今天做成了什么、明天先动哪件**。
        if _looks_like_signoff(text):
            return self._answer_signoff()
        # 「我回来了」（V1.417）：模型会答「欢迎回来，您今天还有 3 件事」——
        # 复述一遍清单，等于没有交代他不在的这段时间。与收工语同一处闸门。
        if _looks_like_return(text):
            return self._answer_return(text)
        forgotten = self._forget_note(text)
        if forgotten is not None:
            return forgotten
        if any(w in text for w in _STANDING_ASKS) and any(
            w in text for w in ("记", "规", "定")
        ):
            return self._answer_remembered()
        if self._is_standing_note(text):
            return self._remember(text)
        # 「这件事我想做到财务签收为止」= 定完成标准（V1.402）。排在模型之前：
        # 模型会把它记成一条叫「做到财务签收为止」的待办，或者反问一句
        # 「是改成等财务签收的状态吗」—— 两者都不落地。
        standard = self._set_done_standard(text, context_ids)
        if standard is not None:
            return standard
        # 「报价单那事做到一半了」= 报进展（V1.420）。同样排在模型之前：
        # 模型会把它读成一次含糊的表态，回一句「是想记下来还是查进展」。
        progress = self._note_progress(text, context_ids)
        if progress is not None:
            return progress
        # 「财务回话了」= 那条等候收掉（V1.439）。排在模型之前：模型会把它
        # 当成一次新的记事，于是库里多一条「在等对方回话」，而原来那条等
        # 候一直挂着 —— 对方早就回过了，屏上还写着「在等」。
        heard = self._hear_back(text)
        if heard is not None:
            return heard
        # 「帮我催一下财务」= 催那条正在等的事（V1.440），不是新记一条
        # 「催财务」。它排在模型之前：模型会把它记成一条没日子没提醒的
        # 待办，而库里本来就有答案 —— 在等的是哪一条。
        nudge = self._nudge(text)
        if nudge is not None:
            return nudge
        # 「不用等财务了」= 撤掉这条等候，但那件事还留着（V1.443）。排在
        # 「还没回话」之前：混着说的时候（「还没回，我不等了」）决定在后一句。
        let_go = self._let_go(text)
        if let_go is not None:
            return let_go
        # 「财务还没回话」= 把问他的点往后挪，不是新记一条（V1.442）。
        # 排在模型之前：模型会把这句话记成一条叫「财务还没回」的待办，而
        # 真正在等的那条继续停在「跟进日已过」上 —— 明天再问、后天再问。
        still = self._still_waiting(text)
        if still is not None:
            return still
        # 「下周三我在上海出差」= 那天不在，不是一条待办（V1.421）。
        # 同样排在模型之前：模型会把它记成一条叫「在上海出差」的事务，
        # 而老板的意思是「那天别给我排事」。
        away = self._away_move(text)
        if away is not None:
            return away
        # 「改成每周二早上九点」→「看日报那条」（V1.399）。上一轮是**规则层**
        # 问的「哪一条」，这一句也只有规则层接得住：它没有时间词，模型会把它
        # 当成一次新的改期（真机里日期被挪走、周期没动，回执还说改好了）。
        # 所以这条待答必须排在模型**之前**；用不上就随 :meth:`recurring_move`
        # 清掉 —— 它只活一轮。
        if self._rule_spec_pending is not None:
            settled = self.recurring_move(text.strip(), context_ids=context_ids)
            if settled is not None:
                return settled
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

        # 停用 / 更换周期（V1.359）：**同样排在 ``plan_mutation`` 之前**。
        # 「不用每天提醒我了」会被它认成「放下」，「改成每周一早上九点」
        # 会被认成「改期」—— 两种都会把一件还活着的周期事务改成别的样子，
        # 而用户只是要换提醒节奏。判据在 :meth:`recurring_move` 里，
        # 定不到那条带规则的事务就返回 ``None``，原路不动。
        moved = self.recurring_move(stripped, context_ids=context_ids)
        if moved is not None:
            return moved
        delayed = self.snooze_move(stripped, context_ids=context_ids)
        if delayed is not None:
            return delayed
        from ..cli.parse import is_habit_statement

        if is_habit_statement(stripped):
            return ChatReply(
                ChatReplyKind.ANSWER,
                "这句更像你在说情况，我没记成任务。要记成一条就说「记一下：每天写周报」。",
                suggestions=("记一件事",),
            )
        # 「这周做了几次」（V1.364）：记录表在库里，模型看不见它。
        if self.counts_occurrences(stripped):
            return self._answer_done_count(stripped)
        # 「刚才提醒我什么」（V1.368）：送达账在 ``reminder_fired`` 里，
        # 模型看不见它 —— 让它答，它会照着「接下来有什么」编一句像样的话。
        from ..cli.parse import is_fired_question

        if is_fired_question(stripped):
            return self._answer_fired(stripped)

        # 「把今天的会都往后推半小时」（V1.445）：不涉及「哪一件」，说的是
        # 这一天排着的一批。**必须排在改动闸之前** —— plan_mutation 对这句话
        # 返回 None（它没有强指代），于是它会一路滑到「这句我拿不准要改哪一件」
        # 或者更糟：被当成在看「今天」那一屏，回一句「今天没有排进来的事务」。
        shifted = self._shift_day(stripped)
        if shifted is not None:
            return shifted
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

        # 「刚才说的那个会改到四点」（V1.374）：这句话是**改期**，可它点的
        # 那一条对不上（「那个会」不是库里任何一条的标题）。原先它会掉进下面
        # 的松指代 —— 「那个」接住上一屏唯一那条 —— 然后被当成**问进展**，
        # 回一句「明天下午三点给张总打电话聊合同，到点提醒你」。用户听到的
        # 像是「已经改好了」，四点到点什么都不会发生。
        #
        # 猜错对象比不答更糟（改期是动库），所以这里宁可问一句。
        if (
            mutation is not None
            and not mutation.has_strong_target
            and self._sounds_like_reschedule(stripped)
        ):
            return self._cannot_identify(stripped)
        # 指代优先于意图：上一轮给了 7 条，现在问「第二个」不该被当成
        # 一个新任务（`read_intent` 只会说它不是问句）—— 先试着接上下文。
        referred = self._resolve_reference(stripped, context_ids)
        if referred is not None:
            # 指代接住的这一条，如果这句话本身在说「换个时间」（V1.374），
            # 那它不是在问进展 —— 交给动手那条路。
            #
            # 真机探针：「给张总打电话聊合同改到明天四点」原先答「本来就排
            # 在明天，还是那天」：`_answer_about` 只比日子、不比钟点，于是
            # 「改到四点」被当成「没变化」。用户听到的是确认，四点不会响。
            if (
                mutation is not None
                and self._sounds_like_reschedule(stripped)
                and _shares_enough(referred.title, stripped)
            ):
                # 同一道「含糊名词」闸（V1.391）：`_run_plan` 里早就拦了，
                # 这条规则路没拦 —— 「刚才说的那个会改到四点」会真的把
                # 「打电话聊合同」挪到四点。两条路必须同一把尺子。
                if _vague_noun_conflicts(stripped, referred.title):
                    return self._cannot_identify(stripped)
                return self.mutate(stripped, context_ids=[referred.task_id])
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
        # **「提醒我 X」是记事，不是来要提醒清单**（V1.432）。真机（无模型时
        # 也成立）：「明早八点提醒我带合同」被「提醒」二字拽进提醒视图，
        # 答「接下来没有到点的提醒」—— 他交代了一件事，得到的是一句「没有」，
        # 而那件事**根本没被记下**。判据是封闭形状：说了「提醒我 / 叫我 /
        # 喊我」且**不是问法**（没有「什么 / 哪些 / 几点 / 吗」）。
        if _is_remind_instruction(text):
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

    def _timeline(self, task: Task) -> list[str]:
        """这一条**后来怎么了**（V1.401）。

        此前「进展」答的是一屏字段（意图 / 状态 / 完成标准 / 在等 / 下一步）——
        那是**现在长什么样**，不是**中间发生过什么**。老板隔一晚回来问
        「昨天那个报价单怎么样了」，要听的是「周三记下、周四挪到期、昨天
        标了一轮做完」，而不是「状态：进行中」。

        三条克制：

        * 只取**有意义**的事件：提醒响过、顺延到今天这两类每天都在发生，
          念出来就是一串噪音（与 V1.368 排除 ``RESUME`` 同一条理由）；
        * 日期一律说人话（``speak_day``），**内容里的 ISO 日期一个字都不念**
          —— 库里 ``排期：未排 → 2026-12-17`` 这种是给我看的；
        * 只有一条 ``created`` 时不念：那等于「它还在」，没有信息量。
        """
        today = self._clock.today()
        try:
            records = self._tasks.records_of(task.id)
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "【进展】这条的历史读不出来（task=%s）：%s", task.id, exc, exc_info=True
            )
            return []
        lines: list[str] = []
        for record in records:
            if record.type in _TIMELINE_SKIP:
                continue
            said = _timeline_phrase(record)
            if not said:
                continue
            when = speak_day(record.ts.date(), today)
            lines.append(f"{when} {said}")
        if len(lines) < 2:
            return []
        return lines[-4:]

    def retro(self, text: str, turns: Sequence[Any] | None = None) -> ChatReply | None:
        """是「昨天我们说到哪儿了」就给答复，否则 ``None``（V1.406）。

        做成公共方法不是为了复用那两行 —— 而是因为**三个入口都要在模型之前
        认出这句话**：Web 端点自己就认，飞书 / 终端走 Repl，Repl 在 ``plan_reply``
        之前也得认（模型会把它判成 show 或 record，判完就再也到不了这里）。
        判据只写一份，三个入口才可能答出同一句话。
        """
        if not _looks_like_retro(text):
            return None
        return self._answer_retro(turns)

    def signoff(self, text: str) -> ChatReply | None:
        """是「今天到这儿」这类收工语就给答复，否则 ``None``（V1.414）。

        与 :meth:`retro` 同一个理由做成公共方法：**三个入口都要在模型之前
        认出这句话**。判据只有一份（``_looks_like_signoff``），三个入口才
        可能答出同一句收工。
        """
        if not _looks_like_signoff(text):
            return None
        return self._answer_signoff()

    def returned(self, text: str) -> ChatReply | None:
        """是「我回来了」这类回来语就给答复，否则 ``None``（V1.417）。

        与 :meth:`retro` / :meth:`signoff` 同一个理由做成公共方法：**三个入口
        都要在模型之前认出这句话**。交给模型，它会答「欢迎回来，您今天还有
        3 件事」—— 那是复述，不是秘书开口的第一句。
        """
        if not _looks_like_return(text):
            return None
        return self._answer_return(text)

    def _answer_retro(self, turns: Sequence[Any] | None) -> ChatReply:
        """「昨天我们说到哪儿了」—— 复盘的是**对话**，不是事务（V1.406）。

        ## 为什么是流水而不是任务账本

        「说到哪儿」问的是**昨天这张嘴停在哪一句**。任务账本能答「那几件的
        状态」，但它答不出「你最后跟我说的是什么」——而人第二天接话，接的
        正是那一句。两本账本来就在（``conversation_turns``），问题只是没有
        人按天回读。

        ## 为什么 ``turns is None`` 要明说

        没接上流水和「昨天没说话」是两个结论。原路默认返回空会话、然后照
        「昨天没说话」答，就是**用一条假话盖住一个接线失误** —— 这仓里最不
        许出现的那种静默。所以缺件时把缺件说出来。

        ## 只念开头和结尾

        一天说二十轮，全念一遍没有意义；人复盘也只问「头一句」和「最后一句」。
        中间那轮只在有三轮以上时带一句（同一句话复述两遍不算信息）。
        """
        def out(body: str, items: tuple[ChatItem, ...] = ()) -> ChatReply:
            return ChatReply(
                kind=ChatReplyKind.ANSWER, text=body, route="retro", items=items
            )

        if turns is None:
            return out(
                "这条线上我没接上会话流水，说不出昨天聊了什么 —— 别把它当成"
                "「昨天没说话」。"
            )
        day = self._clock.today() - timedelta(days=1)
        day_text = day.isoformat()
        spoken = [
            t for t in turns
            if str(getattr(t, "created_at", "") or "")[:10] == day_text
        ]
        if not spoken:
            return out("昨天这条线上没说过话。")
        asks = [
            _quote_said(str(getattr(t, "text", "") or ""))
            for t in spoken
            if getattr(t, "role", "") == ROLE_USER
        ]
        said_by_me = [
            _quote_said(str(getattr(t, "text", "") or ""))
            for t in spoken
            if getattr(t, "role", "") == ROLE_BOT
        ]
        asks = [a for a in asks if a]
        said_by_me = [a for a in said_by_me if a]
        if not asks:
            # 只有我这边的记录（上游补写 / 掉了一句用户话）：不假装是他说的。
            last = said_by_me[-1] if said_by_me else ""
            body = "昨天这条线上只留下我这边的话，最后一句是「" + last + "」"
            return out(body + "。" if last else "昨天这条线上没说过话。")
        # 引文里点到的事要带上 id（V1.407）：老板下一句几乎必然是「那件现在
        # 怎么样了」。复盘不带 id，那句「那件」就落回「你说的是哪一条」——
        # 刚把名字念给他听过，转头又问一遍，是最伤人的那种忘。
        items = self._retro_items("".join(asks) + "".join(said_by_me))
        if len(asks) == 1:
            body = f"昨天只说了一轮：你说「{asks[0]}」"
            if said_by_me:
                body += f"，我回「{said_by_me[-1]}」"
            return out(body + "。", items)
        parts = [f"昨天说了 {len(asks)} 轮", f"开头你说「{asks[0]}」"]
        if len(asks) >= 3:
            # 取**倒数第二句**而不是第二句：接着说话的人记得的是「刚才那句」，
            # 一天里最早那句往往已经换了话题（真机里中间那格念的是「早上好」）。
            parts.append(f"之前还说到「{asks[-2]}」")
        tail = f"最后你说「{asks[-1]}」"
        if said_by_me:
            tail += f"，我回「{said_by_me[-1]}」"
        return out("，".join(parts) + "；" + tail + "。", items)

    def _retro_items(self, blob: str) -> tuple[ChatItem, ...]:
        """复盘引文里点到的那几件事（最多两件），带 id 交给下一轮（V1.407）。

        判据是**标题出现在引文里** —— 引文就是原话，而标题本来也是从原话里
        来的，所以这是同一个字符串的两次比较，不涉及任何猜测。命中不了就
        不硬凑：一句「那件」指错人，比让他重说一遍贵得多。
        """
        try:
            open_tasks = self._tasks.list_open()
        except Exception as exc:  # noqa: BLE001 - 读不到就当作没点名
            log.warning(
                "【_retro_items】读不到未结束的事务（%s）：%s",
                type(exc).__name__, exc, exc_info=True,
            )
            return ()
        hits = [t for t in open_tasks if (t.title or "") and t.title in blob]
        # 按**在引文里最后一次出现的先后**排（后出现的在前）：最后提到的那件
        # 才是「那件」。按库里的顺序排，问「那件」时指的可能是一小时前那件。
        hits.sort(key=lambda t: blob.rfind(t.title), reverse=True)
        return tuple(self._detail_item(t) for t in hits[:2])

    def _answer_progress_for(self, task: Task) -> ChatReply:
        view = self._restore.open_task(task.id)
        bits: list[str] = []
        if view.task.intent:
            bits.append(f"意图：{view.task.intent}")
        # V1.337：「｜形状 动作」是领域模型的字段名，用户读它得不到任何东西 ——
        # 状态本身（待办/进行中/等待中）已经把话说完了。
        bits.append(f"状态：{view.task.state.label}")
        # 先算时间线：有了逐条经历，``progress_note`` 那行就是**同一批记录
        # 拼成的长句**（还带 ``排期：未排 → 2026-12-22`` 这种内部形状），
        # 印两遍等于让用户读两遍同一件事（V1.401 由测试逮到）。
        history = self._timeline(view.task)
        if view.effective_definition_of_done:
            bits.append(f"完成标准：{view.effective_definition_of_done}")
        if view.progress_note and not history:
            kept = _drop_routine(view.progress_note)
            if kept:
                bits.append(f"进度：{self._human_stamps(kept)}")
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
        body = f"「{view.task.title}」\n" + "\n".join(bits)
        if history:
            body += "\n经历：\n" + "\n".join(f"· {line}" for line in history)
        return ChatReply(
            ChatReplyKind.ANSWER,
            body,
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
        # 「这周做了几次」排在模型之前（V1.364）：答案在记录表里，是按类型
        # 数行数；模型看不见那张表，让它答只能得到一个像样的数字。
        if self.counts_occurrences(text):
            return self._tag(self._answer_done_count(text), "occurrences")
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
        # 「张总那边有什么要跟的」先按**点名的人或事**筛一遍（V1.372）。
        # 排在 role 之后：说的是库里真有的脉络名时，那个才是他问的东西。
        mentioned = self._answer_mention(text)
        if mentioned is not None:
            return mentioned
        # 「有哪些脉络」：先点名后列举。顺序反过来会坏 ——
        # 「有哪些角色」里没有真名，_match_role 本来就返回 None，
        # 所以先查名单不影响点名的那条路。
        if any(w in text for w in _ROLE_LIST_WORDS):
            return self._tag(self._answer_roles(text), "role")
        # 「我欠谁的回话」（V1.482）：库里只记着「我在等别人」，没记「别人在等
        # 我」—— 老实说没记，别答成「没有谁在等你回话」（那是另一件事）。
        if "我欠" in text and any(w in text for w in ("回话", "回复", "回音", "答复")):
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    "库里只记着「我在等别人」的事 —— 谁在等我回话没记，这句答不了。\n"
                    "想跟一句就说「等张总回…」，我记上（那是你在等对方）。",
                    suggestions=("我在等什么", "今天该做什么"),
                ),
                "waiting",
            )
        _left_m = _DAYS_LEFT_RE.search(text)
        if _left_m is not None:
            return self._tag(self._answer_days_left(_left_m.group(0)), "days_left")
        if any(w in text for w in _WAITING_WORDS):
            return self._tag(self._answer_waiting(), "waiting")
        # 「刚才提醒我什么」必须排在「有什么提醒」**前面**（V1.368）：
        # 后者看未来，前者问已经响过的那一次。顺序反了就会被答成
        # 「接下来 14:30 有个会」—— 答非所问，而且不报错。
        from ..cli.parse import is_fired_question

        if is_fired_question(text):
            return self._tag(self._answer_fired(text), "fired")
        if any(w in text for w in _REMINDER_WORDS):
            return self._tag(self._answer_reminders(), "reminders")
        if any(w in text for w in _WHY_WORDS):
            return self._tag(self._answer_why(text), "why")
        if _is_review_ask(text):
            # 必须排在 ``_PROGRESS_WORDS`` **之前**：「这周怎么样」里的
            # 「怎么样」在进展那张表上，于是它被问答「你说的是哪一条」——
            # 问一周的总结，被当成问某一条的进展（V1.378 实测）。
            return self._tag(self._answer_review(), "review")
        if any(w in text for w in _PROGRESS_WORDS):
            return self._tag(self._answer_progress(text), "progress")
        # 「周末 / 下周末有什么安排」（V1.487）：排在「下周」之前 —— 不排，
        # 「下周末呢」会被「下周」抢去答整周。
        _weekend = self._answer_weekend(text)
        if _weekend is not None:
            return self._tag(_weekend, "weekend")
        _weekday_named = (
            re.search(r"(?:周|星期|礼拜)[一二三四五六日天]", text) is not None
        )
        if (
            any(w in text for w in _NEXT_WEEK_WORDS)
            and any(w in text for w in _NEXT_WEEK_ASKS)
            and not _weekday_named
        ):
            return self._tag(self._answer_week(next_week=True), "next_week")
        # 「最近三天有什么安排」「接下来一周有什么」（V1.480）：问的是未来
        # 一段日子 —— 落进今天视图（「今天就一件…」）看着像答对了。
        _span_m = _PLAN_SPAN_RE.search(text)
        if (
            _span_m is not None
            and _cn_num(_span_m.group(1)) > 0
            and not any(w in text for w in _DONE_WORDS + _DID_WORDS)
            and any(a in text for a in _TOMORROW_ASKS)
        ):
            _amount = _cn_num(_span_m.group(1))
            _unit = _span_m.group(2).lstrip("个")
            _days = _amount * {"天": 1, "周": 7, "月": 30}[_unit]
            _today = self._clock.today()
            return self._tag(
                self._answer_span(
                    _today,
                    _today + timedelta(days=_days - 1),
                    f"接下来 {_amount} {_unit}",
                ),
                "span",
            )
        # 「这周五有什么」（V1.491）：句子里点了具体某一天，`这周` 不能把它抢去
        # 答整周 —— 交给下面的 `_answer_named_day`。
        if any(w in text for w in _WEEK_WORDS) and not _weekday_named:
            # 「这周我做了什么」问的是**做完的**（V1.373）。不先接这一句，
            # 它会被 week 视图答成一串还没做的事 —— 问过去答未来。
            if any(w in text for w in _DID_WORDS):
                window = self._time_window(text)
                if window is not None:
                    return self._tag(self._answer_closed(text, *window), "closed")
            return self._tag(self._answer_week(), "week")
        if any(w in text for w in _TOMORROW_WORDS) and any(
            a in text for a in _TOMORROW_ASKS
        ):
            # 在 today 之前判（V1.393）：「明天有什么安排」的「安排」会被
            # ``_TODAY_WORDS`` 抢走，问明天答今天。
            return self._tag(
                self._answer_on_day(
                    self._clock.today() + timedelta(days=1),
                    self._part_of(text),
                ),
                "tomorrow",
            )
        # 「后天呢」「周四呢」「12 月 18 号有什么」—— 句子里点了具体日子，
        # 就该答那一天（V1.398）。此前「后天呢」落到 all 视图：把别的五件
        # 一起念了出来，**问一天答一库**，而屏幕上看不出答错了。
        if not any(w in text for w in _RESCHEDULE_WORDS) and any(
            a in text for a in _TOMORROW_ASKS
        ):
            named = self._answer_named_day(text)
            if named is not None:
                return self._tag(named, "day")
        # 「帮我看看下午」（V1.491）：没写「今天」，问的就是今天那半天。
        if _LOOK_AT_PART_RE.search(text):
            _p = self._part_of(text)
            if _p:
                return self._tag(
                    self._answer_on_day(self._clock.today(), _p), "today"
                )
        if any(w in text for w in _TODAY_WORDS):
            # 「今天下午有什么」（V1.488）：说了半天就只答那半天 —— 此前落
            # `_answer_today`，把上午 10:00 的会也说成「今天下午」的。
            _part = self._part_of(text)
            if _part:
                return self._tag(
                    self._answer_on_day(self._clock.today(), _part), "today"
                )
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
            log.warning("模型选路失败，交给规则链", exc_info=True)
            return None
        allowed = {name for name, _ in _VIEWS}
        return picked if picked in allowed else None

    def _dispatch_route(self, name: str, text: str) -> ChatReply | None:
        """按名字渲染一个视图。**满足不了就返回 ``None``**，不硬来。"""
        # 句子里点了具体某一天（后天 / 周四 / 12 月 18 号）就答那一天，
        # 哪怕模型把它判成了 all / tomorrow（V1.398）。真机「后天呢」被
        # 判成 all，于是把另外五件也念了一遍 —— 模型选对了「要看清单」，
        # 错的是「哪一天」，而那一天在句子里写得明明白白。
        if name in ("today", "tomorrow", "all"):
            named = self._answer_named_day(text)
            if named is not None:
                return self._tag(named, "day")
        if name == "today":
            return self._tag(self._answer_today(), "today")
        if name == "tomorrow":
            return self._tag(
                self._answer_on_day(
                    self._clock.today() + timedelta(days=1),
                    self._part_of(text),
                ),
                "tomorrow",
            )
        if name == "week":
            if _is_review_ask(text):
                # 模型可能把「总结一下这周」也判成 week（都跟这一周有关）。
                # 判成 week 也没关系 —— 问总结就答总结，不答清单。
                return self._tag(self._answer_review(), "review")
            return self._tag(self._answer_week(), "week")
        if name == "next_week":
            return self._tag(self._answer_week(next_week=True), "next_week")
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
        if name == "done_this_week":
            # 「这周我做了什么」（V1.373）。此前闭集里**只有**「上周做完的」
            # 这一格，于是模型面对这句只能选它，答出「上周没有已结束的事务」
            # —— 方向整个反了。闭集缺一格不是模型的错。
            return self._tag(self._answer_closed_week(), "closed")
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
    def _record(
        self,
        text: str,
        also: Sequence[str] = (),
        *,
        kind: TaskKind | None = None,
    ) -> ChatReply:
        """记一件事。``also`` 是**同一句话里的另外几件**（V1.352）。

        ``kind`` 由调用方指定形状（V1.441）：给定时**不再问模型**。这条口子
        只给「这句话本身已经说明了它是什么」的情形用 —— 比如「等他们回话」
        就是我们刚刚认出来的等候，没必要再让模型猜一遍，猜反了会落成待办。
        """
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
        if kind is None:
            kind = TaskKind(self._llm.classify(text, []).kind)
        else:
            kind = TaskKind(kind)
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
        if captured.duplicate:
            # 老板把同一句话说两遍是常事（没听清、怕漏、手滑）。**不新建**，
            # 也不装成刚记下 —— 让他知道「这条已经在册上」，才敢不再说一遍。
            #
            # **但「另一件」不能跟着一起被吞**（V1.390）：真机（金标评测）
            # 「明天上午十点跟张总对预算，下午三点把材料发给财务」，第一段
            # 早就在册上，于是整句回了「这条已经在册上了」—— 那半句「把材料
            # 发给财务」从来没被记过，而回执读起来像都记好了。去重只看第一段，
            # 所以有 ``also`` 时必须继续往下走。
            if also:
                return self._record_more(
                    text, captured, kind, role_ids, also, first_is_old=True
                )
            return self._maybe_voice(
                ChatReply(
                    ChatReplyKind.RECORDED,
                    self._already_had(task, captured),
                    items=(self._detail_item(task),),
                    suggestions=(_follow_up_sentence(task.title), "今天该做什么"),
                    task_id=task.id,
                    facts=self._record_facts(task, captured, scheduled, reminder)
                    # 「这一格之前就记过」写进事实表（V1.412 真机）：模型
                    # 改写措辞时会顺手说「已经在册上了」—— 真记过的（这条
                    # 路）该说，新记的不许说。自检靠这一格分辨。
                    + (("在册上", "之前就记过"),),
                ),
                asked=self._already_had(task, captured),
            )
        if also:
            return self._record_more(
                text, captured, kind, role_ids, also
            )
        # V1.336：回执原先是
        #   ``已记下 —— 形状 动作，角色 工作，排到 2026-12-18。id bfac9ce1``
        # V1.338：这一句话搬进 ``services/receipt.py`` —— 飞书那条路
        # （``Repl._create``）是**第二份实现**，它一直在念「形状 / 状态 /
        # id= / /contact」这些用户用不上的东西。一句话只该有一份实现。
        clash = same_slot(self._tasks, task, captured.due or captured.reminder)
        text = receipt_line(
            title=task.title or text.strip(),
            today=self._clock.today(),
            role_names="、".join(self._role_names(task)),
            waiting_on=captured.waiting_on,
            scheduled=scheduled,
            due=captured.due,
            reminder=reminder,
            recurring=getattr(captured, "recurring", None),
            clash_title=(clash.title or "") if clash is not None else "",
        )
        if scheduled is not None:
            away_note = self._away_on(scheduled)
            if away_note is not None:
                text += f"\n那天你在「{away_note}」，要不要换个日子？"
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
                    task, captured, scheduled, reminder, clash
                ),
            ),
            # **记事是发生最多的一句话**（V1.343）。原先这一句没接 voice，
            # 于是用户最常看到的那条回执一直是模板腔：「已记下：… —— 工作，
            # 排到 12 月 18 日。」而事实（标题 / 脉络 / 哪天 / 几点提醒）
            # 一个字都不能由模型改 —— 它只负责把这几样说顺。
            asked=text,
        )

    # -- 具体回答 ------------------------------------------------------------ #
    def _already_had(self, task, captured) -> str:
        """「这条已经在册上了」（V1.383）—— 措辞只有一份，在 receipt 里。"""
        return already_had_line(
            title=task.title or "",
            today=self._clock.today(),
            scheduled=captured.scheduled,
            reminder=captured.reminder,
            waiting_on=captured.waiting_on,
        )

    def _record_more(
        self,
        text: str,
        first,
        kind: TaskKind,
        role_ids: Sequence[str],
        also: Sequence[str],
        *,
        first_is_old: bool = False,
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
        missed: list[str] = []
        for piece in also:
            if is_deadline_only(piece):
                # 「后天下午三点把材料发给财务，**周五前必须给到**」—— 后半句
                # 不是第二件事，是前半句的交期（V1.412）。模型把它拆成两段，
                # 于是库里长出一条叫「周五前必须给到」的事务：清单上多一行
                # 读不懂的话，而真正的交期反而没落到那一条上。
                # 所以这里不只**不建**这一条，还要把它落成第一件的截止 ——
                # 只是不建的话，那句「周五前」就整段丢了（真机回执：
                # 「排在后天，没设截止」）。
                carried = self._carry_deadline(first.task, piece)
                if carried is not None:
                    # 交期刚落上，事实表里还没有这一格 —— 不回写的话回执只
                    # 会说「到点提醒你」，他专门交代的「周五前」一个字没回。
                    first = replace(first, due=carried)
                continue
            try:
                one = capture_task(
                        piece,
                        kind=kind,
                        resolve_roles=lambda: list(role_ids),
                        tasks=self._tasks,
                        clock=self._clock,
                        llm=self._llm,
                        lock=self._lock if self._lock is not None else _NULL_LOCK,
                        default_day=base_day,
                    )
            except Exception:  # noqa: BLE001 —— 第二件记不上，不能连累第一件
                # 但**要说出来**（V1.394）：静默少记一件、回执照旧写「记下了
                # 2 件」，用户第二天才发现少一条 —— 那正是「静默处理」最贵的
                # 形状。这里既 log 也在回执里点名。
                log.warning("「%s」这半句没记上", piece, exc_info=True)
                missed.append(piece)
                continue
            if one.duplicate:
                # 这半句已经在册上（V1.383）：列出来会让他以为记了两条。
                continue
            captures.append(one)
        # 交期可能在循环里才落到第一件上（``_carry_deadline`` 那条路）。
        # ``captures`` 是这个循环**开始前**建好的，不回写第一格的话，
        # 回执与事实表读到的还是「没有交期」的那一份 —— 库里明明有（真机）。
        captures[0] = first
        today = self._clock.today()
        lines, facts = [], []
        for index, one in enumerate(captures, 1):
            when = self._when_words(one, today)
            line = _day_then_title(when, one.task.title)
            # 第一段本来就在册上时要说出来（V1.390）：不说的话「记下了 2 件」
            # 会让他以为那件又记了一遍。
            if first_is_old and index == 1:
                line += "（本来就在册上）"
            lines.append(line)
            facts.append((f"第 {index} 件", f"{one.task.title}｜{when}"))
        roles = "、".join(self._role_names(captures[0].task))
        if roles:
            facts.append(("归到", roles))
        if missed:
            # 回执里点名那几段没记上的 —— 「记下了 1 件」而不说另一段丢了，
            # 用户会以为那句他本来就没交代。
            facts.append(("没记上", "、".join(missed)))
        head = f"记下了 {len(captures)} 件："
        tail = (
            "\n另外这半句我没记上：" + "、".join(missed) + " —— 你再说一遍，我重记。"
            if missed
            else ""
        )
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.RECORDED,
                head + "\n" + "\n".join(lines) + tail,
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

    def _carry_deadline(self, task: Task, phrase: str) -> datetime | None:
        """把那半句交期落到**这一件**上（V1.412）。

        「周五前必须给到」不带钟点，落到那天 23:59（与记事时的规矩一致，
        见 `capture._DEADLINE_CLOCK`）：这一天之内的占位，念的时候说「周五前」。
        解析不出日子就记一笔日志 —— 这一句里的交期确实丢了，别装成落上了。

        返回落上的那个时刻（没落上就是 ``None``）：调用方要拿它**改写回执的
        事实表**。此前这里只写库不回话，于是库里明明有交期，回执却只说
        「到点提醒你」，自检也查不出 —— 那一格从来没进过事实表（V1.412 真机）。
        """
        from ..cli.parse import parse_date_expr

        today = self._clock.today()
        day = parse_date_expr(phrase, today)
        if day is None:
            log.warning("「%s」认不出是哪天，交期没落上（%s）", phrase, task.title)
            return None
        when = deadline_moment(day)
        existing = getattr(task, "due_time", None)
        if existing is not None and existing.date() == day:
            return existing
        self._tasks.set_due_time(task.id, when)
        return when

    def _when_words(self, captured, today: date) -> str:
        """一条事务「什么时候」的人话：``明天 15:00 提醒`` / ``周三前得完``。

        钟点和交期是两格，两个都有时都要说（V1.412）：「后天 15:00 提醒」只
        回答了**什么时候叫他**，他问的是「什么时候得办完」—— 那一格就在
        后面，说出来才对得上「周五前必须给到」那半句。
        """
        day = captured.scheduled or (
            captured.reminder.date() if captured.reminder is not None else None
        )
        words = speak_day(day, today) if day is not None else "还没排期"
        due = captured.due
        if getattr(captured, "recurring", None):
            return f"{captured.recurring} 提醒"
        if captured.reminder is not None:
            said = f"{words} {captured.reminder:%H:%M} 提醒"
            if due is not None:
                said += f"，{speak_day(due.date(), today)}前得完"
            return said
        if due is not None:
            return f"{words} {due:%H:%M} 截止"
        return words

    def _record_facts(
        self, task: Task, captured, scheduled, reminder, clash=None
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
            # 只说了日子没说钟点的交期，钟点是 ``23:59`` 这个占位（V1.403）：
            # 念出来用户会以为他定了一个精确到分钟的截止，而他说的是「周五前」。
            due_words = self._day_words(captured.due.date())
            if captured.due.hour == 23 and captured.due.minute == 59:
                due_words += "前得完"
            else:
                due_words = self._stamp(captured.due) + " 前"
            facts.append(("截止", due_words))
        if captured.recurring:
            # 重复提醒（V1.358）：说「每天 08:00」，不说「明天 08:00」——
            # 后者会让模型把它说成一次性的，用户第二天等不到就会觉得坏了。
            facts.append(("提醒", captured.recurring))
        elif reminder is not None:
            facts.append(("提醒", self._stamp(reminder)))
        else:
            # 明写「没有提醒」：不写的话模型会顺着「排到明天」补一句
            # 「到点提醒你」—— 这条在 V1.344 实测里真的发生过。
            facts.append(("提醒", _NO_REMINDER))
        if captured.waiting_on is not None:
            facts.append(("在等", str(captured.waiting_on)))
        # 那一刻你已经有别的事了（V1.392）：秘书会顺口说一句，工具不会。
        # 判据在 ``capture.same_slot`` —— 模板回执那条路也要说，所以只有一份。
        if clash is None:
            clash = same_slot(
                self._tasks, task, captured.due or captured.reminder
            )
        if clash is not None:
            facts.append(("同刻还有", f"「{clash.title}」"))
        # 那天他不在（V1.421）：不拦着记事（事情该记还得记），但要说出来 ——
        # 否则「下周三 10:00 跟张总对预算」会安静地落进一个他在上海的日子。
        if scheduled is not None:
            away_note = self._away_on(scheduled)
            if away_note is not None:
                facts.append(("那天你不在", away_note))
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

    def _clash_buckets(self, tasks) -> list[tuple[str, list[str]]]:
        """同刻压着两件以上的格子（V1.397）。只认**有钟点**的。"""
        buckets: dict[str, list[str]] = {}
        for task in tasks:
            when = task.due_time or task.reminder_time
            if when is None:
                continue
            buckets.setdefault(f"{when:%H:%M}", []).append(task.title)
        return [(slot, titles) for slot, titles in sorted(buckets.items()) if len(titles) > 1]

    def _clash_line(self, tasks) -> str:
        """同一天里撞在同一刻的，顺口说一句（V1.397 真机）。

        探针里「明天上午有什么」答的是「明天有 2 件：09:00 项目评审会、
        10:00 跟张总对预算」—— 事实没错，可 10:00 那一格**压着两件**，
        回复一个字没提。秘书会顺口说「十点那会儿你撞上了」，列表机不会：
        它只负责把库里的行摆出来，撞不撞是用户自己的事。

        只认**有钟点**的（只排了日子的那种，撞不上）；同刻两件以上才说。
        """
        clashes = self._clash_buckets(tasks)
        if not clashes:
            return ""
        return "；".join(
            f"{slot} 那会儿撞了 {len(titles)} 件：{'、'.join(titles)}"
            for slot, titles in clashes
        ) + "。"

    def _clash_facts(self, tasks) -> tuple[tuple[str, str], ...]:
        """撞车进事实表，措辞那层才不会把它说丢（V1.397）。

        只加在正文里不够：``_maybe_voice`` 拿事实表当唯一原料，表里没有
        「同刻还有」，模型就没有理由提这件事 —— 而它提不提，用户看到的差别
        就是「秘书」和「清单」。SPEAK_SYSTEM 第 13 条正是读这一格。
        """
        clashes = self._clash_buckets(tasks)
        if not clashes:
            return ()
        return (
            (
                "同刻还有",
                "；".join(f"{slot} 还有{'、'.join(titles)}" for slot, titles in clashes),
            ),
        )

    @staticmethod
    def _part_of(text: str) -> str:
        """这句话指的是哪一段（上午/下午/晚上），没说就空串。

        **一处判据**（V1.398）：`_answer_free` 与 `_answer_on_day` 两处都要用，
        各写一份就会出现「问下午答全天」——那个 bug 不抛异常，只是答错。
        """
        if "上午" in text or "早上" in text:
            return "上午"
        if "下午" in text:
            return "下午"
        if "晚上" in text:
            return "晚上"
        return ""

    @staticmethod
    def _in_part(hour: int, part: str) -> bool:
        if part == "上午":
            return hour < 12
        if part == "下午":
            return 12 <= hour < 18
        if part == "晚上":
            return hour >= 18
        return True

    def _set_done_standard(
        self, text: str, context_ids: Sequence[str] = ()
    ) -> ChatReply | None:
        """「这件事我想做到财务签收为止」= 设完成标准（V1.402）。

        真机里这句话被当成**改状态**反问了一句（「您是想改成等财务签收的
        状态，还是…」），它既没落库也没回答 —— 而用户要的是「这件事算完」
        的定义，这是秘书最该记住的一句话之一（``effective_definition_of_done``
        会出现在之后每一次「到哪一步了」里）。

        排在模型之前：模型只会把它说成一件事（记一条叫「做到财务签收为止」
        的待办），而「做到什么程度算完」和「要做哪件事」是两回事。

        三条闸：①含「做到…为止 / 算完」这类收尾词；②不是问句；③认得出
        是哪一条（标题里提到，或上一屏只有一条）。
        """
        if not self._looks_like_standard(text):
            return None
        # 定位用**标准之前那半句**（V1.403 真机）：整句
        # 「把报价单发给财务我想做到财务签收为止」比任何标题都长，
        # `_resolve_task` 认不出来，于是回落给模型 —— 模型新建了一条
        # 「把报价单发给财务并跟到签收」，而用户以为改的是原来那条。
        target = self._resolve_task(_standard_head(text)) or self._resolve_task(text)
        if target is None and len(context_ids) == 1:
            target = self._tasks.get(context_ids[0]) if context_ids else None
            if target is not None and not target.is_open:
                target = None
        if target is None:
            return None
        standard = _standard_from(text)
        if not standard:
            return None
        previous = self._restore.open_task(target.id).effective_definition_of_done
        lock = self._lock if self._lock is not None else _NULL_LOCK
        try:
            with lock:
                after = self._tasks.set_definition_of_done(target.id, standard)
        except Exception as exc:  # noqa: BLE001 —— 写库失败必须说出来
            log.warning(
                "【完成标准】没改成功（task=%s）：%s", target.id, exc, exc_info=True
            )
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"「{target.title}」的完成标准没改成：{type(exc).__name__}。",
            )
        line = f"「{after.title}」算完的标准记下了：做到「{standard}」才算完。"
        if previous and previous != standard:
            line += f"（原来是「{previous}」）"
        return ChatReply(
            ChatReplyKind.RECORDED,
            line,
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _away_on(self, day) -> str | None:
        """那天他在不在（V1.421）。读不出来就说「不知道」，不假称空着。"""
        away = self._away
        if away is None:
            return None
        try:
            hit = away.on(day)
        except Exception as exc:  # noqa: BLE001 —— 读失败要留痕，但不改答案形状
            log.warning("【不在】读不出来（%s）：%s", day, exc, exc_info=True)
            return None
        return None if hit is None else hit.note

    def _away_phrase(self, aways: Sequence, today) -> str:
        """把「哪几天不在」说成一句（V1.424）：连着的同一件事合成一段。

        一天一行那五天出差就会念成「周三「北京出差」、周四「北京出差」…」，
        听着像五趟差 —— 而他说的是一趟。
        """
        parts: list[str] = []
        run_start = None
        run_note = ""
        prev = None
        for item in aways:
            if run_start is not None and item.day == prev + timedelta(days=1) and item.note == run_note:
                prev = item.day
                continue
            if run_start is not None:
                parts.append(self._away_one(run_start, prev, run_note, today))
            run_start, run_note, prev = item.day, item.note, item.day
        if run_start is not None and prev is not None:
            parts.append(self._away_one(run_start, prev, run_note, today))
        return "、".join(parts)

    @staticmethod
    def _away_one(start, end, note: str, today) -> str:
        return f"{_span_words(start, end, today)}「{note}」"

    def _away_between(self, start, end) -> list:
        """这一段时间里他哪几天不在（V1.422）。读不出来就当没有，不编。"""
        away = self._away
        if away is None:
            return []
        try:
            return list(away.between(start, end))
        except Exception as exc:  # noqa: BLE001 —— 读失败留痕，答案形状不变
            log.warning("【不在】这一周读不出来：%s", exc, exc_info=True)
            return []

    def _away_move(self, text: str) -> ChatReply | None:
        """「下周三我在上海出差」= 那天不在；「下周三不出差了」= 撤掉（V1.421）。

        为什么要一道闸：这句话此前被记成**一条待办**（「在上海出差」），
        于是那天屏上凭空多一件、「有空吗」答成「排着 1 件」、到了那天还
        开始算逾期 —— 三层症状，一层比一层难发现。

        撤掉那一半同样要有：「不」紧挨着说法时不是「不在」，是「不用记了」。
        没有这道闸，改口会被读成又出一次差，而那几天从此再也排不进事。
        """
        if self._away is None:
            return None
        today = self._clock.today()
        # 一段日子先认（V1.424）：「下周三到周五」不是下周三那一天。
        cleared_span = _parse_away_clear_span(text, today)
        if cleared_span is not None:
            days, note = cleared_span
            lock = self._lock if self._lock is not None else _NULL_LOCK
            gone = 0
            try:
                with lock:
                    for day in days:
                        gone += 1 if self._away.clear(day) else 0
            except Exception as exc:  # noqa: BLE001 —— 撤不掉必须说出来
                log.warning("【不在】这一段没撤掉：%s", exc, exc_info=True)
                return ChatReply(
                    ChatReplyKind.CANNOT,
                    f"这几天的「{note}」没撤掉：{type(exc).__name__}。",
                )
            if not gone:
                return None
            return ChatReply(
                ChatReplyKind.RECORDED,
                f"记下了：{_span_words(days[0], days[-1], today)}"
                f"（{len(days)} 天）不算你不在，照常排事。",
            )
        cleared = _parse_away_clear(text, today)
        if cleared is not None:
            day, note = cleared
            try:
                lock = self._lock if self._lock is not None else _NULL_LOCK
                with lock:
                    gone = self._away.clear(day)
            except Exception as exc:  # noqa: BLE001 —— 撤不掉必须说出来
                log.warning("【不在】没撤掉（%s）：%s", day, exc, exc_info=True)
                return ChatReply(
                    ChatReplyKind.CANNOT,
                    f"{speak_day(day, today)}的「{note}」没撤掉："
                    f"{type(exc).__name__}。",
                )
            if not gone:
                return None
            return ChatReply(
                ChatReplyKind.RECORDED,
                f"记下了：{speak_day(day, today)}不算你不在，那天照常排事。",
            )
        parsed = parse_away(text, today)
        # 整段先说（V1.426）：「下周我休假」「下个月我休假」单日解不出来
        # （parse_away 需要具体哪天），此前就掉进记事、被记成一条没排期的
        # 待办；这里先吃这两种说法，整段的界在回执里明写。
        broad = _parse_away_broad(text, today)
        if broad is not None:
            return self._away_mark_span(broad[0], broad[1], today, text=text)
        if parsed is None:
            return None
        # 一段日子先看（V1.424）：「下周三到周五」的**单日**解也解得出来
        # （解成下周三），所以必须排在单日之前，否则三天被记成一天。
        span = _parse_away_span(text, today)
        if span is not None:
            return self._away_mark_span(span[0], span[1], today, text=text)
        day, note = parsed
        try:
            lock = self._lock if self._lock is not None else _NULL_LOCK
            with lock:
                self._away.mark(day, note)
        except Exception as exc:  # noqa: BLE001 —— 记不上必须说出来
            log.warning("【不在】没记上（%s）：%s", day, exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"{speak_day(day, today)}「{note}」没记上：{type(exc).__name__}。",
            )
        # 那天已经排了事（V1.423）：「记下你不在」之后必须说清**那天有东西**
        # —— 否则他整句话的重点（那天本来排着两件事）一个字都没被听到，
        # 到了那天才发现两件事撞在出差日上。
        on_day: list[Task] = []
        try:
            on_day = [t for t in self._repo.list_open() if t.scheduled_for == day]
        except Exception as exc:  # noqa: BLE001 —— 查不动就说查不动，别猜「没有」
            log.warning("【不在】那天有没有排事查不出来（%s）：%s", day, exc, exc_info=True)
        body = f"记下了：{speak_day(day, today)}你在「{note}」，那天我不给你排事。"
        ask = _do_it_tail(text)
        if ask is not None:
            # 「明天出差，帮我把行程理一下」（V1.455）：日子记下了，但另
            # 半句是要动手的事 —— 不说这一句，他会以为行程已经被我理过。
            body += f"\n「{ask}」这种事我做不了，得你自己来；日子我记住了。"
        if on_day:
            names = "、".join(f"「{t.title}」" for t in on_day[:3])
            more = f"等 {len(on_day)} 件" if len(on_day) > 3 else ""
            body += (
                f"\n可那天已经排着{names}{more} —— 要不要我挪开？"
                "说一句「把 X 挪到周四」这样的就行。"
            )
        return ChatReply(
            ChatReplyKind.RECORDED,
            body,
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _away_mark_span(
        self, days: list, note: str, today, *, text: str = ""
    ) -> ChatReply:
        """一段时间都不在（V1.424）：一天一行写下去，已有的排期一次报清。"""
        lock = self._lock if self._lock is not None else _NULL_LOCK
        try:
            with lock:
                for day in days:
                    self._away.mark(day, note)
        except Exception as exc:  # noqa: BLE001 —— 记不上必须说出来
            log.warning("【不在】这一段没记上：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"这段「{note}」没记上：{type(exc).__name__}。",
            )
        clash: list[Task] = []
        try:
            clash = [t for t in self._repo.list_open() if t.scheduled_for in set(days)]
        except Exception as exc:  # noqa: BLE001 —— 查不动就说查不动，别猜「没有」
            log.warning("【不在】这几天有没有排事查不出来：%s", exc, exc_info=True)
        span = _span_words(days[0], days[-1], today)
        body = (
            f"记下了：{span}（{len(days)} 天）你在「{note}」，"
            "这几天我不给你排事。"
        )
        ask = _do_it_tail(text)
        if ask is not None:
            body += f"\n「{ask}」这种事我做不了，得你自己来；日子我记住了。"
        if clash:
            names = "、".join(f"「{t.title}」" for t in clash[:3])
            more = f"等 {len(clash)} 件" if len(clash) > 3 else ""
            body += (
                f"\n可这几天已经排着{names}{more} —— 要不要我挪开？"
                "说一句「把 X 挪到某一日」这样的就行。"
            )
        return ChatReply(
            ChatReplyKind.RECORDED,
            body,
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _note_progress(
        self, text: str, context_ids: Sequence[str] = ()
    ) -> ChatReply | None:
        """「报价单那事做到一半了」= 记进展（V1.420）。

        真机里这句话被答成一句反问（「你是想让我记下来，还是想查它现在的
        进展？」）—— 一句话里事和进展都说了，没有歧义，反问等于没听见。
        秘书该做的是**记在案**：往后「报价单到哪一步了」就有东西可答。

        三条闸，缺一条就 ``None``（让它掉回记事/查询/澄清洗三选一）：
        ①句尾是进展说法（``mutate.plan_progress`` 的封闭集）；
        ②认得出是哪一条（标题里的词）；
        ③那条还活着。

        认不出是哪一条时**不猜**，也**不退到「上一屏只有一条」**：把进展
        记到别的事上比没记更糟 —— 那条事会带着别人的进度前进，而回执
        念的还是它自己的名字。
        """
        plan = plan_progress(text)
        if plan is None:
            return None
        # **只按名字找，不拿「上一屏只有一条」去凑**（V1.420 真机）。
        # 第一版在这里退到「上一屏只有一条就用它」，真机立刻撞出来：
        # 上一屏只有「把报价单发给财务」，而他说的是「报销那事做到一半了」
        # —— 进展被记到了报价单上，回执还理直气壮念了那条的名字。
        # 名字说不上的进展，宁可问一句，也不能挂到别人的账上。
        target = self._resolve_task(plan.keywords) if plan.keywords else None
        if target is None:
            return ChatReply(
                ChatReplyKind.CLARIFY,
                f"「{plan.keywords}」我没对上号 —— 手上没有叫这个名字的。"
                f"是哪一条？说个全名，我把「{plan.content}」记到那条上。",
            )
        lock = self._lock if self._lock is not None else _NULL_LOCK
        try:
            with lock:
                after = self._tasks.note(target.id, plan.content)
        except Exception as exc:  # noqa: BLE001 —— 写不进去必须说出来
            log.warning(
                "【进展】没记上（task=%s）：%s", target.id, exc, exc_info=True
            )
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"「{target.title}」的进展没记上：{type(exc).__name__}。",
            )
        return ChatReply(
            ChatReplyKind.RECORDED,
            f"记下了：「{after.title}」—— {plan.content}。",
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _looks_like_standard(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return False
        if stripped.endswith(("？", "?", "吗", "呢")):
            return False
        return any(w in stripped for w in _STANDARD_TAILS)

    def _is_standing_note(self, text: str) -> bool:
        """这句是不是在**交代规矩**（V1.399）。

        三条闸，收得紧：①必须是陈述（问句不是交代）；②不能带周期提醒词
        （「以后每天三点提醒我」是提醒，不是规矩）；③必须以引导词开头。
        第三闸刻意不用「包含」——「记一下：明天十点跟张总对预算」里也有
        「记一下」，那是记事，包含匹配会把它存成一条规矩（静默改错人）。
        """
        stripped = text.strip()
        if not stripped:
            return False
        if stripped.endswith("？") or stripped.endswith("?") or stripped.endswith("呢"):
            return False
        if any(w in stripped for w in _STANDING_NOT):
            return False
        return any(stripped.startswith(w) for w in _STANDING_LEADS)

    def _rule_kind(self, content: str) -> str:
        """这条规矩算「约定」还是「偏好」。

        判据只有一组词，**不猜**：分不清就按约定（约定进的是「怎么办事」，
        比偏好更接近交代规矩的本意）。
        """
        if any(w in content for w in ("优先", "先看", "先做", "最要紧", "最重要")):
            return "偏好"
        if any(w in content for w in ("别", "不要", "不许", "少发", "少写")):
            return "偏好"
        return "约定"

    def _remember(self, text: str) -> ChatReply:
        """记住一条规矩（V1.399）。

        存的是**原话**（去掉引导词之后），不重写成「机器句子」：规矩是他
        说的，改一遍就可能是另一件事，而这条会进每一轮的提示 —— 改错的
        代价不是一次回答，是往后每一句都歪。
        """
        if self._memory is None:
            return ChatReply(
                ChatReplyKind.CANNOT,
                "这条我记不下来：这一路的记忆没接上。",
                suggestions=("今天该做什么",),
            )
        content = text.strip()
        for lead in _STANDING_LEADS:
            if content.startswith(lead):
                content = content[len(lead):]
                break
        content = content.strip("，。：、,.: 　")
        if not content:
            return self._clarify(text)
        try:
            existing = [
                entry for entry in self._memory.list_all()
                if entry.kind in _RULE_KINDS and entry.content.strip() == content
            ]
            if existing:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    f"这条早就记着了：{content}。",
                    suggestions=("你记住了什么",),
                )
            entry = self._memory.add(content, kind=self._rule_kind(content),
                                     source_ref="chat")
        except Exception as exc:  # noqa: BLE001 —— 记不上就说记不上
            log.warning("【记规矩】写不进去：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"这条没记上（{type(exc).__name__}），再试一次或者换个说法。",
                suggestions=("今天该做什么",),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"记下了：{entry.content}。往后记事和安排我照这个来。",
            suggestions=("你记住了什么",),
        )

    def _rules(self) -> list:
        """他定过的规矩，**老的在前**（V1.399）。

        顺序不是装饰：列举与删除共用这份列表，而序号要靠它。``list_all``
        给的是最新在前 —— 直接拿来编号，新记一条就会把「第 2 条」挤到后面，
        用户照着刚才的序号说「忘掉第 2 条」，删掉的是别人那条，且不报错。

        次序**只来自**库里的那份排序（插入序，老的在前）：不再按
        ``(created_at, id)`` 重排 —— 同一秒里说了两条（真机连说两句、
        测试里时钟冻住）created_at 完全相同，id 是 uuid，谁先谁后随机，
        序号就跟着飘（V1.399 被 ``test_forgetting_uses_the_same_numbering``
        抓到：列第 1 条是报价单，删掉的却是张总那条）。
        """
        if self._memory is None:
            return []
        try:
            entries = [
                entry for entry in self._memory.list_oldest_first()
                if entry.kind in _RULE_KINDS
            ]
        except Exception as exc:  # noqa: BLE001
            log.warning("【记规矩】读不出来：%s", exc, exc_info=True)
            return []
        return entries

    def _answer_remembered(self) -> ChatReply:
        """「你记住了什么」（V1.399）。**一份计算**：列与删都走 :meth:`_rules`。"""
        entries = self._rules()
        if not entries:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "还没定过规矩。说一句「以后…」我就记下来，比如「以后报价单一律发给财务」。",
                suggestions=("今天该做什么",),
            )
        lines = [
            f"{index}. {entry.content}" for index, entry in enumerate(entries, start=1)
        ]
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"你定过的规矩（{len(entries)} 条）：\n" + "\n".join(lines),
            suggestions=("今天该做什么",),
        )

    def _forget_note(self, text: str) -> ChatReply | None:
        """「忘掉第 2 条」（V1.399）。

        序号必须是**同一份计算**：与 :meth:`_answer_remembered` 共用
        :meth:`_rules`。两处各算一次，症状是照着序号说过去、删掉的是别人那条，
        而且不报错（V1.243 的老坑，同一类）。
        """
        m = re.search(r"第\s*(\d+)\s*条", text)
        if m is None:
            return None
        # 「忘掉第 2 条**事务**」说的是事务，不是规矩。两种序号都在用，
        # 短语里带这些词就交回下游（那里有自己的两段确认）。
        if any(w in text for w in ("事务", "事项", "任务", "脉络", "角色")):
            return None
        if not any(w in text for w in ("忘", "删掉", "去掉", "不要了", "撤销")):
            return None
        entries = self._rules()
        index = int(m.group(1))
        if not entries or index < 1 or index > len(entries):
            return ChatReply(
                ChatReplyKind.CLARIFY,
                "没有这一条。说「你记住了什么」我把现在的规矩列出来。",
                suggestions=("你记住了什么",),
            )
        target = entries[index - 1]
        if self._memory is None:
            return ChatReply(
                ChatReplyKind.CANNOT,
                "这条删不掉：这一路的记忆没接上。",
                suggestions=("今天该做什么",),
            )
        try:
            self._memory.delete(target.id, via="chat")
        except Exception as exc:  # noqa: BLE001
            log.warning("【记规矩】删不掉：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"这条没删掉（{type(exc).__name__}），再试一次。",
                suggestions=("你记住了什么",),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"忘掉了：{target.content}。往后不再照这条来。",
            suggestions=("你记住了什么",),
        )

    def _reschedule_ask(self, text: str) -> ChatReply:
        """「换成周四呢」—— 问清要挪哪一条（V1.398）。

        不猜：改错一条比多问一句贵得多（§〇.9.3 代价不对称）。句子里若
        说了哪一天，就把它说出来，省得他再打一遍日子。
        """
        from ..cli.parse import parse_date_expr

        when = parse_date_expr(text, self._clock.today())
        target = f"到{self._day_words(when)}" if when is not None else ""
        open_tasks = list(self._tasks.list_open())[:3]
        picks = tuple(
            f"把「{t.title}」改{target}" if target else f"把「{t.title}」改期"
            for t in open_tasks
        )
        body = f"要改哪一条？说清哪一件、挪{target or '到哪天'}，我就给你改。"
        if open_tasks:
            body += "手上还开着的：" + "、".join(f"「{t.title}」" for t in open_tasks)
        return ChatReply(
            ChatReplyKind.CLARIFY,
            body,
            items=tuple(self._detail_item(t) for t in open_tasks),
            suggestions=picks or ("今天该做什么",),
        )

    def _answer_named_day(self, text: str) -> ChatReply | None:
        """句子里点了**具体某一天**（后天 / 周四 / 12 月 18 号）就答那一天。

        V1.398 真机：「后天呢」被 all 视图接走，把另外五件也念了一遍 ——
        问一天答一库，而屏幕上完全看不出答错了（清单里确实有那两件）。
        解析不出日子就返回 ``None``，交回原来的路由（不猜）。

        今天留给 ``_answer_today``：那里含着逾期顺延与提示信号，是「先动
        哪个」的答案，隔一天要的只是清点。
        """
        from ..cli.parse import parse_date_expr

        # 改期是**动手**（V1.398）：真机「换成周四呢」被这里当查询，答成
        # 「明天三件」—— 周四压着两件，而它说的是明天。判据放在本函数里，
        # 两个调用点（规则链 + dispatch）就都受保护，不会一处挡一处漏。
        if any(w in text for w in _RESCHEDULE_WORDS):
            return None
        # 「这个月有什么安排」「下个月有什么安排」（V1.478）：问的是**整月**，
        # 此前落进今天视图（「今天就一件…」）。周有周视图，月不能拿今天糊。
        if _MONTH_SCOPE_RE.search(text) is not None:
            return self._answer_month(text)
        today = self._clock.today()
        day = parse_date_expr(text, today)
        if day is None or day == today:
            return None
        return self._answer_on_day(day, self._part_of(text))

    def _answer_on_day(self, day: date, part: str = "") -> ChatReply:
        """按**某一天**列清单（V1.393）。

        只做一件事：把排在那一天的还没结束的事务摆出来。**不排序、不算分**
        —— 排序只属于「今天」（那里的顺序含着逾期顺延与提示信号，用户要的
        是「先动哪个」）。隔一天问「有什么」，要的是清点，不是建议。

        ``part`` 非空时只答那一段（V1.398）：真机问「那下午呢」，此前把
        上午的三件全套到下午头上，还重复了 10:00 的撞车句 —— 每个字都对，
        合起来是假的。
        """
        items = [
            task
            for task in self._tasks.list_open()
            if getattr(task, "scheduled_for", None) == day
        ]
        if part:
            # 只说了日子的那种排期分不到某一段里，单独说一句，不硬塞。
            loose_when = [t for t in items if (t.due_time or t.reminder_time) is None]
            items = [
                t
                for t in items
                if (t.due_time or t.reminder_time) is not None
                and self._in_part((t.due_time or t.reminder_time).hour, part)
            ]
        else:
            loose_when = []
        items.sort(
            key=lambda task: (
                (task.due_time or task.reminder_time) is None,
                task.due_time or task.reminder_time or datetime.max,
                task.title or "",
            )
        )
        want = self._day_words(day) + part
        # 「哪天有什么」这一屏也要说清那天在不在（V1.422）：屏上写着
        # 「明天没有排进来的事务」，人读到的是「明天没事」，而他明天在
        # 上海出差 —— 两句话都对，但只有一句是他要的。
        away_note = self._away_on(day)
        if not items:
            if loose_when:
                tail = "那天另有只排了日子、没给钟点的：" + "、".join(
                    f"「{t.title}」" for t in loose_when
                )
                head_text = f"{want}没有排进来的事。{tail}"
                if away_note is not None:
                    head_text += f"那天你在「{away_note}」。"
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    head_text,
                    items=tuple(self._detail_item(t) for t in loose_when),
                    generated_at=day.isoformat(),
                )
            empty_text = (
                f"{want}没有排进来的事务。"
                if away_note is None
                else f"{want}你在「{away_note}」，没有排进来的事务。"
            )
            return ChatReply(
                ChatReplyKind.ANSWER,
                empty_text,
                generated_at=day.isoformat(),
            )
        clocked = [
            f"{task.title}（{(task.due_time or task.reminder_time):%H:%M}）"
            for task in items
            if (task.due_time or task.reminder_time) is not None
        ]
        # 全部压在同一刻：只说一次「都在 15:00」，**不排先后**（V1.398 真机）。
        # 「15:00 A、15:00 B」读起来像两件事各占一个下午；而它们其实撞在
        # 同一个点。判据来自数据本身（钟点只有一个），不是从措辞里猜。
        slots = {
            (task.due_time or task.reminder_time)
            for task in items
            if (task.due_time or task.reminder_time) is not None
        }
        same_slot = len(slots) == 1 and all(
            (task.due_time or task.reminder_time) is not None for task in items
        )
        if len(items) == 1:
            head = f"{want}就一件：{clocked[0] if clocked else items[0].title}。"
        elif same_slot:
            head = (
                f"{want}有 {len(items)} 件，都在 {next(iter(slots)):%H:%M}："
                + "、".join(task.title for task in items)
                + "。"
            )
        else:
            # 一句话说完，**不排成 1. 2.**（V1.393 真机返修）：数字列表是目录，
            # 而条目本来就在气泡下面摆着 —— 再说一遍就是两份清单（V1.350
            # 同一条判据：用户要的是秘书说一句）。
            ordered = [t for t in items if (t.due_time or t.reminder_time) is not None]
            loose = [t for t in items if (t.due_time or t.reminder_time) is None]
            parts = [
                f"{(t.due_time or t.reminder_time):%H:%M} {t.title}" for t in ordered
            ] + [t.title for t in loose]
            head = f"{want}有 {len(items)} 件：" + "、".join(parts) + "。"
        if away_note is not None:
            # 有安排也照样说一句那天人在哪（V1.491）：「下周四有什么安排」
            # 改由「按天视图」答之后，出差这一句跟着没了 —— 排着事却在外地
            # 是老板最该知道的那一句。
            head += f"那天你在「{away_note}」。"
        if part:
            # 问「明天下午」而下午只有一件：光列那件等于让他自己算剩下的时间。
            # **不说「几点到几点都空」** —— 库里没有时长，那会变成编。
            head += f"{part}就这 {len(items)} 件，其余时间没排。"
        # 全部压在同一刻时撞车句不必再补（V1.398 真机）：正文已经说了
        # 「都在 15:00」，再说一遍「那个点你已经有 A 和 B」只是念两次。
        # 事实表里的「第一件」也换成「都在」—— 同刻没有先后。
        clash = "" if same_slot else self._clash_line(items)
        if clash:
            head += clash
        lead = (
            (
                "都在",
                f"{next(iter(slots)):%H:%M} "
                + "、".join(task.title for task in items),
            )
            if same_slot
            else ("这一件" if len(items) == 1 else "第一件", items[0].title)
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            head,
            items=tuple(self._detail_item(task) for task in items),
            generated_at=day.isoformat(),
            # 「其余」必须进事实表（V1.405）：真机问「明天上午有什么」，
            # 模板说了两件，模型改写后只剩「先是项目评审会」——它把另一条
            # 吞了，而事实表里根本没有那一条的名字。**不是它会撒谎，是
            # 我们没给它原料**（V1.347 同一条：给表，不给一句话）。
            facts=(("哪天", want), ("几件事", f"{len(items)} 件"), lead)
            + (() if away_note is None else (("那天你在", away_note),))
            + (
                ()
                if same_slot
                else (("其余", "、".join(t.title for t in items[1:]) or "没有"),)
            )
            + (() if same_slot else self._clash_facts(items)),
        )

    def _stale_line(self, tasks: Sequence[Any]) -> str:
        """今天这屏里，哪件已经挂了好几天（V1.400）。

        秘书会提一句「这件从上周三就压着了」，列表机不会 —— 老板最能感知
        的不是排序分数，是**它记得这件事放多久了**。只提一件、只提 ≥3 天的：
        两天以内还在正常节奏里，天天念就是催命。

        「挂了几天」用的是这条事务**被记下来**的那天，不是它排的日子 ——
        排期只说明打算哪天做，不说明这件事已经等了多久。
        """
        from .receipt import speak_day

        today = self._clock.today()
        worst: Any = None
        days = 0
        for scored in tasks:
            task = getattr(scored, "task", scored)
            created = getattr(task, "created_at", None)
            if created is None:
                log.warning(
                    "【今天】这条没有 created_at，挂多久算不出来（task=%s）",
                    getattr(task, "id", "?"),
                )
                continue
            span = (today - created.date()).days
            if span > days:
                worst, days = task, span
        if worst is None or days < 3:
            return ""
        when = speak_day(worst.created_at.date(), today)
        return f"最久的那件「{worst.title}」从{when}就挂着了，{days} 天没动。"

    def _due_soon_line(self, on_screen: Sequence[Any]) -> str:
        """明天就到期的、今天根本没排在清单里的一件（V1.403）。

        「不漏事」里最贵的一种漏，是**有明确交期、但它今天没排进来**：
        「周五前给财务」记在库里，今天这屏只列了排今天的，于是它一整天
        不出现 —— 到周五才想起来，那时已经晚了。

        三条克制（同 :meth:`_stale_line`）：只提一件、只看两天以内、
        已经排在今天这屏的不提（清单里已经有了，再说一遍是啰嗦）。
        """
        from .receipt import speak_day

        today = self._clock.today()
        shown = {getattr(getattr(s, "task", s), "id", "") for s in on_screen}
        soon: Any = None
        gap = 99
        for task in self._repo.list_open():
            if task.id in shown:
                continue
            due = getattr(task, "due_time", None)
            if due is None:
                continue
            left = (due.date() - today).days
            if 0 <= left <= 2 and left < gap:
                soon, gap = task, left
        if soon is None:
            return ""
        when = speak_day(soon.due_time.date(), today)
        if gap == 0:
            return f"还有「{soon.title}」今天就要交，它没排在清单里。"
        return f"另外，「{soon.title}」{when}要交，今天还没排进清单。"

    def _overdue_line(self, on_screen: Sequence[Any]) -> str:
        """交期**已经过了**、事还没动的那一件（V1.413）。

        ``_due_soon_line`` 只看「今天到后天」，于是交期过掉的那一类从两头
        漏出去：它不在今天视图里（排期是别的日子），也不在「快到期」那一格
        （那是往后看两天）。真机上「周三前给财务」到了周四就彻底消失 ——
        秘书最不该漏的正是这一种。

        三条克制（同 :meth:`_stale_line`）：只提一件、只提**过了**的
        （逾期本身就是信号，不再按天数分档）、已经在屏上的不提。
        """
        from .receipt import speak_day

        today = self._clock.today()
        shown = {getattr(getattr(s, "task", s), "id", "") for s in on_screen}
        worst: Any = None
        late = 0
        for task in self._repo.list_open():
            if task.id in shown:
                continue
            due = getattr(task, "due_time", None)
            if due is None:
                continue
            over = (today - due.date()).days
            if over > late:
                worst, late = task, over
        if worst is None:
            return ""
        when = speak_day(worst.due_time.date(), today)
        return f"另外，「{worst.title}」{when}就该交了，到现在还没动。"

    def _answer_clock_ask(self, text: str) -> ChatReply | None:
        """「今天几号」「现在几点」（V1.469）。

        真机：「今天几号」被答成了一屏**今天的事务清单**（撞上 ``今天``
        那个视图词）—— 问的是日期，答的是一堆事；「现在几点」落到澄清卡
        （「你是要记一件事，还是想看点什么？」）。秘书连今天几号都答不上来，
        别的账也就没人信了。判据收整句：要**既有 day 词/现在，又有问法**
        且句子里不许别的东西（「本周几件事」不算）。
        """
        raw = (text or "").strip()
        if not raw:
            return None
        m = _CLOCK_ASK_DATE_RE.match(raw)
        if m is not None:
            day_word = m.group("day") or "今天"
            offset = {"今天": 0, "今日": 0, "明天": 1, "明日": 1,
                      "后天": 2, "大后天": 3}[day_word]
            day = self._clock.today() + timedelta(days=offset)
            label = "今天" if day_word in ("今天", "今日") else day_word
            week = "一二三四五六日"[day.weekday()]
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}是 {day.year} 年 {day.month} 月 {day.day} 日，星期{week}。",
                suggestions=("今天该做什么",),
            )
        if _CLOCK_ASK_TIME_RE.match(raw) is not None:
            now = self._clock.now()
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"现在 {now:%H:%M}。",
                suggestions=("今天该做什么",),
            )
        # 「这周五是几号」「下周三是哪天」（V1.485）：此前被周视图吞成清点清单。
        m = _WEEKDAY_DATE_RE.match(raw)
        if m is not None:
            from ..cli.parse import parse_date_expr

            scope = m.group("scope") or ""
            expr = f"{scope}周{m.group('day')}"
            day = parse_date_expr(expr, self._clock.today())
            if day is not None:
                week = "一二三四五六日"[day.weekday()]
                label = f"{scope}周{m.group('day')}"
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{label}是 {day.month} 月 {day.day} 日，星期{week}。",
                    suggestions=("今天该做什么",),
                )
        return None

    def _answer_day_clock_ask(self, text: str) -> ChatReply | None:
        """「明天几点开会」（V1.472）—— 问的是那一天排着什么，答那一天。

        真机落到澄清卡（「你是要记一件事，还是想看点什么？」）。日子词可省
        （「几点开会」= 今天）；解析日期与别处**同一份** ``parse_date_expr``。
        """
        m = _DAY_CLOCK_ASK_RE.match((text or "").strip())
        if m is None:
            return None
        day = self._clock.today()
        word = m.group("day")
        if word:
            from ..cli.parse import parse_date_expr

            parsed = parse_date_expr(word, self._clock.today())
            if parsed is None:
                return None
            day = parsed
        return self._tag(self._answer_on_day(day), "day")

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
            # 空态也要报「明天就到期的」：这一屏说「没有排进来的事务」是
            # 真的，但老板听到的是「今天没事」，而明天有一件要交（V1.403）。
            due_soon = self._due_soon_line(view.items)
            overdue = self._overdue_line(view.items)
            empty_body = f"{self._day_words(view.day)}没有排进来的事务。{extra}"
            if due_soon:
                empty_body += "\n" + due_soon
            if overdue:
                empty_body += "\n" + overdue
            # 今天人在不在（V1.422）：这一屏是每天第一句，最该先说这个 ——
            # 「今天没有排进来的事务」在出差那天是实话，但不是他要的答案。
            away_note = self._away_on(view.day)
            if away_note is not None:
                empty_body = f"{self._day_words(view.day)}你在「{away_note}」。\n" + empty_body
            return ChatReply(
                ChatReplyKind.ANSWER,
                empty_body,
                facts=(
                    (("快到期", due_soon),) if due_soon else ()
                ) + ((("已逾期", overdue),) if overdue else ()),
                suggestions=("我上周完成了什么", "有什么提醒"),
                generated_at=view.day.isoformat(),
            )
        items = tuple(self._item(s) for s in view.items)
        # 「先干哪件」在**有钟点**的日子里不许排在钟点前面（V1.429）。
        # 真机：「明天下午三点跟张总对预算，四点给财务发材料」→ 明天这一屏
        # 念成「先给财务发材料，再跟张总对预算」—— 排序信号压过了他的
        # 日程，而他看到的是「秘书把我四点的活排到三点前面」。
        # 全是钟点时才按时间排：有一件没钟点（「明天把材料发出去」）就退回
        # 原来的信号顺序，因为那件没有可比的时间。
        clocked_all = all(
            (
                getattr(getattr(s, "task", s), "due_time", None)
                or getattr(getattr(s, "task", s), "reminder_time", None)
            )
            is not None
            for s in view.items
        )
        if clocked_all and len(items) > 1:
            order = sorted(
                range(len(view.items)),
                key=lambda i: (
                    getattr(getattr(view.items[i], "task", view.items[i]), "due_time", None)
                    or getattr(getattr(view.items[i], "task", view.items[i]), "reminder_time")
                ),
            )
            items = tuple(items[i] for i in order)
            view_items = tuple(view.items[i] for i in order)
        else:
            view_items = tuple(view.items)
        by_clock = clocked_all and len(items) > 1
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
                + ("按时间排：\n" if by_clock else "按我觉得该先动的顺序：\n")
                + "\n".join(lines)
            )
            facts = (
                ("今天", self._day_words(view.day)),
                ("几件事", f"{len(items)} 件"),
                ("第一件", items[0].title),
                ("第一件为什么在前", items[0].reasons[0] if items[0].reasons else ""),
                ("其余", "、".join(it.title for it in items[1:]) or "没有"),
            )
        stale = self._stale_line(view.items)
        if stale:
            head = head + "\n" + stale
            facts = tuple(facts) + (("挂最久的", stale),)
        due_soon = self._due_soon_line(view.items)
        if due_soon:
            head = head + "\n" + due_soon
            facts = tuple(facts) + (("快到期", due_soon),)
        overdue = self._overdue_line(view.items)
        if overdue:
            head = head + "\n" + overdue
            facts = tuple(facts) + (("已逾期", overdue),)
        away_note = self._away_on(view.day)
        if away_note is not None:
            head = head + f"\n（今天你在「{away_note}」，上面这些要不要挪开？）"
            facts = tuple(facts) + (("今天不在", away_note),)
        return ChatReply(
            ChatReplyKind.ANSWER,
            head + "\n（顺序只是启发式提示，不是评分）",
            items=items,
            suggestions=("我在等什么", "为什么这条排第一", "有什么提醒"),
            generated_at=view.day.isoformat(),
            facts=facts,
        )

    def _answer_signoff(self) -> ChatReply:
        """收工语要拿到**今天做成了什么 + 明天先动哪件**（V1.414）。

        真机里「今天就这样，我先走了」被答成「手上没有未结束的」—— 那是
        在数**还剩**几件，不是收工该听的话。一个秘书在老板关电脑那一分钟
        只该说两句：今天成了哪几件、明天第一件是什么。
        """
        from .receipt import speak_day

        now = self._clock.now()
        today = now.date()
        day_start = datetime.combine(today, datetime.min.time())
        # 窗口是 ``[start, end)``，所以「现在」要往后让一毫秒：刚标完完成
        # 的那一件 ``completed_at`` 正好等于 now，不收就被切掉（V1.414 实测
        # 「今天成了 0 件」）。
        done = [
            t
            for t in self._repo.list_closed_between(
                day_start, now + timedelta(milliseconds=1)
            )
            if t.state is TaskState.DONE
        ]
        open_tasks = list(self._repo.list_open())
        tomorrow = today + timedelta(days=1)
        ahead = [t for t in open_tasks if t.scheduled_for == tomorrow]
        facts: list[tuple[str, str]] = []
        if done:
            head = f"今天成了 {len(done)} 件：" + "、".join(f"「{t.title}」" for t in done[:3])
            if len(done) > 3:
                head += f" 等 {len(done)} 件"
            head += "。"
            facts.append(("今天做完", "、".join(t.title for t in done)))
        else:
            head = "今天一件都没标完成 —— 是都在路上，还是没来得及说？"
            facts.append(("今天做完", "没有"))
        if ahead:
            first = ahead[0]
            when = ""
            if first.reminder_time is not None:
                when = f"（{first.reminder_time:%H:%M} 提醒你）"
            elif first.due_time is not None:
                when = f"（{speak_day(first.due_time.date(), today)}前得完）"
            head += f"\n明天先动「{first.title}」{when}。"
            facts.append(("明天第一件", first.title + when))
        elif open_tasks:
            head += "\n明天还没排事，手上这 %d 件要不要今晚先排一下？" % len(open_tasks)
            facts.append(("明天第一件", "还没排"))
        else:
            head += "\n明天一早我不叫你 —— 手上空的。"
            facts.append(("明天第一件", "没有"))
        if open_tasks:
            head += f"\n（手上还有 {len(open_tasks)} 件没结束，明天接着说。）"
            facts.append(("手上还剩", f"{len(open_tasks)} 件"))
        # 「要不要今晚先排一下」这句话在 V1.414 只是**问**，没有一条能回答
        # 它的路（V1.418 才补上批量改期）。会做的动作要摆成按钮，
        # 别让人去背一句话（V1.231）——所以手上还有今天没弄完的，就把
        # 「都挪到明天」放在第一枚。
        carried = [
            t
            for t in open_tasks
            if t.scheduled_for is not None and t.scheduled_for <= today
        ]
        if carried:
            suggestions = ("都挪到明天", "明天该做什么", "这周我做了什么")
            facts.append(("今天没弄完", f"{len(carried)} 件"))
        else:
            suggestions = ("明天该做什么", "这周我做了什么")
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.ANSWER,
                head,
                suggestions=suggestions,
                facts=tuple(facts),
                generated_at=today.isoformat(),
            ),
            asked="今天就这样",
        )

    def _answer_return(self, text: str = "我回来了") -> ChatReply:
        """「我回来了」该听到的是**他不在的这段时间里发生了什么**（V1.417）。

        秘书在老板推门进来那一分钟只该说三句：响过什么、成了什么、下一件
        是什么。此前这句话会被模型当成寒暄或一条查询，答「欢迎回来，您今天
        还有 3 件事」—— 复述一遍清单，等于没有交代这段时间。
        """
        from .receipt import speak_day

        now = self._clock.now()
        today = now.date()
        day_start = datetime.combine(today, datetime.min.time())
        # 与 ``_answer_signoff`` 同一个坑：窗口 ``[start, end)``，「现在」要
        # 往后让一毫秒，否则刚刚响过/刚标完的那一条被切掉。
        fired = self._tasks.fired_reminders(day_start, now + timedelta(milliseconds=1))
        titles = {t.id: t.title for t in self._repo.list_all()}
        done = [
            t
            for t in self._repo.list_closed_between(
                day_start, now + timedelta(milliseconds=1)
            )
            if t.state is TaskState.DONE
        ]
        open_tasks = list(self._repo.list_open())
        overdue = [
            t for t in open_tasks if t.due_time is not None and t.due_time < now
        ]
        facts: list[tuple[str, str]] = []
        parts: list[str] = []
        if fired:
            latest = fired[-1]
            missing = titles.get(latest.task_id, "已删掉的一条")
            parts.append(
                f"到点提醒过 {len({r.task_id for r in fired})} 次，最近一条是"
                f" {latest.ts:%H:%M} 的「{missing}」"
            )
            facts.append(("提醒过", f"{len(fired)} 次"))
        if done:
            parts.append(
                "成了 " + "、".join(f"「{t.title}」" for t in done[:3])
                + (f" 等 {len(done)} 件" if len(done) > 3 else "")
            )
            facts.append(("今天做完", "、".join(t.title for t in done)))
        if not parts:
            parts.append("没什么事，也没人找你")
            facts.append(("这段时间", "没有新情况"))
        head = "回来了。" + "；".join(parts) + "。"
        if overdue:
            head += (
                f"\n有 {len(overdue)} 件已经逾期，最久的那件是「{overdue[0].title}」"
                f"（{speak_day(overdue[0].due_time.date(), today)}前该交）。"
            )
            facts.append(("已逾期", f"{len(overdue)} 件"))
        ahead = [
            t
            for t in open_tasks
            if t.reminder_time is not None and t.reminder_time >= now
        ]
        ahead.sort(key=lambda t: t.reminder_time)
        if ahead:
            nxt = ahead[0]
            when = f"{nxt.reminder_time:%H:%M}"
            if nxt.reminder_time.date() != today:
                # 真机：晚上八点说「我回来了」，下一件落在**明天** 10:00，
                # 而当时只印了「10:00」—— 那读起来像十点还没到。
                when = f"{speak_day(nxt.reminder_time.date(), today)} {when}"
            head += f"\n接下来是 {when} 的「{nxt.title}」。"
            facts.append(("下一件", f"{when} {nxt.title}"))
        else:
            # 没有提醒、只有交期的那一类（「下午三点跟张总对预算」）也要说
            # 出来：真机第一版只找提醒格，于是那句成了「今天没再排钟点」，
            # 而他手上明明有一件 15:00 得办完的事。
            due_ahead = [
                t for t in open_tasks if t.due_time is not None and t.due_time >= now
            ]
            due_ahead.sort(key=lambda t: t.due_time)
            if due_ahead:
                nxt = due_ahead[0]
                when = f"{nxt.due_time:%H:%M}"
                if nxt.due_time.date() != today:
                    when = f"{speak_day(nxt.due_time.date(), today)} {when}"
                head += f"\n接下来是 {when} 前得办完的「{nxt.title}」。"
                facts.append(("下一件", f"{when} {nxt.title}"))
            elif open_tasks:
                head += f"\n今天没再排钟点，手上还有 {len(open_tasks)} 件。"
                facts.append(("手上还剩", f"{len(open_tasks)} 件"))
            else:
                head += "\n手上是空的，今天没有下一件。"
                facts.append(("手上还剩", "没有"))
        # 同一枚按钮（V1.419）：回来时手上还压着今天的活，最可能要说的就是
        # 「都挪到明天」；会做的事摆成按钮，不问拼写。
        carried = [
            t
            for t in open_tasks
            if t.scheduled_for is not None and t.scheduled_for <= today
        ]
        suggestions = ("今天该做什么", "有什么提醒")
        if carried:
            suggestions = ("都挪到明天",) + suggestions
        return self._maybe_voice(
            ChatReply(
                ChatReplyKind.ANSWER,
                head,
                suggestions=suggestions,
                facts=tuple(facts),
                generated_at=today.isoformat(),
            ),
            asked=text,
        )

    def _answer_waiting(self) -> ChatReply:
        """「我在等什么」——**空结果不许说成「没事了」**（V1.387）。

        真机撞到的原话：「还有几个没弄完」被模型判成了问等候，于是答
        「现在没有卡住的事」，而库里明摆着三件没做。那句话在**没有人等我
        回话**这个范围内是真的，但它读出来是「全部办完了」—— 老板会以为
        今天可以收工。判错意图是偶发的（重跑同一句就对了），所以修法不能
        只靠把路由管严：**这一屏自己要说清自己的范围**。

        改成两句：先说「没有人在等我回话」，再把**手上还剩几件**摆出来。
        前一句是它的答案，后一句是它答不了的那个更大范围 —— 少了后者，
        这个视图的空结果就是一句会骗人的话。
        """
        waiting = [t for t in self._repo.list_all() if t.state.value == "blocked"]
        if not waiting:
            mine = [t for t in self._repo.list_all()
                    if t.state.value not in ("done", "dropped")]
            if not mine:
                return ChatReply(
                    ChatReplyKind.ANSWER, "现在没有卡住的事，手上也是空的。",
                    suggestions=("今天该做什么",),
                )
            head = (
                f"没有谁在等你回话 —— 都在你自己手上，{len(mine)} 件。"
            )
            return ChatReply(
                ChatReplyKind.ANSWER,
                head + "\n（这几件不需要等别人，到点我提醒你。）",
                suggestions=("今天该做什么", "全部未结束的事"),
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

    def _answer_days_left(self, phrase: str) -> ChatReply:
        """「这周还几天」「本月还剩几天」（V1.482）：问的是剩多少天，不是清单。"""
        today = self._clock.today()
        weekday_names = "一二三四五六日"
        if "月" in phrase:
            nxt = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
            end = nxt - timedelta(days=1)
            left = (end - today).days
            if left <= 0:
                body = f"今天就是这个月最后一天（{today.month} 月 {today.day} 日）。"
            else:
                body = (
                    f"今天是 {today.month} 月 {today.day} 日，到月底还有 {left} 天"
                    f"（{end.month} 月 {end.day} 日）。"
                )
            return ChatReply(
                ChatReplyKind.ANSWER, body, suggestions=("这个月有什么安排", "今天该做什么")
            )
        left = 6 - today.weekday()
        if left <= 0:
            body = f"今天就是周日（{today.month} 月 {today.day} 日），这周到今天为止。"
        else:
            end = today + timedelta(days=left)
            body = (
                f"今天周{weekday_names[today.weekday()]}，离周日还有 {left} 天"
                f"（{end.month} 月 {end.day} 日）。"
            )
        return ChatReply(
            ChatReplyKind.ANSWER, body, suggestions=("这周有什么安排", "今天该做什么")
        )

    def _stamp(self, when: datetime) -> str:
        """一个时刻说人话：「12 月 8 日 12:00」。"""
        return f"{self._day_words(when.date())} {when:%H:%M}"

    def _nudge_words(self, when: datetime, now: datetime) -> str:
        """延后到什么时候：今天只说「11:34」，跨天就得说「明天 11:24」。

        只显示时分会让「二十四小时后」读成「今天 11:24」（V1.366 实测），
        用户看到的是一个比现在**早**的时刻 —— 比不说更坏。
        """
        if when.date() == now.date():
            return f"{when:%H:%M}"
        return self._stamp(when)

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

    def _rule_words(self, task: Task) -> str | None:
        """这条任务的重复规则说人话（V1.358）：``每天 08:00``。

        规则坏了就当没有 —— 这一屏是「下次什么时候叫我」，一条坏规则不该
        让整屏报错，也不该凭空多出一句周期承诺。
        """
        from .recurrence import RecurrenceError, parse_rule
        from .receipt import recurring_words

        try:
            rule = parse_rule(task.reminder_rule)
        except RecurrenceError:
            log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
            return None
        if rule is None:
            return None
        return recurring_words(rule)

    # ── 重复提醒能停，也能换（V1.359）────────────────────────────
    def recurring_move(
        self, text: str, *, context_ids: Sequence[str] = ()
    ) -> ChatReply | None:
        """「不用每天提醒了」「改成每周一早上九点」—— 卸规则 / 换规则。

        为什么是规则先走、而不是模型先说话：**模型看不见库里那条规则**。
        用户说「不用每天提醒了」，模型手里只有一句话，它可以回得漂亮，
        但没有地方能落到 ``reminder_rule`` 上 —— 于是回执说得像办了，
        明天八点照响。这类句子的裁决只依赖两样东西（这句话 + 库里那条
        规则），恰好是规则看得见、模型看不见的那一半。

        三条克制：

        * **只有已经带规则的事务能被停/能改**。一句话里有「每天」不等于
          库里有周期，定不到就返回 ``None``，交给模型或让他说清是哪件。
        * **定位不许猜**：``context_ids`` 里唯一命中的那条 → 原话里点名
          到标题的那条 → 全库只剩一条带规则的。三条都不成立就 ``None``
          （改错规则和删错一样，不会立刻被发现）。
        * **停用就连提醒一起停**。``set_reminder_rule(None)`` 的既有语义是
          「只清规则、留着时间当一次性」，但用户说「不用每天提醒了」时
          留着明天八点那一次，等于没听懂 —— 那是继续打扰。所以这里显式
          把时间也清掉，并在回执里把「原来那次也一起取消了」说出来。
        """
        from ..cli.parse import (
            is_recurring_change,
            is_recurring_skip,
            is_recurring_stop,
            is_time_change,
            parse_recurrence,
        )

        stripped = text.strip()
        # 上一句问过「改成…哪一条」的意图只活这一轮：本句要么认出那条线，
        # 要么本句不是在回答它 —— 留着会让十句之后一句名词短语突然改周期。
        pending = self._rule_spec_pending
        self._rule_spec_pending = None
        if not stripped:
            return None
        stopping = is_recurring_stop(stripped)
        changing = not stopping and is_recurring_change(stripped)
        # 只动钟点（V1.360）：「改成八点半」既没说周期也没说日子。
        timing = (
            not stopping
            and not changing
            and is_time_change(stripped, self._clock.today())
        )
        # 跳过最近这一次（V1.361）：「明天这次别叫了」—— 周期还在。
        skipping = (
            not (stopping or changing or timing) and is_recurring_skip(stripped)
        )
        if not (stopping or changing or timing or skipping):
            if pending is None:
                return None
            # 他回的是「看日报那条」—— 上一句问的是「改成…哪一条」。**这句
            # 没有时间词**，交给模型就会被当成一句新的改期（真机里就是这么
            # 把日期挪走、周期没动的）。定不到就不猜。
            ruled = [t for t in self._tasks.list_open() if self._rule_words(t)]
            target = self._locate_named(stripped, context_ids, ruled)
            if target is None:
                # 候选就在刚才那句反问里，所以按「共享得最多」挑，而不是按
                # 「够不够指名道姓」（真机标题带壳，后者永远够不着）。
                target = _pick_by_share(stripped, ruled)
            if target is None:
                return None
            return self._change_ruled(target, pending, self._rule_words(target) or "")
        if skipping:
            # 跳过的对象是「下一次」，所以候选集是**有提醒时间**的，不只是
            # 带规则的：一次性提醒也该能被跳过。
            timed = [t for t in self._tasks.list_open() if t.reminder_time]
            target = self._locate_named(stripped, context_ids, timed)
            return None if target is None else self._skip_once(target)
        ruled = [t for t in self._tasks.list_open() if self._rule_words(t)]
        if stopping:
            # 「不用**每天**提醒了」只可能指 daily 那条（V1.361 实测返修）：
            # 库里两条规则（一条 daily 一条 weekly）时，原逻辑会说「不唯一」
            # 然后去问一句，而这句话里周期的种类已经说出来了。
            ruled = self._narrow_by_period(stripped, ruled)
        target = self._locate_named(stripped, context_ids, ruled)
        if target is None:
            if changing:
                # 「改成每周二早上九点」——**两条都像**时要问，但问的是「改成
                # 什么」已经说了，只差「哪一条」。把那个 spec 留在规则层：
                # 模型看不见库，也就接不住紧接着的「看日报那条」（V1.399 真机
                # 里它把日期挪走了、周期没动）。
                spec = parse_recurrence(
                    stripped, self._clock.today(), require_intent=False
                )
                if spec is not None and ruled:
                    self._rule_spec_pending = spec
                    return ChatReply(
                        ChatReplyKind.CLARIFY,
                        f"改成{_recurring_phrase(spec)}，是哪一条？",
                        suggestions=tuple(t.title or "" for t in ruled if t.title),
                    )
            return None
        old = self._rule_words(target) or ""
        if stopping:
            return self._stop_ruled(target, old)
        spec = parse_recurrence(
                    stripped, self._clock.today(), require_intent=False
                )
        if spec is None:
            if timing:
                return self._retime_ruled(target, old, stripped)
            return None
        return self._change_ruled(target, spec, old)

    def snooze_move(
        self, text: str, *, context_ids: Sequence[str] = ()
    ) -> ChatReply | None:
        """「十分钟后再叫我」—— 这一次往后推，别的不动（V1.365）。

        为什么在模型之前：延后要落到 ``reminder_snoozes`` 这张表上，而
        模型看不见它 —— 让它答，回执会说「好，十分钟后提醒你」，而库里
        什么都没有，十分钟后不会响。

        四个去向必须分开，这是这一刀的全部理由：做完 / 跳过 / 改时间 /
        延后。前三件在 V1.361–363 有了，唯独最常见的那个「我现在不方便，
        晚点」没有 —— 于是用户要么白等，要么把这件事当成做完了。

        定位沿用 ``_locate_named`` 的三档（点名 → 说了指代才看上一屏 →
        全库唯一），候选是**有提醒时间**的那些。
        """
        from ..cli.parse import is_snooze_request, parse_delay, strip_delay_frame

        stripped = text.strip()
        if not is_snooze_request(stripped):
            return None
        timed = [t for t in self._tasks.list_open() if t.reminder_time]
        target = self._locate_named(stripped, context_ids, timed)
        if target is None:
            return None
        # 句子里带着一件**库里没有的事**时，这不是延后，是新建（V1.370）。
        # 实测的那句：「两小时后提醒我给张总回电话」—— 它有提醒形状、有时长，
        # 于是被当成延后，定到了库里唯一那条带提醒的「看日报」上，回一句
        # 「本来就在 12:51 叫你，不用再往后推」，而**那件事根本没记下来**。
        # 用户以为记下了，到点什么都没有 —— 比没听懂更糟。
        naked = strip_delay_frame(stripped)
        if naked and not _shares_enough(target.title, naked):
            return None
        delay = parse_delay(stripped)
        if delay is None:
            # 「过一会儿」没给量。**不替他定**十分钟还是半小时 —— 定错了
            # 他会在不该被打扰的时候被打扰，而且不会知道是自己没说的。
            return ChatReply(
                ChatReplyKind.CLARIFY,
                f"「{target.title}」多久之后再叫你？说个时长就行。",
                suggestions=("十分钟后再提醒我", "半小时后再提醒我", "一小时后"),
            )
        until = self._clock.now() + delay
        lock = self._lock if self._lock is not None else _NULL_LOCK
        due_at = target.reminder_time
        now = self._clock.now()
        if due_at is not None and due_at > now and until >= due_at:
            # 延后到的时刻已经压到「还没响过的那一次」后面去了 —— 这一句
            # 的真实意图是「这次就别单独叫了」，不是延后（V1.366）。还照建
            # 的话它会先响一次延后、再到点响一次：同一件事敲两遍门。
            #
            # ``due_at > now`` 这个前提不能省：**一次性**提醒响过之后
            # ``reminder_time`` 是过去那个时刻，而延后到 9:30 正是要它
            # 再响一次 —— 少了这半个条件，一次性任务的延后会被全部误拒。
            with lock:
                self._tasks.unsnooze(target.id)
            words = self._stamp(due_at)
            sep = "" if words[:1] in "今明后昨" else " "
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"「{target.title}」本来就在{sep}{words} 叫你，"
                "这次不用再往后推，我按原来的来。",
                suggestions=("有什么提醒", "今天该做什么"),
            )
        with lock:
            self._tasks.snooze(target.id, until)
        rule = self._rule_words(target)
        sentence = f"「{target.title}」这次推到 {self._nudge_words(until, now)} 再叫你"
        if rule:
            nxt = target.reminder_time
            if nxt is not None:
                # 说清「下一次没被动过」：延后最怕的就是用户以为整个排程
                # 都挪到了十分钟后（那明天就不响了）。
                sentence += f"；下一次照旧，{self._stamp(nxt)}"
        sentence += "。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            sentence,
            suggestions=("今天该做什么", "有什么提醒"),
        )

    @staticmethod
    def _locate_named(
        text: str, context_ids: Sequence[str], ruled: Sequence[Task]
    ) -> Task | None:
        """在**带规则的那几条**里定位，定不到就 ``None``（绝不猜）。"""
        if not ruled:
            return None
        by_id = {t.id: t for t in ruled}
        # **点名优先于上一屏**（V1.359 实测返修）。原先的顺序是「context 里
        # 唯一命中的那条先用」，结果上一句刚记下「给张总回电话」、这一句说
        # 「不用每天提醒我看日报了」，停掉的是**回电话** —— context 只是
        # 上一屏有什么，不等于这句话在说它。
        hits = [t for t in ruled if t.title and _shares_enough(t.title, text)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None  # 两条都点到了：该问，不能挑
        # 只有**说了指代**才回头看上一屏。「不用每天提醒了」里没有任何
        # 指代，上一屏恰好只有一条带规则的也不能拿它顶 —— 那是猜。
        if any(w in text for w in _REFER_WORDS):
            picked: dict[str, Task] = {}
            for tid in context_ids:
                if tid in by_id:
                    picked[tid] = by_id[tid]
            if len(picked) == 1:
                return next(iter(picked.values()))
        if len(ruled) == 1:
            # 唯一候选 ≠ 就是它（V1.391）。真机：库里只有「看日报」带规则，
            # 用户说「把设计那个改到十点半」—— 指代的是另一件（那件没规则），
            # 结果改的是日报的提醒时刻，两边都不报错。
            # 判据：说了指代（「那个/这条/它」）而候选标题一个字都不沾 → 不猜。
            if any(w in text for w in _DEMONSTRATIVES) and not _shares_enough(
                ruled[0].title, text
            ):
                return None
            return ruled[0]
        return None

    def _narrow_by_period(self, text: str, ruled: Sequence[Task]) -> list[Task]:
        """按这句话说的周期种类先筛一遍：每天 → daily，每周X → weekly。

        筛空了就退回原集合（宁可交给「不唯一就问」，也不能因为种类对不上
        就一条都不看）。
        """
        from .recurrence import RecurrenceError, parse_rule

        if not ruled:
            return list(ruled)
        if "工作日" in text:
            # 「工作日」是 weekly 的一个取值（V1.362），按星期几筛。
            same_days = []
            for task in ruled:
                try:
                    rule = parse_rule(task.reminder_rule)
                except RecurrenceError:
                    log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
                    continue
                if rule is not None and tuple(sorted(rule.weekdays)) == (1, 2, 3, 4, 5):
                    same_days.append(task)
            return same_days or list(ruled)
        if any(w in text for w in ("每天", "每日", "天天")):
            want = "daily"
        elif "每周" in text or "每星期" in text:
            want = "weekly"
        else:
            return list(ruled)
        same: list[Task] = []
        for task in ruled:
            try:
                rule = parse_rule(task.reminder_rule)
            except RecurrenceError:
                log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
                continue
            if rule is not None and rule.kind == want:
                same.append(task)
        return same or list(ruled)

    def _stop_ruled(self, task: Task, old: str) -> ChatReply:
        lock = self._lock if self._lock is not None else _NULL_LOCK
        when = task.reminder_time
        with lock:
            self._tasks.set_reminder_rule(task.id, None)
            after = self._tasks.set_reminder_time(task.id, None)
        line = f"「{after.title}」不再{old} 提醒你了"
        if when is not None:
            line += f"，{self._stamp(when)} 那次也一起取消了"
        return ChatReply(
            ChatReplyKind.RECORDED,
            line + "。想再定一次，跟我说一句就行。",
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _change_ruled(self, task: Task, spec, old: str) -> ChatReply:
        from .recurrence import RecurrenceRule, local_zone_name
        from .receipt import recurring_words

        rule = RecurrenceRule(
            kind=spec.kind,
            time=spec.time,
            timezone=local_zone_name(),
            weekdays=spec.weekdays,
        )
        lock = self._lock if self._lock is not None else _NULL_LOCK
        with lock:
            after = self._tasks.set_reminder_rule(task.id, rule)
            after = self._align_next_day(after)
        line = f"「{after.title}」以后{recurring_words(rule)} 提醒你"
        if old:
            line += f"（原来{old}）"
        if after.reminder_time is not None:
            line += self._next_phrase(after.reminder_time)
        return ChatReply(
            ChatReplyKind.RECORDED,
            line + "。",
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _align_next_day(self, task: Task) -> Task:
        """换了节奏，``scheduled_for`` 也得跟着挪到下一次（V1.399）。

        真机实测：「每天八点半提醒看日报」改成「每周二 09:00」之后，
        ``reminder_time`` 已经落到下周二，而 ``scheduled_for`` 还停在明天 ——
        于是问「明天有什么」仍把它算进去，答「明天两件」而明天只有一件。
        **一件事在屏上算哪天，看的是 ``scheduled_for``**，两者不同步就是
        同一件东西两个说法，且两边都不报错。
        """
        when = task.reminder_time
        if when is None or task.scheduled_for == when.date():
            return task
        try:
            return self._tasks.schedule(task.id, when.date())
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "【换周期】下一次的日子没同步过去（task=%s）：%s",
                task.id,
                exc,
                exc_info=True,
            )
            return task

    def _retime_ruled(self, task: Task, old: str, text: str) -> ChatReply | None:
        """只把钟点换掉，周期原样留着（V1.360）。

        「改成八点半」这句话里没有任何周期词 —— 用户要的是把每天那个
        八点挪到八点半，不是重新交代一遍「每天」。所以这里拿旧规则的
        ``kind`` 与 ``weekdays`` 去配新钟点，时区沿用规则的时区（用户
        当初没选过时区，不能在这里重新猜一个）。
        """
        from ..cli.parse import parse_time_expr
        from .recurrence import RecurrenceError, RecurrenceRule, parse_rule
        from .receipt import recurring_words

        try:
            rule = parse_rule(task.reminder_rule)
        except RecurrenceError:
            log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
            return None
        clock = parse_time_expr(text, self._clock.today())
        if rule is None or clock is None:
            return None
        try:
            new_rule = RecurrenceRule(
                kind=rule.kind,
                time=f"{clock:%H:%M}",
                timezone=rule.timezone,
                weekdays=rule.weekdays,
            )
        except RecurrenceError:
            log.warning("新的周期规则建不起来（task=%s），这一句不改", task.id)
            return None
        lock = self._lock if self._lock is not None else _NULL_LOCK
        with lock:
            after = self._tasks.set_reminder_rule(task.id, new_rule)
            after = self._align_next_day(after)
        line = f"「{after.title}」的提醒从 {old} 改成 {recurring_words(new_rule)}"
        if after.reminder_time is not None:
            line += self._next_phrase(after.reminder_time)
        return ChatReply(
            ChatReplyKind.RECORDED,
            line + "。",
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _next_phrase(self, when: datetime | None) -> str:
        """「下一次 12 月 17 日 08:30」/「下一次明天 15:00」。

        中文里数字与汉字之间留空格读着舒服，但「下一次 明天」那个空格是
        多余的 —— 按首个字是不是数字决定，别一律加。
        """
        if when is None:
            return ""
        words = self._stamp(when)
        sep = "" if words[:1] in "今明后昨" else " "
        return f"，下一次{sep}{words}"

    def _skip_once(self, task: Task) -> ChatReply | None:
        """这次不叫，下一次照旧（V1.361）。

        和停用是两件事：「不用每天提醒了」卸规则，「明天这次别叫了」只是
        这一次不响 —— 周期还在。区别必须落到**只动 ``reminder_time``**：
        规则原样留着，否则用户说「明天别叫」会连以后的都停掉。

        一次性提醒没有「下一次」，跳过就是**清掉那一次**，事务还在 ——
        回执要把这件说清楚，免得他以为整件被撤了。
        """
        from .recurrence import RecurrenceError, parse_rule

        when = task.reminder_time
        if when is None:
            return None
        try:
            rule = parse_rule(task.reminder_rule)
        except RecurrenceError:
            log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
            rule = None
        lock = self._lock if self._lock is not None else _NULL_LOCK
        if rule is None:
            with lock:
                after = self._tasks.set_reminder_time(task.id, None)
            return ChatReply(
                ChatReplyKind.RECORDED,
                f"「{after.title}」这次不叫了（原定{self._stamp(when)}）。"
                "事务还在，要重新定个时间跟我说一声。",
                items=(self._detail_item(after),),
                task_id=after.id,
            )
        nxt = rule.next_after(when)
        with lock:
            after = self._tasks.set_reminder_time(task.id, nxt)
        return ChatReply(
            ChatReplyKind.RECORDED,
            f"「{after.title}」这次先不叫了（原定{self._stamp(when)}），"
            f"{self._next_phrase(nxt)[1:]}。",
            items=(self._detail_item(after),),
            task_id=after.id,
        )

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
            self._detail_item(
                t,
                (
                    f"{self._rule_words(t)} 提醒你，下一次 {self._stamp(t.reminder_time)}"
                    if self._rule_words(t)
                    else f"{self._stamp(t.reminder_time)} 提醒你"
                ),
            )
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
        """「做完的」与「放下的」必须分开数（V1.377）。

        ``list_closed_between`` 查的是**已结束**（``completed_at`` 或
        ``dropped_at`` 落在窗口里），因为它早先服务于「结束了哪些」。
        可「我做了什么」问的是**做成的**：探针里放下一条报价单之后再问
        「这周我做了什么」，回的是「这周只有一件，是…，这件已经放弃了」
        —— 把放弃说成了做过。分开数之后两件事各自说清。
        """
        closed = self._repo.list_closed_between(start, end)
        done = [t for t in closed if t.state is TaskState.DONE]
        dropped = [t for t in closed if t.state is TaskState.DROPPED]
        if not done and not dropped:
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
        body = (
            f"{label}完成 {len(items)} 件：\n"
            + "\n".join(f"{i}. {it.title} —— {it.detail}"
                        for i, it in enumerate(items, 1))
            if items
            else f"{label}没有做完的事。"
        )
        if dropped:
            body += f"\n另外放下 {len(dropped)} 件（不算做完）：" + "、".join(
                f"「{t.title}」" for t in dropped[:5]
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            body,
            items=items + tuple(self._detail_item(t, t.state.label) for t in dropped),
            suggestions=("今天该做什么", "有什么提醒"),
        )

    def _answer_closed_week(self) -> ChatReply:
        """「这周我做了什么」（V1.373）。

        闭集里原先只有「上周做完的」那一格，模型面对这句只能选它，于是答
        「上周没有已结束的事务」—— 问这周答上周，方向反了还不报错。
        闭集缺一格不是模型的错，是闭集的错。
        """
        today = self._clock.today()
        monday = today - timedelta(days=today.weekday())
        start = datetime.combine(monday, datetime.min.time())
        end = datetime.combine(monday + timedelta(days=7), datetime.min.time())
        return self._answer_closed("", start, end, "这周")

    def counts_occurrences(self, text: str) -> bool:
        """这句在数某件定期的事做过几次吗（V1.364）？

        两条路都算，因为人会把动词省掉：

        * 有计数词 + 做过的痕迹（``is_done_count_question``）；
        * 有计数词 + **点得着一条带规则的事**（「这周日报几次」）。

        第二条必须要求「带规则」：不带规则的那条只有一次完成，
        「这周这件事几次」对它没有意义，交给正常理解层即可。
        """
        from ..cli.parse import is_done_count_question

        if is_done_count_question(text):
            return True
        if not re.search(r"(几次|几回|几天|多少次|多少回)", text):
            return False
        return any(
            t.title and _shares_enough(t.title, text)
            for t in self._tasks.list_open()
            if self._rule_words(t)
        )

    def _count_window(
        self, text: str
    ) -> tuple[datetime, datetime | None, str]:
        """数次数用哪段窗口。**默认本周**，不是今天。

        「这周做了几次」问的是成绩，答案天然按周读；而「今天几次」几乎
        不会有人问（今天做没做看清单就够了）。所以没有明确时间词时取本周，
        并把标签写进回执 —— 猜了哪段窗口必须说出来。
        """
        today = self._clock.today()
        now = self._clock.now()
        midnight = datetime.combine(today, datetime.min.time())
        monday = today - timedelta(days=today.weekday())
        start_of_week = datetime.combine(monday, datetime.min.time())

        if _YESTERDAY_RE.search(text):
            y = today - timedelta(days=1)
            return (
                datetime.combine(y, datetime.min.time()),
                midnight,
                "昨天",
            )
        if _LAST_WEEK_RE.search(text):
            return (
                start_of_week - timedelta(days=7),
                start_of_week,
                "上周",
            )
        if _TODAY_ONLY_RE.search(text):
            return (midnight, now + timedelta(seconds=1), "今天")
        if "这个月" in text or "本月" in text:
            return (midnight.replace(day=1), None, "这个月")
        found = _RANGE_TOKEN_RE.search(text)
        if found:
            amount, unit = int(found.group(1)), found.group(2)
            days = amount * {"天": 1, "周": 7, "个月": 30}[unit]
            return (now - timedelta(days=days), None, f"最近 {amount} {unit}")
        return (start_of_week, None, "这周")

    def _answer_missed(self) -> ChatReply | None:
        """「有什么漏了的吗」：报**过了点还没动的**那几条（V1.375）。

        两类都算漏：
        * 从前面顺延来的（``view.rollover``）—— 原定日已经过去；
        * 今天排着、钟点已经过了还没动的 —— 到点了却没动它。

        「没漏」也要说清是**按什么口径**算的：说「没有漏的」而不给口径，
        用户没法判断你是不是只看了提醒那张账（旧答复就是这么错的）。
        """
        now = self._clock.now()
        view = self._today.view()
        late: list = []
        seen: set[str] = set()
        for item in view.rollover.items:
            late.append(item.task)
            seen.add(item.task.id)
        for item in view.items:
            task = item.task
            if task.id in seen:
                continue
            # 截止时间与提醒时刻都算「该做的那一刻」（V1.375）：说了钟点的
            # 句子可能落成 `due_time`（截止）也可能只落 `reminder_time`
            # （叫我一下），两者任一已过就是过了点。
            moment = task.due_time or task.reminder_time
            if moment is not None and moment < now:
                late.append(task)
        if not late:
            total = len(view.items)
            if total == 0:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    "今天没排进来的事，也没有从前面顺延下来的 —— 没有漏的。",
                    suggestions=("今天该做什么", "全部未结束的事"),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"没有漏下的：今天排着的 {total} 件都还没过点，"
                "前面也没有顺延下来的。",
                suggestions=("今天该做什么",),
            )
        lines = []
        for task in late[:8]:
            # 说了钟点的显示钟点，比「今天」有用 —— 用户要判断「过了多久」，
            # 「今天 今天上午十点看日报」那种重复也一并消掉（V1.375 实测）。
            moment = task.due_time or task.reminder_time
            when = f"{moment:%H:%M}" if moment is not None else ""
            if not when and task.scheduled_for:
                when = speak_day(task.scheduled_for, self._clock.today())
            lines.append(_day_then_title(when, task.title))
        head = f"有 {len(late)} 件该动还没动："
        return ChatReply(
            ChatReplyKind.ANSWER,
            "\n".join([head, *lines]),
            items=tuple(self._detail_item(t) for t in late[:8]),
            suggestions=("今天该做什么", "我该先做哪件"),
        )

    def _answer_what_said(self, text: str) -> ChatReply | None:
        """「上次跟张总说的那件事是什么」—— 翻自己的流水，不靠印象（V1.449）。

        真机：「上次跟张总说的那件事是什么」落到澄清卡（「我没把握 —— 你是
        要记一件事，还是想看点什么？」）。这句话问的是**我说过的原话**，
        而那本账就在 ``conversation_turns`` 里 —— 让她猜，她会编出一句
        「像那么回事」的话；那是这本仓最不能出的错。

        判据三件一起满足才认：
        ① 句首就是「上次 / 上回 / 之前 / 那天 / 前几天 / 昨天」这类回指；
        ② 有「说 / 聊 / 提」；
        ③ 问的是「什么 / 啥 / 哪些 / 哪件」。
        缺一条就交回别的路由 —— 「上次说的那件事我办完了」是交代状态，
        不是来查账，多认一句就会把一句正事吞成一次查询。
        """
        if self._conversations is None:
            return None
        stripped = text.strip().rstrip("。！!")
        if not stripped.startswith(_RECALL_STARTS):
            return None
        if not any(w in stripped for w in ("说", "聊", "提")):
            return None
        if _RECALL_ASK_RE.search(stripped) is None:
            return None
        found = _RECALL_WHO_RE.search(stripped)
        if found is None:
            return None
        who = found.group(1).strip()
        if not who or who in ("这个", "那个", "他", "她", "我"):
            return None
        hits = self._conversations.said_before(who)
        if not hits:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"最近这些天我没找到跟「{who}」有关的原话 —— 我只答得出流水里"
                "真记着的，编不出来。",
                suggestions=("今天该做什么", "我在等什么"),
            )
        from .receipt import speak_day

        today = self._clock.today()
        lines: list[str] = []
        for turn in hits:
            day = date.fromisoformat(turn.created_at[:10])
            said = turn.text.strip().replace("\n", " ")
            if len(said) > 60:
                said = said[:60] + "…"
            lines.append(f"· {speak_day(day, today)}：「{said}」")
        if len(lines) == 1:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"跟「{who}」有关的，{lines[0][2:]}。",
                suggestions=("今天该做什么", f"{who}那边有什么要跟的"),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"跟「{who}」有关的原话，最近有这几句：\n" + "\n".join(lines),
            suggestions=("今天该做什么", f"{who}那边有什么要跟的"),
        )

    def _answer_chase_his(self, text: str) -> ChatReply | None:
        """「王总那边催得紧，先办他那件」—— 要的是**把那一件提上来**（V1.450）。

        此前这句落到「放到哪条脉络？」：一个刚交代过正事的人，被问「这是
        什么事」。它的答案不在模型手里 —— 王总名下挂着哪几件只有库知道。

        答两件事：**那一件是什么、什么时候**；以及一条可执行的话（挪到今天
        或先催一回）。**不做静默改库**：老板没说要改期，替他把日子挪了，
        明天那一屏就会少一条他不知道去哪了的活。
        """
        if _CHASE_RE.search(text) is None:
            return None
        found = _CHASE_WHO_RE.search(text)
        if found is None:
            return None
        who = found.group(1).strip()
        if not who or who in _NOT_A_PERSON:
            return None
        mine = [
            t
            for t in self._repo.list_open()
            if _shares_enough(who, t.title)
            or (t.waiting_on is not None and who in t.waiting_on.who_or_what)
        ]
        if not mine:
            return None
        from .receipt import speak_day

        today = self._clock.today()
        rows = []
        for task in mine[:3]:
            when = ""
            if task.scheduled_for is not None:
                when = f"{speak_day(task.scheduled_for, today)}，"
            elif task.due_time is not None:
                when = f"{speak_day(task.due_time.date(), today)} {task.due_time:%H:%M} 到期，"
            rows.append(f"· {task.title}（{when}{task.state.label}）")
        if len(rows) == 1:
            ask = f"要挪到今天、还是先催{who}一回？一句话就行。"
        else:
            ask = f"说先动哪一件，我替你挪到今天；要催{who}也直接说一声。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{who}那边挂着 {len(mine)} 件：\n" + "\n".join(rows) + f"\n{ask}",
            items=tuple(self._detail_item(t) for t in mine[:3]),
            suggestions=(f"催一下{who}", "今天该做什么"),
        )

    def _answer_state_ask(self, text: str) -> ChatReply | None:
        """「这个合同签了没有」—— 问的是**已在办的那一条到哪儿了**（V1.451）。

        真机里这句被当成一件事记了下来：库里多出一条叫「这个合同签了没有」
        的待办。问句落库是最坏的一种错 —— 他没交代任何事，明天那一屏却多
        出一条不知道是谁的活，而真那条（合同）一个字没动。

        三档回答，**都不改库**：
        ① 挑得出一条 → 说它现在什么状态、什么时候到期；
        ② 挑不出但库里有已完成/已放弃的 → 「那条已经办完了」；
        ③ 一条都对不上 → 「我这儿没有跟「X」有关的事在办」，并给出处。
        """
        found = _STATE_ASK_RE.search(text.strip())
        if found is None:
            return None
        subject = found.group(1).strip()
        ask = found.group(2)
        # 去掉没信息量的前缀：「这个合同」→「合同」；但「跟张总的合同」得留着。
        subject = re.sub(r"^(?:这个|那个|上次那个|上次的|刚才那个)", "", subject)
        # 句尾的「那件事 / 这个事」不带着问 ——「张三那件事批了吗」问的是张三。
        subject = re.sub(r"(?:那|这)(?:件事|个事|件)$", "", subject)
        subject = subject.strip("的，, ")
        if len(subject) < 2 or subject in _NOT_A_PERSON:
            return None
        opened = [
            t for t in self._repo.list_open() if _shares_enough(subject, t.title)
        ]
        from .receipt import speak_day

        today = self._clock.today()
        if opened:
            task = opened[0]
            # 「回话了吗 / 回复了吗」归**回音**那条线（V1.439/V1.442）：同一句
            # 问句问的是别人动没动，答「还没标完成」是另一件事。这里只借路，
            # 不另写一套口径 —— 那句「还没回音，从今早等到现在」已经钉住过。
            if any(w in ask for w in ("回话", "回复")):
                heard = self._answer_hear_back(subject, opened)
                if heard is not None:
                    return heard
            when = ""
            if task.scheduled_for is not None:
                when = f"排在{speak_day(task.scheduled_for, today)}"
            if task.due_time is not None:
                when += f"（{task.due_time:%m-%d %H:%M} 到期）" if when else (
                    f"{task.due_time:%m-%d %H:%M} 到期"
                )
            # 「签了没有 / 回话了没有」问的是**别人动没动**，那属于等候，不是
            # 「我还没开始」——同一句回执两套话。
            if any(w in ask for w in ("回话", "回复", "批")):
                head = (
                    f"「{task.title}」还没有回音 —— 状态是{task.state.label}"
                    + (f"，{when}" if when else "")
                    + "。有回音了说一声，我把这条收掉。"
                )
            else:
                head = (
                    f"「{task.title}」还没标完成 —— 状态是{task.state.label}"
                    + (f"，{when}" if when else "")
                    + "。做完了说一声，我记一笔。"
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                head,
                items=(self._detail_item(task),),
                suggestions=("今天该做什么", "还有几件没做完"),
            )
        closed = [
            t
            for t in self._repo.list_all()
            if _shares_enough(subject, t.title) and not t.is_open
        ]
        if closed:
            task = closed[0]
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"「{task.title}」已经{task.state.label}了"
                + (
                    f"（{speak_day(task.completed_at.date(), today)}）"
                    if task.completed_at is not None
                    else ""
                )
                + "。",
                suggestions=("今天该做什么",),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"我这儿没有跟「{subject}」有关的事在办 —— 要是另一件我没记下来的，"
            "说一句我就记上。",
            suggestions=("记一件事", "全部未结束的事"),
        )

    def _answer_done_tasks(self, text: str) -> ChatReply | None:
        """「我今天做了几件事」—— 数**标过完成的事务**（V1.451）。

        「做了几次」与「做了几件事」不是一件事：前者数次数（周期件一天做三回
        算三回），后者数件数。真机里这句落到「放到哪条脉络？」—— 问成绩的人
        被问「这是什么事」。
        """
        if _DONE_TASKS_RE.search(text) is None or "几次" in text:
            return None
        start, end, label = self._count_window(text)
        stop = end if end is not None else self._clock.now()
        done = [
            t
            for t in self._repo.list_all()
            if t.completed_at is not None and start <= t.completed_at < stop
        ]
        if not done:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}还没有标完成的事。",
                suggestions=("今天该做什么", "还有几件没做完"),
            )
        done.sort(key=lambda t: t.completed_at)
        lines = [f"· {t.title}（{t.completed_at:%H:%M}）" for t in done[:8]]
        more = "" if len(done) <= 8 else f"\n另有 {len(done) - 8} 件没列出来。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}标完了 {len(done)} 件：\n" + "\n".join(lines) + more,
            suggestions=("今天该做什么", "还有几件没做完"),
        )

    def _answer_due_when(self, text: str, context_ids: Sequence[str]) -> ChatReply | None:
        """「这件事什么时候到期」—— 答日期，不反问（V1.454）。

        三种指法都要接住：① 上一屏指着的那条（``context_ids``）；② 句子里
        点了名（「张总那件什么时候到期」）；③ 手上只有一条未结束的。
        三条都不成立时**说清按什么算不出来**，而不是给一句「我没把握」。
        """
        if _DUE_WHEN_RE.search(text) is None:
            return None
        # 「第二个什么时候到期」走既有那条（模型 + `named_ids` / 上一屏），
        # 序号的解析在那边有多处规矩（空屏回退、只认最近一屏）；在这里接一
        # 半会把它整条盖掉 —— V1.352 那条用例就是这么红的。
        if _ORDINAL_RE.search(text) is not None:
            return None
        from .receipt import speak_day

        today = self._clock.today()
        opened = list(self._repo.list_open())
        by_id = {t.id: t for t in opened}
        target = None
        # **点了名的先说话**（V1.493）：真机「销售周报什么时候到期」紧接在
        # 刚改期过「给张总回电话」之后问，上一屏 context_ids 指着回电话 ——
        # 先看 context 就答成了「回电话排在周五」，把问的那条「销售周报」晾在
        # 一边，且不报错。标题名 → 人名 → 松散长片段的顺序与下面原判据一致，
        # 任一命中唯一即止；都没命中才退回上一屏指着的那条。
        named = [t for t in opened if _shares_enough(text, t.title)]
        if len(named) == 1:
            target = named[0]
        if target is None:
            # 「张总那件什么时候到期」：标题是「跟张总过一下合同」，共同连续
            # 只有两个字，`_shares_enough` 的「不少于标题一半」够不着 —— 但带
            # 称谓的人名本身就是指名道姓（同 V1.453 `pick_target` 的同一条
            # 道理）。仍然只认唯一。
            from ..services.mutate import _person_words

            who = set(_person_words(text))
            if who:
                # 用**包含**比，不用集合相交：`_person_words` 从标题里取出的
                # 是「跟张总」（它前面那个字会一起被吞进来），句子里是
                # 「张总」—— 相交为空，包含成立。
                hit = [t for t in opened if any(w in t.title for w in who)]
                if len(hit) == 1:
                    target = hit[0]
        if target is None:
            # 带壳的标题（「这周五前把周报写完」）只被说了芯（「周报」）：
            # 连续对上 2 个字就算点到，仍只认唯一（V1.474）。
            loose = [t for t in opened if _longest_shared_run(t.title, text) >= 2]
            if len(loose) == 1:
                target = loose[0]
        if target is None:
            for task_id in context_ids:
                if task_id in by_id:
                    target = by_id[task_id]
                    break
        if target is None and len(opened) == 1:
            target = opened[0]
        if target is None:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "你问的是哪一件的截止？说个名字（或者先问我「今天该做什么」看一眼）。",
                suggestions=("今天该做什么", "全部未结束的事"),
            )
        bits: list[str] = []
        same_day = (
            target.due_time is not None
            and target.scheduled_for is not None
            and target.due_time.date() == target.scheduled_for
        )
        if target.scheduled_for is not None:
            bits.append(f"排在{speak_day(target.scheduled_for, today)}")
        if target.due_time is not None:
            # 同一格日子不再说第二遍（「排在明天；明天 10:00 到期」是机器抄库）
            if same_day:
                bits[-1] = (
                    f"排在{speak_day(target.scheduled_for, today)} "
                    f"{target.due_time:%H:%M} 截止"
                )
            else:
                bits.append(
                    f"{speak_day(target.due_time.date(), today)} "
                    f"{target.due_time:%H:%M} 到期"
                )
        if target.reminder_time is not None:
            bits.append(
                f"{speak_day(target.reminder_time.date(), today)} "
                f"{target.reminder_time:%H:%M} 提醒你"
            )
        body = "；".join(bits) if bits else "还没排日子，也没定截止"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{target.title}」{body}（{target.state.label}）。",
            items=(self._detail_item(target),),
            suggestions=("今天该做什么", "还有几件没做完"),
        )

    def _answer_away_when(self, text: str) -> ChatReply | None:
        """「我下周哪天不在」「下周什么时候出差」—— 读 ``away_days``，不猜（V1.456）。

        真机里这句落进澄清卡（问「你是想记一件事，还是想看点什么」）：
        答案就在那张表里，而话题里没有任何一条能被「反向追问」捞出来。
        窗口默认**未来七天**并写进回执（猜了哪段窗口必须说出来）。
        """
        if _AWAY_ASK_RE.search(text) is None:
            return None
        today = self._clock.today()
        start, end, label = self._day_window(text)
        aways = [a for a in self._away_between(start, end) if a.day <= end]
        if not aways:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}（{_span_words(start, end, today)}）没有哪天不在，照常排事。",
                suggestions=("这周我得盯哪几件事", "有哪些事拖太久了"),
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}你不在的是：{self._away_phrase(aways, today)}"
            f"（{len(aways)} 天）。那几天我不给你排事。",
            suggestions=("这周我得盯哪几件事", "今天该做什么"),
        )

    def _answer_itinerary(self, text: str) -> ChatReply | None:
        """「帮我把下周的行程列一下」—— 列出来，不是记一条待办（V1.456）。

        真机里它被记成一条叫「把下周的行程列一下」的待办，回执还写着
        「今天不用惦记它」—— 他要的是**看**，落库等于把问题变成负担。
        """
        if _ITINERARY_RE.search(text) is None:
            return None
        today = self._clock.today()
        start, end, label = self._day_window(text)
        try:
            scheduled = [
                t
                for t in self._repo.list_open()
                if t.scheduled_for is not None and start <= t.scheduled_for <= end
            ]
        except Exception as exc:  # noqa: BLE001 —— 读不动就说读不动
            log.warning("【行程】排期读不出来：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"{label}的行程我没读出来：{type(exc).__name__}。",
            )
        scheduled.sort(key=lambda t: (t.scheduled_for, t.due_time or datetime.max))
        aways = [a for a in self._away_between(start, end) if a.day <= end]
        lines: list[str] = []
        if aways:
            # 连着三天出差要念成一段（`_away_phrase`），不能一天一行 ——
            # 一天一行听上去像三趟差（与 V1.424 同一条）。
            lines.append(f"· {self._away_phrase(aways, today)}，不排事")
        for task in scheduled:
            when = f"{task.due_time:%H:%M} " if task.due_time is not None else ""
            lines.append(f"· {task.scheduled_for:%m-%d}　{when}{task.title}")
        span_words = _span_words(start, end, today)
        head = span_words if label in span_words else f"{label}（{span_words}）"
        if not lines:
            body = f"{head}是空的 —— 还没排事，也没记出差。"
        elif len(lines) == 1:
            body = f"{head}只有一件：\n{lines[0]}"
        else:
            body = f"{head}一共 {len(lines)} 件：\n" + "\n".join(lines)
        return ChatReply(
            ChatReplyKind.ANSWER,
            body,
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _answer_trip(self, text: str) -> ChatReply | None:
        """「出差这几天有什么事要我跟进」—— 窗口**按出差那几天算**（V1.456）。

        真机落进澄清卡。它其实是一个很自然的秘书问法：「我出差那几天，
        有什么得盯着」。窗口取库里记着的**最近一段不在**，说清楚是哪几天。
        """
        if _TRIP_ASK_RE.search(text) is None:
            return None
        today = self._clock.today()
        aways = [a for a in self._away_between(today, today + timedelta(days=60))]
        if not aways:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "我这儿没记着你要出差 —— 哪天不在跟我说一句，我好替你挡排期。",
                suggestions=("这周我得盯哪几件事", "今天该做什么"),
            )
        start, end = aways[0].day, aways[0].day
        for item in aways[1:]:
            if item.day == end + timedelta(days=1) and item.note == aways[0].note:
                end = item.day
                continue
            break
        span_words = _span_words(start, end, today)
        try:
            due = [
                t
                for t in self._repo.list_open()
                if t.scheduled_for is not None and start <= t.scheduled_for <= end
            ]
        except Exception as exc:  # noqa: BLE001 —— 读不动就说读不动
            log.warning("【出差】那几天的排期读不出来：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"{span_words}的排期我没读出来：{type(exc).__name__}。",
            )
        due.sort(key=lambda t: (t.scheduled_for, t.due_time or datetime.max))
        if not due:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{span_words}你在「{aways[0].note}」，那几天一件都没排 —— 干净。",
                suggestions=("这周我得盯哪几件事", "今天该做什么"),
            )
        lines = [
            f"· {t.scheduled_for:%m-%d}　"
            + (f"{t.due_time:%H:%M} " if t.due_time is not None else "")
            + t.title
            for t in due[:6]
        ]
        more = f"\n另有 {len(due) - 6} 件。" if len(due) > 6 else ""
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{span_words}你在「{aways[0].note}」，那几天排着 {len(due)} 件：\n"
            + "\n".join(lines)
            + more,
            items=tuple(self._detail_item(t) for t in due[:6]),
            suggestions=("这周我得盯哪几件事", "有哪些事拖太久了"),
        )

    def _answer_remaining(self, text: str) -> ChatReply | None:
        """「这周还剩什么事没做完」—— 数**没结束**的，不是已结束的（V1.457）。

        真机把这句答成「本周没有已结束的事务」：`结束` 那个词把句子送进了
        「做了什么」的格子，而「剩」与「做了」是相反的两件事 —— 答反了
        不抛异常、不写日志，用户只看到一句与自己无关的答复。
        """
        if _REMAIN_RE.search(text) is None:
            return None
        # ③ **没有窗口就不接**：「手头还有哪些事」问的是总量（那条路数全部，
        #    V1.387）；这里默认窗口是「未来七天」，接过来就把一句问总数的话
        #    变成一个有范围的答复，还少念几件。只有说清了哪段日子（或说
        #    「没做完」）才由这里答。
        if _REMAIN_WINDOW_RE.search(text) is None and _REMAIN_UNDONE_RE.search(text) is None:
            return None
        # ① 计数疑问（「还剩几件」「总共还有几条」）走既有那条按总量答的路
        #    （V1.387）—— 它数的是**全部**，不按窗口切；这里接会答成「未来
        #    七天还剩 2 件」，把一句问总数的话变成一个范围。
        if _REMAIN_COUNT_RE.search(text) is not None:
            return None
        # ② 「今天没做完的都挪到明天」（V1.418）里也有「没做完」，但那是**要
        #    动库**的句子 —— 判据直接用 `plan_mutation`，不另写一套动词表。
        from ..services.mutate import plan_mutation

        if plan_mutation(text, self._clock.today()) is not None:
            return None
        today = self._clock.today()
        start, end, label = self._day_window(text)
        try:
            opened = [t for t in self._repo.list_open()]
        except Exception as exc:  # noqa: BLE001 —— 读不动就说读不动
            log.warning("【剩】读不出来：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"没读出来手上还剩什么：{type(exc).__name__}。",
            )
        inside = [
            t
            for t in opened
            if t.scheduled_for is not None and start <= t.scheduled_for <= end
        ]
        unscheduled = [t for t in opened if t.scheduled_for is None]
        inside.sort(key=lambda t: (t.scheduled_for, t.due_time or datetime.max))
        if not inside and not unscheduled:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}手上没有剩的了 —— 都清完了。",
                suggestions=("今天该做什么", "有什么提醒"),
            )
        lines = [
            f"· {t.scheduled_for:%m-%d}　"
            + (f"{t.due_time:%H:%M} " if t.due_time is not None else "")
            + t.title
            for t in inside
        ]
        head = (
            f"{label}还剩 {len(inside)} 件：\n" + "\n".join(lines)
            if inside
            else f"{label}没有排着日子的事"
        )
        if unscheduled:
            names = "、".join(f"「{t.title}」" for t in unscheduled[:4])
            more = f" 等 {len(unscheduled)} 件" if len(unscheduled) > 4 else ""
            head += f"\n另有{names}{more}还没排日子。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            head,
            items=tuple(self._detail_item(t) for t in inside[:6]),
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _day_window(self, text: str):
        """这句话问的是哪一段日子（V1.456）。默认**未来七天**并带上标签。"""
        today = self._clock.today()
        if re.search(r"下个月|下月", text):
            first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
            nxt = (first + timedelta(days=32)).replace(day=1)
            return first, nxt - timedelta(days=1), "下个月"
        if re.search(r"下周|下个星期|下礼拜", text):
            monday = today + timedelta(days=7 - today.weekday())
            return monday, monday + timedelta(days=6), "下周"
        if re.search(r"这周|本周|这个星期|这礼拜", text):
            monday = today - timedelta(days=today.weekday())
            return monday, monday + timedelta(days=6), "这周"
        if "明天" in text:
            tomorrow = today + timedelta(days=1)
            return tomorrow, tomorrow, "明天"
        if "今天" in text:
            return today, today, "今天"
        return today, today + timedelta(days=6), "未来七天"

    def _answer_case_ask(self, text: str) -> ChatReply | None:
        """「合同那事现在什么情况」「报价单到哪一步了」（V1.458）。

        真机里这两句一句被**记成待办**、一句答「没找到你说的是哪一条。现在
        也没排进来的事务」—— 后一句还自相矛盾：库里明明两条都在。秘书被问
        「那事怎么样了」，答的应该是**那一格**：状态、日子、最近一条进展。
        """
        if _CASE_ASK_RE.search(text) is None:
            return None
        # 「…的进展怎么样」「我最近状态怎么样」走既有那条（它印草稿与完成
        # 标准，形状更全），这里只接**它答不上来的**几种说法：那事/这事 +
        # 什么情况 / 怎么样了 / 到哪一步。
        if "进展" in text or "状态" in text:
            return None
        subject = _CASE_SUBJECT_RE.sub("", text)
        subject = re.sub(r"[。.!！…？?]+$", "", subject.strip())
        words = re.sub(
            r"(?:那事|那件事|这事|这件事|这个事|那件|这件|目前|现在|最近|已经|的)+",
            " ",
            subject,
        ).strip()
        # 「合同谈得怎么样了」：主语后面常挂一个「谈得/聊得/办得」，
        # 它是问句的壳，不是那件事的名字 —— 留着就认不出是哪一条。
        words = re.sub(r"(?:谈|聊|说|办|做|弄|推|走)得$", "", words).strip()
        # 两类主语**不接**：①时间是范围词（「这周怎么样」是周回顾）；②纯指代
        # （「那个项目进展怎么样」）—— 后者该问「你说的是哪一条」，而不是
        # 断言「我这儿没有对得上的事」：他指的可能是三条里的任意一条。
        if not words or words in _CASE_STOP_SUBJECTS:
            return None
        if _CASE_POINTER_RE.match(words) is not None:
            return None
        task = self._resolve_task(words)
        if task is None:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"我这儿没有跟「{words}」对得上的事 —— 要是另一件没记下来的，"
                "说一句我就记上。",
                suggestions=("今天该做什么", "这周我得盯哪几件事"),
            )
        bits: list[str] = [task.state.label]
        today = self._clock.today()
        if task.scheduled_for is not None:
            bits.append(f"排在{speak_day(task.scheduled_for, today)}")
        if task.waiting_on is not None:
            bits.append(f"在等{task.waiting_on.who_or_what}")
        if task.due_time is not None:
            bits.append(f"{task.due_time:%m-%d %H:%M} 截止")
        latest = ""
        try:
            records = self._tasks.records_of(task.id)
        except Exception as exc:  # noqa: BLE001 —— 读不动就说读不动
            log.warning("【情况】记录读不出来（%s）：%s", task.id, exc, exc_info=True)
            records = []
        if records:
            # 只用**能念成人话**的那几条（`_timeline_phrase`）：建单那条
            # 记录的内容是入库键（「[动作] （意图待澄清）」），念出来等于
            # 把库里的机器话贴到脸上。
            for record in reversed(records):
                if record.type not in _CASE_TALK_TYPES:
                    continue
                said = _timeline_phrase(record)
                if said:
                    when = speak_day(record.ts.date(), today)
                    latest = f"\n最近一条（{when}）：{said}"
                    break
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"「{task.title}」—— {'，'.join(bits)}。" + latest,
            items=(self._detail_item(task),),
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _answer_forgot(self, text: str) -> ChatReply | None:
        """「有什么我忘了交代的」—— 答**我这儿还欠着的那几件**（V1.461）。

        秘书被问这句，能答的只有三格：还在等别人回话的、还没排日子的、今明
        两天到期却没设提醒的。此前这句落澄清卡（「你是要记一件事，还是想看
        点什么」）—— 把一个秘书该答的问题变成让他解释自己。
        """
        if _FORGOT_RE.search(text) is None:
            return None
        today = self._clock.today()
        tomorrow = today + timedelta(days=1)
        try:
            opened = self._repo.list_open()
        except Exception as exc:  # noqa: BLE001 —— 读不动就说读不动
            log.warning("【忘】读不出来：%s", exc, exc_info=True)
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"没读出来手上还有什么：{type(exc).__name__}。",
            )
        waiting = [t for t in opened if t.waiting_on is not None]
        loose = [t for t in opened if t.scheduled_for is None]
        bare = [
            t
            for t in opened
            if t.scheduled_for in (today, tomorrow) and t.reminder_time is None
        ]
        if not (waiting or loose or bare):
            return ChatReply(
                ChatReplyKind.ANSWER,
                "没有漏下的 —— 手上的都排了日子、也有人盯着。",
                suggestions=("今天该做什么", "这周我得盯哪几件事"),
            )
        blocks: list[str] = []
        if waiting:
            who = "、".join(
                sorted({t.waiting_on.who_or_what for t in waiting if t.waiting_on})
            )
            names = "、".join(f"「{t.title}」" for t in waiting[:3])
            more = f" 等 {len(waiting)} 件" if len(waiting) > 3 else ""
            blocks.append(f"· 还在等{who}回话：{names}{more}")
        if loose:
            names = "、".join(f"「{t.title}」" for t in loose[:3])
            more = f" 等 {len(loose)} 件" if len(loose) > 3 else ""
            blocks.append(f"· 还没排日子：{names}{more}")
        if bare:
            names = "、".join(f"「{t.title}」" for t in bare[:3])
            more = f" 等 {len(bare)} 件" if len(bare) > 3 else ""
            blocks.append(f"· 今明两天到期、没设提醒：{names}{more}")
        return ChatReply(
            ChatReplyKind.ANSWER,
            "这几件是悬着的：\n" + "\n".join(blocks),
            items=tuple(
                self._detail_item(t) for t in (waiting + loose + bare)[:6]
            ),
            suggestions=("今天该做什么", "还有几件没做完"),
        )

    def _answer_stuck(self, text: str) -> ChatReply | None:
        """「有哪些事拖太久了」—— 数「记下来几天了」（V1.452）。

        「挂了多久」用的是**被记下来**的那天，不是排期那天：排期只说明打算
        哪天做，不说明这件事已经等了多久（与 ``_stale_line`` 同一口径）。
        门槛 3 天：两天以内还在正常节奏里，天天念就是催命。
        """
        if _STUCK_RE.search(text) is None:
            return None
        today = self._clock.today()
        aged = []
        for task in self._repo.list_open():
            created = getattr(task, "created_at", None)
            if created is None:
                continue
            span = (today - created.date()).days
            if span >= 3:
                aged.append((span, task))
        if not aged:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "没有拖着的 —— 手上这几件都还没压到第三天。",
                suggestions=("今天该做什么", "还有几件没做完"),
            )
        aged.sort(key=lambda pair: pair[0], reverse=True)
        lines = [f"· {t.title}（挂了 {n} 天）" for n, t in aged[:5]]
        more = "" if len(aged) <= 5 else f"\n另有 {len(aged) - 5} 件也过了三天。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"拖着的有 {len(aged)} 件：\n" + "\n".join(lines) + more,
            items=tuple(self._detail_item(t) for _, t in aged[:5]),
            suggestions=("今天该做什么", "我该先做哪件"),
        )

    def _answer_chase_list(self, text: str) -> ChatReply | None:
        """「有没有该催的人」—— 数「等了几天」（V1.452）。

        判据是**跟进日到了没有**（``follow_up_at <= now``），不是「等得久不
        久」：跟进日就是当时说好的「到时候我问你一句」，到了没问才是失职。
        一件都没到也要说清「在等几件、还没到催的时候」—— 答「没有」而不给
        口径，用户没法判断你是不看账还是真没有。
        """
        if _CHASE_LIST_RE.search(text) is None:
            return None
        now = self._clock.now()
        waits = [t for t in self._repo.list_open() if t.kind is TaskKind.WAIT]
        if not waits:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "现在没有在等谁回话的事 —— 该催的人一个也没有。",
                suggestions=("今天该做什么", "有什么提醒"),
            )
        due = [
            t
            for t in waits
            if t.waiting_on is not None and t.waiting_on.follow_up_at is not None
            and t.waiting_on.follow_up_at <= now
        ]
        if not due:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"现在在等 {len(waits)} 件，都还没到该催的时候：\n"
                + "\n".join(
                    f"· {t.title}（等{t.waiting_on.who_or_what}"
                    + (
                        f"，{t.waiting_on.follow_up_at:%m-%d %H:%M} 再问"
                        if t.waiting_on is not None
                        and t.waiting_on.follow_up_at is not None
                        else ""
                    )
                    + "）"
                    for t in waits[:5]
                ),
                items=tuple(self._detail_item(t) for t in waits[:5]),
                suggestions=("我在等什么", "今天该做什么"),
            )
        lines = []
        for task in due[:5]:
            since = task.waiting_on.since if task.waiting_on is not None else None
            days = (now.date() - since.date()).days if since is not None else 0
            who = task.waiting_on.who_or_what if task.waiting_on is not None else "对方"
            lines.append(f"· {who}：「{task.title}」（等了 {days} 天）")
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"该催的有 {len(due)} 件：\n" + "\n".join(lines) + "\n催谁就说一句「催一下 X」。",
            items=tuple(self._detail_item(t) for t in due[:5]),
            suggestions=("我在等什么", "今天该做什么"),
        )

    def _answer_due_list(self, text: str) -> ChatReply | None:
        """「我最近有什么要交的」（V1.470）—— 念**还没结束、有截止**的那几件。

        真机落到澄清卡（「你是要记一件事，还是想看点什么？」）。截止与哪天
        在库里两列都有，这一句是秘书最该答得出的问题之一。按截止早晚排；
        过了期的单独标出来（说「已过」而不是把它混在「要交的」里）。
        """
        if _DUE_LIST_RE.search(text) is None:
            return None
        today = self._clock.today()
        opened = list(self._repo.list_open())
        dated = sorted(
            (t for t in opened if t.due_time is not None),
            key=lambda t: t.due_time,
        )
        # 「周五前有什么要交的」（V1.486）：说了哪一天之前就**只数到那天**
        # —— 此前把周六的也念了进来（问周五，答到大后天）。
        bound_label = ""
        if "前" in text or "之前" in text or "以前" in text:
            from ..cli.parse import parse_date_expr

            bound = parse_date_expr(text, today)
            if bound is not None and bound != today:
                dated = [t for t in dated if t.due_time.date() <= bound]
                bound_label = f"{speak_day(bound, today)}前"
        if bound_label and not dated:
            rest = [t for t in opened if t.due_time is not None]
            tail = (
                f"（手上 {len(rest)} 件有截止，都在之后）" if rest else ""
            )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{bound_label}没有要交的。{tail}",
                suggestions=("我最近有什么要交的", "今天该做什么"),
            )
        if not dated:
            if not opened:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    "手上还没事，也就没有要交的 —— 要办什么说一句，我记上。",
                    suggestions=("记一件事", "今天该做什么"),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"手上 {len(opened)} 件都没定截止日子 —— 谁要什么日子交，说一句我记上。",
                suggestions=("今天该做什么", "全部未结束的事"),
            )
        lines: list[str] = []
        for t in dated[:5]:
            when = speak_day(t.due_time.date(), today)
            late = "（已过）" if t.due_time.date() < today else ""
            lines.append(f"· {when} {t.due_time:%H:%M}{late}　{t.title}")
        more = "" if len(dated) <= 5 else f"\n另有 {len(dated) - 5} 件。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{bound_label}要交的有 {len(dated)} 件（按截止早晚）：\n" + "\n".join(lines) + more,
            items=tuple(self._detail_item(t) for t in dated[:5]),
            suggestions=("今天该做什么", "这周我得盯哪几件事"),
        )

    def _answer_overdue_list(self, text: str) -> ChatReply | None:
        """「哪些事已经过期了」（V1.473）—— 全库**过了截止还没结束**的那几条。

        真机落到澄清卡。与「漏了什么」（只看今天那屏）不同：这一句问的是
        全库的，跨天也要念出来（周一忘了交的预算，周三问也要在）。
        """
        if _OVERDUE_LIST_RE.search(text) is None:
            return None
        now = self._clock.now()
        today = self._clock.today()
        opened = list(self._repo.list_open())
        late = sorted(
            (
                t
                for t in opened
                if (t.due_time or t.reminder_time) is not None
                and (t.due_time or t.reminder_time) < now
            ),
            key=lambda t: t.due_time or t.reminder_time,
        )
        if not late:
            if not opened:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    "手上还没事，也就没有过期的 —— 要办什么说一句，我记上。",
                    suggestions=("记一件事", "今天该做什么"),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"没有过期的 —— 手上 {len(opened)} 件都没过截止。",
                suggestions=("今天该做什么", "我最近有什么要交的"),
            )
        lines: list[str] = []
        for t in late[:5]:
            due = t.due_time or t.reminder_time
            delta = now - due
            if delta.days >= 1:
                ago = f"过了 {delta.days} 天"
            elif delta.seconds >= 3600:
                ago = f"过了 {delta.seconds // 3600} 小时"
            else:
                ago = f"过了 {max(1, delta.seconds // 60)} 分钟"
            lines.append(
                f"· {speak_day(due.date(), today)} {due:%H:%M}　{t.title}（{ago}）"
            )
        more = "" if len(late) <= 5 else f"\n另有 {len(late) - 5} 件。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"已经过了截止时间的有 {len(late)} 件（过最久的排前面）：\n"
            + "\n".join(lines)
            + more,
            items=tuple(self._detail_item(t) for t in late[:5]),
            suggestions=("今天该做什么", "我最近有什么要交的"),
        )

    def _answer_no_deadline(self, text: str) -> ChatReply | None:
        """「哪些事没有截止时间」「还有什么事没安排时间」（V1.486）。

        真机都落澄清卡。两问分开答：没有截止 = ``due_time is None``；没排
        日子 = ``scheduled_for is None``。空的结果也要说清口径（「手上 N 件
        都定了截止」而不是一句「没有」）。
        """
        if _NO_SLOT_RE.search(text) is not None:
            label, miss = "没排日子", "scheduled_for"
        elif _NO_DUE_RE.search(text) is not None:
            label, miss = "没有截止时间", "due_time"
        else:
            return None
        opened = list(self._repo.list_open())
        bare = [t for t in opened if getattr(t, miss) is None]
        if not bare:
            if not opened:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    "手上还没事，也就没有没定时间的 —— 要办什么说一句，我记上。",
                    suggestions=("记一件事", "今天该做什么"),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"没有漏定的 —— 手上 {len(opened)} 件都定了。",
                suggestions=("今天该做什么", "全部未结束的事"),
            )
        lines = [f"· {t.title}" for t in bare[:5]]
        more = "" if len(bare) <= 5 else f"\n另有 {len(bare) - 5} 件。"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}的有 {len(bare)} 件：\n" + "\n".join(lines) + more,
            items=tuple(self._detail_item(t) for t in bare[:5]),
            suggestions=("今天该做什么", "全部未结束的事"),
        )

    def _answer_clash_ask(self, text: str) -> ChatReply | None:
        """「明天有没有撞车」（V1.477）—— 同刻压着两件的那几格，直接答。

        真机落到澄清卡。日子词用 ``parse_date_expr``（与别处同一份）；
        只认有钟点的同刻（``_clash_buckets`` 的口径），不另造一份判据。
        """
        if _CLASH_ASK_RE.search(text) is None:
            return None
        from ..cli.parse import parse_date_expr

        today = self._clock.today()
        day = parse_date_expr(text, today) or today
        want = "今天" if day == today else speak_day(day, today)
        tasks = [
            t
            for t in self._repo.list_open()
            if t.scheduled_for == day
        ]
        if not tasks:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{want}没有排进来的事，也就没有撞车的。",
                suggestions=("明天有什么安排", "今天该做什么"),
            )
        clashes = self._clash_buckets(tasks)
        if not clashes:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{want}没有撞车的 —— {len(tasks)} 件排在不同钟点。",
                items=tuple(self._detail_item(t) for t in tasks),
                suggestions=("明天有什么安排", "今天该做什么"),
            )
        body = "；".join(
            f"{slot} 那会儿撞了 {len(titles)} 件：{'、'.join(titles)}"
            for slot, titles in clashes
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{want}有撞车：{body}。挑一件挪个钟点就行（说「把某件挪到几点」）。",
            items=tuple(self._detail_item(t) for t in tasks),
            suggestions=("明天有什么安排", "今天该做什么"),
        )

    def _answer_first(self, text: str = "") -> ChatReply | None:
        """「我该先做哪件」—— 顺序来自参谋层，不在这里另排一遍（V1.376）。

        探针里这句被答成「今天上午十点看日报，就这一件」：它只看了今天视图。
        而一个秘书回答「先做哪件」时，第一顺位往往是**我欠出去的、已经逾期
        的那一件** —— 那条可能在今天视图里排得很靠后，甚至没排期。

        没有参谋层（未注入）或它给不出结果时，退回今天视图第一条 ——
        宁可给它今天这件，也不给一句「我算不出来」。

        点名了某一天（「明天最要紧的是什么」，V1.476）就**只答那一天**：
        此前它拿今天的「先动这件」去答「明天」的，屏幕上看着像答对了。
        """
        if text:
            from ..cli.parse import parse_date_expr

            today0 = self._clock.today()
            day = parse_date_expr(text, today0)
            if day is not None and day != today0:
                want = speak_day(day, today0)
                day_tasks = [
                    t
                    for t in self._repo.list_open()
                    if t.scheduled_for == day
                ]
                if not day_tasks:
                    return ChatReply(
                        ChatReplyKind.ANSWER,
                        f"{want}没有排进来的事 —— 不用先动哪一件。",
                        suggestions=("明天有什么安排", "今天该做什么"),
                    )
                day_tasks.sort(
                    key=lambda t: (
                        t.reminder_time or t.due_time or datetime.max,
                        t.title,
                    )
                )
                top_task = day_tasks[0]
                when = top_task.reminder_time or top_task.due_time
                clock = f"（{when:%H:%M}）" if when is not None else ""
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{want}先动这件：「{top_task.title}」{clock}。",
                    items=(self._detail_item(top_task),),
                    suggestions=("明天有什么安排", "今天该做什么"),
                )
        top = None
        if self._advisor is not None:
            report = self._advisor.report()
            if report is not None and report.top:
                top = report.top[0]
        if top is not None:
            task = self._tasks.get(top.task_id) if hasattr(self._tasks, "get") else None
            if task is not None:
                why = f"（{top.fact}）" if top.fact else ""
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    f"先动这件：「{task.title}」{why}。",
                    items=(self._detail_item(task, top.fact),),
                    suggestions=("今天该做什么", "全部未结束的事"),
                )
        view = self._today.view()
        if view.items:
            task = view.items[0].task
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"先动这件：「{task.title}」—— 今天排在最前面的就是它。",
                items=(self._detail_item(task),),
                suggestions=("今天该做什么",),
            )
        # 今天空着（V1.381）：被问「哪件最急」时答「最急的也要到明天才排上」
        # 等于没答。今天就这一件也说不出来时，就把**最近要动的那一件**端上
        # 来，并说清是哪天 —— 秘书不会让老板听完还得自己再问一遍。
        today = self._clock.today()
        upcoming = [
            t
            for t in self._repo.list_open()
            if t.scheduled_for is not None and t.scheduled_for > today
        ]
        if not upcoming:
            return None
        upcoming.sort(
            key=lambda t: (
                t.scheduled_for,
                t.reminder_time or t.due_time or datetime.max,
            )
        )
        task = upcoming[0]
        when = speak_day(task.scheduled_for, today)
        clock = ""
        if task.reminder_time is not None:
            clock = f" {task.reminder_time:%H:%M}"
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"今天还空着。最近要动的是「{task.title}」—— 排在{when}{clock}。",
            items=(self._detail_item(task),),
            suggestions=("今天该做什么", "明天该做什么"),
        )

    def _answer_fired(self, text: str) -> ChatReply:
        """「刚才提醒我什么」「今天有提醒漏了吗」—— 答**已经响过**的那几条（V1.368）。

        为什么必须自己答：延后行会销账、``reminder_time`` 会推到下一次，
        一条送达过的提醒在库面上留不下任何能顺着找回来的东西，除了
        ``reminder_fired`` 这张审计账。交给模型，它会照着「接下来有什么」
        编一句像样的话。

        窗口默认**今天**（问「刚才」的人不会想听昨天的事），说「昨天」才换
        昨天 —— 与 ``_count_window`` 默认本周相反，因为「提醒过」天然指刚才。
        """
        today = self._clock.today()
        now = self._clock.now()
        midnight = datetime.combine(today, datetime.min.time())
        if "昨天" in text:
            start, end, label = midnight - timedelta(days=1), midnight, "昨天"
        else:
            start, end, label = midnight, now + timedelta(seconds=1), "今天"
        fired = self._tasks.fired_reminders(start, end)
        if not fired:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}到点还没提醒过什么。",
                suggestions=("今天该做什么", "有什么提醒"),
            )
        # 同一件事今天可能响过两次（延后到期是**新的一次打扰**），按事务
        # 聚成一条，取最后一次 —— 用户问「刚才」时，他要的是最近那句。
        grouped: dict[str, list] = {}
        for record in fired:
            grouped.setdefault(record.task_id, []).append(record)
        titles = {t.id: t.title for t in self._repo.list_all()}
        lines: list[str] = []
        untouched = 0
        for task_id, moments in grouped.items():
            last = moments[-1]
            title = titles.get(task_id)
            after = self._after_words(task_id, last)
            if title is None:
                title, after = "已删掉的一条", ""
            elif after == _NOT_TOUCHED:
                untouched += 1
            suffix = f" —— {after}" if after else ""
            lines.append(f"  {last.ts:%H:%M} {title}{suffix}")
        # 最近的排最前：问「刚才」的人先要看到刚才那条。
        lines.reverse()
        head = f"{label}到点提醒过 {len(grouped)} 次"
        if untouched:
            head += f"，其中 {untouched} 次还没动"
        return ChatReply(
            ChatReplyKind.ANSWER,
            head + "：\n" + "\n".join(lines),
            suggestions=("今天该做什么", "有什么提醒"),
        )

    def _recap_today(self, text: str) -> ChatReply | None:
        """「刚才我说了什么 / 几件事」—— 把今天交代过的事**摆回去**（V1.390）。

        真机实测：一段对话里刚记了三件，问「刚才我说了几件事」，答的是
        「刚才您只说了「今天好累」「你帮我盯着点」「明天几点有空」，没提具体
        要办的事」—— 它读的是最近三条**闲聊**，而那三件不在窗口里。

        这一句对老板的意思是「我交代的你接住了吗」，答案在库里（今天新建的
        事务），不在最近三条对话里。所以这句必须自己答，不能交给模型照着
        上下文猜 —— 猜出来的「没提具体要办的事」比不答更糟。
        """
        if not _asks_recap(text):
            return None
        today = self._clock.today()
        label, start, end = _recap_window(text, today)
        made = [t for t in self._tasks.created_since(start) if t.created_at < end]
        if not made:
            # 「今天」与「昨天」不能共用一句话：说「今天还没记下」是答复，
            # 说成「昨天还没记下」却像在否认他昨天做过的事（V1.393）。
            if label == "今天":
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    "今天还没记下要办的事 —— 刚才那几句都是聊天。",
                    suggestions=("今天该做什么", "记一件事"),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}没有记下要办的事。",
                suggestions=("今天该做什么", "还有几件没做完"),
            )
        lines: list[str] = []
        for task in made:
            day = task.scheduled_for
            head = speak_day(day, today) if day is not None else "还没排日子"
            # 标题常带「明天」（那是照老板的说法留的），前面再写一遍就是
            # 「明天　明天上午十点…」（V1.388 同一条判据，共用一份）。
            line = _day_then_title(head, task.title)[len("· ") :]
            # **已经放下的照旧列出来**：老板问「我说了几件」，答「2 件」而
            # 他明明说了 3 件，等于把自己刚做过的事抹掉了。放在行尾标注，
            # 数量才对得上账。
            if not task.is_open:
                line += "（已放下）" if task.state is TaskState.DROPPED else "（已办完）"
            lines.append("  " + line)
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}你交代了 {len(made)} 件，都记下了：\n" + "\n".join(lines),
            suggestions=("今天该做什么", "还有几件没做完"),
        )

    def _after_words(self, task_id: str, fired: Any) -> str:
        """那条提醒响过之后，这件事被怎么了（V1.368）。

        这一句是回执的价值所在：「提醒过你 14:30 跟张总碰头」不解决问题，
        「提醒过你，你后来延到 15:10」才解决问题。
        """
        try:
            records = self._tasks.records_of(task_id)
        except Exception:      # noqa: BLE001 —— 读不到就当没动过，别让一句话崩掉
            log.warning("读提醒之后的记录失败，这一句按「没动过」答", exc_info=True)
            return _NOT_TOUCHED
        later = [
            r for r in records
            if r.ts > fired.ts
            and r.type is not RecordType.REMINDER_FIRED
        ]
        if not later:
            return _NOT_TOUCHED
        seen_done = False
        seen_snooze: str | None = None
        for record in later:
            if record.type is RecordType.OCCURRENCE_DONE:
                seen_done = True
            elif record.type is RecordType.STATUS_CHANGE and "→ 已完成" in (
                record.content or ""
            ):
                seen_done = True
            elif record.type is RecordType.NOTE and (record.content or "").startswith(
                "延后到 "
            ):
                seen_snooze = record.content.replace("延后到 ", "")
        if seen_done:
            return "已经标完成了"
        if seen_snooze:
            return f"你后来延到 {seen_snooze}"
        return "动过一下（看了或者改了）"

    def _answer_done_count(self, text: str) -> ChatReply:
        """「这周看日报做了几次」—— 数记录，不猜（V1.364）。

        这个数字只有一处真源：``task_records`` 里的 ``occurrence_done``。
        不拿「事务完成了没有」凑数（那会把每天的同一件事数成七件），
        也不让模型算（它看不见记录表，答出来只能是个像样的数）。
        """
        start, end, label = self._count_window(text)
        records = self._same_day_once(self._tasks.done_occurrences(start, end))
        # 点名就只答那一条：问「看日报」的时候，别把打卡也堆上来。
        named = [
            t for t in self._repo.list_all()
            if t.title and _shares_enough(t.title, text)
        ]
        if len(named) == 1:
            only = named[0]
            mine = [r for r in records if r.task_id == only.id]
            if not mine:
                return ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{label}「{only.title}」还没标过完成。"
                    "做完的时候说一句「看日报做完了」，我就记一笔。",
                    suggestions=("今天该做什么",),
                )
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}「{only.title}」做了 {len(mine)} 次"
                f"（{self._days_words(mine, label)}）。",
                suggestions=("今天该做什么", "有什么提醒"),
            )
        if not records:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}还没有哪件定期的事记过完成。"
                "做完的时候说一句「看日报做完了」，我就记一笔。",
                suggestions=("今天该做什么",),
            )
        grouped: dict[str, list[datetime]] = {}
        for record in records:
            grouped.setdefault(record.task_id, []).append(record)
        titles = {t.id: t.title for t in self._repo.list_all()}
        lines = [f"{label}标过完成的 {len(grouped)} 件定期的事："]
        for task_id, moments in grouped.items():
            title = titles.get(task_id) or "已删掉的一条"
            lines.append(
                f"  {title} —— {len(moments)} 次"
                f"（{self._days_words(moments, label)}）"
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            "\n".join(lines),
            suggestions=("今天该做什么", "有什么提醒"),
        )

    @staticmethod
    def _same_day_once(records: Sequence) -> list:
        """同一件事在同一天只算一次。

        为什么需要：点两次「标完成」很正常（点错了、以为没点上），而推进
        指针的动作是**幂等错方向**的 —— 第二次会把下一次再往后推一天。
        记录里因此会有两条，答「做了 2 次」就把一件一天的事说成了两件。
        """
        seen: set[tuple[str, date]] = set()
        kept: list = []
        for record in records:
            key = (record.task_id, record.ts.date())
            if key in seen:
                continue
            seen.add(key)
            kept.append(record)
        return kept

    def _days_words(self, moments: Sequence, label: str) -> str:
        """哪几天做的。周内说「周一」，跨周就说月日 —— 别混着说。

        同一句回执里既有「周一」又有「12 月 3 日」读着别扭，所以按**窗口**
        决定口径：本周 / 上周说星期几，其余一律说月日。

        收记录也收时刻：两种都是在问「那是哪一天」。
        """
        stamps = [getattr(m, "ts", m) for m in moments]
        days = sorted({s.date() for s in stamps})
        weekly = label in ("这周", "上周", "本周")
        names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        if weekly:
            words = [names[d.weekday()] for d in days]
        else:
            words = [f"{d.month} 月 {d.day} 日" for d in days]
        return "、".join(words)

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

    def _answer_week(self, *, next_week: bool = False) -> ChatReply:
        """这周（今天起七天）或下周（下周一~周日）要盯的几件（V1.346 / V1.377）。

        不重排、不算分：这一屏回答的是「这周都有什么」，按天读最顺。
        分数与排序属于「今天先动哪件」，混进来就变成第二份今天视图。

        ``next_week`` 不是「今天起第 8 天」而是**下周一到下周日**：用户说
        「下周有什么安排」指的是那个周，不是往后推七天（V1.377）。
        """
        today = self._clock.today()
        if next_week:
            start = today + timedelta(days=7 - today.weekday())
            end = start + timedelta(days=6)
        else:
            start, end = today, today + timedelta(days=6)
        tasks = self._repo.list_open_between(start, end)
        # 「到 12 月 20 日」要在「到」后面留空格：中文里那是两个词，
        # 挤成「到12 月 20 日」读起来像手滑（Web 实测抓到的）。
        day_words = self._day_words(end)
        span = f"{self._day_words(start)}到{' ' if day_words[:1].isdigit() else ''}{day_words}"
        if next_week:
            head, empty = f"下周（{span}）", "还没排进来的事。要不要现在定两件？"
        else:
            head, empty = f"这周（从今天到{' ' if day_words[:1].isdigit() else ''}{day_words}）", "没有排进来的事。要不要我先替你排几件？"
        # 「下周约李总吃饭」还没排日子 → 它不在这一屏里，而它的名字里就是
        # 「下周」（V1.377 实测）。只认标题里明说下周这一种，且只说一句：
        # 这是提醒，不是把没排期的往这段日子里塞（那要由用户定）。
        loose = self._unscheduled_next_week() if next_week else []
        tail = ""
        if loose:
            tail = "\n另外「" + "」「".join(t.title for t in loose[:3]) + "」名字里说了下周，还没定日子。"
        # 这一周他哪天不在（V1.422）：清单只写着「那天有几件」，
        # 而他很可能会照着这张单一格一格往里塞事。
        _away = self._away_between(start, end)
        if _away:
            tail += "\n不在的日子：" + self._away_phrase(_away, today)
        if not tasks:
            # 空清单也要把事实交出去（V1.422 真机）：没有 facts 时措辞层
            # 会把「不在的日子」读成「定了一件事：下周三去上海出差」——
            # 「不在」这个词一旦被读成排进去的事，整段总结就反了。
            empty_facts: list[tuple[str, str]] = [
                ("下周" if next_week else "这周", f"{self._day_words(start)} 到 {self._day_words(end)}"),
                ("几件", "0 件"),
            ]
            if _away:
                empty_facts.append(
                    (
                        "不在的日子",
                        self._away_phrase(_away, today) + "（那几天不排事）",
                    )
                )
            if loose:
                empty_facts.append(("名字里说下周但没定日子", "、".join(t.title for t in loose[:3])))
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{head}{empty}{tail}",
                suggestions=("全部未结束的事", "今天该做什么"),
                facts=tuple(empty_facts),
            )
        lines = []
        for i, task in enumerate(tasks, 1):
            line = f"{i}. {self._day_words(task.scheduled_for)}　{task.title}"
            if task.due_time is not None and task.due_time.date() != task.scheduled_for:
                line += f"（截止{self._day_words(task.due_time.date())}）"
            lines.append(line)
        facts: list[tuple[str, str]] = [
            ("下周" if next_week else "这周", f"{self._day_words(start)} 到 {self._day_words(end)}"),
            ("几件", f"{len(tasks)} 件"),
        ]
        for i, task in enumerate(tasks, 1):
            when = self._day_words(task.scheduled_for)
            if task.due_time is not None and task.due_time.date() != task.scheduled_for:
                when += f"，截止{self._day_words(task.due_time.date())}"
            facts.append((f"第 {i} 件", f"{when}　{task.title}"))
        if _away:
            facts.append(
                (
                    "不在的日子",
                    self._away_phrase(_away, today) + "（那几天不排事）",
                )
            )
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{head}有 {len(tasks)} 件：\n" + "\n".join(lines) + tail,
            items=tuple(self._detail_item(t) for t in tasks),
            suggestions=("今天该做什么", "哪条最该先做"),
            facts=tuple(facts),
        )

    def _answer_weekend(self, text: str) -> ChatReply | None:
        """「周末有什么安排」「下周末呢」（V1.487）。

        真机两句都答错了：「周末有什么安排」落今天视图；「下周末呢」被
        「下周」抢去答了整周（还把周一的念出来）。周末是周六+周日两天。
        """
        m = _WEEKEND_RE.search(text)
        if m is None or not any(a in text for a in _TOMORROW_ASKS):
            return None
        if any(w in text for w in _RESCHEDULE_WORDS):
            return None
        today = self._clock.today()
        mon = today - timedelta(days=today.weekday())
        which = m.group("which") or "这"
        if which in ("上", "下下"):
            return None
        base = mon + timedelta(days=7 if which == "下" else 0)
        sat, sun = base + timedelta(days=5), base + timedelta(days=6)
        start = max(sat, today) if which != "下" else sat
        label = "下周末" if which == "下" else "这个周末"
        tasks = self._repo.list_open_between(start, sun)
        span = f"{self._day_words(sat)}到 {self._day_words(sun)}"
        if not tasks:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{label}（{span}）没有排进来的事 —— 好好歇着。",
                suggestions=("这周有什么安排", "下周有什么安排"),
            )
        lines = [
            f"{i}. {self._day_words(t.scheduled_for)}　{t.title}"
            for i, t in enumerate(tasks, 1)
        ]
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{label}（{span}）有 {len(tasks)} 件：\n" + "\n".join(lines),
            items=tuple(self._detail_item(t) for t in tasks),
            suggestions=("下周有什么安排", "今天该做什么"),
        )

    def _answer_month(self, text: str) -> ChatReply:
        """「这个月有什么安排」「下个月有什么安排」（V1.478）。

        周视图有 ``_answer_week``，月此前没有 —— 两句都落进今天视图（「今天
        就一件…」），屏幕上看着像答对了：确实有事，只是那是一个月的。
        """
        today = self._clock.today()
        if re.search(r"下个月|下月", text):
            first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
            label = "下个月"
        else:
            first = today.replace(day=1)
            label = "这个月"
        nxt = (first + timedelta(days=32)).replace(day=1)
        end = nxt - timedelta(days=1)
        return self._answer_span(first, end, label, empty_suffix="要不要现在定两件？")

    def _answer_span(
        self, start: date, end: date, label: str, *, empty_suffix: str = ""
    ) -> ChatReply:
        """一段日子（月 / 「最近 N 天 / 接下来 N 周」）里排着的事（V1.478 / V1.480）。

        周有 ``_answer_week``、日有 ``_answer_on_day``，月与任意长度的一段
        共用这里：只清点、不排序、不排分。
        """
        tasks = self._repo.list_open_between(start, end)
        span = f"{self._day_words(start)}到 {self._day_words(end)}"
        head = f"{label}（{span}）"
        if not tasks:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{head}没有排进来的事。{empty_suffix}",
                suggestions=("今天该做什么", "下周有什么安排"),
                facts=((label, f"{self._day_words(start)} 到 {self._day_words(end)}"), ("几件", "0 件")),
            )
        lines = [
            f"{i}. {self._day_words(task.scheduled_for)}　{task.title}"
            + (
                f"（截止{self._day_words(task.due_time.date())}）"
                if task.due_time is not None
                and task.due_time.date() != task.scheduled_for
                else ""
            )
            for i, task in enumerate(tasks, 1)
        ]
        facts: list[tuple[str, str]] = [
            (label, f"{self._day_words(start)} 到 {self._day_words(end)}"),
            ("几件", f"{len(tasks)} 件"),
        ]
        for i, task in enumerate(tasks, 1):
            facts.append((f"第 {i} 件", f"{self._day_words(task.scheduled_for)}　{task.title}"))
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"{head}有 {len(tasks)} 件：\n" + "\n".join(lines),
            items=tuple(self._detail_item(t) for t in tasks),
            suggestions=("今天该做什么", "下周有什么安排"),
            facts=tuple(facts),
        )

    def _unscheduled_next_week(self) -> list:
        """没排日子、但标题里明说了「下周」的那几条（V1.377）。

        「记一件事：下周约李总吃饭」记下时不带日子，于是问「下周有什么安排」
        这一屏里没有它 —— 而它的名字里就是下周。用户读到「下周还没排进来的
        事」时，会以为库里真的只有空档。这里只挑出它们说一句，不替用户定日子。
        """
        return [
            t
            for t in self._repo.list_open()
            if t.scheduled_for is None and any(w in (t.title or "") for w in _NEXT_WEEK_WORDS)
        ]

    def _answer_review(self) -> ChatReply:
        """「总结一下这周」：一段话说清做完什么、卡在哪、下周接手什么（V1.378）。

        与 :meth:`_answer_week` 是**两个问题**：那一屏回答「这周都有什么」，
        这一屏回答「这周过得怎么样」。探针里问总结拿到的是「这周有三件，
        先办今天上午十点看日报」—— 内容全对，答的是「接下来做什么」。
        所以这里不列待办清单，只报四段事实：做成的、放下的、在等的、
        还没排日子的，末尾一句「先动哪件」。**不评价、不打分**（〇.8.6）。
        """
        today = self._clock.today()
        monday = today - timedelta(days=today.weekday())
        start = datetime.combine(monday, datetime.min.time())
        end = datetime.combine(monday + timedelta(days=7), datetime.min.time())
        closed = self._repo.list_closed_between(start, end)
        done = [t for t in closed if t.state is TaskState.DONE]
        dropped = [t for t in closed if t.state is TaskState.DROPPED]
        open_all = self._repo.list_open()
        waiting = [t for t in open_all if getattr(t, "waiting_on", None) is not None]
        loose = [t for t in open_all if t.scheduled_for is None]
        scheduled_open = [t for t in open_all if t.scheduled_for is not None]
        if not (done or dropped or open_all):
            return ChatReply(
                ChatReplyKind.ANSWER, "这周库里还什么都没有。要不要先说一件要办的事？",
                suggestions=("今天该做什么",),
            )
        names = lambda items, n=2: "、".join(f"「{t.title}」" for t in items[:n])
        parts: list[str] = []
        if done:
            parts.append(f"做完 {len(done)} 件，{names(done)}")
        if dropped:
            parts.append(f"放下 {len(dropped)} 件（不算做完），{names(dropped, 1)}")
        if waiting:
            parts.append(f"{len(waiting)} 件在等别人回话，{names(waiting, 1)}")
        # 「手上还排着几件」一定要说：只报做完与悬着的，模型会把这周说成
        # 「就这一件」（V1.378 真机实测）—— 事实表里没有的那一段，它会自己编。
        if scheduled_open:
            parts.append(f"还排着 {len(scheduled_open)} 件要动的，{names(scheduled_open)}")
        if loose:
            parts.append(f"{len(loose)} 件没排日子，{names(loose, 1)}")
        if not parts:
            parts.append("没有结束的事，手上也没有悬着的")
        body = "这周小结：" + "；".join(parts) + "。"
        # 刻意**不**在这里给「先动哪件」：问总结回答排序正是这一版要收掉的
        # 那个毛病（V1.378 真机第一轮改完仍是「先看今天上午十点的日报」）。
        # 「先动哪件」有它自己的问法（`_answer_first`），两屏不合并。
        facts: list[tuple[str, str]] = [("本周", f"{self._day_words(monday)} 起")]
        for label, items in (
            ("做完", done), ("放下", dropped), ("在等", waiting),
            ("排着", scheduled_open), ("没排日子", loose),
        ):
            if items:
                facts.append((label, f"{len(items)} 件"))
                for i, task in enumerate(items[:3], 1):
                    facts.append((f"{label} {i}", task.title))
        return ChatReply(
            ChatReplyKind.ANSWER,
            body,
            items=tuple(
                self._detail_item(t) for t in (done + dropped + waiting)[:8]
            ),
            suggestions=("今天该做什么", "哪条最该先做", "下周有什么安排"),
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
            lines.append(_day_then_title(day, task.title))
        return ChatReply(
            ChatReplyKind.ANSWER,
            f"还没结束的有 {len(items)} 件：\n" + "\n".join(lines),
            items=items,
            suggestions=("今天该做什么", "我在等什么"),
        )

    def _answer_watch(self, text: str) -> ChatReply | None:
        """「你帮我盯着点」—— 把「我能做到什么」说清楚（V1.396）。

        实测模型答的是「好，我盯着。明天三件都压在一天……有变动我提醒您」：
        听着像秘书，但本仓**没有后台巡检、没有变更订阅** —— 那句是空头支票。
        用户不会回来核对那句，他会等；等到忘了，信用就没了。

        所以这里只报两件真事：到点提醒、每天早上一句（V1.334 已落地）。
        能点出眼下最该动的那一件就点一句，不能就只说边界 —— **不承诺盯**。
        """
        if not any(word in text for word in _WATCH_PHRASES):
            return None
        # 问句不算托付：「你要帮我盯着点吗」「这周我得盯哪几件」都是在问，
        # 答「我做不到那些」等于换了话题。
        if "吗" in text or any(word in text for word in ("哪几", "哪些", "什么")):
            return None
        lines = [
            "我能做到两件：到点提醒你；每天早上一句，把当天要动的先说一遍。",
            "别的变动我盯不到 —— 有新情况你跟我说一声，我马上记下。",
        ]
        today = self._clock.today()
        due_today = sorted(
            (t for t in self._repo.list_open() if t.scheduled_for == today),
            key=lambda t: (t.due_time or t.reminder_time) is None,
        )
        if due_today:
            first = due_today[0]
            when = first.due_time or first.reminder_time
            clock = f"{when:%H:%M} " if when is not None else ""
            lines.append(f"眼下最该动的是「{first.title}」（{clock}今天）。")
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                "\n".join(lines),
                items=tuple(self._detail_item(t) for t in due_today[:1]),
            ),
            "today",
        )

    def _answer_free(self, text: str) -> ChatReply | None:
        """「明天上午有空吗」（V1.373）。

        实测被答成今天：「明天上午有空吗」→「今天就一件：今天上午十点看
        日报」—— 问哪天答哪天是 V1.340 定过的规矩，这里漏了一类问法：
        **它不是在问清单，是在问空档**。答案同样只能在库里找。

        说得出上下午的条件是那一条**带着钟点**。只说了日子的那种排期，
        诚实写法是「那天还有一件只排了日子」，不硬塞进上午或下午。
        """
        from ..cli.parse import parse_date_expr

        # 「下周哪天能空出来」问的是**哪一天**空，不是「这一周有什么」
        # （V1.379 实测：它被答成「下周还没排进来的事」，等于说整周都空）。
        # 「这周还剩几天能安排事」是同一个问题的另一种问法，原先漏在
        # 判据外，被答成清单「这周有 2 件」（V1.381 探针）—— 它问的是
        # **还有多少空间**，不是里面装着什么。
        _week_scope = _WEEK_WORDS + _NEXT_WEEK_WORDS + ("这周", "下周")
        _asks_span = ("哪天", "哪几天", "哪一天", "几天")
        _asks_room = ("空", "腾", "闲", "能安排", "排得下", "还能塞", "安排事")
        if (
            any(w in text for w in _asks_span)
            and any(w in text for w in _asks_room)
            and any(w in text for w in _week_scope)
        ):
            return self._answer_free_week(
                next_week=any(w in text for w in _NEXT_WEEK_WORDS)
            )
        # 「这周哪天最忙」（V1.479）：问的是哪天事最多，此前落进周视图清点。
        if (
            any(w in text for w in _asks_span)
            and any(w in text for w in ("最忙", "最满", "事最多"))
            and any(w in text for w in _week_scope)
        ):
            return self._answer_busy_week(
                next_week=any(w in text for w in _NEXT_WEEK_WORDS)
            )
        if not any(w in text for w in _FREE_MARKS):
            return None
        today = self._clock.today()
        day = parse_date_expr(text, today)
        if day is None:
            return None
        part = self._part_of(text)

        on_that_day = [t for t in self._repo.list_open() if t.scheduled_for == day]
        timed: list[tuple[int, Task]] = []
        untimed: list[Task] = []
        for task in on_that_day:
            when = task.reminder_time or task.due_time
            if when is None:
                untimed.append(task)
            else:
                timed.append((when.hour, task))

        hits = [
            t
            for h, t in sorted(timed, key=lambda p: p[0])
            if self._in_part(h, part)
        ]
        when_words = speak_day(day, today) + (part or "")
        lines = [
            f"· {(t.reminder_time or t.due_time):%H:%M}　{t.title}" for t in hits
        ]
        if not hits and not untimed:
            # 「那天我不在」比「空着」是更该说的一句（V1.421）：空着听起来
            # 可以往里塞事，而他那天在出差 —— 同一个问题两个不同的答案。
            away = self._away_on(day)
            if away is not None:
                return self._tag(
                    ChatReply(
                        ChatReplyKind.ANSWER,
                        f"{when_words}你在「{away}」，那天我不给你排事。",
                        suggestions=("今天该做什么", "这周我得盯哪几件事"),
                    ),
                    "free",
                )
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{when_words}空着，没有排进来的事。",
                    suggestions=("那天该做什么", "今天该做什么"),
                ),
                "free",
            )
        body = f"{when_words}排着 {len(hits)} 件：\n" + "\n".join(lines) if hits else ""
        # 「明天几点有空」问的是**空档**，只把忙碌列一遍等于答了另一个问题
        # （V1.396 真机：三件都压在 09:00–10:00，回复却只列了这三件）。
        # 没有指定上下午时补一句「以后没有排进来的事」—— 这是库里的事实，
        # **不假设每件占多久**（本仓没记时长，说「11 点以后空」就是编）。
        if hits and not part:
            last_hour = max(hour for hour, _ in timed)
            body += f"\n{last_hour:02d}:00 以后没有排进来的事。"
        # 问「明天下午有空吗」而下午只有一件时，光列那件等于让他自己算
        # 「剩下的时间呢」。给一句真话：这一段里只有这几件（V1.398）。
        # **不说「几点到几点都空」** —— 库里没有时长，那会变成编。
        if hits and part:
            body += f"\n{part}就这 {len(hits)} 件，其余时间没排。"
        clash = self._clash_line(hits)
        if clash:
            body += "\n" + clash
        # 那天他不在这件事，**有没有别的事都要说**（V1.421）：出差那天
        # 排着两件，比「那天空着」更需要他知道。
        away_note = self._away_on(day)
        if away_note is not None:
            line = f"那天你在「{away_note}」，我不给你排事。"
            # 正文还空着时这句要自己带日子，否则「那天」指不回哪一天。
            body = (body + "\n" + line) if body else when_words + line
        if untimed:
            # 「那天还有只排了日子…」只在正文已经说过那天时才顺；正文是空的
            # （一件带钟点的都没有）时，这句话得自己成句 —— 否则读起来是
            # 「下周三另有那天还有只排了日子…」（V1.421 真机）。
            tail = "只排了日子、没给钟点的：" + "、".join(
                f"「{t.title}」" for t in untimed
            )
            body = (body + "\n那天还有" + tail) if body else f"{when_words}另有{tail}"
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                body,
                items=tuple(self._detail_item(t) for t in hits + untimed),
                suggestions=("今天该做什么", "这周我得盯哪几件事"),
            ),
            "free",
        )

    def _answer_free_week(self, *, next_week: bool) -> ChatReply:
        """「下周哪天能空出来」：**逐天**说，哪几天有事、哪几天空（V1.379）。

        这一屏的答案是「哪几天」，所以列的是**有事的那些天** + 一句「其余
        都空着」：全列七行反而是清单。今天的问法只从今天往后算（过去的日子
        说「空着」没有意义）。
        """
        today = self._clock.today()
        if next_week:
            start = today + timedelta(days=7 - today.weekday())
            end = start + timedelta(days=6)
            span_label = "下周"
        else:
            start = today
            end = today + timedelta(days=6 - today.weekday())
            span_label = "这周剩下"
        busy: list[tuple[date, list[Task]]] = []
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            on_day = [t for t in self._repo.list_open() if t.scheduled_for == day]
            if on_day:
                busy.append((day, on_day))
        span = f"{self._day_words(start)}到{' ' if self._day_words(end)[:1].isdigit() else ''}{self._day_words(end)}"
        # 这一周有哪几天他不在（V1.422）：「空出来」不等于「能排事」——
        # 出差那几天确实是空的，但往那儿排事就是白排。
        away_days = self._away_between(start, end)
        away_tail = ""
        if away_days:
            away_tail = "\n不在的日子（那几天不排事）：" + self._away_phrase(
                away_days, today
            )
        if not busy:
            if not away_days:
                return self._tag(
                    ChatReply(
                        ChatReplyKind.ANSWER,
                        f"{span_label}（{span}）天天都空着，哪天都行。",
                        suggestions=("今天该做什么", "下周有什么安排"),
                    ),
                    "free",
                )
            # 有「不在的日子」时**不许说「天天都空着」**（V1.438）：真机里
            # 同一屏上下两句自相矛盾 ——「这周剩下天天都空着，哪天都行」，
            # 底下紧跟着「不在的日子：明天『要去杭州出差』」。出差那天确实
            # 没有排事，但往那儿排事就是白排，所以他问「哪天空」要的答案是
            # **能排事的那些天**，不是「库里没东西的那些天」。
            gone = {item.day for item in away_days}
            free = [
                start + timedelta(days=offset)
                for offset in range((end - start).days + 1)
                if start + timedelta(days=offset) not in gone
            ]
            if not free:
                head = f"{span_label}（{span}）没有能排事的日子。"
            else:
                names = "、".join(self._day_words(day) for day in free)
                head = f"{span_label}（{span}）空着的是：{names}。"
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    head + away_tail,
                    suggestions=("今天该做什么", "下周有什么安排"),
                ),
                "free",
            )
        lines = []
        for day, tasks in busy:
            # 问「哪天」的人要的是星期，不是编号日期：两种都给，先星期。
            spoken = speak_day(day, today)
            when = (
                spoken
                if not spoken[:1].isdigit()
                else f"周{'一二三四五六日'[day.weekday()]}（{spoken}）"
            )
            line = f"· {when}　{len(tasks)} 件：" + "、".join(
                t.title for t in tasks[:3]
            )
            lines.append(line)
        free_days = (end - start).days + 1 - len(busy)
        body = (
            f"{span_label}（{span}）有 {len(busy)} 天排着事：\n" + "\n".join(lines)
        )
        if free_days:
            body += f"\n另外 {free_days} 天是空的。"
        if away_tail:
            body += away_tail
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                body,
                items=tuple(
                    self._detail_item(t) for _d, tasks in busy for t in tasks[:3]
                ),
                suggestions=("今天该做什么", "下周有什么安排"),
            ),
            "free",
        )

    def _answer_busy_week(self, *, next_week: bool) -> ChatReply:
        """「这周哪天最忙」「下周哪天最满」（V1.479）—— 答那一天，附上事由。

        与 :meth:`_answer_free_week` 是同一个问题的两面：那面问空，这面问满。
        """
        today = self._clock.today()
        if next_week:
            start = today + timedelta(days=7 - today.weekday())
            end = start + timedelta(days=6)
            span_label = "下周"
        else:
            start = today
            end = today + timedelta(days=6 - today.weekday())
            span_label = "这周剩下"
        span = f"{self._day_words(start)}到{' ' if self._day_words(end)[:1].isdigit() else ''}{self._day_words(end)}"
        opened = list(self._repo.list_open())
        busy: list[tuple[date, list[Task]]] = []
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            on_day = [t for t in opened if t.scheduled_for == day]
            if on_day:
                busy.append((day, on_day))
        if not busy:
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{span_label}（{span}）哪天都不忙 —— 一件都没排。",
                    suggestions=("今天该做什么", "下周有什么安排"),
                ),
                "busy",
            )
        top = max(len(tasks) for _day, tasks in busy)
        winners = [(day, tasks) for day, tasks in busy if len(tasks) == top]
        names = "、".join(self._day_words(day) for day, _tasks in winners)
        if len(winners) == 1:
            body = (
                f"{span_label}（{span}）最忙的是{names}（{top} 件）："
                + "、".join(t.title for t in winners[0][1][:4])
            )
        else:
            body = f"{span_label}（{span}）最忙的是{names}，各 {top} 件。"
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                body,
                items=tuple(self._detail_item(t) for _day, tasks in winners for t in tasks),
                suggestions=("今天该做什么", "下周有什么安排"),
            ),
            "busy",
        )

    def _answer_prepare(self, text: str) -> ChatReply | None:
        """「我下午要见客户，准备点什么」—— 答那一件事的已知底子（V1.463）。

        秘书被问这句，能答三样：这件事排在什么时候、跟它沾着的还有哪几件、
        哪一步我做不了（拟材料、核单子）。此前这句落澄清卡 —— 他没在问「该
        记录还是该查」，他在问「我该带什么」。
        """
        if _PREPARE_RE.search(text) is None:
            return None
        body = _PREPARE_RE.sub(" ", text).split("，")[0].split(",")[0]
        body = re.sub(r"[。！!？?…\s]+", "", body)
        words = _PREPARE_LEAD_RE.sub("", body)
        words = _PREPARE_VERB_RE.sub("", words).strip()
        if len(words) < 2:
            return None
        today = self._clock.today()
        task = self._resolve_task(words) or self._resolve_task(body)
        opened = self._repo.list_open()
        related = [
            t
            for t in opened
            if t is not None
            and (task is None or t.id != task.id)
            and _shares_enough(words, t.title)
        ]
        if task is None and not related:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"我这儿没有跟「{words}」对得上的事 —— 要是还没记，说一句我就排上。\n"
                "该带什么我替你写不了（我不会拟材料、核单子）；"
                "把它记成一条、到点喊你，这两件我能做。",
                suggestions=("记一件事", "今天该做什么"),
            )
        lines: list[str] = []
        if task is not None:
            bits = [task.state.label]
            if task.scheduled_for is not None:
                bits.append(f"排在{speak_day(task.scheduled_for, today)}")
            if task.due_time is not None:
                bits.append(f"{task.due_time:%H:%M} 前截止")
            lines.append(f"「{task.title}」—— {'，'.join(bits)}。")
        if related:
            names = "、".join(f"「{t.title}」" for t in related[:4])
            more = f" 等 {len(related)} 件" if len(related) > 4 else ""
            lines.append(f"跟它沾着的还有：{names}{more}。")
        lines.append(
            "该带什么我替你写不了（我不会拟材料、核单子）；"
            "要我把「带什么」记成一条、到点喊你，说一句就行。"
        )
        return ChatReply(
            ChatReplyKind.ANSWER,
            "\n".join(lines),
            items=tuple(
                self._detail_item(t) for t in ([task] if task else []) + related[:5]
            ),
            suggestions=("记一件事", "今天该做什么"),
            task_id=task.id if task is not None else None,
        )

    def _answer_tidy(self, text: str) -> ChatReply | None:
        """「把报价单和时间捋一遍」—— 让我**动手理**，这我做不了（V1.462）。

        真机把这句记成了一条待办，回执是「已记下：把报价单和时间捋一遍 ——
        工作，还没排日子，今天不用惦记它」。挂在他名下的是一句**对我说的话**，
        而他以为我已经去理了 —— 与 V1.455「帮我把行程理一下」同一类。
        """
        match = _TIDY_RE.search(text)
        if match is None:
            return None
        # 「把跟张总过一下合同的会改到上午十点」（V1.489）：这是**改期**，
        # `把…过一下` 只是被改的那件事的名字 —— 被 tidy 抢去会说「这件事
        # 我做不了」，而用户要的是挪钟点。
        if any(w in text for w in _RESCHEDULE_WORDS):
            return None
        obj = (match.group("obj") or "").strip()
        if not any(sep in obj for sep in ("和", "、", "跟", "与")):
            return None
        if any(w in text for w in ("记", "提醒", "到时候")):
            return None
        return ChatReply(
            ChatReplyKind.CANNOT,
            f"「把{obj}捋一遍」这件事我做不了 —— 我不会替你核数、对单子、"
            "整理材料；我只能记事、到点提醒你。\n"
            "要的话我记一条，到时候喊你一次。",
            suggestions=("记一件事", "今天该做什么"),
        )

    def _answer_plan_ask(self, text: str) -> ChatReply | None:
        """「帮我排一下明天」—— 让我**替他把日子排好**，这我做不了（V1.471）。

        真机落到「放到哪条脉络？」—— 用户若答一句「工作」，库里就多一条叫
        「帮我排一下明天」的事务，而他一件事都没被排过。判据收**整句**：
        「排/安排/规划」+ 一下 + 只有时间词（明天/这周/…），后面不再跟具体
        事由 ——「帮我安排明天九点跟张总开会」是一件真事，照旧走记事。
        """
        if _PLAN_ASK_RE.match(text) is None:
            return None
        if any(w in text for w in ("记", "提醒", "到时候")):
            return None
        return ChatReply(
            ChatReplyKind.CANNOT,
            "替你把日子排好这件事我做不了 —— 我不替你决定哪件事放哪天。\n"
            "我能做的是：把明天排着的事念给你（「明天有什么安排」），"
            "或者把你说好的哪件事挪到某天（「把周报挪到周四」）。",
            suggestions=("明天有什么安排", "今天该做什么"),
        )

    def _answer_do_it(self, text: str) -> ChatReply | None:
        """「帮我把明天要带的东西准备好」—— 这不是一件能记的事，是**让我去做**（V1.381）。

        真机原话（2026-12-15，Web 探针第三批）::

            我：帮我把明天要带的东西准备好
            她：记下了，明天要带的东西准备好，归到默认脉络，排在明天。
                没设提醒，到点我不会主动叫你。

        一句「帮我准备」，被当成了老板自己的待办记进库 —— 明天那一行里
        写着他自己的名字，而他以为有人替他办了。这比答不上来危险得多。
        能说的只有真话：我不会动手，只能记下来、到点提醒；要不要记成
        一条提醒，让他自己点头。

        判据只认「帮我/替我/给我」+ 一个**动手**的动词，且句子里没有
        「记」「提醒」—— 有那两个字的是记事，走原路。
        """
        if not any(w in text for w in _DO_IT_FRAMES):
            return None
        if any(w in text for w in ("记", "提醒", "叮嘱", "到时候")):
            return None
        hit = next((w for w in _DO_IT_VERBS if w in text), None)
        if hit is None:
            return None
        return ChatReply(
            ChatReplyKind.CANNOT,
            "这件事我做不了 —— 我不会替你发消息、打电话、下单，也不会替你去准备"
            "材料；我只能记事、到点提醒你。\n"
            f"「{hit}」这一步得你自己来。要的话我记一条，到点喊你一次。",
            suggestions=("记一件事", "明天有什么安排"),
        )

    def _answer_hear_back(self, subject: str, open_tasks: list) -> ChatReply | None:
        """「X 那边有回音了吗」按**回音**回答（V1.439）。

        三种情形分开说：还在等（说清从什么时候开始等）、已经到了并且那条
        等候收掉了、没有在等的也没有收掉的（交回别的路由，不编）。
        """
        waits = [t for t in open_tasks if t.kind is TaskKind.WAIT]
        if not waits:
            waits = [
                t
                for t in self._repo.list_open()
                if t.kind is TaskKind.WAIT
                and (
                    _shares_enough(subject, t.title)
                    or (
                        t.waiting_on is not None
                        and subject in t.waiting_on.who_or_what
                    )
                )
            ]
        if waits:
            task = waits[0]
            since = task.waiting_on.since if task.waiting_on is not None else None
            when = ""
            if since is not None:
                when = f"（从 {since.month} 月 {since.day} 日 {since:%H:%M} 起）"
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{subject}那边还没回音{when} —— 在等的是「{task.title}」。",
                    items=(self._detail_item(task),),
                    suggestions=(f"{subject}回话了", "今天该做什么"),
                    task_id=task.id,
                ),
                "wait",
            )
        closed = [
            t
            for t in self._repo.list_all()
            if t.kind is TaskKind.WAIT
            and t.state is TaskState.DONE
            and _shares_enough(subject, t.title)
        ]
        if closed:
            task = closed[0]
            return self._tag(
                ChatReply(
                    ChatReplyKind.ANSWER,
                    f"{subject}那边的回音到了 —— 「{task.title}」这条等候已经收掉。",
                    items=(self._detail_item(task),),
                    suggestions=("今天该做什么", "这周我得盯哪几件事"),
                ),
                "wait",
            )
        return None

    def _nudge(self, text: str) -> ChatReply | None:
        """「帮我催一下财务」——**催的是那条正在等的事**，不是新记一条（V1.440）。

        真机：清单里已经有「报价单已发财务，等回话」（等候），说一句
        「帮我催一下财务」，库里于是多了一条叫「催财务」的待办 —— 没有
        日子、没有提醒，明天也不会响；而真正在等的那条还静静挂着。
        「催」这个动作落在谁身上，库里本来就有答案。

        克制的两条：①只有在**真有那条等候**时才接管（没有就交回记事那条
        路，「下周三记得催张总签合同」是另一件事）；②不自己定时刻 ——
        什么时候催是他的事，这里只把那条摆出来，并给两个按得下去的选择。
        """
        raw = (text or "").strip()
        if not raw:
            return None
        found = _NUDGE_RE.search(raw)
        if found is None:
            return None
        who = found.group(1) or ""
        waits = [t for t in self._tasks.list_open() if t.kind is TaskKind.WAIT]
        if not waits:
            return None
        hit = None
        if who:
            hit = next(
                (
                    t
                    for t in waits
                    if who in t.title
                    or (t.waiting_on is not None and who in t.waiting_on.who_or_what)
                ),
                None,
            )
        elif len(waits) == 1:
            hit = waits[0]
        if hit is None:
            return None
        target = who or (
            hit.waiting_on.who_or_what if hit.waiting_on is not None else "对方"
        )
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                f"在等的那条是「{hit.title}」—— 还没排催它的时候。"
                f"要我现在定个点提醒你催{target}吗？",
                items=(self._detail_item(hit),),
                suggestions=(f"半小时后提醒我催{target}", f"今天下午三点提醒我催{target}"),
                task_id=hit.id,
            ),
            "wait",
        )

    def _still_waiting(self, text: str) -> ChatReply | None:
        """「还没回话 / 还在等」—— 把问他的那个点往后挪，不新建（V1.442）。

        跟进时刻到了，我问他一句，他答「财务还没回」。此前这句话会走记事：
        库里多出一条叫「财务还没回」的待办，而**真正在等的那条**继续停在
        「跟进日已过」上 —— 于是明天再问一遍，后天再问一遍，每次他都得
        回一句，每次库里多一条。这不是秘书，这是闹钟。

        他给的是**状态**，不是一件新事。所以：把跟进时刻顺延两天，说清挪到
        哪天；不新建一条，也不把那条等候收掉（收掉的判据是回音真到了，
        归 :meth:`_hear_back`）。
        """
        from ..services.mutate import _QUESTION_WORDS

        raw = (text or "").strip()
        if not raw:
            return None
        if any(word in raw for word in _QUESTION_WORDS):
            # 「财务回话了吗」是问句，答案在库里，归 _answer_mention 那条路。
            return None
        if _STILL_WAITING_RE.search(raw) is None:
            return None
        waits = [t for t in self._tasks.list_open() if t.kind is TaskKind.WAIT]
        if not waits:
            return None
        hit = None
        named = [
            t
            for t in waits
            if (t.waiting_on is not None and t.waiting_on.who_or_what in raw)
            or _shares_enough(t.title, raw)
        ]
        if len(named) == 1:
            hit = named[0]
        elif not named and len(waits) == 1:
            hit = waits[0]
        if hit is None:
            return None
        from .capture import _default_follow_up

        now = self._clock.now()
        # 顺延必须**真的往后**：默认值是从「现在」算两天，而原定那个点可能
        # 恰好就是两天后（他刚记下、跟进时刻还没到就来答一句）—— 那样回执
        # 写着「挪到 X」而库里的值一动没动，是最难被发现的那种假话。
        current = hit.waiting_on.follow_up_at if hit.waiting_on is not None else None
        base = current if current is not None and current > now else now
        when = _default_follow_up(base)
        lock = self._lock if self._lock is not None else _NULL_LOCK
        with lock:
            self._tasks.set_followup(hit.id, when, via="chat", by_system=True)
        who = hit.waiting_on.who_or_what if hit.waiting_on is not None else "对方"
        # 「他们」「对方」这类代词不当名字用：「催一下他们」是句病话。
        is_named = who not in _NOT_A_PERSON
        ask = (
            f"想早点催{who}，说一句「催一下{who}」也行。"
            if is_named
            else "想早点催，说一句「帮我催一下」也行。"
        )
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                f"「{hit.title}」还挂着 —— 我把问你的点挪到 "
                f"{when.month} 月 {when.day} 日 {when:%H:%M}。" + ask,
                items=(self._detail_item(hit),),
                suggestions=(
                    f"帮我催一下{who}" if is_named else "帮我催一下",
                    f"{hit.title}办完了",
                ),
                task_id=hit.id,
            ),
            "wait",
        )

    def _let_go(self, text: str) -> ChatReply | None:
        """「不用等财务了」—— 撤掉等候，那条事还在（V1.443）。

        闭环的另一头。V1.441 让等候自己会回来问，V1.442 让它会顺延，于是
        只剩最后一格没接：**他不想等了**。此前说「这事不用等财务了」，回的
        是「我没把握 —— 你是要记一件事，还是想看点什么？」；那条等候继续
        挂着，跟进日照样来问，问的还是他已经放弃的那件事。

        「不等了」不是「做完了」，也不是「不做了」：他要的多半是那句
        「这件事我还是得办，只是不再靠对方回话」。所以撤掉等候、退回清单，
        把「还在」说出来，并给两个真按得下去的下一步（定个点，或直接不做了）。
        """
        from ..services.mutate import _QUESTION_WORDS

        raw = (text or "").strip()
        if not raw or len(raw) > 24:
            return None
        if any(word in raw for word in _QUESTION_WORDS):
            return None
        if _LET_GO_RE.search(raw) is None:
            return None
        waits = [t for t in self._tasks.list_open() if t.kind is TaskKind.WAIT]
        if not waits:
            return None
        hit = None
        named = [
            t
            for t in waits
            if (t.waiting_on is not None and t.waiting_on.who_or_what in raw)
            or _shares_enough(t.title, raw)
        ]
        if len(named) == 1:
            hit = named[0]
        elif not named and len(waits) == 1:
            hit = waits[0]
        if hit is None:
            return None
        who = hit.waiting_on.who_or_what if hit.waiting_on is not None else "对方"
        is_named = who not in _NOT_A_PERSON
        kept = "他们" if not is_named else who
        lock = self._lock if self._lock is not None else _NULL_LOCK
        with lock:
            # 退回普通待办：set_kind 会把 BLOCKED 挪回 INBOX、清掉 waiting_on，
            # 于是三处「跟进日已过」的判据同时不再命中（它们都读 waiting_on）。
            after = self._tasks.set_kind(hit.id, TaskKind.ACTION, reason="不再等了")
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                f"好，不再等{kept}了 —— 「{hit.title}」我留着（{after.state.label}），一个字没删。"
                f"要给它定个点，说一句「明天上午十点提醒我做这个」；"
                f"真不做了就说「这条不做了」。",
                items=(self._detail_item(after),),
                suggestions=("明天上午十点提醒我做这个", "这条不做了"),
                task_id=hit.id,
            ),
            "wait",
        )

    def _answer_mention(self, text: str) -> ChatReply | None:
        """「张总那边有什么要跟的」「合同的事到哪一步了」（V1.372）。

        秘书被问事，最自然的轴是**人**或**那件事**，不是「全部」。实测：
        问「张总那边有什么要跟的」，回的是库里全部四条 —— 连「看日报」
        都在里面。答得不假，但没回答问题，而且列得越长越像在念库。

        判据只有一条：句子里点了名（`X 那边…` / `X 的事…`），**且这个名
        在库里真能对上**。对不上就返回 ``None`` 交回别的路由 —— 猜一个人名
        去筛，筛空了会答成「张总那边没事了」，那是更坏的答案。
        """
        stripped = text.strip().rstrip("？?。！!")
        found = _MENTION_RE.match(stripped)
        if found is None:
            return None
        subject = found.group(1).strip()
        if subject in ("这个", "那个", "这件", "那件", "刚才", "之前", "其他", "别的"):
            return None
        open_tasks = [
            t for t in self._repo.list_open() if _shares_enough(subject, t.title)
        ]
        # 「财务那边有回音了吗」问的不是清单，是**回音**（V1.439）。此前它
        # 被当成「那边还有几件」，答成一串日子加标题 —— 一句「还没回音，
        # 从今早等到现在」才是他要的。收掉之后也用同一句口径告诉他。
        if any(w in stripped for w in ("回音", "回话", "回复", "答复", "消息")):
            heard = self._answer_hear_back(subject, open_tasks)
            if heard is not None:
                return heard
        if not open_tasks:
            return None
        today = self._clock.today()
        lines = []
        for task in open_tasks:
            day = (
                speak_day(task.scheduled_for, today)
                if task.scheduled_for
                else "还没排日子"
            )
            lines.append(_day_then_title(day, task.title))
        heading = (
            f"{subject}那边还有 {len(open_tasks)} 件："
            if found.group(2) == "那边"
            else f"和「{subject}」有关的有 {len(open_tasks)} 件："
        )
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                heading + "\n" + "\n".join(lines),
                items=tuple(self._detail_item(t) for t in open_tasks),
                suggestions=(f"{subject}那边还有什么", "今天该做什么"),
            ),
            "mention",
        )

    def _sounds_like_reschedule(self, text: str) -> bool:
        """这句是不是在说「换个时间」，而不是在问。

        只在**定位那一条**时用（V1.374）：问的是「刚才说的那个会改到四点」，
        动作明确、对象含糊。判据用 ``plan_mutation`` 的动作一处口径，不在
        这里另写一份「改到/挪到/推到」的动词表 —— 两处一起漂就是两套事实。

        不用 :func:`is_time_change`：它只认「没带日子的钟点微调」，
        「改到明天四点」在它眼里是 False（带了日子），可它明明是一次改期。
        """
        from ..services.mutate import plan_mutation

        mutation = plan_mutation(text, self._clock.today())
        return mutation is not None and mutation.action == "reschedule"

    def _cannot_identify(self, text: str) -> ChatReply:
        """认不出「说的是哪一条」时怎么答（V1.464）。

        真机那句「没找到你说的是哪一条。现在也没排进来的事务。」在自己脑袋上
        打了一枪：库里明明有两条，只是**今天**没排着 —— 用户读到的意思成了
        「你什么都没有」。三种情形分开说：一件都没记过 / 今天没排着（念手上
        还没结束的）/ 今天排着（照旧念今天那一屏）。
        """
        view = self._today.view()
        opened = self._repo.list_open()
        if not opened:
            return ChatReply(
                ChatReplyKind.ANSWER,
                "我这儿还一件都没记 —— 要办什么说一句，我记上。",
                suggestions=("记一件事", "今天该做什么"),
            )
        if not view.items:
            shown = opened[:6]
            return ChatReply(
                ChatReplyKind.ANSWER,
                "你说的是哪一条？今天没排着事，手上还没结束的是：\n"
                + "\n".join(f"· {t.title}" for t in shown),
                items=tuple(self._detail_item(t) for t in shown),
                suggestions=tuple(t.title for t in shown[:3]),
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
        if not any(w in text for w in _DONE_WORDS + _DID_WORDS):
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
        # 「上午干了什么」—— 一天里的半天也要认（V1.466）。此前落到澄清卡：
        # 问句里有「干了什么」，可窗口认不出「上午」，`_time_window` 返回
        # None，整句就被当成「我没听懂」交回去了。半天的**两头**都要卡：
        # 只卡起点，上午的窗口会一路开到此刻，14:00 做的也会被说成上午。
        for _word, _from, _to, _label in (
            ("上午", 0, 12, "今天上午"),
            ("早上", 0, 12, "今天早上"),
            ("今早", 0, 12, "今天早上"),
            ("中午", 11, 14, "今天中午"),
            ("下午", 12, 18, "今天下午"),
            ("晚上", 18, 24, "今天晚上"),
        ):
            if _word in text:
                return (
                    midnight + timedelta(hours=_from),
                    min(
                        now + timedelta(seconds=1),
                        midnight + timedelta(hours=_to),
                    ),
                    _label,
                )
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
            plan, context_ids=tuple(context_ids), open_tasks=self._tasks.list_open(),
            today=self._clock.today(),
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

    def _clock_in_text(
        self, text: str, when: date | None, task: Task
    ) -> tuple[int, int] | None:
        """改期这句话里**明说**的钟点（V1.374）。没有就 ``None``。

        「给张总打电话聊合同改到明天四点」——``plan_mutation`` 只认日子，
        「四点」在它眼里不存在，于是改完回执写「本来就排在明天，还是那天」，
        而四点不会响。解析留在语言层（这里），写库仍只有
        :func:`apply_mutation` 一个入口。

        没说上下午的 1–6 点沿用**原定那一次的半天**：原来下午三点、改到
        「四点」= 下午四点。人在白天说话，「四点」几乎不指凌晨，而他原话
        已经给过一次半天，那是最贴的上下文。原话说了凌晨/早上/上午/中午
        的，一律照他说的。
        """
        if when is None:
            return None
        from ..cli.parse import parse_time_expr

        # 只认**动词之后**那段里的钟点（V1.381）。「明天十点我有别的安排，
        # 把张总那个挪到下午四点」—— 前半句的「十点」是在说来不了的那个
        # 时间，真正要落库的是「挪到」后面的四点。从动词处切一段再解析，
        # 全句里有两个时间也不会挑错；动词后没给钟点（「改到明天」）再退回
        # 全句，那是「明天下午三点改到四点」这类把半天承下来的老路子。
        cut = -1
        for word in _MOVE_WORDS:
            found = text.rfind(word)
            if found >= 0:
                cut = max(cut, found + len(word))
        tail = text[cut:] if cut >= 0 else ""
        moment = parse_time_expr(tail, when) if tail else None
        if moment is None:
            moment = parse_time_expr(text, when)
        if moment is None:
            return None
        hour, minute = moment.hour, moment.minute
        # 「没写上下午的 4 点」才继承原定那一次的半天（V1.374）。这一格
        # 只在**原话一个上下午词都没有**时才成立 —— 原话说了「上午十一点」
        # 就照 11:00，再加 12 就成 23:00（V1.381 实测：回执写着「上午十一点」，
        # 落库却是 23:00，第二天那句「哪件最急」也因此排错）。
        # 判据看真正被解析的那一段：动词后有钟点看动词后，没有才看整句。
        scope = tail or text
        _any_period = (
            "凌晨", "早上", "早晨", "上午", "中午", "下午", "傍晚", "晚上", "夜里"
        )
        if (
            hour < 12
            and not any(w in scope for w in _any_period)
            and (task.reminder_time or task.due_time) is not None
            and (task.reminder_time or task.due_time).hour >= 12
        ):
            # **半天挂在「它原来那个钟点」上，不挂在「有没有设提醒」上**
            # （V1.431）：真机「把跟张总对预算改到四点」，那条的 15:00 是
            # ``due_time``、提醒一格空着，于是这一格不成立 → 落成 **04:00
            # 前办完**，回执照念「04:00」—— 看着像秘书把下午的会挪到了凌晨。
            hour += 12
        return (hour, minute)

    def _relative_clock(self, text: str, task: Task) -> tuple[int, int] | None:
        """「推迟半小时」「提前一小时」——相对量改期（V1.437）。

        真机：「明天上午十点跟张总开会」→「把这个会推迟半小时」，回的是
        **「改到哪天？」** —— 他给的是量，不是日子；这条明明有钟点，往后
        挪半小时就是答案。一句话听不懂，原因只有一个：**只认了日子，没认
        相对量**。

        三条克制：

        * 方向词必须**只出现一边**（都是「推迟」或都是「提前」）——
          两边都有说不清方向，宁可问一句；
        * 说的是时长（`parse_delay`），「推迟到四点」那种绝对时刻不在这里
          （那是 `_clock_in_text` 的活）；
        * 挪过**零点**就返回 ``None``：那不只是改钟点，还得改日子，
          而这条路上只动钟点 —— 猜一天比问一句贵。
        """
        from ..cli.parse import parse_delay

        plus = any(word in text for word in ("推迟", "延后", "往后", "晚"))
        minus = any(word in text for word in ("提前", "提早", "往前"))
        if plus == minus:
            return None
        delta = parse_delay(text)
        if delta is None:
            return None
        base = task.reminder_time or task.due_time
        if base is None:
            return None
        moved = base + delta if plus else base - delta
        if moved.date() != base.date():
            return None
        return (moved.hour, moved.minute)

    def _hear_back(self, text: str) -> ChatReply | None:
        """「财务回话了」= 那条等候要收掉（V1.439）。

        真机：「把报价单发给财务了，等他们回话」→ 落成一条等候；过一会儿
        他说「财务回话了，说周五前给」—— 系统**又新建了一条**，上面那条
        等候一直挂着「在等对方回话」，而对方早就回过了。秘书收到回音的第
        一件事是划掉那条等着的，不是再记一条等着的。

        三条克制：

        * 疑问不在这里（「财务回了吗」是查进展，走 ``_answer_progress``）；
        * **对得上的才收**：标题或「在等谁」里出现这个人才动手；对不上
          就返回 ``None``，让这句话照旧走它自己的路；
        * 后面还带着新承诺（「说周五前给」）时，收完那条再把新承诺记成一
          件事 —— 收掉的与新记的是两件事，回执要说清两件。
        """
        from ..cli.parse import parse_date_expr
        from ..services.mutate import _QUESTION_WORDS

        raw = (text or "").strip()
        if not raw or any(word in raw for word in _QUESTION_WORDS):
            return None
        match = _HEARD_RE.search(raw)
        if match is None:
            return None
        who = match.group(1)
        if who in _NOT_A_PERSON:
            who = ""
        rest = raw[match.end():].strip("，,。！! ")
        rest = re.sub(r"^(?:说|说是|讲|回复说|答复说)", "", rest).strip("，,。 ")
        # 新承诺里得**既有个日子、又有件事**才另记一条（「他说周五前把
        # 合同寄过来」）。只有日子加一个动词的（「周五前给」）是复述回音
        # 内容 —— 记下来会多一条永远不完成的待办，标题还叫「周五前给」。
        new_item = ""
        if rest:
            leftover = re.sub(r"^\s*[^\u4e00-\u9fff]*", "", rest)
            if _content_chars(leftover) >= 2 and parse_date_expr(
                rest, self._clock.today()
            ) is not None:
                new_item = rest
        waits = [t for t in self._tasks.list_open() if t.kind is TaskKind.WAIT]
        hit = None
        if who:
            hit = next(
                (
                    t
                    for t in waits
                    if who in t.title
                    or (t.waiting_on is not None and who in t.waiting_on.who_or_what)
                ),
                None,
            )
        elif len(waits) == 1:
            # 没点名又只有一条在等：那就是它了，不必再问「哪一条」
            hit = waits[0]
        if hit is None:
            # 没有对应的等候、但回音里带了一件**新的事**（「张总回话了，
            # 说周五前把合同寄过来」）：记录的标题要是那件事，不是
            # 「张总回话了，说…」这句转述 —— 后者挂在清单上像个录音。
            if new_item:
                # 直接交给记事那条路：它自己会说「已记下：…」，再包一句
                # 「这句话我记下了」就是同一件事说两遍。
                return self._record(new_item)
            return None
        after = apply_mutation(
            self._tasks,
            hit,
            Mutation(DONE),
            self._lock if self._lock is not None else _NULL_LOCK,
            self._clock.today(),
        )
        sentence = (
            f"「{hit.title}」这条等候收掉了 —— {who or '对方'}回音到了。"
        )
        recorded = self._record(new_item) if new_item else None
        if recorded is not None:
            return ChatReply(
                ChatReplyKind.RECORDED,
                sentence + "\n" + recorded.text,
                items=(self._detail_item(after),) + tuple(recorded.items),
                task_id=recorded.task_id,
            )
        return ChatReply(
            ChatReplyKind.RECORDED,
            sentence,
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _names_no_day(self, text: str) -> bool:
        """这句话里**一个日子都没点**吗（V1.434）。

        改期时用它把「只挪钟点」与「连着日子一起挪」分开：原话没有日子，
        「到两点」只能是他原定那天的两点；原话点了日子，才允许动那一天。

        判据直接问 :func:`~freeagent.cli.parse.parse_date_expr`，**不另维护
        一份词表** —— 两处各有一份，迟早一处认、一处不认，而这种分叉不报错
        （表现是「同一句话在两个入口改到不同天」）。
        """
        from ..cli.parse import parse_date_expr

        return parse_date_expr(text, self._clock.today()) is None

    def _shift_day(self, text: str) -> ChatReply | None:
        """「把今天的会都往后推半小时」—— 一天里的一批，一起挪（V1.445）。

        真机：这句此前得到「这句我拿不准要改哪一件 —— 直接说一句「把它标完成」
        …」。而它其实不涉及「哪一件」：**说的是这一批**。秘书听到这种话不会
        反问，他会把今天排着的那几件一个一个往后挪，然后报给你挪了几件。

        三条刻意的判据：
        ① 只认「都 / 全部 / 全都」**加上**推后动词，**再**加上可解析的时长 ——
           三样缺一既不动手（「都推到下周」那种没量的，交给改期那条路）；
        ② 只挪**有钟点**的（``reminder_time`` 或非 23:59 的 ``due_time``）：
           只排了日子、没有钟点的事，往后推半小时在库里的结果是「一动没动」，
           回执却会说挪了 —— 这种一件件报出来，比默默漏掉强；
        ③ 带周期规则的不动（它自己算下一次）。

        名词过滤只做一层：句子里出现「会」就只挑标题带「会 / 碰头 / 谈 / 汇报」
        的，否则挑这一天排着的全部 —— 别把「张总的事」也一起推走。
        """
        raw = (text or "").strip()
        if not raw or _BULK_SHIFT_RE.search(raw) is None:
            return None
        from ..cli.parse import parse_delay
        from ..services.mutate import _QUESTION_WORDS

        if any(word in raw for word in _QUESTION_WORDS):
            return None
        delta = parse_delay(raw)
        if delta is None:
            return None
        today = self._clock.today()
        day = today
        for word, offset in (("后天", 2), ("明天", 1), ("今天", 0), ("今日", 0)):
            if word in raw:
                day = today + timedelta(days=offset)
                break
        # 这一天排着的：**日子那一格可以是空的**（真机里「下午三点和张总开个会」
# 落成 `scheduled_for=None` + `due_time=今天 15:00`），只看 `scheduled_for`
# 会得到「今天没有排着要挪的事」，而屏上明明摆着两件今天到点的。
        day_tasks = [
            t
            for t in self._tasks.list_open()
            if t.scheduled_for == day
            or (t.due_time is not None and t.due_time.date() == day)
            or (t.reminder_time is not None and t.reminder_time.date() == day)
        ]
        if "会" in raw:
            day_tasks = [
                t for t in day_tasks
                if any(word in t.title for word in ("会", "碰头", "谈", "汇报"))
            ]
        if not day_tasks:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{'今天' if day == today else f'{day.month} 月 {day.day} 日'}"
                "没有排着要挪的事。要不要我先替你排几件？",
                suggestions=("今天该做什么",),
            )
        moved: list[tuple[str, str, str]] = []
        skipped: list[str] = []
        lock = self._lock if self._lock is not None else _NULL_LOCK
        with lock:
            for task in day_tasks:
                if task.reminder_rule is not None:
                    skipped.append(task.title)
                    continue
                if task.reminder_time is not None:
                    before = task.reminder_time
                    self._tasks.set_reminder_time(task.id, before + delta)
                    moved.append((task.title, f"{before:%H:%M}", f"{before + delta:%H:%M}"))
                    continue
                due = task.due_time
                if due is not None and not (due.hour == 23 and due.minute == 59):
                    self._tasks.set_due_time(task.id, due + delta)
                    moved.append((task.title, f"{due:%H:%M}", f"{due + delta:%H:%M}"))
                    continue
                skipped.append(task.title)
        if not moved:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"那一天排着的 {len(skipped)} 件都没有具体钟点（"
                + "、".join(f"「{t}」" for t in skipped[:3])
                + "），往后推时间也没处落。要挪日子就说「把这几件都挪到明天」。",
                suggestions=("今天该做什么",),
            )
        head = (
            f"{'今天' if day == today else f'{day.month} 月 {day.day} 日'}"
            f" {len(moved)} 件都往后挪了："
        )
        body = "；".join(f"「{title}」{before} → {after}" for title, before, after in moved)
        tail = (
            f"另有 {len(skipped)} 件没有具体钟点，没动。"
            if skipped
            else ""
        )
        return self._tag(
            ChatReply(
                ChatReplyKind.ANSWER,
                head + body + "。" + tail,
                items=tuple(
                    self._detail_item(self._tasks.get(t.id)) for t in day_tasks[:3]
                ),
            ),
            "moved",
        )

    def mutate(self, text: str, *, context_ids: Sequence[str] = ()) -> ChatReply:
        """「把它标完成」这类话：**直接做**，不再答「我还不会」（V1.339）。

        三个入口的判据是同一份（``services/mutate.py`` 的纯规则），
        所以终端、飞书、Web 不会各认一套动词。做了什么就说什么，并且
        **说清落了哪一条** —— 用户要能一眼确认动的是不是他那件事。
        """
        plan = plan_mutation(text, self._clock.today())
        if plan is None:
            # 「把今天的会都往后推半小时」不属于「哪一件」（V1.445）：它说的是
            # 这一天排着的一批。放在 plan 之前 —— 这句话根本不该产出计划。
            shifted = self._shift_day(text)
            if shifted is not None:
                return shifted
            # 认不出是哪种改动：如实说，且**别教命令**（推送通道没有命令行）。
            return self._cannot_mutate(text)
        if plan.action == DONE and plan.bulk:
            return self._finish_all(
                plan, context_ids, explicit=self._bulk_is_explicit(text)
            )
        if plan.action == RESCHEDULE and plan.bulk:
            # 「今天没做完的都挪到明天」（V1.418）：收工语末尾问的那句
            # 「要不要今晚先排一下」，到这里才有能回答的一句话。
            return self._move_all(plan, text)
        open_tasks = self._tasks.list_open()
        target, candidates = pick_target(
            plan, context_ids=tuple(context_ids), open_tasks=open_tasks,
            today=self._clock.today(),
        )
        if target is None and plan.action == RESUME:
            # 「这件我接着跟」而它已经被放下了（V1.410）：放下的件不在
            # ``list_open`` 里，于是这句一路走到「没找到你说的那一条」——
            # 可 V1.339 的回执一直写着「想捡回来说一句就行」。**那句话当时
            # 是做不到的**。捡回来只对 RESUME 有意义（改期、标完成对已经
            # 结束的件没有意义），所以只给这一种动作放开。
            target, candidates = pick_target(
                plan,
                context_ids=tuple(context_ids),
                open_tasks=[
                    t for t in self._tasks.list_all()
                    if t.state is TaskState.DROPPED
                ],
                today=self._clock.today(),
            )
        if target is None:
            return self._which_one(candidates, plan)
        if (
            plan.action == WAIT
            and target.kind is not TaskKind.WAIT
            and not _WAIT_REFRAME_RE.search(text)
        ):
            # 「等张总回话说合同条款能不能改」（V1.457）：关键词「合同」命中了
            # 那条「跟张总过一下合同」，于是**一条正在办的事被改成等候中** ——
            # 排期和截止还在，状态却变成「球在对方手里」，回执写着「挪进等候
            # 了」。他说的是**新的一件在等**，不是把旧那件挂起。
            #
            # 判据只放开「没有改口框架」的说法：带「把/改成/标成/设为」的仍是
            # 显式改状态（「把周报改成等张总回话」），那条照旧动原条。
            return self._record(text, kind=TaskKind.WAIT)
        # 只说了钟点也算说了时间（V1.391）：「改到十点半」不是「没说哪天」，
        # 它指的是这条本来就排着的那天改成 10:30，由 ``apply_mutation``
        # 只动钟点。真没给时间才问。
        at_time = None
        period_note = ""
        if plan.action == RESCHEDULE:
            at_time = self._clock_in_text(
                text,
                plan.when if plan.when is not None else target.scheduled_for,
                target,
            )
            if at_time is None:
                # 「推迟半小时」给的是**量**不是钟点（V1.437）：模型那条路
                # （``_run_plan``）早就接了，规则这条路没接 —— 于是同一句
                # 「把这个会推迟半小时」在装没装模型的机器上两个结果：
                # 一个有模型就挪、一个只会反问「改到哪天」。
                at_time = self._relative_clock(text, target)
            if at_time is None:
                # 「把跟张总的会挪到下午」（V1.468）：只给了**半天**、没给钟点。
                # 此前 `_clock_in_text` 返回 None，接着 `needs_when` 成立 →
                # 反问「改到哪天？」—— 他说的是几点，被问的是哪天，答非所问。
                # 按半天的起始钟点落下去，并在回执里**说清是按几点算的**：
                # 估了不说，与猜错一样难发现（同 V1.460「按一天算」的规矩）。
                _period = _after_move_period(text)
                if _period is None and plan.when is None:
                    _period = _period_word(text)
                if _period is not None:
                    at_time = (_period[1], 0)
                    period_note = (
                        f"（没给钟点，按{_period[0]} {_period[1]} 点算的）"
                    )
        if plan.needs_when and at_time is None:
            return ChatReply(
                ChatReplyKind.CLARIFY,
                "改到哪天？说个日子就行（明天 / 下周三 / 12 月 18 日）。",
                suggestions=("明天", "下周"),
            )
        # 「那个会改到四点」：名词与这一条一个字都不沾，就不许动（V1.391）。
        # 模型那条路（``_run_plan``）早有这道闸，规则这条路没有 —— 于是
        # 同一句话在「先问一句」和「真的改掉」之间取决于它走哪条路。
        if plan.action == RESCHEDULE and _vague_noun_conflicts(text, target.title):
            return self._vague_reschedule_reply(target, text)
        # 改到**已经过去**的日子不落库（V1.355）。同一条闸，两个入口共用。
        if plan.action == RESCHEDULE and plan.when is not None:
            if plan.when < self._clock.today():
                return self._past_day_reply(target, plan.when, text)
        after = apply_mutation(
            self._tasks, target, plan,
            self._lock if self._lock is not None else _NULL_LOCK,
            self._clock.today(),
            at_time=at_time,
        )
        # 带周期的一条「做完了」是这次做完了：状态没变、指针往前走了
        # （V1.363）。回执必须说清「还会再叫你」，否则用户会以为这条结束了。
        if plan.action is DONE and after.state is not TaskState.DONE:
            sentence = self._advanced_sentence(after)
        elif plan.action == WAIT:
            # 「我在等他回复」落成的是**状态**：这条不再催老板，改记「在等谁」。
            # 但**不是永远不管**（V1.444）：跟着跟进时刻说清哪天我再问一句，
            # 否则这句话听起来像「放下了」，而库里那条其实一直挂着。
            who = plan.waiting or "对方"
            follow = (
                after.waiting_on.follow_up_at
                if after.waiting_on is not None
                else None
            )
            if follow is not None:
                tail = (
                    f"{follow.month} 月 {follow.day} 日 {follow:%H:%M} 我再问你一句；"
                    "有回音了你说一声就行。"
                )
            else:
                tail = "这条我不再催你，等有回音了你说一声。"
            sentence = f"「{after.title}」挪进等候了 —— 在等{who}。" + tail
        elif plan.action == RESUME:
            # 回执要说清「只是球回来了，不是办完了」（V1.382）。此前这句
            # 落到模型手里被判成 DONE，回执写着「标完成了」—— 那件事一个字
            # 都没办，第二天不会再提醒，用户以为做完了。
            if plan.waiting:
                sentence = (
                    f"「{after.title}」回到你手上了 —— {plan.waiting}那边有回音，"
                    "接着办；这条我照常提醒你。"
                )
            else:
                sentence = f"「{after.title}」回到你手上了 —— 这条我照常提醒你。"
        else:
            sentence = self._mutation_sentence(
                target, after, plan, self._clock.today()
            )
        if period_note:
            sentence = sentence + period_note
        return ChatReply(
            ChatReplyKind.RECORDED,
            sentence,
            items=(self._detail_item(after),),
            task_id=after.id,
        )

    def _finished_matching(self, text: str) -> Task | None:
        """这句要动的那条是不是**已经结束**了（放下 / 做完）（V1.410）。

        结束掉的件不在 ``list_open`` 里，模型和规则两层都挑不到 —— 于是
        用户点得出名的东西被答成「哪一条」。判据复用 ``plan_mutation`` +
        ``pick_target``，不另写一套词表。
        """
        ruled = plan_mutation(text, self._clock.today())
        if ruled is None:
            return None
        ended = [
            t for t in self._tasks.list_all()
            if t.state in (TaskState.DROPPED, TaskState.DONE)
        ]
        task, _ = pick_target(ruled, context_ids=(), open_tasks=ended)
        return task

    def _already_finished(self, task: Task) -> ChatReply:
        """「这条已经结束了」怎么说 —— 并且说清**回去的路**。"""
        if task.state is TaskState.DROPPED:
            words = (
                f"「{task.title}」已经放下了 —— 它不在清单里，所以刚才那一步"
                "不用再做。想捡回来的话说一句「接着跟」，它就回到你手上。"
            )
            suggestions = ("接着跟", "今天该做什么")
        else:
            words = (
                f"「{task.title}」已经做完了 —— 不用再动。"
                "要是又要办一次，重新跟我交代一遍就行。"
            )
            suggestions = ("今天该做什么",)
        return ChatReply(
            ChatReplyKind.ANSWER,
            words,
            items=(self._detail_item(task),),
            suggestions=suggestions,
            task_id=task.id,
        )

    def _advanced_sentence(self, after: Task) -> str:
        """「这次算做完了，下一次明天 08:30 还会叫你（每天 08:30）。」"""
        words = self._rule_words(after)
        line = f"「{after.title}」这次算做完了"
        line += self._next_phrase(after.reminder_time)
        if words:
            line += f" 还会叫你（{words}）"
        return line + "。"

    def _which_one(self, candidates: Sequence[Task], plan: Mutation) -> ChatReply:
        """挑不唯一就问一句 —— **绝不猜**（猜错是改坏数据，且不会立刻被发现）。

        给出的按钮是**整句话**（「把第2条标完成」），不是序号：点下去要能直接
        被 :func:`plan_mutation` 认出来。只回一个「第2条」的话，那句话里没有
        动词，服务端也不知道他指的是哪件事该做什么 —— 而服务端**不存状态**，
        这是刻意的（重启不丢、多端可测）。
        """
        if not candidates:
            # V1.465：那句「现在没有未结束的事」在自己脑袋上打了一枪 ——
            # 真机「周四的会推到周五」撞到它，而库里五条都还开着。没有
            # 候选有两种情形：库里真空（照旧劝他记一条）/ 认不出是哪件
            # （把手上还没结束的摆出来，让他指一条）。
            opened = self._repo.list_open()
            if not opened:
                return ChatReply(
                    ChatReplyKind.CANNOT,
                    "没找到你说的那一条 —— 手上还没有未结束的事，没有可改的。"
                    "要办什么直接说一句，我记上。",
                    suggestions=("记一件事", "今天该做什么"),
                )
            shown = opened[:6]
            return ChatReply(
                ChatReplyKind.CANNOT,
                "认不出你说的是哪件 —— 手上还没结束的是：\n"
                + "\n".join(f"· {t.title}" for t in shown)
                + "\n换个说法点明是哪件（「把周报标完成」），我照办。",
                items=tuple(self._detail_item(t) for t in shown),
                suggestions=tuple(t.title for t in shown[:3]),
            )
        words = {DONE: "标完成", DROP: "先放放", UNREMIND: "先不提醒"}.get(
            plan.action, ""
        )
        if plan.action == WAIT:
            # 按钮上把人名写出来（V1.381）：两条都挂着「张总」时，一句
            # 「改成在等对方」逼着用户再猜一次我在等谁。
            words = f"改成在等{plan.waiting or '对方'}"
        if plan.action == RESUME:
            words = "接着跟"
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

    def _bulk_is_explicit(self, text: str) -> bool:
        """这句是不是**明确**的批量指令（「都标完成」）而不是含糊的「都做完了」。"""
        from ..services.mutate import _BULK_EXPLICIT_RE

        return bool(_BULK_EXPLICIT_RE.search(text or ""))

    def _move_all(self, plan: Mutation, text: str) -> ChatReply:
        """「今天没做完的都挪到明天」—— 一批的改期（V1.418）。

        动哪一批看他说的是哪一天（V1.460）：「明天的事都挪到后天」动的是
        **明天那一批**；只说「都挪到明天」才是「今天及以前还没结束的」。
        日期没给的（「都往后挪」）不猜，问一句。
        """
        from .receipt import speak_day

        today = self._clock.today()
        scope = plan.from_day if plan.from_day is not None else today
        scope_words = "今天" if scope == today else speak_day(scope, today)
        if plan.when is None:
            return ChatReply(
                ChatReplyKind.CLARIFY,
                f"{scope_words}那批挪到哪天？说个日子就行（明天 / 下周一）。",
                suggestions=(f"把{scope_words}的事都挪到明天",),
            )
        if plan.when < today:
            return ChatReply(
                ChatReplyKind.CANNOT,
                f"{speak_day(plan.when, today)}已经过了，不能挪到那天。",
                suggestions=("都挪到明天",),
            )
        if plan.when == scope:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"挪到{speak_day(plan.when, today)}和原来同一天 —— 没动。",
                suggestions=(f"{speak_day(plan.when, today)}该做什么",),
            )
        lock = self._lock if self._lock is not None else _NULL_LOCK
        if scope == today:
            targets = [
                t
                for t in self._tasks.list_open()
                if t.scheduled_for is not None and t.scheduled_for <= today
            ]
        else:
            targets = [
                t
                for t in self._tasks.list_open()
                if t.scheduled_for is not None and t.scheduled_for == scope
            ]
        if not targets:
            return ChatReply(
                ChatReplyKind.ANSWER,
                f"{scope_words}没有排着的事 —— 不用挪。"
                f"{speak_day(plan.when, today)}照旧。",
                suggestions=("明天该做什么",),
            )
        moved: list[Task] = []
        for task in targets:
            moved.append(
                apply_mutation(
                    self._tasks,
                    task,
                    Mutation(RESCHEDULE, when=plan.when, source=plan.source),
                    lock,
                    today,
                )
            )
        words = speak_day(plan.when, today)
        titles = "、".join(f"「{t.title}」" for t in moved[:3])
        if len(moved) > 3:
            titles += f" 等 {len(moved)} 件"
        how = "按一天算，" if plan.shifted else ""
        return ChatReply(
            ChatReplyKind.RECORDED,
            f"{scope_words}的 {len(moved)} 件都挪到{words}了{how and '（' + how.rstrip('，') + '）'}"
            f"：{titles}。",
            items=tuple(self._detail_item(t) for t in moved[:8]),
            suggestions=(f"{words}该做什么", "今天该做什么"),
            facts=(("挪到", words), ("挪了几件", str(len(moved)))),
        )

    def _finish_all(
        self, plan: Mutation, context_ids: Sequence[str], *, explicit: bool = False
    ) -> ChatReply:
        """「都做完了」—— 一批的收尾（V1.411）。

        秘书**不替**他把手上的事一起标完成：说这句话时他刚办完几件，而库里
        可能还有下周的事。判据只有一条：上一屏摆着的**正好是这些件**才一起
        标（那正是他看见的那些）；否则问一句，并把全部摆出来 —— 猜错的代价
        是几条事务被他从清单里摘掉，而他不会立刻发现。
        """
        open_tasks = self._tasks.list_open()
        lock = self._lock if self._lock is not None else _NULL_LOCK
        today = self._clock.today()
        if not open_tasks:
            return ChatReply(
                ChatReplyKind.CANNOT,
                "手上没有未结束的事 —— 没有可标的。",
                suggestions=("今天该做什么",),
            )
        single = Mutation(DONE, source=plan.source)
        if len(open_tasks) == 1:
            only = open_tasks[0]
            after = apply_mutation(self._tasks, only, single, lock, today)
            return ChatReply(
                ChatReplyKind.RECORDED,
                self._mutation_sentence(only, after, single, today),
                items=(self._detail_item(after),),
                task_id=after.id,
            )
        seen = {t.id for t in open_tasks}
        shown = [i for i in context_ids if i in seen]
        if explicit or (shown and set(shown) == seen):
            # 「都标完成」是他对我上一句「是这些都算完吗」的回答（V1.411），
            # 或者上一屏摆着的正好是手上全部 —— 两种都直接做，不再问第二遍。
            done = [
                apply_mutation(self._tasks, task, single, lock, today)
                for task in open_tasks
            ]
            names = "".join(f"「{task.title}」" for task in done)
            return ChatReply(
                ChatReplyKind.RECORDED,
                f"{len(done)} 件都标完成了：{names}。",
                items=tuple(self._detail_item(task) for task in done),
                suggestions=("今天该做什么",),
            )
        lines = "\n".join(
            f"{i}. {task.title}" for i, task in enumerate(open_tasks, start=1)
        )
        return ChatReply(
            ChatReplyKind.CLARIFY,
            f"手上还有 {len(open_tasks)} 件没结束：\n{lines}\n"
            "是这些都算完，还是只标其中几件？",
            items=tuple(self._detail_item(task) for task in open_tasks),
            suggestions=("都标完成", "把第1条标完成"),
        )

    @staticmethod
    def _mutation_sentence(before: Task, after: Task, plan: Mutation, today) -> str:
        """改完说什么：**落了哪一条 + 变成了什么样**，两件都要（V1.339）。

        「改好了」不够 —— 用户得能确认动的是不是他那件事；也只有说清
        「还在全部里」，用户才知道 `drop` 不是删除（撤得回来）。

        V1.353 起签名收成 ``before``/``after`` 两个任务：改期要把**原来
        哪天**说出来，而哪天原来是只有改之前那条才知道的事。
        """
        if plan.action == UNREMIND:
            # 撤了提醒不等于放下（V1.409）：事还在今天的清单里，只是不叫了。
            # 「还在清单里」必须说出来 —— 否则用户以为这条被挪走了。
            says = (
                f"提醒撤了：「{after.title}」—— 事还留在清单里，"
                "只是到点不叫你了。"
            )
            if after.reminder_time is not None:
                says = (
                    f"「{after.title}」的提醒还留着一处（"
                    f"{after.reminder_time.month} 月 {after.reminder_time.day} 日"
                    f" {after.reminder_time.hour:02d}:{after.reminder_time.minute:02d}），"
                    "没撤干净 —— 再说一句「别提醒了」我接着撤。"
                )
            return says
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

