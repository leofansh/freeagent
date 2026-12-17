"""CLI 对话循环。

形态：斜杠显式命令 + 自然语言混合。
* ``/today`` ``/roles`` ``/task <id>`` 等确定动作走命令；
* 建事务、补充意图走自然语言，交由 ``LLMProvider`` 分类。

每轮循环都会先检查提醒（合并成一条摘要），这也是 V1「系统不运行就不通知」
这一局限的补偿方式。
"""

from __future__ import annotations

import enum
import logging
import os
import re
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from ..app import App, build_app
from .. import subject
from ..domain import (
    DEFAULT_ROLE_NAME,
    ORIGIN_SELF,
    ConflictError,
    FreeAgentError,
    NotFoundError,
    STATE_LABELS,
    TaskKind,
    ValidationError,
    WaitingKind,
    WaitingOn,
)
from ..help_text import render_help
from ..services.chat import ChatReplyKind
from ..services.conversation_log import CHANNEL_LABELS
from ..services.capture import capture_task, same_slot
from ..services.receipt import already_had_line, receipt_line
from ..services.focus import Focus, FocusState, focus_of
# 屏尾与晨报那几行收在服务层（V1.326/V1.327）：Web 今日页要用同一份实现，
# 长在这里就只有终端看得见。``promise_due_line`` / ``waiting_due_line`` 仍
# 从这里可导入，是**有意保留的公开名**（既有测试与外部脚本这么取），别删。
from ..services.hints import (
    brief_line,
    first_look_line,
    promise_due_line,
    screen_hints,
    waiting_due_line,
)
from ..services.intent import (
    DEFER_REPLY,
    UNDO_EMPTY_REPLY,
    UNDO_RECENT_AMBIGUOUS_REPLY,
    UNDO_RECENT_MINUTES,
    clarify_option_reply,
    clarify_write_selected,
    is_deferred,
    is_undo,
    pleasantry_reply,
)
from ..services.memory import (
    DEFAULT_REVIEW_DAYS,
    DEFAULT_USAGE_DAYS,
    GLOBAL_SCOPE,
    MemoryMinimalPair,
    role_scope,
)
from ..services.context import (
    assemble_snapshot,
    context_digest,
    render_context,
    resolve_speaker,
    turns_text,
)
from ..services.llm import (
    InputIntent,
    IntentKind,
    RoleHint,
    guess_to_input,
    read_intent,
    resolve_intent,
)
from ..services.llm.deepseek import DeepSeekProvider
from ..services.principal import PrincipalService
from ..services.promise import DUE_SOON_HOURS
from ..services.scorecard import ScorecardService
from ..services.standing import cadence_label
from ..services.sorting import DISCLAIMER_MARKER, score_and_sort
from ..services.upfront import upfront_line
from ..services.weigh import weigh
from . import parse, render

__all__ = ["Repl", "main", "DEFAULT_ROLE_NAME", "KIND_ALIASES"]

#: ``DEFAULT_ROLE_NAME`` 现在**从 domain 导入**（见上面的 import），不再
#: 在这里定义。原先它只住在本文件，而 ``services/chat.py`` 也需要同一个名字
#: —— 那里去 ``from ..domain import DEFAULT_ROLE_NAME`` 拿不到，飞书里发第一
#: 条事务就 ImportError。仍然列进 ``__all__``：这是本模块原先的公开名，
#: 去掉等于破坏别人的 import。
#
#: 不能反过来让 ``chat`` 从 ``cli`` 拿 —— 那是 services 依赖 cli，分层就倒了。

#: ``/kind`` 接受的中英文写法。
KIND_ALIASES: dict[str, TaskKind] = {
    "action": TaskKind.ACTION,
    "动作": TaskKind.ACTION,
    "wait": TaskKind.WAIT,
    "等候": TaskKind.WAIT,
    "reminder": TaskKind.REMINDER,
    "提醒": TaskKind.REMINDER,
}

#: 「把这条会话删掉」这类请求的**整句**封闭集（V1.251）。
#:
#: 为什么是整句、不是包含匹配：V1.229 的教训 —— 规则层多认一句，就多一类
#: **静默吞掉正事**的坑（「左侧菜单中，模具寿命看板，放到分析报表菜单下」
#: 曾因含「菜单」被当成来要菜单）。会话删除同理：「删会话之前的草稿先看看」
#: 是一件事，「删掉会话」是一个请求，包含匹配分不出这两者。
#:
#: 一句话该交给谁（V1.315，P1.1 收尾）。
#:
#: 这是**分流顺序的唯一声明处**：``_dispatch`` 只负责按这里的结果去调方法，
#: 谁先看这句话的判断不再散在五个 ``if`` 里。五个值对应五条出口：
#:
#: * :attr:`ASK` —— 有角色归属追问挂着，这句话是回答（``/skip`` 也是它）；
#: * :attr:`ABANDON` —— 追问挂着时敲了别的斜杠命令：先放弃追问，再当命令；
#: * :attr:`SLASH` —— 普通斜杠命令；
#: * :attr:`SESSION_DELETE` —— 「删掉这条会话」：只给去处，一句也不建；
#: * :attr:`PLAN` —— Plan 模式下的自由文本：只沟通、不落库；
#: * :attr:`NATURAL` —— 其余自由文本（记事 / 委派 / 看东西都从这里进去）。
#:
#: 刻意**不**直接拿 :meth:`Repl.focus` 当路由：``focus()`` 是给「观测面与
#: 跨通道对齐」用的，它把 Plan 归成 IDLE、把 BRIEF 排在 ANSWER 前面；而
#: 分流要的是另一件事 —— 追问要**拦斜杠**（``/help`` 不能被当成角色名），
#: 委派挂起时却**不能**拦（那时还要能敲 ``/cancel``）。两把尺子不同，
#: 混用就会在「追问与委派同时挂着」这种角落里改变行为。
class Route(str, enum.Enum):
    ASK = "ask"
    ABANDON = "abandon"
    SLASH = "slash"
    SESSION_DELETE = "session_delete"
    PLAN = "plan"
    NATURAL = "natural"


#: 认出来也只是**给去处**，不执行任何东西 —— 删除不可撤销（〇.9.3），
#: 只在网页上做，这条线压根不提供入口。
_SESSION_DELETE_WHOLE = frozenset({
    "删掉这条会话", "删掉会话", "删除会话", "删会话", "删除这条会话",
    "把这条会话删掉", "删了这条会话", "这条会话删掉", "删掉当前会话",
    "delete session", "delete this session",
})

#: 整句比较前裁掉的标点与空白（与招呼那套同一组思路：裁语气、不裁字）。
_SESSION_DELETE_TRIM = "，。！？!?.,~～、 　\t\r\n"

log = logging.getLogger(__name__)

#: ``/memory stats`` 每组清单最多打印几条（V1.297）。超出只报数、给去处。
#: 10 的取法是一屏能读完的量：诊断屏让人滑三屏，等价于什么都不给。
STATS_LIST_CAP = 10

_USAGE: dict[str, str] = {
    "/session": "/session    最近 8 条会话（新→旧，标出「现在」这条）\n"
    "           /session list all  连已归档的一起看（归档行带收起来的时间）\n"
    "           /session new [标题] 开一条新线（旧线不删，切得回去）\n"
    "           /session use <序号> 切回第几条（序号取自上一屏；也可给 id 前几位）\n"
    "           /session rename <标题> 给当前这条改名\n"
    "           /session archive <序号> 收起来（流水一句不删，可 unarchive 放回）\n"
    "           /session unarchive <序号> 放回列表",
    "/today": "/today",
    "/weigh": "/weigh     代价对照：两件事撞在同一处时，把各自的代价摆出来供你拍板（只摆事实，不替你决定）\n"
    "           /weigh <序号> 记下这一板（当时那板会被冻结，7 天后与现在并排对质）",
    "/week": "/week      本周回顾：完成了什么、卡在哪、下周承诺了什么",
    "/decisions": "/decisions  决策日志：拍过哪些板，以及今天到期的那些（当时那板 vs 现在，只摆事实）",
    "/feedback": "/feedback   留痕：审批分账、委派履历、改版差异、以及没派出去的卡在哪\n"
    "           /feedback obs [路径]  把每轮派活的观察导成 JSON（只记录不打分，默认落状态目录）\n"
    "           /feedback eval [路径] [--all]  轮次导成 pytest 模块（默认只失败轮次，加 --all 连成功轮，人审后挪进 tests/）",
    "/model": "/model      连续性个人模型：从你的记录现推的画像（节奏/关系账/承诺与目标），只读聚合，只摆事实不评价",
    "/pending": "/pending [N [标题]|drop N]   待处理收集器：收下的图片/文件；N 澄清成事务，drop N 明确忽略",
    "/capture": "/capture   批量倾倒：粘贴一大坨文本，空行结束；每行切成一条进待处理队列",
    "/mail": "/mail    邮件入口：粘贴邮件正文，空行结束；整段一条进待处理队列（首行当标题）",
    "/all": "/all [open|closed|all]   默认 open",
    "/roles": "/roles [all]",
    "/role": "/role <名字|id>",
    "/role-add": "/role-add <名字> [备注]",
    "/role-rename": "/role-rename <名字> <新名字>",
    "/role-silence": "/role-silence <名字> [on|off]   省略=静置，on=恢复活跃",
    "/role-dod": "/role-dod <名字> <完成标准|off>",
    "/role-del": "/role-del <名字>",
    "/task-del": "/task-del <id> confirm   删事务（不可恢复；先输一次只看后果）",
    "/merge": "/merge <源角色> <目标角色>",
    "/new": "/new <角色> | <描述>",
    "/delegate": "/delegate <项目绝对路径> | <角色> | <需求>",
    "/task": "/task <id>",
    "/start": "/start <id>",
    "/pause": "/pause <id>",
    "/done": "/done <id>",
    "/drop": "/drop <id>",
    "/kind": "/kind <id> <action|wait|reminder> [等谁]",
    "/wait": "/wait <id> <等谁>",
    "/followup": "/followup <id> <日期|off>",
    "/move": "/move <id> <角色>",
    "/unrole": "/unrole <id> <角色>",
    "/dod": "/dod <id> <完成标准|off>",
    "/today-pin": "/today-pin <id> [YYYY-MM-DD|off]",
    "/note": "/note <id> <内容>",
    # 记忆（设计文档 3.7）。用法文本的值**必须以命令名开头**（test_doc_contract 会查）。
    "/remember": "/remember <内容>    记一条全局偏好（= /memory add 偏好）",
    "/memory": (
        "/memory [list [global|角色]|add <偏好|约定|修正|目标> <内容>|"
        "add-role <角色> <类别> <内容>|search <关键词>|stats [天数]|"
        "review [天数]|review confirm <id> [<id>...]|"
        "edit <id> <新内容>|del <id>|merge <保留id> <id>... [confirm]]"
    ),
    "/redispatch": "/redispatch <id> [原因]",
    # 服务对象（V1.289）：只报告，不切换 —— 切换要换库，得重启进程。
    "/subject": "/subject    现在服务的是谁、这台机器上还有谁、怎么切",
    "/subject archive": "/subject archive <名字> [confirm]    把不再用的对象的库挪进 archive/（不删）",
    # 上下文可观测（V1.293）：看这一轮真送进模型的是什么、裁掉了什么。
    "/context": "/context    这一轮送进模型的上下文（同样一次组装，先说裁了什么）",
    # 简报是派发给执行器的唯一输入，此前人看不到它（/brief 预览，V1.103）。
    "/brief": "/brief <id>    看这条委派实发的简报与协作象限",
    # 配对码**只能由桥接签发**（它看得见发消息的人），终端只负责核销。
    "/pair": "/pair <配对码>",
    "/draft": "/draft <id> [要求]",
    "/revise": "/revise <id> <新内容>",
    "/artifact": "/artifact <id> [版本号]",
    "/accept": "/accept <id> [版本号]",
    # 恢复出厂：整仓唯一真正删数据的功能，口令必须逐字对上。
    # 与 /drop 分开成两条，而且**刻意不提供无口令快捷方式** ——
    # 「慢一点」是这个功能该有的摩擦。
    "/reset-data": "/reset-data <确认口令>",
    "/steps": "/steps <id>",
    "/plan": "/plan <id>",
    # 交互模式（设计文档 12.7.2）。**不叫 /plan** —— 那个名字已经是
    # 「拆步骤/排期参考」了，撞名的后果是静默错绑（详见 _cmd_mode_plan 的注释）。
    # 用法文本的值**必须以命令名开头**（test_doc_contract 会查）——
    # 它被拿去做「你敲了 X，正确的用法是 X …」这种回话，缺了前缀就成了
    # 一句没有主语的说明。
    "/mode-plan": "/mode-plan —— 进入规划：只沟通、不落库、可多轮",
    "/mode-build": (
        "/mode-build —— 退出规划并发确认卡（还不执行）；"
        "/mode-build ok 确认建事务、cancel 先留着、"
        "discard 计划丢掉、回正常模式"
    ),
    "/tick": "/tick",
    "/llm": "/llm            查看当前智能层与配置（不显示 Key）",
    # 对外承诺（11.19）。用法文本的值**必须以命令名开头**（test_doc_contract 会查）。
    "/promise": (
        "/promise [记 <事务id> <承诺> [关系=名字] [期限=时间]"
        "|keep <序号>|break <序号>|withdraw <序号>|postpone <序号> <日期>]"
        "  对外承诺：我答应别人的"
    ),
    "/contact": "/contact [关系名 [备注]]  关系对象：事务背后的人（可检索）",
    # 人生角色关注面（11.24 / V1.68）。用法文本的值**必须以命令名开头**
    # （test_doc_contract 会查）。关注面是持续责任，不是待办。
    "/care": (
        "/care [<角色> <关注面> [每周X|每月X号]|done <序号>]"
        "  人生角色关注面：这个角色该周期性关心的东西；到点进每日总览"
    ),
    # 催办草稿（20.1.4）。用法文本的值**必须以命令名开头**（test_doc_contract 会查）。
    "/nudge": (
        "/nudge [序号]  该催的事务；给序号就出草稿"
        "（**只铺事实、正文留白，绝不代发**）"
    ),
    # 常设指令（V1.307）：「定期交什么」，不是定时任务。触发交给宿主，
    # 这里只负责交代、查、手动跑一次、撤销。
    "/standing": (
        "/standing [list|show <序号>|add <名字> ; <报什么> ; <周期>|run <序号> [--force]|revoke <序号>]"
        "  常设指令：定期按同一口径交一次账（周期 daily / weekly:mon / monthly:1）"
    ),
    # 秘书自评（V1.302）：三条验收各一项当下账面数。只读、不新增判定。
    "/scorecard": (
        "/scorecard   秘书自评：漏没漏事、记没记错、越没越权，各报一项当下的数"
        "（只读，不算评分）"
    ),
    # 用法文本的值**必须以命令名开头**（test_doc_contract 会查）。
    "/agents": "/agents       有哪些执行器可用、装了没、能不能派（只看不派）",
    # 业务系统边界探针。与 /agents 同一类：只看不派；只读一次目录、不查数据。
    "/openmos": "/openmos     业务系统接通了没有、能查哪些报表（只读一次目录，不查数据）",
    "/link": (
        "/link <已有的脸> <要加的脸> <依据>   一个人的几张脸绑到一起\n"
        "       例：/link feishu:ou_xxx mos:49 飞书 open_id 与 OpenMOS 的 users.id=49 同名\n"
        "       /link 不带参数 = 列出所有人和他们的脸"
    ),
    "/name": (
        "/name <脸> <显示名> <依据>   补录 / 更正这个人怎么称呼\n"
        "       例：/name feishu:ou_xxx 范里 本人自报\n"
        "       留一条改名记录，不改绑脸；只认已经在表里的脸"
    ),
    "/ask": "/ask <问题>    问执行器一句（只读：不改文件、不建事务、不问审批；会带上你记下的记忆）",
    "/help": "/help",
    "/quit": "/quit",
}

# ── 撤销不掉的动手，聊天框里不做（设计文档 〇.9.3 / V1.236）────────────── #
#
# 为什么拦在**命令层**而不是各命令内部：这是**一条判据**（后果能不能撤销），
# 不是二十个命令各自的偏好。写二十处等于二十个地方会漂，而漂掉的那一处
# 不会报错 —— 它会安静地把一条事务删掉。
#
# 为什么只拦**动手**、不拦**看**：``/task-del <id>`` 不带 confirm 时只打印
# 「删了会带走什么」，那是安全的那一半，挡掉它等于把教学路径也拿走了。
# 用户要先看得见后果，才谈得上「去 Web 上动手」。
#: 撤销不掉的命令 → 触发条件。**一张表，不写 if/elif 链**（12.1.3）。
#:
#: - ``None``：整条命令都不可撤销；
#: - 字符串：只有出现这个标记词的那一种用法不可撤销。
#:
#: 为什么 ``/task-del`` ``/memory`` 是标记词而不是整条：``/task-del <id>``
#: 不带 confirm 时只打印「删了会带走什么」，``/memory list`` 更是只读 ——
#: 那是安全的那一半，挡掉它等于把「先看后果」也一起拿走了。**拦的是动手，
#: 不是看。**
IRREVERSIBLE_RULES: dict[str, str | None] = {
    "/role-del": None,     # 删角色：底下的事务会变成无归属
    "/merge": None,        # 合并角色：原子重定向，拆不回来
    "/reset-data": None,   # 恢复出厂
    "/link": None,         # 绑脸：错绑会把两个人的记录混成一个
    "/pair": None,         # 加白名单：授权
    "/task-del": "confirm",
    "/memory": "del",
}

#: 「表里没有这条命令」的哨兵。``dict.get`` 的默认值不能是 ``None`` ——
#: 那和「整条都拦」撞成同一个值，而撞了之后的表现是**所有命令都被拦**。
_ABSENT = object()

#: 拦下时说的话。**说后果、给去处、不说教** —— 界面不该替用户复述命令语法。
IRREVERSIBLE_REMOTE_REPLY = (
    "这一步收不回来，我不在聊天里做。\n"
    "到电脑上打开值守的 Web 页 —— 那里看得见它会连带影响什么。"
)


def refuses_irreversible(cmd: str, args: list[str]) -> bool:
    """这条命令在**远程聊天通道**里该不该只给去处、不动手（〇.9.3）。

    纯函数，因为这条判据要能被单独钉住：命令表越长，越需要一个地方回答
    「哪些属于收不回来的那一类」，而不是散在二十个 handler 里各判一次。
    """
    rule = IRREVERSIBLE_RULES.get(cmd, _ABSENT)
    if rule is _ABSENT:
        return False
    if rule is None:
        return True
    return any(arg.lower() == rule for arg in args)


_RELATION_MARK = "关系="


def _split_relation(tokens: list[str]) -> tuple[list[str], str | None]:
    """把 ``关系=名字`` 从其余 token 里摘出来。

    **刻意用显式标记，不用位置猜**（与 ``/promise 记`` 同一条纪律）：
    「周三」这种既是日期又可能是人名的词，位置猜会误判；误判的代价是
    把「在等张总」记成「在等一个叫周三的关系」。

    返回 ``(其余 token, 关系名或 None)``。关系名可以为空（``关系=``），
    那表示「我要挂关系，但名字还没给」—— 调用方据此报错而不是静默忽略，
    因为静默忽略会让用户以为挂上了。
    """
    rest: list[str] = []
    name: str | None = None
    for token in tokens:
        if token.startswith(_RELATION_MARK):
            name = token[len(_RELATION_MARK):].strip() or ""
        else:
            rest.append(token)
    if name == "":
        raise FreeAgentError(
            f"{_RELATION_MARK} 后面要写关系名（例：{_RELATION_MARK}张总）"
        )
    return rest, (name or None)


def _readable_span(seconds: int) -> str:
    """把秒数说成人话。**只用于展示，不参与任何判断。**

    审批留痕里「等了多久」是个关键事实（秒回 = 他正盯着，躺满 TTL =
    根本没看见），但 ``7432`` 这种数字读不出这个差别。
    """
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分钟"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} 小时"
    return f"{seconds / 86400:.1f} 天"


_HELP = render_help()


def parse_delegate_args(args: list[str]) -> tuple[str, str, str]:
    """解析 ``/delegate`` 的参数，返回 ``(项目, 角色, 需求)``。

    支持两种写法，因为用户会照着文档敲：

    - ``/delegate D:/proj/myapp | 工作项目A | 加个邮箱登录``  ← 文档里写的
    - ``/delegate D:/proj/myapp 工作项目A 加个邮箱登录``

    踩过的坑：按位置取 ``args[1]`` 当角色，可文档里的 ``|`` 会被切成
    独立的一个词，于是角色取到字面量 ``"|"``、需求吞掉角色名 ——
    **照文档敲必然错**。800 多个测试全绿，因为没有一个测过命令行解析。

    **分隔符的判定规则**：一个词等于 ``|``、或以 ``|`` 开头时才算分隔符。
    刻意**不**无差别地按 ``|`` 切字符串 —— 需求里常有 ``a|b`` 这种内容
    （比如表格），按字符切会把它变成 ``a b``，需求被悄悄改写。

    缺的段返回空串，由调用方给明确提示，不猜。
    """
    segments: list[list[str]] = [[]]
    saw_separator = False
    for token in args:
        if token == "|":
            segments.append([])
            saw_separator = True
        elif token.startswith("|"):
            # 贴着的写法：``|工作项目A``。第一个词作为新段，其余留在这段。
            segments.append([])
            saw_separator = True
            segments[-1].extend(token[1:].split())
        else:
            segments[-1].extend(token.split())

    if saw_separator:
        parts = [" ".join(seg) for seg in segments if seg]
    else:
        # 没写 ``|`` 就是纯位置参数：每个词自成一「段」，
        # 需求横跨第 3 段往后（这样 ``加个 邮箱 登录`` 不会被切碎）。
        # 踩过的坑：这里原本无条件走 ``segments``，于是无分隔符时整串
        # 挤进第一段 —— 角色和需求双双变空。
        parts = [token for token in args if token]
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0], "", ""
    if len(parts) == 2:
        return parts[0], parts[1], ""
    return parts[0], parts[1], " ".join(parts[2:])


@dataclass(slots=True)
class _Pending:
    """等待用户回答的一次追问。"""

    text: str
    kind: str
    role_guesses: tuple


#: 交互模式（设计文档 12.7.2）。
#:
#: ``plan`` = 只沟通、零副作用、可多轮累积；``build`` = 正常执行。
#:
#: 刻意只用两个字面量、**不引入第三个模式**：本项目反复吃过「多加一个状态就
#: 多一处会漂移」的亏（状态文件假绿灯、待批队列、Plan 状态三层各说各话）。
MODE_PLAN = "plan"
MODE_BUILD = "build"

#: 待填简报态回喂上下文时，已说的那半句最多带多少字（V1.283）。
#: 带全文会把一段草稿整塞进状态行，而这段的作用只是「别从头再问一遍」。
FOCUS_BRIEF_CHARS = 80


#: 通道标识。**不同的通道有不同的送达方式**，所以它是一个维度而不是装饰
#: （设计文档 11.11）。
#:
#: 为什么必须显式区分：``delegate_chat_id`` 是「回推目的地」，而它的值来自
#: ``channel_ctx.chat_id``。在只有飞书一个通道时，那个字段里装的**总是**
#: 一个真会话 ID，于是「能不能推」这个问题不需要问。多一个 WEB 通道之后，
#: 往同一个列里塞进去的是常量 ``"web"`` —— 它**不是会话 ID**，库里于是多了
#: 一条假地址，而执行器会拿着它去发消息（实测症状：一条指向错误方向的
#: 「缺少 FEISHU_APP_ID」警告）。
CHANNEL_TERMINAL = "terminal"
CHANNEL_WEB = "web"
CHANNEL_FEISHU = "feishu"

#: **能主动推送**的通道。终端的 ``None`` 与 WEB 的请求-响应都不在其中 ——
#: 它们的结果靠「落库 + 下次拉取」送达，没有「推」这回事（11.11.2）。
#:
#: 刻意做成集合而不是 ``if ctx.channel == CHANNEL_FEISHU``：将来加微信时
#: 要改的是**一处名单**，而不是散落在各处的等值比较。
PUSH_CHANNELS = frozenset({CHANNEL_FEISHU})

#: ``/session list`` 一屏最多几条。八条的理由很实际：手机上一屏能看完，
#: 而序号也只有一位数 —— 「/session use 11」在飞书里是没有意义的输入。
SESSION_LIST = 8

#: 会话抽屉卡上最多挂几枚按钮（V1.251）。
#:
#: 正文仍然列满 :data:`SESSION_LIST` 条 —— 卡片只是「最近五条一键直达」，
#: 不是列表本身。五枚的理由与上面同一条：手机上再多就得滚动去找，
#: 而滚动找一排按钮不如直接看正文。
SESSION_CARD_ITEMS = 5

#: 会话 id 前缀的形状（v40 起是 uuid4：十六进制 + 连字符）。
#: 卡片按钮带的是「完整 id」，手敲的可以只给前几位，所以这里只判形状、
#: 不判长度 —— 长度门槛（≥4）在 :meth:`Repl._cmd_session` 里，那里才知道
#: 全库有多少条会话、4 位会不会撞。
_SESSION_ID_RE = re.compile(r"^[0-9a-f][0-9a-f-]{3,}$")

#: `/session` 的子命令名。**必须是全集**：判断「这个词是 id 还是子命令」
#: 靠它，漏一个就会把那条子命令当成 id 前缀吞掉（且不报错）。
_SESSION_SUBS = frozenset({
    "list", "ls", "new", "n", "use", "switch", "resume",
    "rename", "title", "archive", "hide", "unarchive", "restore",
})


@dataclass(frozen=True, slots=True)
class _ChannelCtx:
    """这条命令来自哪个通道的哪个会话（飞书 / WEB / 终端）。

    终端发起的为 ``None``。有了它，「在飞书里派一件事、结果自己飞回来」
    才成立 —— 委派得知道往哪儿回。

    :attr:`channel` 是 11.11 补的**维度**。在此之前这个类只有 ``chat_id``，
    而 ``chat_id`` 的**语义随通道变**：飞书的是一个真会话 ID
    （``oc_xxx``），WEB 的是一个常量（``"web"``）。两件事装在同一个字段里，
    调用方就无法回答「这个地址能不能推」—— 于是唯一的写法是猜。
    """

    chat_id: str
    sender_open_id: str = ""
    #: 通道标识，取 :data:`CHANNEL_TERMINAL` / :data:`CHANNEL_WEB` /
    #: :data:`CHANNEL_FEISHU`。
    #:
    #: 默认 ``terminal``：这个类**多数**构造点是终端。给默认值而不是必填，
    #: 是因为「不知道自己是哪个通道」时的正确姿态是**最保守的那个** ——
    #: 终端不推送，于是漏判的后果是「少推一次」，而不是「推错地方」。
    channel: str = CHANNEL_TERMINAL

    #: 「这句话属于哪条会话」的**位置键**（V1.247）。飞书里是 `oc_…`（主聊天流）
    #: 或 `om_…`（话题根消息）；Web 是常量 `"web"`；终端没有。
    #:
    #: 为什么与 ``chat_id`` 分开：``chat_id`` 回答**往哪儿回**（投递地址），
    #: 这个回答**现在看的是哪条线**（会话桶）。话题里两者不同 —— 一句话回在
    #: 群里，但它属于那条话题。V1.243 的 `/session` 一族把它当成 ``chat_id``，
    #: 于是在话题里敲命令改的是**主线**的绑定：不报错，只是改错了地方。
    #:
    #: 空串 = 退回 ``chat_id``（老调用方与「一个 chat 只有一条线」等价）。
    conversation_key: str = ""


class Repl:
    def __init__(
        self,
        app: App,
        out=sys.stdout,
        channel_ctx: _ChannelCtx | None = None,
    ) -> None:
        self.app = app
        self.out = out
        self._pending: _Pending | None = None

        #: **委派要件**（项目名, 要做的事），半截状态。
        #:
        #: 与 ``_pending`` 并列，因为它们是同一类东西：「这个会话现在处于
        #: 什么状态」。分开存是因为**回答的问题不同**：``_pending`` 是「这条
        #: 该归哪条脉络」，本字段是「这件事到底是不是你要的」。
        self._pending_delegate: tuple[str | None, str] | None = None
        #: 当前交互模式（设计文档 12.7.2）。``build`` = 正常，``plan`` = 只沟通、
        #: **零副作用**。
        #:
        #: 刻意与 ``_pending`` 并列放在同一个对象上：它们是同一类东西——
        #: 「这个会话现在处于什么状态」。**本字段有落盘副本**：进出 Plan 时
        #: 经 :class:`~freeagent.services.plan_state.PlanStore` 写到
        #: ``plan_sessions`` 表，所以 ``ChannelService._repls`` 这个 **LRU**
        #: （``channel.py:292``）淘汰掉本对象之后，:meth:`restore_plan` 能把
        #: 它读回来。
        #:
        #: 之前这里是纯内存的，实测症状是**静默丢失**：A 进入 plan 说了两句
        #: → B 插进来挤掉 A → A 再说一句拿到的是空 ``_plan``、模式退回
        #: ``build``，且没有任何提示。报错他会重来，静默丢失他只会以为
        #: 系统记错了。
        self._mode: str = MODE_BUILD
        #: Plan 模式下累积的计划行。**只进不出，直到退出 Plan**。
        self._plan: list[str] = []
        #: 从盘上恢复 Plan 后、**还没说给用户听**的那句话（12.7.2 恢复时要说清）。
        #:
        #: 为什么不在 ``restore_plan`` 里直接 ``_say`` 完事：恢复发生在**新建
        #: Repl 的那一刻**，而那一刻的输出目标（``out``）要么还没绑到本条
        #: 消息的 buffer（飞书：``channel.py`` 在建好之后才重绑 ``repl.out``），
        #: 要么是一个**用完就丢**的临时 buffer（Web：``_web_repl`` 里那个
        #: ``io.StringIO()``）。写进去=写给了没人看的地方，与静默丢失同效。
        #: 所以改成**先记下、等真有话要回时随第一句讲出来**。
        self._resume_notice: str | None = None
        #: 已发出、**等待用户点确认**的计划快照（设计文档 12.7.2）。
        #:
        #: 非空 = 有一张确认卡在飞书里等着。刻意存**快照**而不是直接用
        #: ``_plan``：卡片上印的是发出时的计划，用户确认期间可能又说了
        #: 几句 —— 那时若无条件执行，就是批准了他**没看过的东西**，
        #: 而确认卡的全部意义就是「他核对过」。
        self._last_plan_confirm: tuple[str, ...] = ()
        #: 上一轮回答里列出的事务 id，按出现顺序。
        #:
        #: 问句交给 :meth:`ChatService.respond` 后，它靠这个把「第二个」
        #: 接回具体那一条。Web 那边是由**客户端**回传 ``last_items`` 的，
        #: 而 Repl 是常驻进程、自己有地方放 —— 不存的话终端和飞书里
        #: 多轮就接不上（「今天该做什么」→「第二个为什么」会掉回兜底）。
        self._last_items: list[str] = []
        #: 最近**真正提到过**的事（V1.351）：空屏不清它。
        #:
        #: 「刚才那个」与「第二个」是两种指代，落点也不同：前者指「话里说过
        #: 的那件」，后者指「屏幕上第 N 行」。共用一份 id 时，一句「今天该
        #: 做什么」（今天没排事 → 空屏）就把「刚才」的落点一起清掉了，
        #: 症状是「答得没错，就是接不上」，而且不报错。
        self._named_items: list[str] = []
        #: 刚记下的那一条 ``(id, 标题)``，供「记错了」一次撤回（V1.316）。
        #:
        #: **只留一条**：能撤的窗口就是「刚刚」。留一列会变成「撤销历史」，
        #: 那等于把「删除」做成一个需要选序号的新命令 —— 撤一条错记不该这么重。
        #: 用户一说别的，这里就被新的覆盖；表达撤意的句子也只认它。
        self._last_capture: tuple[str, str] | None = None
        #: 上一句回的是「这条已经在册上了」（V1.383），存的是那条的标题。
        #:
        #: 为什么需要它单独一格：``_last_capture`` 空着时，``_undo_recent_capture``
        #: 会去库里找「最近十分钟那一条」—— 而这次**库里恰好只有一条**（就是
        #: 早就记下的那条），于是「记错了」把它删了，还回一句「已经删了」。
        #: 用户重说一遍只为确认记上，接着一句「记错了」把真事删了 —— 实测复现。
        #:
        #: **刻意不随每条消息清空**（与 ``_last_choices`` 那组不同）：它描述的
        #: 是「上一句没新建」，而用户要看的是**上一条回执**，中间隔着这句话
        #: 自己。清空的正主是「真的新建了一条」（见 ``_create``）与用掉一次
        #: （见 ``_undo_last_capture``）。
        self._already_said: str = ""
        #: 盘上的待答状态**读过了吗**（V1.246 / §〇.10.10）。
        #:
        #: 只在第一次 `handle` 时读，且**只在内存为空时覆盖** —— 一个常驻的
        #: Repl 手里已经有更新的事实，回读会把用户刚说的话冲掉。
        self._state_loaded = False
        #: 上一条回复附带的**只读视图选项**，供通道层（飞书）渲染按钮卡。
        #: 终端不读它 —— 终端本来就能直接敲命令，给它加按钮没有意义。
        self._last_choices: tuple[str, ...] = ()
        #: 上一条回复附带的**事务动作卡**（``(task_id, title)``），供通道层发卡。
        #: 终端不读它 —— 终端能直接敲 ``/start``，加按钮没有意义。
        #:
        #: 归属与 :attr:`_last_choices` **同类**（「那一条回复的卡片」），
        #: 所以每条消息都要清（见 ``ChannelService._run``）——
        #: 粘住的后果是「下一句无关的话也长出一张动作卡」。
        self._last_task_action: tuple[str, str] | None = None
        #: 情境建议按钮（V1.235）：本轮回复附带的 ``(文案, 命令, 任务id)``。
        #: 与 ``_last_task_action`` 同归属 —— 属于「那一条回复」的卡，
        #: channel 每条消息清空（见 services/channel.py 的重置点）。
        self._last_suggestions: tuple[tuple[str, str, str], ...] = ()
        #: 建议卡的抬头（V1.251）。空串 = 由通道用默认那句「下一步…」；
        #: 会话抽屉会把它换成「会话」。**只是措辞**，不改任何行为。
        self._last_suggestions_note: str = ""
        #: 本轮刚刚**切换了会话**（``/session new`` / ``/session use``）。
        #:
        #: 由通道层读一次并回收这个桶里的 Repl（见 `ChannelService._run`）：
        #: 换了线，指代状态（``_last_items`` / ``_pending`` / ``_plan``）就
        #: 不该跟着走 —— 但清空动作发生在本对象内部，而「这桶该换人」只有
        #: 持有 ``_repls`` 的通道层能做，所以留一个旗子交接。
        self._session_reset = False
        #: 上一次 `/session list` 打印的是**哪一屏**（"recent" / "all"）。
        #:
        #: 序号必须与「用户眼睛看到的那一屏」对齐：`list all` 之后敲
        #: `/session archive 10`，若按默认屏去算，第 10 条是另一条 ——
        #: 那不会抛异常，只会收错会话。所以 `use` / `archive` / `unarchive`
        #: 一律沿用这一屏，而不是各自决定（V1.243 定的「同一份计算」，这里
        #: 是它在「有多个屏」之后的延伸）。
        self._session_scope = "recent"
        #: 远程来源。**刻意做成构造参数而不是全局** —— 这样「谁发起的」
        #: 是显式传入的，不会因为某个 handler 忘了传递就静默变成「来自终端」。
        self.channel_ctx = channel_ctx

    # -- 输出 --------------------------------------------------------------- #
    def _say(self, text: str = "") -> None:
        # V1.495：这一轮模型出了意外、退回了规则/模板 —— 第一句回话末尾把
        # 「出了什么事」告诉 CEO，说一次就消。不静默退回。
        note = getattr(self, "_pending_incident", "")
        if note:
            self._pending_incident = ""
            text = f"{text}\n（{note}）" if text else f"（{note}）"
        print(text, file=self.out)

    def _names(self) -> dict[str, str]:
        return render.role_names(self.app.roles.list_roles(include_merged=True))

    def _usage(self, cmd: str) -> None:
        self._say(f"用法：{_USAGE.get(cmd, cmd)}")

    # -- 主循环 ------------------------------------------------------------- #
    def run(self) -> None:
        self._say("值守 · 输入 /help 看命令，直接说话也行。")
        if self.app.llm_name != "RuleBasedProvider":
            self._say(f"智能层：{self.app.llm_name}（模型失败会自动退回规则推断）")
        report = self._startup_report()
        if report:
            self._say(report)
        # 日快照（V1.303）：开工时把今天的数记一笔，趋势才有料。
        # **先记再进主循环**，且不因为记不上就说一句 —— 它只是天气记录，
        # 不是「今天能不能开工」的条件（record() 自己永不抛）。
        self._scorecard().record()
        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt) as exc:
                log.warning("【run】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say()
                break
            if not line:
                continue
            if not self.handle(line):
                break

    def _startup_report(self) -> str:
        """开机第一屏主动报一句「有东西在拖」（V1.300；V1.334 起一天一次）。

        《秘书级演进任务分解》P1.2 的留项是「主动上门汇报」：等候超时、承诺
        逾期这些事**不该等被问**。但后台常驻推送在本仓是明确不做的事（9.2：
        系统不运行时就没有通知，不假装有），所以只做**看得见的那一半**
        —— 开工（终端启动、宿主 ``run-due``）时说一句，而不是等人想起 /today。

        V1.334 把口径搬进 ``services/upfront.py`` 并补了两件事：**按天占坑**
        （一天只敲一次门，第三遍起它就成开机横幅了）与**跟上次比**
        （「比昨天少 1 件」比「3 件在拖」有用）。这里只负责打印，判据与边界
        全在那个模块的 docstring 里 —— 同一句话的字只该有一处写。
        """
        return upfront_line(self.app)

    def handle(self, line: str, *, check_reminders: bool = True) -> bool:
        """处理一行输入。返回 ``False`` 表示应退出循环。

        ``check_reminders=False`` 供**远程通道**（飞书等）使用：
        提醒必须由通道自己按节奏推送，不能在这里被顺带消费掉。
        原因见 :mod:`freeagent.services.channel`。
        """
        if check_reminders:
            digest = self.app.reminders.due()
            digest_text = render.render_digest(digest)
            if digest_text:
                try:
                    self._say(f"[提醒] {digest_text}")
                except Exception:
                    # 说失败 = 没送达：退坑，下一轮还会提醒 —— 宁可重复
                    # 也不静默丢弃（设计文档 9.2；V1.234 占坑式契约）。
                    self.app.reminders.release(digest)
                    raise
                # 说出去才记账。占坑在 due() 里已完成，这里补审计。
                self.app.reminders.acknowledge(digest)
            # 安静窗口内 due() 返回空摘要但带 quiet_until —— 这里**也说出来**：
            # 否则终端每轮都「什么都没发生」，用户无从知道窗口把它压后了（9.8）。
            elif digest.is_quiet:
                self._say(f"[提醒] {digest.quiet_note()}")
        # 每条消息先清上一轮的卡：选项卡、动作卡、建议按钮（V1.235）都属于
        # 「那一条回复」—— 粘住的后果是「下一句无关的话也长出上一句的
        # 按钮」。channel 层在复用 Repl 前也清一遍（双保险），但生命周期的
        # 正主在这里：直接驱动 Repl 的测试与 CLI 循环同样不该被粘住。
        # ``_last_plan_confirm`` 刻意不清 —— 那是「待确认」的状态，必须活到
        # 用户点了确认或取消为止（见 services/channel.py 同名注释）。
        self._last_choices = ()
        self._last_task_action = None
        self._last_suggestions = ()
        # 建议卡的抬头随场景变（V1.251）：记完事务是「下一步」，会话抽屉是
        # 「会话」。写死一句「下一步」放在会话列表上会变成一句谎话。
        self._last_suggestions_note = ""
        if line in ("/quit", "/exit", "/q"):
            self._say("再见。")
            return False
        # 恢复告知排在本条回复之前，且**只说一次**（12.7.2 恢复时要说清）。
        # 放这里而不是 handle 开头：/quit 不该附带这句话 —— 用户都要走了，
        # 告诉他「上次的规划还在」只是噪声。
        self._flush_resume_notice()
        self.restore_state()
        try:
            return self._dispatch(line)
        finally:
            # 每条消息之后写一次：**下一次**进来的那个 Repl（可能是同一个，
            # 也可能是重启后新建的）读到的就是「现在在等什么」。
            self._persist_state()

    # -- 降级告知 ----------------------------------------------------------- #
    def _report_degradation(self) -> None:
        """模型不可用时**如实告知**，不静默劣化。

        用户必须知道刚才那句判断是规则猜的，不是模型说的。
        """
        reason = getattr(self.app.llm, "degraded_reason", None)
        if not reason:
            return
        self.app.llm.last_degradation = None  # 只说一次
        self._say(f"（模型不可用，已退回规则推断：{reason}）")

    # -- 派发 --------------------------------------------------------------- #
    def _route(self, line: str) -> Route:
        """这句话该交给谁（V1.315）。**只判不改状态** —— 判定与动手分开。

        顺序就是契约，逐条都有理由：

        1. 追问挂着 → 先看斜杠：``/skip`` 是这次追问的合法选项，别的斜杠
           命令 = 放弃追问再执行。**绝不能**把 ``/help`` 当成角色名建出
           一个叫 ``/help`` 的角色（角色是组织结构，污染代价最大）。
        2. 斜杠命令。
        3. 「删掉这条会话」：给去处、不建事（V1.251）。
        4. Plan 模式：自由文本一律不落库（设计文档 12.7.2）。
        5. 其余走记事（委派挂起也在这里面判 —— 那时还要能敲斜杠命令，
           所以它**不**在第一步拦）。
        """
        if self._pending is not None:
            if line.startswith("/") and line != "/skip":
                return Route.ABANDON
            return Route.ASK
        if line.startswith("/"):
            return Route.SLASH
        if self._session_delete_asked(line):
            return Route.SESSION_DELETE
        if self._mode == MODE_PLAN:
            return Route.PLAN
        return Route.NATURAL

    def _dispatch(self, line: str) -> bool:
        try:
            route = self._route(line)
            if route is Route.ABANDON:
                self._pending = None
                self._say("（已取消这次追问）")
                return self._command(line)
            if route is Route.ASK:
                return self._handle_pending(line)
            if route is Route.SLASH:
                return self._command(line)
            if route is Route.SESSION_DELETE:
                # 删除会话**没有命令入口**（V1.249 / 〇.9.3），于是「删掉这条会话」
                # 这句话此前会当成一件正事被记下来 —— 比不答更糟：用户以为删了。
                # 这里只回它该去哪，一句话也不建。
                return True
            if route is Route.PLAN:
                # Plan 模式下**自由文本一律不落库**（设计文档 12.7.2）。
                # 刻意在这里拦、而不是在 _natural 里判：_natural 是「记事」的正路，
                # 塞一个模式判断进去，它就同时负责两件事，而 Plan 的「零副作用」
                # 一旦漏判，用户会在规划阶段发现库里多了一条没要过的事务。
                return self._plan_say(line)
            return self._natural(line)
        except FreeAgentError as exc:
            self._say(f"[出错] {exc}")
            return True
        finally:
            self._report_degradation()

    # -- 会话焦点（跨通道同一套枚举的只读视图）----------------------------- #
    def focus(self) -> FocusState:
        """本会话此刻的焦点：把内部半截状态归到与飞书同一套枚举。

        映射口径（与 ``feishu.conversation.focus_of`` 同一把尺子）：

        - ``_pending_delegate`` 非空 → :attr:`Focus.BRIEF`：委派要件待补全 /
          待确认，下一句是交委派的输入；
        - ``_pending`` 非空 → :attr:`Focus.ANSWER`：角色归属追问待答，
          下一句是回答；
        - Plan 模式 → :attr:`Focus.IDLE`：规划是工作模式，不是在等一道回答；
        - 其余 → :attr:`Focus.IDLE`。

        这里**只读数、不改状态**；分流行为仍由 ``_dispatch`` 既有顺序决定，
        本方法是观测面与跨通道对齐口径，不接管路由。优先级 BRIEF > ANSWER
        复用中性层 :func:`focus_of`，不在 Repl 里另写一份。
        """
        state = focus_of(
            has_brief=self._pending_delegate is not None,
            has_question=self._pending is not None,
        )
        if state.focus is Focus.IDLE and self._mode == MODE_PLAN:
            return FocusState(Focus.IDLE, "Plan 规划模式：自由文本不落库")
        return state

    # -- 「删掉这条会话」：给去处，不动手 ------------------------------------ #
    def _session_delete_asked(self, line: str) -> bool:
        """用户在聊天里要求删掉当前会话 —— 指到网页，**一句也不建**（V1.251）。

        删除是这条线上唯一撤不回来的动作（〇.9.3），所以它只有 Web 入口、
        而且要两次点头（V1.249）。可那也意味着：终端与飞书里说这句话，此前
        会走 :meth:`_natural` 被当成一件正事**记成一条事务** —— 用户会以为
        会话已经删了。**沉默地做错事，比明确说一句「去网页做」糟得多。**

        判据是整句封闭集（见 ``_SESSION_DELETE_WHOLE``），不是包含匹配：
        「删会话之前的草稿先看一眼」是一件事，不该被这里截走。
        """
        if line.strip(_SESSION_DELETE_TRIM).lower() not in _SESSION_DELETE_WHOLE:
            return False
        self._say(
            "会话删除只在网页上做 —— 这里没有这个入口（撤不回来的动作，"
            "不放最容易被误触的地方）。\n"
            "到电脑上打开值守的网页 →「回顾」页 → 找到那条 →「删除」："
            "它会先告诉你这条一共几句，再让你确认一次。\n"
            "还接着当前位置的会话删不掉 —— 先切到别的会话（或开一条新线）再回来删。"
        )
        return True

    # -- Plan 模式（设计文档 12.7.2）------------------------------------ #
    def _plan_say(self, text: str) -> bool:
        """Plan 模式下的一句话：**只沟通，不落库**。

        刻意**不**复用 :meth:`_natural`：那条路的职责是「判定后建事务」，
        混进模式判断会让 Plan 的零副作用依赖分支正确 —— 而 Plan 期多出一条
        没要过的事务，正是这个模式要杜绝的那件事。

        这里**不假装能理解**：本切片还没有 action 维度，所以只回「记下了」并
        原样复述。**说清边界比假装听懂重要** —— 08:01 那次它就是满口答应
        「我去查」，执行时才被拒。

        ## 确认卡挂着的时候不接受新内容

        ``_last_plan_confirm`` 非空 = 有一张卡在等用户点。这时候他打的**任何**
        自由文本都追加进计划，于是卡片上印的旧版与他以为要批准的内容**不一致**
        —— 而他看到的回复恰恰是「记下了」，像是成功了。

        所以这里**明确拒绝追加**并说明为什么。实测这个坑是我自己的测试撞出来的：
        「/mode-build 之后、点确认之前，随便说一句」把那句话吸进了计划。
        """
        if self._last_plan_confirm:
            self._say(
                f"（确认卡还挂着，计划仍是那 {len(self._last_plan_confirm)} 条。）\n"
                f"  你说的这句**没有**加进去 —— 否则卡上印的和实际会执行的对不上，"
                f"而你看到的回复却像成功了。\n"
                f"  先点「确认执行」或「再想想」，或者先 /mode-plan 重新规划。"
            )
            return True
        self._plan.append(text)
        self._persist_plan()
        self._say(
            f"（Plan {len(self._plan)}）记下了：{text}\n"
            f"规划中不建事务、不改文件。要动手时说 /mode-build。"
        )
        return True

    # -- Plan 状态的落盘 --------------------------------------------------- #
    def _plan_store(self):
        """Plan 状态存储。**每次现取**，不要缓存到 ``__init__``。

        缓存会在「换库」之后留下一个指向旧连接的 store，而写进旧库的
        Plan 读回来永远是空的 —— 症状是「落盘了但重启后还是丢」。
        """
        from ..services.plan_state import PlanStore

        return PlanStore(self.app.conn)

    def _persist_plan(self) -> None:
        """把当前 Plan 状态写盘。**静默失败**：存不上不该打断对话。

        刻意吞掉异常：写盘是**锦上添花**，而这一刀的全部承诺是「零副作用」——
        为存状态而报错，会让用户以为自己的话被弄丢了。存不上退化成
        「这次会话内仍然有效」，那本来就是本功能的上限。
        """
        key = self._state_key(create=True)
        if not key:
            return  # 终端会话 / 没有会话账本：无处可存
        try:
            # **写盘必须持进程级锁**（V1.246 加压实测）：sqlite 连接是所有
            # 线程共用的，而自由文本那条路只持「按会话」的锁 —— 两个 chat
            # 的 commit 交错时，一个线程会把另一个线程还没写完的事务提交掉，
            # 或者撞上 `cannot commit - no transaction is active`。理由与
            # `ChannelService._note` 完全相同，别改回锁外。
            with self.app.lock:
                self._plan_store().save(key, self._mode, tuple(self._plan))
        except Exception as exc:  # noqa: BLE001
            log.warning("【_persist_plan】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass

    def _drop_plan_state(self) -> None:
        """把盘上的 Plan 状态删掉。**静默失败**，理由同 :meth:`_persist_plan`。

        调用方**必须先写一次终态再调它**（``_discard_plan`` / ``_confirm_plan``
        都这么做）：drop 失败时盘上留着的是「刚写的那个终态」，而不是旧计划。
        只 drop 不写的后果是「丢弃/确认之后一重启，计划又回来了」—— 那等于
        系统没照做他要求的动作，却什么也没说。
        """
        key = self._state_key()
        if not key:
            return
        try:
            with self.app.lock:  # 同上：drop 也要 commit
                self._plan_store().drop(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("【_drop_plan_state】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass

    def restore_plan(self) -> bool:
        """从磁盘恢复本会话的 Plan。**有得恢复返回 True。**

        由 :class:`~freeagent.services.channel.ChannelService` 在**新建**
        Repl 时调用 —— 那正是 LRU 淘汰掉旧实例之后、新会话进来的时候。
        没有这一步，淘汰即静默丢失（实测过，见 ``_mode`` 的注释）。

        恢复成功时**记下**一句待说的话（``_resume_notice``），而不是在这里
        直接输出 —— 此刻的 ``out`` 还没绑到本条消息（见 ``_resume_notice``
        的注释）。真正说出来由 :meth:`handle` 在下一句回复前完成。
        """
        key = self._state_key()
        if not key:
            return False
        try:
            saved = self._plan_store().load(key)
        except Exception:  # noqa: BLE001
            return False
        if saved is None:
            return False
        if saved.mode != MODE_PLAN and not saved.lines:
            # 「build + 空计划」= 什么都值得恢复的都没有（典型来源：
            # discard/确认之后落下的终态，而删行没删掉）。这种情况**要说
            # 一句「上次的会话状态已恢复」就是噪声**，且会让用户以为有别的东西。
            return False
        self._mode = saved.mode
        self._plan = list(saved.lines)
        self._resume_notice = self._resume_text(saved)
        return True

    def _resume_text(self, saved) -> str:
        """恢复 Plan 时的那句告知（12.7.2「恢复时要说清」）。

        措辞刻意**不做假设**：只陈述盘上有什么、还处于什么模式，把「要不要
        接着规划」交回用户。说不清就等于又静默接续了一次。
        """
        if saved.mode == MODE_PLAN:
            n = len(saved.lines)
            tail = f"，已记下 {n} 条" if n else "，还没记下任何内容"
            # 「不想继续」这句必须给**真能走的**那条路（V1.91）：旧版写的是
            # 「/mode-build 或直接重说」，而无参 /mode-build 只是重新出一张
            # 确认卡 —— 照做会得到一张卡，用户更懵。
            return (f"（上次的规划还在{tail}。现在是 Plan 模式：只沟通、不落库；"
                    f"要动手时说 /mode-build；不想继续就说 /mode-build discard"
                    f"（计划丢掉、回正常模式）。）")
        # 落在盘上的也可能是 build 模式（例如写盘后用户又退出了规划）。
        # 这时**不谎称**「在规划」——照样说清、让用户知道系统记得他。
        return "（上次的会话状态已恢复。）"

    def _flush_resume_notice(self) -> None:
        """把待说的恢复告知说出去，**只说一次**。"""
        if self._resume_notice:
            self._say(self._resume_notice)
            self._resume_notice = None

    # ⚠️ 刻意**不叫** ``_cmd_plan``：本文件第 1169 行已有那个名字（拆步骤，
    # ``/plan <id>``）。Python 类体里**后定义覆盖先定义**，而我在上文先写了
    # 同名方法，于是 ``self._cmd_plan`` 解析到的是**它** —— 后果是 Plan 模式
    # 入口静默接到「拆步骤」上：不报错、不建任何东西、只回一句用法。
    # **静默的错绑比报错难查得多**，所以这里必须用不同的名字。
    def _cmd_mode_plan(self, args: list[str]) -> bool:
        self._mode = MODE_PLAN
        self._plan = []
        self._persist_plan()
        self._say("（Plan）只沟通、不落库。说完说 /mode-build 再动手。")
        return True

    def _cmd_mode_build(self, args: list[str]) -> bool:
        """退出规划。**四个形态，不新增命令**：

        - ``/mode-build`` → **发确认卡，不动手**（Plan 仍在，可继续补）
        - ``/mode-build ok`` → 确认：把计划落成事务
        - ``/mode-build cancel`` → 取消：计划留着，回到 Plan 继续沟通
        - ``/mode-build discard`` → **丢弃**：计划清空、回正常模式（V1.91）

        刻意不加 ``/confirm`` / ``/cancel`` 这两个新命令 —— 命令表每多一条，
        说明书与设计文档的**计数**就跟着漂移一次（上次加 ``/mode-*`` 时刚
        付过这个代价）。而给已有命令加参数，代价是零。

        ## 为什么必须有 ``discard``（V1.91 补的出边）

        这不是「多一个方便的参数」，是**状态机少了一条出边**。此前退出 Plan
        的唯一路径是 ``ok``，而 ``cancel`` 的语义是「计划留着、继续规划」：

        - 进了 ``/mode-plan`` 又改主意「算了不弄了」→ **没有一条命令能回到
          正常模式**，只能确认一份不想要的计划；
        - Plan 是**落盘**的（``_persist_plan`` + 启动时 ``restore_plan``），
          所以「关掉重开」也逃不掉 —— 重启后照样被恢复回 Plan；
        - 更糟的是当时恢复提示写的是「不想继续就 /mode-build 或直接重说」，
          而 ``/mode-build`` 无参只是**重新出一张确认卡**，等于提示在指错路。

        对照生态里的 ``opencode-feishu-plugin``：它每条临时态命令（``/new``
        ``/form``）都配了一条 ``/cancel`` 收场 —— 这是对的，进得去就得出得来。
        我们借它的**结论**（每个临时态必须有零副作用出口），但按本仓纪律
        **不借它的形态**（不新增命令，加参数）。
        """
        chat_id = self.channel_ctx.chat_id if self.channel_ctx else ""
        choice = args[0].strip().lower() if args else ""

        # 「丢掉计划、回正常模式」——**必须排在「没有计划」的早退之前**。
        # 否则进了 Plan 但一句没说（计划为空）时，用户连唯一的出边都走不了，
        # 那正是这个 bug 最容易被撞到的形态（进错模式、什么都没说、想退出）。
        if choice in ("discard", "abandon", "drop", "放弃", "算了"):
            return self._discard_plan(chat_id)

        if not self._plan:
            # 分不清「在 Plan 里但空手」和「本来就在 build」是旧版的两个谎之一：
            # 前者说「已经在 build 模式」是假话，而用户正卡在这里找出路。
            if self._mode == MODE_PLAN:
                self._say(
                    "（现在是 Plan 模式，还没记下任何内容 —— 你说的每句话都只"
                    "进计划、不落库。）\n"
                    "  要开始规划就说一句话；要回正常模式就说 /mode-build discard。"
                )
            else:
                self._say("（已经是正常模式，没有待确认的计划。）")
            return True

        if choice in ("cancel", "no"):
            # 计划**留着** —— 他可能只是想再想想，不是想丢掉。
            self._last_plan_confirm = ()
            self._say("（好，先留着。想继续补就说 /mode-plan "
                      "或直接再说一句。）")
            return True

        if choice in ("ok", "yes", "确认"):
            return self._confirm_plan()

        # 无参数：**发确认卡**。
        #
        # 这里**不切模式、也不清计划**：确认可能不来，也可能来「再想想」。
        # 提前切走的话，取消就回不来了。
        #
        # 快照存一份：卡片上印的是**发出时**的计划，而用户确认期间可能又
        # 说了几句 —— 那时若无条件执行，就是**批准了他没看过的东西**。
        # ``_confirm_plan`` 会拿快照与当前计划比对，不一致就要求重新确认。
        self._last_plan_confirm = tuple(self._plan)
        self._say(
            f"（build）{len(self._plan)} 条待确认。"
            "**还没有执行任何东西** —— 确认之后才动手。"
        )
        for line in self._plan:
            self._say(f"· {line}")
        return True

    def _discard_plan(self, chat_id: str) -> bool:
        """丢掉计划、退回正常模式。**这是 Plan 状态机唯一的无副作用出边。**

        ## 三条都要一起做，少一条就留个「幽灵计划」

        1. 内存：``_plan`` 清空、``_last_plan_confirm`` 清空（挂着的确认卡
           随之作废，否则用户点「确认执行」会把已经丢掉的计划建出来）；
        2. 模式：``_mode = MODE_BUILD``；
        3. 盘上：**先写**「build + 空计划」再 ``drop``。顺序不能反 ——
           写盘是幂等的、drop 可能失败，而 ``_persist_plan`` 本身**静默失败**
           （它的注释写了理由：不为存状态打断对话）。若只 drop 不写，
           drop 失败时盘上还留着旧计划，用户重启后会被「恢复」回 Plan
           模式 —— 他会以为自己那句话说错了，而系统其实**没执行他要求的
           丢弃**。先写一次空状态，最坏情况也是「盘上是真的：build、无计划」。
        """
        had = len(self._plan)
        self._plan = []
        self._last_plan_confirm = ()
        self._mode = MODE_BUILD
        self._persist_plan()
        self._drop_plan_state()
        if had:
            self._say(
                f"（已退出规划，{had} 条计划**丢掉**了 —— 一条都没建。）\n"
                f"  现在是正常模式，直接说要做什么就行。"
            )
        else:
            self._say("（已退出规划，现在是正常模式。）")
        return True

    def _confirm_plan(self) -> bool:
        """真的动手：把计划里的每一行按**正常路径**建成事务。

        ## 为什么复用 ``_create`` 而不是另写一套

        这一刀要落库、要推断角色、要生成标题 —— 那些都在 :meth:`_create`
        里（含 ``refine_title``）。另写一套就会漂移，而漂移的方向必然是
        「建得比正常路径少」—— 那正是 Plan→Build 最不能坏的地方。

        ## 为什么比对快照

        卡片上印的是发出时的计划。若用户确认期间又说了几句，无条件执行
        就是**批准了他没看过的东西** —— 而确认卡的全部意义就是「他核对过」。
        所以不一致就**要求重新确认**，不猜他想批准哪一版。
        """
        shown = self._last_plan_confirm
        if not shown:
            self._say("（没有待确认的计划 —— 先说 /mode-build。）")
            return True
        if tuple(self._plan) != shown:
            self._last_plan_confirm = ()
            self._say(
                f"（计划在你确认期间变了：确认卡上是 {len(shown)} 条，"
                f"现在 {len(self._plan)} 条。）\n"
                f"  已作废那张卡 —— 请重新说 /mode-build 看最新的一版。"
            )
            return True

        plan = list(self._plan)
        self._plan = []
        self._last_plan_confirm = ()
        self._mode = MODE_BUILD
        # 先写终态（build + 空计划）再删盘上状态 —— 顺序与理由见
        # ``_drop_plan_state``：drop 失败时盘上必须是「真的：已确认且无待办」，
        # 否则重启会把已确认的计划恢复回来，再点一次 ok 就是**重复建事务**。
        self._persist_plan()
        self._drop_plan_state()

        made: list[str] = []
        for line in plan:
            # **走正常路径**，而不是直接调 `_create(line, ACTION, [])`。
            #
            # 后者会让每一条都掉进「未分类」—— 那比用户自己在飞书里说
            # 这句话**差**：`_natural` 里有角色推断、有 kind 判定、有
            # 日期解析。复用它的意思就是字面上的「当你说这句话时会发生什么」。
            self._natural(line)
            if self._pending is not None:
                # 触发追问就必须**停在这里**：追问会吃掉下一条输入，
                # 而剩下的计划行会被当成「回答那个追问」——
                # 于是计划内容被静默改写，而用户以为他批准的是原来那几条。
                self._say(
                    f"（{len(made) + 1} 条需要你先回答一个问题，已停下。"
                    f"剩下的 {len(plan) - len(made) - 1} 条还没建。）"
                )
                break
            made.append(line)
        else:
            self._say(f"（已建 {len(made)} 条事务。）")
        return True

    # -- 追问状态 ----------------------------------------------------------- #
    def _take_reply(self, reply) -> None:
        """把 ChatService 的一轮答复落成终端/飞书的一轮（V1.342）。

        三件事必须一起做，少一件都是「看着答了、下一句接不上」：
        说出正文、把这条答复里的事务记成指代（下一个「第二个」要用）、
        澄清时才挂按钮（正常回答挂按钮 = 每条消息都变成卡片）。
        """
        self._say(reply.text)
        self._last_items = [item.task_id for item in reply.items]
        if self._last_items:
            self._named_items = list(self._last_items)
        self._last_choices = (
            tuple(reply.suggestions)
            if reply.kind is ChatReplyKind.CLARIFY
            else ()
        )

    def _adopt_role_clarify(self, reply, text: str) -> bool:
        """模型那条路的「放到哪条脉络？」要接成终端自己的待答（V1.441）。

        ``plan_reply`` 里也有一份「这句话该记成一条、但归属定不下来」的追问
        （``ChatService._record`` 发出来的）。Web 存得住这条上下文（V1.331），
        终端与飞书存不住 —— 于是同一句追问在两个入口的结果不同：

        - Web：下一句「工作项目A」被当成答案，记下那条；
        - 终端：``_pending`` 是空的，下一句被当成**提问**，回
          「「工作项目A」下没有未结束的事务。」—— 他说的是答案，得到的是
          关于这个答案的统计。用户会以为那句话没记上。

        判据只看形状：``CLARIFY`` 且给的选项全是**已存在的脉络名**。这就是
        那道追问的定义，不靠中文措辞匹配。
        """
        if reply.kind is not ChatReplyKind.CLARIFY:
            return False
        names = tuple(reply.suggestions)
        if not names:
            return False
        existing = {r.name for r in self.app.roles.list_roles()}
        if not set(names) <= existing:
            return False
        result = self.app.llm.classify(
            text, [RoleHint(r.name, r.note) for r in self.app.roles.list_roles()]
        )
        self._pending = _Pending(text, result.kind, ())
        self._say(f"{reply.text}（直接回角色名，或 /skip 跳过）")
        return True

    def _natural(self, text: str) -> bool:
        # 「昨天我们说到哪儿了」（V1.406）**排在模型之前**：模型会把它判成
        # show 或 record，判完就再也到不了 ChatService 的那道闸 —— 于是飞书
        # 里问同一句话，得到的是「最近的有 3 件」，而 Web 上得到的是复盘。
        retro = self.app.chat.retro(text, self._recent_turns())
        if retro is not None:
            self._take_reply(retro)
            return True
        # 「今天就这样，我先走了」（V1.414）：与 Web 同一个闸。不在这里接的话，
        # 收工语会被当成一件要记的事（或一条查询），飞书上的收工就听不到
        # 「今天成了哪几件、明天先动哪件」。
        signoff = self.app.chat.signoff(text)
        if signoff is not None:
            self._take_reply(signoff)
            return True
        # 「我回来了」（V1.417）：同一处闸门。不在这儿认出它，飞书上的回来语
        # 会被记成一条叫「我回来了」的事，而老板要听的是这段时间发生了什么。
        returned = self.app.chat.returned(text)
        if returned is not None:
            self._take_reply(returned)
            return True
        # 纯致谢 / 纯应答（「谢谢」「好的」「收到」）先接住（V1.321）：
        # 它们没有可记的内容，进分类只会换来一句「放到哪个脉络」。
        # 放在能力路由**之前** —— 润滑剂不该先问模型「你想干啥」。
        pleasantry = (
            None if self._pending_delegate is not None else pleasantry_reply(text)
        )
        if pleasantry is not None:
            self._say(pleasantry)
            return True

        # 澄清卡按钮（V1.330）：与 ChatService 同一个判据、同一份文案。
        # 放在这里而不是只放 ChatService —— Repl 的自由文本只有**拿不准**时
        # 才转 ChatService，其余直接记事，于是「都不是」会被记成一条事务。
        option_reply = clarify_option_reply(text)
        if option_reply is not None:
            # 点了「记一件事」= 下一句才是内容（V1.333）：许一次，下一句
            # 不再被同一张卡拦一次。许可由 ChatService 持有（Web 与这里
            # 共用同一个判定），Repl 只是**说出来**的那个人。
            if clarify_write_selected(text):
                self.app.chat.expect_next_as_write()
            self._say(option_reply)
            return True

        # 能力类与招呼先走 ChatService 同一道模型路由（与 Web / 飞书对齐）：
        # 接住就回，措辞由模型组织；接不住再进下面的意图分流。不在此用规则
        # 词表写死招呼话术 —— 那是退回规则应答的老路。
        router = self.app.chat.capability_router
        caps = self.app.chat.capabilities
        if router is not None and caps is not None:
            cap = router.try_route(text, caps, speaker=self._speaker())
            if cap is not None:
                self._say(cap.text)
                self._last_items = [item.task_id for item in cap.items]
                if self._last_items:
                    self._named_items = list(self._last_items)
                self._last_choices = (
                    tuple(cap.suggestions)
                    if cap.kind is ChatReplyKind.CLARIFY
                    else ()
                )
                return True

        # 纯暂缓表态（「这个再说吧」「看情况」「我先想想」）也不是一件要记的事：
        # 不进归属追问、不落库，先接住态度，等他定了再招呼一句。唯一真源在
        # services.intent，与 Web / 飞书共用同一道闸。
        if is_deferred(text):
            self._say(DEFER_REPLY)
            return True

        # 「记错了」「刚才那条别记」：低代价自纠（V1.316）。
        # 误记之后让用户去敲 ``/task del <id>`` 是把成本又推回给他 ——
        # 而秘书记错一次的成本，本来就该由秘书自己抹平。
        # **只撤刚刚那一条**：多一条都不认，免得「记错了」变成一把扫帚。
        if is_undo(text):
            return self._undo_last_capture()

        # 正在等他确认/补一句的委派，先把这一句交回委派流程（V1.342）：
        # 「确认」这两个字在模型眼里什么都是、也什么都不是，不能让它去猜。
        if self._pending_delegate is not None:
            if text.strip() in ("确认", "对", "是", "确认执行"):
                return self._confirm_delegation()
            return self._resume_delegation(text)

        # **先问模型**（V1.342）——与 Web 同一条路、同一个顺序。
        #
        # 此前这里先走 ``try_view``（规则认视图），于是「帮我把所有事务清空」
        # 被只读视图接走、回一串清单；而 Web 上同一句话会得到「删除我不做」。
        # 两个入口两句话，用户看到的是「同一个秘书在两台机器上不一样」。
        # 这一版把顺序对齐：模型先裁决，规则链只兜底。
        ctx = self._build_context(text)
        planned = self.app.chat.plan_reply(
            text, context_ids=self._last_items, context=ctx,
            speaker=self._speaker(), named_ids=self._named_items,
        )
        if planned is not None:
            if self._adopt_role_clarify(planned, text):
                return True
            self._take_reply(planned)
            return True

        # V1.495：模型这一句出了意外（超时/不合规）→ 接下来说明，等第一句
        # 回话由 ``_say`` 附在末尾；没有意外时为空串。
        self._pending_incident = self.app.chat.take_incident()

        # 一句话到底想干什么，必须先分清「记事 / 提问 / 改已有事务」。
        # 不分的后果很具体：问一句会建一条垃圾事务，追问之后下一句还会
        # 被当成角色名建出角色 —— 角色是组织结构，污染代价最大。
        # 只读视图**先**问 ChatService，与 :meth:`ChatService.respond`
        # 内部是同一个判断。
        #
        # 刻意不放成「先调 read_intent 再决定要不要问」—— 那样这条防线
        # 就被绕过了：「全部未结束的事」没有疑问词，read_intent 判成
        # RECORD，于是这里根本不会去问，直接建出一条垃圾事务。
        # 实测就是这么发现的（见 tests/test_routing_eval.py）。
        view = self.app.chat.try_view(text, context=ctx)
        if view is not None:
            self._say(view.text)
            self._last_items = [item.task_id for item in view.items]
            return True

        # 委派意图**先于**记事判断 —— 「帮我改 OpenMOS 的登录」既有动作
        # 动词又像一句话，若先走记事分支就会被建成普通事务，**看着成功、
        # 实际什么都不会发生**（执行器只认 project_path 非空的行）。
        if self._maybe_delegation(text):
            return True

        intent_enabled = bool(
            self.app.config and self.app.config.llm_intent_routing
        )
        guess = resolve_intent(text, self.app.llm, enabled=intent_enabled, context=ctx)
        if guess.kind is IntentKind.UNKNOWN:
            # 模型拿不准：交同一份 ChatService 出中性澄清，不强行记一条事务。
            # ``uncertain=True`` 是关键（V1.329）：否则 ChatService 会**重新
            # 分一遍类**，规则层很容易把它判成 RECORD —— 模型那句 unknown
            # 等于白问，最终还是记了一条事务，只是没人知道。
            reply = self.app.chat.respond(
                text, context_ids=self._last_items, context=ctx,
                speaker=self._speaker(), uncertain=True,
                named_ids=self._named_items,
            )
            self._take_reply(reply)
            return True
        intent = guess_to_input(guess)
        if intent is InputIntent.QUESTION:
            # 问句要**回答**，不是拒绝。
            #
            # 踩过的坑（真在飞书里撞出来的）：这里原先对任何问句一律回
            # NOT_A_TASK_HINT，于是飞书里问「今天该做什么？」得到的是
            # 「查看用命令：/today 今天要动的」—— 而 /today 就写在下一行。
            # 同一句话在 Web 对话框里能正常答上来。
            #
            # 能力早就有：``ChatService`` 里是一套完整问答路由（今天/全部/
            # 在等什么/提醒/为什么/进展/某条角色），Web 走的就是它。
            # 终端与飞书经 Repl 进来，这里却自己另写了一份「一律拒绝」。
            #
            # 所以刻意**不**再写一套问句到命令的映射 —— 直接委派给同一个
            # ChatService：一份逻辑服务两个入口，才不会再次分叉。顺带
            # 拿到 suggestions 之外的多轮指代（「第二个」）。
            reply = self.app.chat.respond(
                text, context_ids=self._last_items, context=ctx,
                speaker=self._speaker(), named_ids=self._named_items,
            )
            # 供通道层（飞书）渲染**按钮卡**用（由 :meth:`_take_reply` 统一给）。
            self._take_reply(reply)
            return True
        if intent is InputIntent.MUTATE:
            # V1.339：改已有的一条**真做**（完成 / 放下 / 改期），与 Web 走
            # 同一个 ``ChatService.mutate``。此前这里是一个「还不会」的
            # 死胡同，而且顺手教了三行命令 —— 飞书里没有命令行可打。
            reply = self.app.chat.respond(
                text, context_ids=self._last_items, context=ctx,
                speaker=self._speaker(), named_ids=self._named_items,
            )
            self._take_reply(reply)
            return True
        existing = self.app.roles.list_roles()
        if not existing:
            # 还没有任何脉络时，问「是哪个脉络」毫无意义。
            # 先解释再创建 —— 首次运行的提示顺序很重要。
            self._say(
                f"（还没有角色，先归入「{DEFAULT_ROLE_NAME}」；"
                f"以后可以 /role-rename 改名或 /merge 合并）"
            )
            with self.app.lock:
                role = self.app.roles.create(DEFAULT_ROLE_NAME)
            self._say(f"  已建角色脉络「{role.name}」")
            self._create(text, self.app.llm.classify(text, []).kind, [role.name])
            return True

        hints = [RoleHint(role.name, role.note) for role in existing]
        result = self.app.llm.classify(text, hints)
        if result.need_clarification:
            self._pending = _Pending(text, result.kind, result.role_guesses)
            self._say(f"{result.clarifying_question}（直接回角色名，或 /skip 跳过）")
            return True
        self._create(text, result.kind, [g.role_name for g in result.role_guesses[:1]])
        return True

    def _handle_pending(self, line: str) -> bool:
        pending = self._pending
        if line in ("/skip", "跳过"):
            self._pending = None
            role = self._ensure_role("未分类")
            self._create(pending.text, pending.kind, [role.name])
            return True

        answer_intent = read_intent(line)
        if answer_intent is InputIntent.QUESTION:
            # 待答态下用户又问了一个问题：交正常问答路由回答，不能把问句
            # 当成角色答案取消掉。原始那条仍在等角色答案，故把待答挂回，
            # 不丢上下文（与 _natural 问句分支同一份 ChatService）。
            reply = self.app.chat.respond(
                line, context_ids=self._last_items,
                context=self._build_context(line), speaker=self._speaker(),
                named_ids=self._named_items,
            )
            self._take_reply(reply)
            self._pending = pending
            return True

        # 先认已存在的角色：角色是**组织结构**，绝不能从一句完整的话里凭空
        # 变出来。早先的 bug 是「问一句 → 被追问 → 下一句被建成同名角色」。
        # 问句已在上面挡掉；这里仍只认**已存在**的角色，新角色必须显式 /role-add。
        role = self._match_role(line)
        if role is not None:
            self._pending = None
            self._create(pending.text, pending.kind, [role.name])
            return True

        # 既不是问句、也不是已有角色名：老板多半转去交代另一件新事。旧那条
        # 先稳妥归档到「未分类」（归属可兜底、事后可改，不丢），新句交正常记事
        # 链路接住 —— 不能像早先那样两句一起被拒掉、静默吞掉（#34 口径 A）。
        self._pending = None
        fallback = self._ensure_role("未分类")
        self._create(pending.text, pending.kind, [fallback.name])
        return self._natural(line)

    def _match_role(self, name: str):
        """按名字/id 前缀找**可操作**的角色：排除已合并的，包含静置的。

        已合并角色不在用户的列表里（文档 3.5），所以命令层也不该按名字捞到它。
        """
        for role in self.app.roles.list_roles(include_inactive=True):
            if role.name == name:
                return role
        for role in self.app.roles.list_roles(include_inactive=True):
            if name and (name in role.name or role.name in name):
                return role
        return None

    def _find_role_by_id(self, key: str):
        for role in self.app.roles.list_roles(include_inactive=True):
            if role.id == key or role.id.startswith(key):
                return role
        return None

    def _ensure_role(self, name: str):
        # 读-改-写：两个线程都「没找到」就会各建一个同名角色。
        # ``app.lock`` 是 **RLock**，所以 :meth:`_create` 里嵌套调用本方法
        # 不会自锁。
        with self.app.lock:
            existing = self.app.roles.find_by_name(name)
            if existing is not None:
                return existing
            role = self.app.roles.create(name)
            self._say(f"  新建角色脉络「{name}」")
            return role

    def _require_role(self, key: str):
        role = self._match_role(key) or self._find_role_by_id(key)
        if role is None:
            raise FreeAgentError(f"找不到角色「{key}」。/roles 看现有角色。")
        return role

    def _resolve_id(self, partial: str) -> str:
        """允许只输 id 的前几位。"""
        for task in self.app.task_repo.list_all():
            if task.id == partial or task.id.startswith(partial):
                return task.id
        raise FreeAgentError(f"找不到事务 {partial}")

    # -- 委派：对话 → 确定要件 → 审批后执行 ------------------------------- #
    def _maybe_delegation(self, text: str) -> bool:
        """这句话是在要求改代码吗？是就接进委派三段。

        ## 为什么不在能力通道里做

        能力通道（:mod:`services.capability`）**只读**。而建委派要写库，
        所以这一步只能在 Repl 里 —— 这也是 ``/api/chat`` 需要把这类句子
        转过来的原因（见 ``web/endpoints_read.py``）。

        ## 判断用 LLM，不用关键词

        「让 opencode 改 X」「帮我改 X 项目」「X 那个 bug 修一下」——
        关键词表必漏。所以这里问模型一次**动作**（``describe``/``howto``/
        ``authorize``/``none``，见 :class:`CapabilityRouter`），复用同一套
        闭合动作集，不另造词表。
        """
        router = self.app.chat.capability_router
        caps = self.app.chat.capabilities
        if router is None or caps is None or not caps.enabled:
            return False
        project, brief = self._delegation_needs(text)
        if project is None and not brief:
            # 模型说「这不是委派」或抽不出任何东西 —— 走它自己那条路
            # （记事 / 提问 / 能力问答）。
            return False
        if project is not None and brief:
            # 两样都有 —— 也**先复述**，不直接建。
            self._pending_delegate = (project, brief)
            self._say("我理解你要的是：")
            self._say(f"  项目：{project}")
            self._say(f"  做的事：{brief}")
            self._say("对的话回「确认」，要改说法就直接说新的。")
            return True
        return self._ask_delegation_parts(brief)


    def _delegation_needs(self, text: str) -> tuple[str | None, str]:
        """这句话里能抽出 ``(项目, 需求)`` 吗？抽不出就 ``(None, ...)``。

        **交给模型抽结构**（``LLMProvider.parse_delegation``），不用规则剥。

        ## 为什么不用规则剥（第一版就是这么写的，错了）

        第一版是「剥掉项目名与一串动词，剩下的就是要做的事」。实测两处出错：

        - 「帮我改一下 README」剥出**空串** —— 需求整个丢了
        - 「把 greet 函数改成返回你好」剥成「greet 函数返回你好」——
          **动作被当成噪声删掉了**，而动词正是要执行的那部分

        规则只在写表的人和用户说同一句话时成立。结构化抽取交给模型，
        它保留了动词（实测 brief 原样是「把 greet 函数改成返回你好」）。

        ## 项目名必须原样取自授权清单

        ``parse_delegation`` 内部按闭集校验，自创名字被丢弃。而抽取不出
        项目时**不挑一个最像的** —— 挑错的代价是**在错误的仓库里动手**。
        """
        caps = self.app.chat.capabilities
        if caps is None or not caps.enabled:
            return None, ""
        try:
            got = self.app.llm.parse_delegation(text, caps.labels())
        except Exception:
            return None, ""
        if not got or not got.is_delegation:
            return None, ""
        project = got.project or None
        return project, (got.brief or "")

    def _ask_delegation_parts(self, brief: str) -> bool:
        """缺要件 —— 问清楚，**不建**。"""
        caps = self.app.chat.capabilities
        assert caps is not None
        if brief:
            self._pending_delegate = (None, brief)
            self._say(f"要改什么？「{brief}」是要做的事，还是项目名？")
            self._say("一句话说完就行，例如「值守的 README 加一行说明」。")
            return True
        self._pending_delegate = (None, "")
        self._say(
            "要用 opencode 改哪个项目？现在授权的是："
            + "、".join(caps.labels())
        )
        self._say("说一句「改 <项目名> “要做的事”」就行。")
        return True

    def _resume_delegation(self, line: str) -> bool:
        """用户补上了缺的那半句 —— 复述一遍，**要他确认**。

        ## 确认卡在这里，不在后面

        闸门（授权卡）管的是「执行器每动一次要不要批」。而**这一步**管的是
        「这件事到底是不是你要的」。两道是不同的东西：前者在链路上，后者
        在链路上**之前**。少了它，一张张授权卡批下去，批的是一份猜出来的
        简报。
        """
        prior_project, prior_brief = self._pending_delegate
        self._pending_delegate = None

        project, brief = self._delegation_needs(line)
        project = project or prior_project
        brief = brief or prior_brief

        if project is None:
            caps = self.app.chat.capabilities
            self._say("项目还是不知道叫哪个。现在授权的是："
                      + "、".join(caps.labels() if caps else ()))
            return True
        if not brief:
            self._pending_delegate = (project, "")
            self._say(f"「{project}」——要改什么？一句话说清就行。")
            return True

        # **复述，不是新建。** 用户确认后才落库。
        self._pending_delegate = (project, brief)
        self._say("我理解你要的是：")
        self._say(f"  项目：{project}")
        self._say(f"  做的事：{brief}")
        self._say("对的话回「确认」，要改说法就直接说新的。")
        return True

    def _confirm_delegation(self) -> bool:
        """确认落库 —— 走 :meth:`_create_delegation`，与命令同一条路。"""
        project, brief = self._pending_delegate or (None, "")
        self._pending_delegate = None
        if not project or not brief:
            self._say("要确认的东西不完整，重新说一句「改 <项目> “要做的事”」。")
            return True

        role_name = self._default_role_name()
        task, err, role, by_default = self._create_delegation(
            project, role_name, brief
        )
        if err:
            self._say(f"[拒绝] {err}")
            return True

        self._say(f"已建委派事务 {task.id[:8]}")
        self._say(f"  项目：{task.project_path}")
        self._say(f"  脉络：{role.name}" + ("（默认第一条）" if by_default else ""))
        self._say("")
        self._say("它现在是「待办」，执行器不会碰它 —— 这是第三道闸门。")
        self._say(f"确认要派：/start {task.id[:8]}")
        if not by_default:
            self._say("（之后每一步它还会发卡问你批不批 —— 那是第四道闸门。）")
        return True

    def _default_role_name(self) -> str:
        roles = self.app.roles.list_roles()
        return roles[0].name if roles else ""

    # -- 自然语言建事务 ----------------------------------------------------- #
    def _create(
        self, text: str, kind: str, role_names: list[str], *, dedupe: bool = True
    ) -> None:
        """把这句话落成一条事务，然后**按终端/飞书的说法**念出来。

        落库那一段全在 :func:`~freeagent.services.capture.capture_task`
        —— Web 的自然语言记同一句话也走它（V1.237）。这里只留两件事：
        角色的取法（没归属就放进「未分类」，Web 那边是拒绝新建），
        以及怎么念。
        """

        def resolve_roles() -> list[str]:
            ids: list[str] = []
            for name in role_names:
                ids.append((self._match_role(name) or self._ensure_role(name)).id)
            if not ids:
                ids.append(self._ensure_role("未分类").id)
            return ids

        captured = capture_task(
            text,
            kind=kind,
            resolve_roles=resolve_roles,
            tasks=self.app.tasks,
            clock=self.app.clock,
            llm=self.app.llm,
            lock=self.app.lock,
            dedupe=dedupe,
        )
        task = captured.task
        scheduled = captured.scheduled
        due = captured.due
        reminder = captured.reminder
        # V1.338：推送通道（飞书）只念**一句话** —— 与 Web 走同一个
        # ``services.receipt.receipt_line``。此前这里是**第二份实现**，念的是
        #   ``形状 动作｜状态 待办｜角色 工作`` / ``已排到 2026-12-18`` /
        #   ``提到 张总，可挂关系账（/contact 张总）`` / ``id=21a5…``
        # 四样用户都用不上：形状是字段名、日期是库里格式、id 给程序用、
        # ``/contact`` 是在推送通道里教人打命令（V1.235 早就判过不行）。
        push = self._is_push_channel()
        self._say()
        if captured.duplicate:
            # 同一件事说了两遍（V1.383）：不新建，也不装成刚记下。
            self._say(
                already_had_line(
                    title=task.title or "",
                    today=self.app.clock.today(),
                    scheduled=scheduled,
                    reminder=reminder,
                    waiting_on=captured.waiting_on,
                )
            )
            # **不设 `_last_capture`**：它指向「刚才那条」，而这条不是刚才
            # 新建的 —— 设了，「记错了」会把那条老的删掉。**而且要先清空**：
            # 它可能还指着上一条真正新建的（V1.383 实测：先记一句、再说一遍
            # 同一句，那句「记错了」删掉的是第一条 —— 回执还说「已经删了」）。
            self._last_capture = None
            self._already_said = task.title or ""
            return
        if push:
            # 那一刻已经有别的事（V1.392）：飞书这条路也走同一句，
            # 判据只有一份（``capture.same_slot``）。
            clash = same_slot(
                self.app.tasks, task, captured.due or captured.reminder
            )
            self._say(
                receipt_line(
                    title=task.title,
                    today=self.app.clock.today(),
                    role_names="、".join(
                        self._names().get(r, "?") for r in task.role_ids
                    ),
                    waiting_on=captured.waiting_on,
                    scheduled=scheduled,
                    due=due,
                    reminder=reminder,
                    recurring=getattr(captured, "recurring", None),
                    clash_title=(clash.title or "") if clash is not None else "",
                )
            )
        else:
            self._say(f"已记下：{task.title}")
            self._say(
                f"  形状 {task.kind.label}｜状态 {task.state.label}"
                f"｜角色 {'、'.join(self._names().get(r, '?') for r in task.role_ids)}"
            )
            # V1.84：不再自动追问「意图还没说清楚」—— 快速记一笔不该被盘问。
            # intent 是可选项，缺了有 [TODO] 兜底（rules.py / deepseek.py），
            # 用户真要补自会用 /steps、/draft 或再补一句。**默认安静记下**。
            if captured.waiting_on is not None:
                self._say(f"  在等：{captured.waiting_on.who_or_what}")
                # 跟进时刻要说出来（V1.441）：等候自己不会进「今天」那一屏，
                # 全靠这个时刻到点问一句。不说，就是替他定了规矩又瞒着他。
                follow = getattr(captured.waiting_on, "follow_up_at", None)
                if follow is not None:
                    self._say(f"  {follow:%Y-%m-%d %H:%M} 我问你一句")
            if reminder is not None:
                self._say(f"  提醒时间：{reminder:%Y-%m-%d %H:%M}")
            if due is not None:
                self._say(f"  截止时间：{due:%Y-%m-%d %H:%M}")
            if scheduled is not None:
                self._say(f"  已排到 {scheduled}")
            # V1.84：提到已登记的关系对象（张总这种）就顺势提一句可挂账 ——
            # **只提示不静默挂**（守 11.19「只显式触发」）。零误判 —— 只认
            # 已登记的名字。**推送通道不提示**：那句话的后半截是命令，
            # 而飞书里没有命令可打（V1.338）。
            for contact in self.app.promise.mentioned_contacts(task.title):
                self._say(f"  提到 {contact.name}，可挂关系账（/contact {contact.name}）")
            self._say(f"  id={task.id}")
        self._last_capture = (task.id, task.title)
        # 真的新建了一条 —— 「刚才没新建」这句话该退场了（V1.383）。
        self._already_said = ""
        self._say()
        # 情境建议按钮（V1.235）：远程通道**不再教命令** —— 那行
        # ``/draft xxx 出个骨架`` 在飞书里就是要用户手打的指令，与
        # 「主体是语言，选择是辅助」（V1.231）相抵触。改成把
        # ``(按钮文案, 命令, 任务id)`` 挂到 ``_last_suggestions``，
        # 由桥接渲染成按钮卡 —— 用户点一下就执行，永远不见命令。
        # 终端没有卡片可发，命令提示是那里唯一的选择，照旧打印。
        suggestions = (
            ("拆步骤", "/steps", task.id),
            ("出个骨架", "/draft", task.id),
        )
        if self.channel_ctx is not None and self.channel_ctx.channel in PUSH_CHANNELS:
            self._last_suggestions = suggestions
        else:
            self._say(
                f"  /draft {task.id[:8]} 出个骨架，/steps {task.id[:8]} 拆步骤。"
            )

    def _undo_last_capture(self) -> bool:
        """撤掉刚刚记下的那一条（V1.316）。**撤不掉就说为什么。**

        闸门在服务层（:meth:`TaskService.delete_task`）：正在跑、有待批项的
        条目会被拒。这里不绕它 —— 绕过等于把「能不能删」的业务规则拆成两份。
        """
        if self._last_capture is None:
            # 上一句我们说「这条已经在册上了」= 这一句**没有新建任何东西**
            # （V1.383）。此时绝不能落到「最近十分钟那条」的兜底：那条是
            # 早就记下的真事，删了之后回执还说「已经删了」，用户以为那件
            # 事本来就没记上 —— 两句话都说错，而且没有一句报错。
            if self._already_said:
                title, self._already_said = self._already_said, ""
                self._say(
                    f"刚才那句没新建东西 —— 「{title}」是先前就记下的那条，"
                    "我没动它。真要删，去今天那一屏里挑。"
                )
                return True
            return self._undo_recent_capture()
        task_id, title = self._last_capture
        return self._drop_capture(
            task_id,
            title,
            tail="（刚才记的那条已经删了；要重新记，把原话再说一遍就行。）",
        )

    def _undo_recent_capture(self) -> bool:
        """指针丢了也认「记错了」（V1.323）：回库里找最近十分钟那条。

        秘书的记性不该跟着进程走 —— 重启一次，昨天说得通的「记错了」
        今天就变成「刚才我没记下什么」，而用户眼里还是同一个助手。

        边界照旧：**十分钟窗口**（短到不误伤更早的事），**恰好一条才动手**，
        **多了拒绝猜**（猜错就是删掉用户没见过的那条，与 V1.317 同口径）。
        """
        since = self.app.clock.now() - timedelta(minutes=UNDO_RECENT_MINUTES)
        try:
            candidates = self.app.tasks.created_since(since)
        except Exception as exc:  # noqa: BLE001 —— 查不出来就如实说
            log.info("【撤回】最近新建的事务查不出来：%s", exc)
            self._say("刚才记了什么：现在查不出来（库读不出来），先 /task list 看一眼。")
            return True
        if not candidates:
            self._say(UNDO_EMPTY_REPLY)
            return True
        if len(candidates) > 1:
            self._say(UNDO_RECENT_AMBIGUOUS_REPLY)
            return True
        task = candidates[0]
        return self._drop_capture(
            task.id,
            task.title,
            tail=f"（{UNDO_RECENT_MINUTES} 分钟内刚记的那条已经删了；要重新记，把原话再说一遍就行。）",
        )

    def _drop_capture(self, task_id: str, title: str, *, tail: str) -> bool:
        """删一条并收拾指针与指代列表。失败时**指针留着**（还能再说一次）。"""
        try:
            self.app.tasks.delete_task(task_id)
        except FreeAgentError as exc:
            self._say(f"这条现在撤不掉：{exc}")
            return True
        if self._last_capture is not None and self._last_capture[0] == task_id:
            self._last_capture = None
        # 指代列表里还挂着这条的话要摘掉，否则下一句「第二个」会指到已删除的。
        if task_id in self._last_items:
            self._last_items = [i for i in self._last_items if i != task_id]
        # 「最近提到过」也要摘：撤掉的那条已经不在库里，再指过去只会找不到。
        if task_id in self._named_items:
            self._named_items = [i for i in self._named_items if i != task_id]
        self._say(f"撤掉了：{title}")
        self._say(tail)
        return True

    # -- 命令派发 ----------------------------------------------------------- #
    def _command(self, line: str) -> bool:
        parts = line.split()
        cmd = parts[0]
        args = parts[1:]
        handler = self._handlers().get(cmd)
        if handler is None:
            self._say(f"未知命令 {cmd}。/help 看命令列表。")
            return True
        # 撤销不掉的动手，只给去处（〇.9.3）。判据与命令表都在模块顶部，
        # 这里只管**在哪儿生效** —— 只有推送通道（飞书）拦：
        # 终端看得见后果（能先跑一遍只打印后果的形式），Web 本来就是
        # 那个「看得见全貌」的地方。拦的是渠道，不是能力。
        if (
            self.channel_ctx is not None
            and self.channel_ctx.channel in PUSH_CHANNELS
            and refuses_irreversible(cmd, args)
        ):
            self._say(IRREVERSIBLE_REMOTE_REPLY)
            return True
        handler(args)
        return True

    def _handlers(self) -> dict[str, Callable[[list[str]], None]]:
        return {
            "/help": self._cmd_help,
            # 刻意**不叫** ``/plan``：那个名字已经被「拆步骤」占用了
            # （``/plan <id>``）。撞名的后果很难看——实测它既不报「未知
            # 命令」、也不建任何东西，界面上只剩一句「用法：/plan <id>」，
            # 用户只会以为这个功能坏了。**沉默的降级比报错更难查。**
            #
            # 签名与其它命令一致（都收 ``args``）：``_command`` 无条件调
            # ``handler(args)``，写成零参lambda 会在运行时 TypeError。
            "/mode-plan": self._cmd_mode_plan,
            "/mode-build": self._cmd_mode_build,
            "/today": self._cmd_today,
            "/weigh": self._cmd_weigh,
            # 决策日志（7.6 / V1.112）。跟 /weigh 挨着 —— 那是拍板的地方，
            # 这是回头看拍过哪些板的地方。
            "/decisions": self._cmd_decisions,
            "/week": self._cmd_week,
            "/feedback": self._cmd_feedback,
            "/model": self._cmd_model,
            "/pending": self._cmd_pending,
            "/capture": self._cmd_capture,
            "/mail": self._cmd_mail,
            "/all": self._cmd_all,
            "/roles": self._cmd_roles,
            "/role": self._cmd_role,
            "/role-add": self._cmd_role_add,
            "/role-rename": self._cmd_role_rename,
            "/role-silence": self._cmd_role_silence,
            "/role-dod": self._cmd_role_dod,
            "/role-del": self._cmd_role_del,
            "/task-del": self._cmd_task_del,
            "/merge": self._cmd_merge,
            "/session": self._cmd_session,
            "/new": self._cmd_new,
            "/delegate": self._cmd_delegate,
            "/task": self._cmd_task,
            "/start": self._cmd_start,
            "/pause": self._cmd_pause,
            "/done": self._cmd_done,
            "/drop": self._cmd_drop,
            "/kind": self._cmd_kind,
            "/wait": self._cmd_wait,
            "/followup": self._cmd_followup,
            "/move": self._cmd_move,
            "/unrole": self._cmd_unrole,
            "/dod": self._cmd_dod,
            "/today-pin": self._cmd_pin,
            "/note": self._cmd_note,
            # 记忆（设计文档 3.7）。/remember 是 /memory add 偏好 的快捷方式。
            "/remember": self._cmd_remember,
            "/memory": self._cmd_memory,
            # 服务对象（V1.289）。只报告「现在是谁、还有谁、怎么切」，
            # **不提供切换**：切换换的是库，进程里的连接与已装配的服务都得重建，
            # 在这里假装切过去只会得到「界面上换了、数据还是老库」这种最坏的假象。
            "/subject": self._cmd_subject,
            # 上下文可观测（V1.293）：真机「它没接住上一句」时，先看这里分清
            # 「没送进去」与「送进去了没用上」。
            "/context": self._cmd_context,
            # 委派恢复入口。与 /note 分开：那条无校验，这条要挡三种不许重派。
            "/redispatch": self._cmd_redispatch,
            "/brief": self._cmd_brief,
            # 飞书配对（设计文档 11.9.8）。码由桥接侧签发，终端只核销。
            "/pair": self._cmd_pair,
            "/draft": self._cmd_draft,
            "/revise": self._cmd_revise,
            "/artifact": self._cmd_artifact,
            "/accept": self._cmd_accept,
            "/steps": self._cmd_steps,
            # 这里是「拆步骤」的 /plan（``/plan <id>``），**不是** Plan 模式。
            # 我曾经把模式入口的 ``/plan`` 写进这一行，于是**静默覆盖**了它：
            # 症状是 ``/plan <id>`` 报「用法：/plan <id>」之外什么也不做，
            # 而``/plan`` 自己也不进模式。已挪到 ``/mode-plan``（上方）。
            "/plan": self._cmd_plan,
            # 恢复出厂。**不带口令就跑 = 打印将要删什么**，不执行 ——
            # 一次无口令调用应当得到「说明」而不是「事故」。
            "/reset-data": self._cmd_reset_data,
            "/tick": self._cmd_tick,
            "/llm": self._cmd_llm,
            # 能力探针（设计文档 11.10.2）。只看不派 —— 见 _cmd_agents。
            "/agents": self._cmd_agents,
            # 业务系统（OpenMOS）的边界探针：接通了没有、能查哪些报表。
            # 与 /agents 同一类：只看不派，且只读一次目录、不查业务数据。
            "/openmos": self._cmd_openmos,
        "/link": self._cmd_link,
        "/name": self._cmd_name,
            # 问一句（设计文档 11.10.6）。刻意放在委派**旁边**而不是混进
            # 委派那张表：它不建事务、不落库，混进去会让人以为它能存东西。
            "/ask": self._cmd_ask,
            # 对外承诺与关系对象（设计文档 11.19）。放在「脉络」那张表**外面**，
            # 因为它不是脉络 —— 关系是「事务背后的人」，与角色正交（11.19.2）。
            "/promise": self._cmd_promise,
            "/contact": self._cmd_contact,
            "/nudge": self._cmd_nudge,
            # 秘书自评（V1.302）。挨着 /nudge：同一批事实的两种看法 ——
            # 那条是「去催谁」，这条是「我这摊子今天什么成色」。
            "/scorecard": self._cmd_scorecard,
            # 人生角色关注面（11.24 / V1.68）：给角色定义「该周期性关心的东西」。
            "/care": self._cmd_care,
            # 常设指令（V1.307）：定期交什么。
            "/standing": self._cmd_standing,
        }

    # ---- 视图 ---- #
    def _cmd_help(self, args: list[str]) -> None:
        """帮助。**先报当前模式**（V1.91）。

        进 Plan 之后用户唯一的困惑是「我现在说的话落不落库」，而这件事必须
        在 ``/help`` 第一行看得到 —— 否则他得靠回忆「我刚才是不是敲过
        /mode-plan」。这也顺手替掉了原本缺一条命令才有的「我在哪」查询：
        不新增 ``/mode``，把状态挂在本来就该看的那一页上。
        """
        if self._mode == MODE_PLAN:
            n = len(self._plan)
            tail = f"，已记下 {n} 条" if n else "，还没记下任何内容"
            self._say(
                f"（当前：Plan 模式{tail} —— 只沟通、不落库。"
                f"要动手说 /mode-build；不干了说 /mode-build discard。）"
            )
        self._say(_HELP)

    def _cmd_today(self, args: list[str]) -> None:
        view = self.app.today.view()
        # 待处理条数一并传给今天视图（11.18）：捕获了没澄清的事，
        # 应该在你每天看的那块屏幕上露个面，而不是躺在目录里等你想起。
        self._say(
            render.render_today(
                view, self._names(), pending_count=self.app.pending.count(),
                advisor=self.app.advisor.report(),
            )
        )
        # 飞书侧：今天**最高优先那条**附一张动作卡（开始做 / 做完啦 / 等会再做）。
        # 终端不读 ``_last_task_action``，设了无副作用；飞书 bridge 读到就发卡。
        # 刻意**只对第一条**（全局排序最高优先）发：卡片是「省一次交互」用的，
        # 每条都发会把飞书变成每句话一张卡（V1.61 起，查询命令可带操作卡；
        # 普通问答仍纯文本，见 test_card_button_command 的边界测试）。
        if view.items:
            top = view.items[0].task
            self._last_task_action = (
                top.id, top.title, STATE_LABELS[top.state],
            )
        # 屏尾那几行（V1.326/V1.327）：承诺临期、该催了、记忆待整理、常设指令
        # —— 判据全在 services.hints 一份实现里，Web 今日页同一个出口。
        for line in screen_hints(self.app):
            self._say(line)

    def _cmd_weigh(self, args: list[str]) -> None:
        """代价对照（设计文档 7.5 / 20.1.14）。

        **只摆代价，不替用户做取舍** —— 这是 19.2 第 2 条壁垒兑现的地方：
        通用产品倾向黑箱打分「显得更智能」，这里反着来 —— 把两件事各自的
        代价摆出来，让主人自己拍板。

        三条纪律落在实现里（``services/weigh.py`` 有详述）：

        * **代价带出处**：每项代价标它的来源列，主人可核对
        * **事实不足就不给**：没有真取舍时如实说「没有需要拍板的取舍」，
          不降格成「那就先做 X」
        * **陈述句**：不出现「你应该」「建议」

        **不读人的任何决策** —— 所以不碰 11.9.11 的自我进化边界：
        本命令的输出与「人点过什么」无关。

        两种形态（**给已有命令加参数，不新增命令** —— 同 V1.91
        ``/mode-build`` 的那条纪律：命令表每多一条，说明书与设计文档的
        计数就跟着漂移一次）：

        * ``/weigh`` —— 只摆取舍
        * ``/weigh <序号>`` —— **记下这一板**（设计文档 7.6）

        **序号指向「此刻重算出来的那组取舍」** —— 与 ``/pending N``
        同一条路：列表会随事务状态变动，超界时说清当前有几位，
        不让用户对空气拍板。
        """
        now = self.app.clock.now()
        today = self.app.clock.today()
        # 全部未结束事务都参与争用 —— 冲突不只发生在今天排的那几条里
        # （一条没排期但今天到期的事，同样抢今天）。
        candidates = self.app.tasks.list_open()
        scored = score_and_sort(
            candidates,
            now,
            today,
            dependents_of=self.app.task_repo.count_dependents,
            energy_windows=self.app.energy_windows,
            promise_of=self.app.promise.promise_of,
        )
        promises_by_task = {
            p.task_id: p for p in self.app.promise.open_promises()
        }
        result = weigh(
            scored,
            now,
            today=today,
            promises_by_task=promises_by_task,
        )

        if not args:
            self._say(render.render_weigh(result))
            return

        # /weigh <序号>：记下这一板
        if len(args) != 1 or not args[0].isdigit():
            self._usage("/weigh")
            return
        index = int(args[0])
        if result is None:
            # 没有取舍就没有可拍板的东西 —— 如实说，不降级成「那就先做 X」
            self._say(render.render_weigh(None))
            return
        if not 1 <= index <= len(result.options):
            self._say(
                f"没有第 {index} 个 —— 此刻摆出来的是 {len(result.options)} 个。"
                "（列表会随事务状态变动，先 /weigh 看现在有哪几个）"
            )
            return
        recorded = self.app.decision.record(result, index - 1)
        self._say(
            render.render_weigh_picked(result, index - 1, is_new=recorded.is_new)
        )

    def _cmd_decisions(self, args: list[str]) -> None:
        """决策日志（设计文档 7.6 / 19.5.4 候选 D）。

        两块：**今天到期的那些**（当时那板 vs 现在，并排对质），
        以及**拍过哪些板**的索引。

        **只摆事实，不评价** —— 它不说「你选对了」也不说「你选错了」。
        对峙的价值在于把「当时怎么想的」和「现在各自什么状态」摆到
        一起让人自己看，不是替人下结论（7.1 / 〇.8.4）。

        **不读人的审批决策** —— 本命令的输出与「人点过什么」无关。
        """
        if args:
            self._usage("/decisions")
            return
        today = self.app.clock.today()
        due = self.app.decision.due(today)
        confrontations = [self.app.decision.confront(d) for d in due]
        self._say(render.render_decisions(confrontations, today=today))
        self._say("")
        self._say(render.render_decision_history(self.app.decision.history()))

    def _cmd_week(self, args: list[str]) -> None:
        """周回顾（设计文档 6.5）。

        **刻意只摆事实**：不按分数排序，也不给「下周该怎么排」的建议 ——
        与 ``/feedback`` 同一条纪律，与第七章「不替用户做取舍」同源。
        """
        view = self.app.week.view()
        self._say(render.render_week(view, self._names()))

    def _cmd_model(self, args: list[str]) -> None:
        """连续性个人模型（设计文档 11.17 / 20.1.1）。

        纯只读聚合：从 ``TaskRecord`` 与 ``Task`` 现推关于你自己的轻量规律，
        **不写库、不排序打分、不给建议**（与 /week、/feedback 同一条纪律），
        也正好契合「不自带 RAG」的定位——规则统计即可，零新依赖。
        """
        view = self.app.personal_model.view()
        self._say(render.render_model(view, self._names()))

    def _cmd_pending(self, args: list[str]) -> None:
        """待处理收集器（设计文档 11.18）。

        三种形态：无参列出；``/pending N [标题]`` 澄清成事务；
        ``/pending drop N`` 明确忽略。

        **澄清是用户显式动作**：捕获侧（飞书 ``_capture_unsupported``）只收
        不建（11.9.10），变成事务的扳机只在这里。所以序号指向的永远是
        「当前待处理列表」里那一条 —— 列表会随澄清/忽略变动，超界时
        说清当前有几位，不让用户对空气操作。
        """
        items = self.app.pending.pending()
        if args and args[0] == "drop":
            rest = args[1:]
            if len(rest) != 1 or not rest[0].isdigit():
                self._usage("/pending")
                return
            index = int(rest[0])
            if not 1 <= index <= len(items):
                self._say(
                    f"没有第 {index} 条待处理项（当前 {len(items)} 条）。"
                    "/pending 看列表。"
                )
                return
            item = items[index - 1]
            try:
                self.app.pending.dismiss(item.id)
            except FreeAgentError as exc:
                log.warning("【_cmd_pending】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"忽略失败：{exc}")
                return
            self._say(
                f"已忽略第 {index} 条。待处理还剩 {self.app.pending.count()} 条。"
            )
            return
        if args and args[0].isdigit():
            index = int(args[0])
            title = " ".join(args[1:]).strip() or None
            if not 1 <= index <= len(items):
                self._say(
                    f"没有第 {index} 条待处理项（当前 {len(items)} 条）。"
                    "/pending 看列表。"
                )
                return
            item = items[index - 1]
            try:
                task = self.app.pending.clarify(item.id, title=title)
            except FreeAgentError as exc:
                log.warning("【_cmd_pending】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"澄清失败：{exc}")
                return
            self._say(
                f"已澄清成事务 {task.id[:8]}：{task.title}\n"
                f"归在「{DEFAULT_ROLE_NAME}」—— 要归位用 "
                f"/move {task.id[:8]} <角色>。\n"
                f"待处理还剩 {self.app.pending.count()} 条。"
            )
            return
        if args:
            self._usage("/pending")
            return
        self._say(render.render_pending(items))

    def _cmd_capture(self, args: list[str]) -> None:
        """批量倾倒（录入口三件之一）：粘贴一大坨文本，按行切成多条进待处理队列。

        多行收集**停在空行**：空行在 REPL 里通常表示「我没话说了」，这里借它
        表示「倒完了」。入队**不建事务** —— 澄清是 ``/pending N``，纪律 11.18。
        """
        self._say("批量倾倒：粘贴文本（可多行），空行结束 —— 每行将进待处理队列。")
        lines = self._collect_multiline()
        if not lines:
            self._say("没有内容，未入队。")
            return
        text = "\n".join(lines)
        try:
            items = self.app.pending.capture_batch(source="cli", text=text)
        except FreeAgentError as exc:
            log.warning("【_cmd_capture】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"入队失败：{exc}")
            return
        self._say(f"已入待处理队列 {len(items)} 条 → /pending 查看并澄清。")

    def _cmd_mail(self, args: list[str]) -> None:
        """邮件入口（录入口三件之一）：粘贴邮件正文，整段一条进待处理队列。

        ``source='mail'`` 标记「这来自一封邮件」。整段一条（**不是按行切分**）——
        邮件是一条承诺 / 等候的载体，不该被拆碎。首行当作标题。不建事务，
        ``/pending`` 澄清。
        """
        self._say("邮件：粘贴邮件正文，空行结束 —— 整段一条进待处理队列，首行当作标题。")
        lines = self._collect_multiline()
        if not lines:
            self._say("没有内容，未入队。")
            return
        title = lines[0]
        body = "\n".join(lines)
        try:
            item = self.app.pending.capture_text(source="mail", text=body, name=title)
        except FreeAgentError as exc:
            log.warning("【_cmd_mail】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"入队失败：{exc}")
            return
        self._say(f"已收进待处理队列 1 条（{item.name}）→ /pending 澄清。")

    def _collect_multiline(self) -> list[str]:
        """从 stdin 收集多行，停在空行或 EOF。``/capture`` 与 ``/mail`` 共用。"""
        lines: list[str] = []
        while True:
            try:
                line = input("").strip()
            except (EOFError, KeyboardInterrupt) as exc:
                log.warning("【_collect_multiline】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                break
            if not line:
                break
            lines.append(line)
        return lines

    def _cmd_promise(self, args: list[str]) -> None:
        """对外承诺（设计文档 11.19）。

        **只由用户显式触发，绝不从对话里静默推断**（11.19.1）——
        抽取「你答应了什么」是弱信号，与 11.10.5「绝不自动触发委派」同型。
        """
        items = self.app.promise.open_promises()
        if not args:
            self._say(
                render.render_promises(
                    items, self._contact_names(), now=self.app.clock.now()
                )
            )
            return

        head = args[0]

        # 记一笔：/promise 记 <事务id> <承诺内容> [关系] [期限]
        if head == "记":
            self._promise_record(args[1:])
            return

        # 落终态：/promise keep|break|withdraw <序号>
        if head in ("keep", "break", "withdraw"):
            if len(args) < 2 or not args[1].isdigit():
                self._usage("/promise")
                return
            index = int(args[1])
            if not 1 <= index <= len(items):
                self._say(
                    f"没有第 {index} 条承诺（当前共 {len(items)} 条）。"
                    "/promise 看列表。"
                )
                return
            promise = items[index - 1]
            action = {
                "keep": ("已兑现", self.app.promise.keep),
                "break": ("已违约", self.app.promise.break_),
                "withdraw": ("已收回", self.app.promise.withdraw),
            }[head]
            label, call = action
            try:
                call(promise.id)
            except FreeAgentError as exc:
                log.warning("【_cmd_promise】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"记不上：{exc}")
                return
            self._say(
                f"第 {index} 条承诺记为「{label}」：{promise.statement}\n"
                f"未兑现的还剩 {self.app.promise.open_count()} 条。"
            )
            return

        # 延期：/promise postpone <序号> <日期>
        if head == "postpone":
            if len(args) < 3 or not args[1].isdigit():
                self._usage("/promise")
                return
            index = int(args[1])
            if not 1 <= index <= len(items):
                self._say(
                    f"没有第 {index} 条承诺（当前共 {len(items)} 条）。"
                    "/promise 看列表。"
                )
                return
            try:
                when = self._parse_moment(args[2])
            except FreeAgentError as exc:
                log.warning("【_cmd_promise】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"日期看不懂：{exc}")
                return
            try:
                self.app.promise.postpone(items[index - 1].id, when)
            except FreeAgentError as exc:
                log.warning("【_cmd_promise】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"延期不上去：{exc}")
                return
            self._say(
                f"第 {index} 条承诺的期限改到 {when:%Y-%m-%d %H:%M}。"
                "（延期不算违约。）"
            )
            return

        self._usage("/promise")

    def _promise_record(self, args: list[str]) -> None:
        """``/promise 记 <事务id> <承诺内容> [关系] [期限]``。

        承诺**必须有兑现物**（11.19.2）：没有兑现物的承诺是空头承诺，
        记下来也无处可查、无从兑现。所以第一个参数是事务 id。

        **关系与期限用显式标记分开**（``关系=张总`` / ``期限=周三``），
        不用位置猜：位置猜的话「周三」这种既是日期又可能是人名的
        东西会被误判 —— 而误判的代价是把「我答应张总」记成「我答应
        陌生人，期限周三」。
        """
        if len(args) < 2:
            self._usage("/promise")
            return
        try:
            task_id = self._resolve_id(args[0])
        except FreeAgentError as exc:
            log.warning("【_promise_record】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"记不上承诺：{exc}")
            return
        statement = args[1]
        rest = args[2:]

        contact_name: str | None = None
        promised_for: datetime | None = None
        for token in rest:
            if token.startswith("关系="):
                contact_name = token[len("关系="):].strip() or None
            elif token.startswith("期限="):
                raw = token[len("期限="):].strip()
                try:
                    promised_for = self._parse_moment(raw)
                except FreeAgentError as exc:
                    log.warning("【_promise_record】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                    self._say(f"期限看不懂：{exc}")
                    return
            else:
                self._say(
                    f"看不懂「{token}」—— 关系写「关系=张总」，"
                    "期限写「期限=明天下午三点」。"
                )
                return

        try:
            promise = self.app.promise.promise(
                statement,
                contact_name=contact_name,
                promised_for=promised_for,
                task_id=task_id,
            )
        except FreeAgentError as exc:
            log.warning("【_promise_record】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"记不上承诺：{exc}")
            return
        who = self._contact_names().get(promise.contact_id or "")
        tail = f"（答应{who}）" if who else ""
        when = f"，期限 {promised_for:%Y-%m-%d %H:%M}" if promised_for else ""
        self._say(
            f"记下了这条承诺{tail}：{promise.statement}{when}\n"
            f"挂在事务 {task_id[:8]} 上。\n"
            f"未兑现的承诺共 {self.app.promise.open_count()} 条。"
        )

    def _cmd_contact(self, args: list[str]) -> None:
        """关系对象（设计文档 11.19 / 20.1.5）。

        与角色脉络**正交**：角色回答「这件事属于哪一块」，关系回答
        「我跟谁之间有这笔账」。
        """
        if not args:
            counts: dict[str, int] = {}
            for promise in self.app.promise.open_promises():
                if promise.contact_id:
                    counts[promise.contact_id] = counts.get(promise.contact_id, 0) + 1
            waits = self._waiting_counts_by_contact()
            self._say(
                render.render_contacts(
                    self.app.promise.contacts(), counts, waiting_counts=waits
                )
            )
            return
        name = args[0]
        note = " ".join(args[1:]).strip() or None
        # 单参数、且这个关系**已经存在** → 查账（「见人前一页账」）。
        # 只有「记备注」（多参数）或「还不存在」才落到创建 ——
        # 关系对象是记账层，查账必须只读、不脏写；为查账去建一个
        # 不存在的人，会把「我有没有这笔账」变成「我造了一笔账」。
        if note is None:
            existing = self.app.promise.find_contact(name)
            if existing is not None:
                self._say(
                    render.render_contact_ledger(
                        self.app.promise.ledger(existing),
                        now=self.app.clock.now(),
                    )
                )
                return
        try:
            contact = self.app.promise.contact(name, note=note)
        except FreeAgentError as exc:
            log.warning("【_cmd_contact】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"记不下关系：{exc}")
            return
        self._say(
            f"关系对象「{contact.name}」（{contact.id[:8]}）已记下。\n"
            "承诺挂到它名下就能按人聚合了：/promise 记 <事务id> <承诺> "
            f"{contact.name}"
        )

    def _contact_names(self) -> dict[str, str]:
        """``{contact_id: 名字}``，给渲染层用。"""
        return {c.id: c.name for c in self.app.promise.contacts()}

    def _waiting_counts_by_contact(self) -> dict[str, int]:
        """每个关系对象名下的**未结束等候**条数。

        与未兑现承诺并排显示，两数一读就是「我跟这个人之间有多少笔
        没结清的账」—— 关系一等化的意义（20.1.5）全在这两行数字上。
        """
        counts: dict[str, int] = {}
        for task in self.app.tasks.list_open():
            waiting = task.waiting_on
            if waiting is not None and waiting.contact_id:
                counts[waiting.contact_id] = counts.get(waiting.contact_id, 0) + 1
        return counts

    # -- 常设指令（V1.307）--------------------------------------------------- #

    def _standing_service(self):
        """常设指令服务；这一台装配里没有就明说，不静默当空列表。"""
        svc = self.app.standing
        if svc is None:
            self._say("这一台装配里没有接常设指令（App.standing 为空）。")
        return svc

    def _standing_pick(self, token: str):
        """按序号（从 1 起）或名字挑一条**未撤销**的常设指令。

        序号与 ``/standing list`` 的编号严格一致 —— 两张屏对不上号，
        人就会按错东西，而这里按错是会跑给人看的。
        """
        svc = self.app.standing
        active = svc.active() if svc is not None else []
        if token.isdigit():
            index = int(token)
            if 1 <= index <= len(active):
                return active[index - 1]
            return None
        for order in active:
            if order.title == token:
                return order
        matches = [o for o in active if o.title.startswith(token)]
        if len(matches) == 1:
            return matches[0]
        return None

    def _cmd_standing(self, args: list[str]) -> None:
        """常设指令（V1.307）：定期交什么。

        四个子命令：无参/``list`` 列出、``add`` 交代一条、``run`` 手动交一次、
        ``revoke`` 撤销。**没有 ``edit``** —— 改口径要重新交代，因为「改」
        会让人以为旧账也跟着改了口径，而历史产出的口径是当时那一条。
        """
        svc = self._standing_service()
        if svc is None:
            return
        if not args or args[0] in ("list", "ls"):
            orders = svc.all()
            if not orders:
                self._say(
                    "还没有常设指令。交代一条："
                    "/standing add 客户承诺周报 ; 我欠谁、谁欠我、承诺到期没有 ; weekly:mon"
                )
                return
            self._say("常设指令（只报库内既有事实；触发由宿主负责，这里不会自己跑）")
            self._say("")
            active = svc.active()
            for i, order in enumerate(active, 1):
                state = (
                    f"上次交账 {order.last_period}" if order.last_period
                    else "还没交过"
                )
                self._say(
                    f"  {i}. {order.title} · {cadence_label(order.cadence)}"
                    f" · {state}"
                )
                self._say(f"     口径：{order.question}")
                if order.quiet_when:
                    self._say(f"     静默：{order.quiet_when}")
            svc.mark_viewed()  # 「我打开了列表」是这一版唯一能诚实记下的读信号
            revoked = [o for o in orders if not o.is_active]
            if revoked:
                self._say("")
                self._say(f"（另有 {len(revoked)} 条已撤销："
                          f"{'、'.join(o.title for o in revoked)}）")
            self._say("")
            self._say("回看上次交了什么：/standing show <序号>")
            return

        sub = args[0]
        rest = args[1:]

        if sub in ("show", "cat"):
            if not rest:
                self._usage("/standing")
                return
            order = self._standing_pick(rest[0])
            if order is None:
                self._say(f"没找到这条（序号/名字）：{rest[0]}。先 /standing list 看看。")
                return
            if not order.last_report:
                self._say(
                    f"「{order.title}」还没交过账 —— 到了这一期宿主会跑；"
                    f"要现在看：/standing run {rest[0]}。"
                )
                return
            when = (
                f"{order.last_run_at:%Y-%m-%d %H:%M}"
                if order.last_run_at
                else "某次"
            )
            self._say(
                f"「{order.title}」上次交账（{when}，本期 {order.last_period}）："
            )
            self._say("")
            for line in order.last_report.splitlines():
                self._say(line)
            svc.mark_viewed()  # 回看也是看
            return

        if sub == "add":
            raw = " ".join(rest).strip()
            if not raw:
                self._usage("/standing")
                return
            parts = [p.strip() for p in raw.replace("|", ";").split(";")]
            parts = [p for p in parts if p]
            if len(parts) < 3:
                self._say(
                    "三样都得给：名字 ; 报什么 ; 周期。例："
                    "/standing add 客户承诺周报 ; 我欠谁、谁欠我、承诺到期没有 ; weekly:mon"
                )
                return
            title, question, cadence = parts[0], parts[1], parts[2]
            quiet_when = parts[3] if len(parts) > 3 else ""
            try:
                order = svc.add(
                    title, question, cadence, quiet_when=quiet_when
                )
            except FreeAgentError as exc:
                log.warning("【_cmd_standing】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(f"没记上：{exc}")
                return
            self._say(
                f"已记下「{order.title}」——{cadence_label(order.cadence)}"
                f" 按「{order.question}」交一次账。"
            )
            self._say(
                "要现在先看一眼：/standing run 1。正式按周期跑要等宿主接上 "
                "run-due —— 这一版不会自己起定时器。"
            )
            return

        if sub == "run":
            if not rest:
                self._usage("/standing")
                return
            force = "--force" in rest
            token = next(a for a in rest if a != "--force")
            order = self._standing_pick(token)
            if order is None:
                self._say(f"没找到这条（序号/名字）：{token}。先 /standing list 看看。")
                return
            report = svc.run(order.id, force=force)
            self._say(report.headline())
            self._say("")
            for line in report.lines:
                self._say(line)
            svc.mark_viewed()  # 产出打到屏上，就是看过了
            return

        if sub in ("revoke", "rm", "off"):
            if not rest:
                self._usage("/standing")
                return
            order = self._standing_pick(rest[0])
            if order is None:
                self._say(f"没找到这条（序号/名字）：{rest[0]}")
                return
            svc.revoke(order.id)
            self._say(
                f"已撤销「{order.title}」—— 以后不再交账。历史产出不删："
                "撤销停的是往后，不是抹掉过去。"
            )
            return

        self._usage("/standing")

    def _cmd_nudge(self, args: list[str]) -> None:
        """该催的事务 / 出催办草稿（设计文档 20.1.4）。

        **起草不发送**：这一命令只产出文本，系统没有「顺手发出去」
        这条路。理由见 :mod:`freeagent.services.nudge` 的纪律 1 ——
        不可逆的动作不该只靠一条纪律守着，得让那条路径不存在。
        """
        targets = self.app.nudge.targets()
        if not args:
            self._say(render.render_nudge_targets(targets))
            return
        if not targets:
            self._say("现在没有到点的催办（等候件的跟进日没过、承诺也没逾期）。")
            return
        raw = args[0]
        picked: object | None = None
        # **先试序号，再试 id 前缀**，而不是靠 ``isdigit()`` 分流。
        # 踩过的坑：`id` 是 ``new_id()`` 的纯 hex，**可能是全数字**
        # （实测 id 前缀 "61316741" 就是），而 ``isdigit()`` 判真后
        # 会被当成序号 61316741，于是「没有第 61316741 条」——
        # 用户明明敲了一个合法的 id，却被告越界。
        # 判据不是「像不像数字」，而是**试过之后哪种解释成立**：
        # 序号在范围内就按序号，超界了再按 id 试一次，两边都不中才报错。
        if raw.isdigit():
            number = int(raw)
            if 1 <= number <= len(targets):
                picked = targets[number - 1]
        if picked is None:
            prefix = raw.lower()
            picked = next(
                (t for t in targets if t.task.id.startswith(prefix)), None
            )
        if picked is None:
            if raw.isdigit():
                self._say(f"没有第 {raw} 条（现有 1..{len(targets)}），"
                          f"也不匹配任何事务 id。")
            else:
                self._say(f"没有匹配 {raw} 的催办项（先 /nudge 不带参数看列表）。")
            return
        task = picked.task  # type: ignore[union-attr]
        self._say(f"催办草稿 · {task.title}")
        self._say("")
        for line in self.app.nudge.draft(picked).splitlines():  # type: ignore[arg-type]
            self._say(f"  {line}")

    def _cmd_scorecard(self, args: list[str]) -> None:
        """秘书自评（V1.302）：三条验收各报一项当下的账面数。

        口径全在 :class:`~freeagent.services.scorecard.ScorecardService`，
        这里只负责排版。**不做成评分**：分母（该有多少件事该做完）本仓
        没有，硬凑一个百分比只会让人记住那个数、忘掉后面三行；
        「误记率」同理 —— 它靠回归钉住（2693 条），不在运行时算，
        屏上要说清这一点，否则会被当成「没测过」。
        """
        card = self._scorecard().snapshot()
        self._say("秘书自评 · 三条验收，今天这几笔（只读，不改任何东西）")
        self._say("")
        for line in card.lines():
            self._say(line)
        self._say("")
        # 缺口单独一行：混进上面三行里会被当成「那一条合格」。
        if self.app.approvals is None:
            self._say("（待批账本没接上 —— 这一台装配里没有 ApprovalStore。）")
        if card.gaps:
            self._say(f"（这几项这次读不出来：{'、'.join(card.gaps)}"
                      f" —— 不是 0，是没算出来。）")
        # 改动率（V1.313）：我记下的东西里有多少被你自己动手改过。
        # 放在趋势之前 —— 它答的是「当下这 7 天准不准」，趋势答的是「有没有
        # 在变好」；先有数、再看走向，反了会盯着一条线猜今天怎么样。
        for line in self._scorecard().change_rates():
            self._say(line)
        # 趋势（V1.303）：一天一行的数字，只画两样 —— 漏没漏事、账乱不乱。
        for line in self._scorecard().trend():
            self._say(line)
        # 常设指令那一路（V1.309）：只问「交出去的东西有没有人看」。
        # 不并进三条验收 —— 它既不是「漏事」也不是「误事」，是「该撤了」。
        standing = getattr(self.app, "standing", None)
        if standing is not None:
            orders = standing.active()
            unread = standing.unread()
            if orders:
                if unread:
                    names = "、".join(o.title for o in unread[:3])
                    self._say(
                        f"常设指令：{len(orders)} 条在役，其中 {len(unread)} 条"
                        f"交过账后再没人打开（{names}）—— 没人看的产出该撤，"
                        f"或改口径。"
                    )
                else:
                    self._say(f"常设指令：{len(orders)} 条在役，交过的都打开看过。")
        self._say(
            "改动率不是误记率：字段被改不等于我判错（需求会变、人也会改口），"
            "所以只报「你动过手」，不报「我错了」。"
        )

    def _scorecard(self) -> ScorecardService:
        """自评服务的唯一构造点。

        `/scorecard` 与开工记账**必须共用同一个构造**：两处各建一个，
        迟早出现「屏上这三行」与「库里那一行」口径不同 —— 而那正是
        趋势最不能有的错（它会把一次装配失误画成一次进步）。
        """
        return ScorecardService(
            nudge=self.app.nudge,
            today=self.app.today,
            memory=self.app.memory,
            pending=self.app.pending,
            approvals=self.app.approvals,
            clock=self.app.clock,
            repo=self.app.scorecard_repo,
            task_repo=self.app.task_repo,
            corrections=self.app.corrections,
        )

    def _cmd_feedback(self, args: list[str]) -> None:
        """执行层与治理层的**事实留痕**：我批得怎么样、派得怎么样、改了什么。

        **刻意只摆事实，不给建议。** 与第七章「摆得更清楚 ≠ 替你决定」
        同构，也与 11.10.5「绝不自动触发委派」同源 —— 一个「建议重派」
        的按钮就是自动触发的前一步。所以输出里没有「建议你…」这种句子。

        三段分开算，任何一段没数据就跳过那一段，而不是整条命令早退：
        「一次都没派过」不该让「我批了 12 次、其中 9 次没看见」也看不见 ——
        恰恰是后者才说明问题出在**打扰方式**上，而不是派发质量上。

        ``obs`` 子参（P0.5）走另一条路：把每轮派活摊平成一份 JSON 落盘。
        它**不是第四段**——那四段是给人读的话，这份是给下一刀（``learning_items``）
        读的燃料，所以刻意不进默认输出，也不改默认行为。
        """
        if args and args[0].strip().lower() == "obs":
            self._export_observations(args[1:])
            return
        if args and args[0].strip().lower() == "eval":
            self._export_eval_module(args[1:])
            return
        self._say_audit_section()
        self._say_delegation_section()
        self._say_dispatch_gap_section()
        self._say_revision_section()
        self._say(
            "\n这些是事实，不是建议 —— 要不要重派、怎么改，由你决定。"
        )

    def _export_observations(self, rest: list[str]) -> None:
        """``/feedback obs [路径]`` —— 把派活观察写成一份 JSON（P0.5）。

        为什么不独立成 ``/observations``：命令表每多一条，说明书与 §12.4 的
        计数都要漂一次（12.1.1 那条纪律，V1.88 刚付过代价）。而它读的东西
        正是 ``/feedback`` 第二段「执行层履历」的原始数据 —— 挂在同一处才对。

        路径用 ``" ".join``：Windows 路径带空格（``D:/项目/我的 目录``），
        只取 ``rest[0]`` 会把后半截悄悄丢掉，导到别处还不报错。
        """
        from ..services import dispatch_observation

        where = " ".join(rest).strip()
        receipt = dispatch_observation.export(
            self.app, where or None
        )
        if not receipt.get("ok"):
            self._say(
                f"没能导出派活观察：{receipt.get('reason') or '原因不明'}"
            )
            return
        self._say(
            f"派活观察已写到 {receipt['path']}（{receipt['count']} 条）\n"
            "  只记录事实：跑了几次命令、动过几个文件、撞没撞上限。\n"
            "  命令退出码不在轮次表里，所以那份 JSON 里 bash_failed 是 null，"
            "别把它当成「全部成功」。"
        )

    def _export_eval_module(self, rest: list[str]) -> None:
        """``/feedback eval [路径] [--all]`` —— 轮次导成可跑的 pytest 模块（V1.210 / V1.211）。

        与 ``obs`` 是同一份燃料的两种读法：``obs`` 交给人看，``eval`` 交给
        ``pytest`` 判。默认**只收失败轮次**：成功的轮次没有可钉的形状缺口。

        ``--all`` 换个问题：默认那份答「出过的事还会不会再出」，它答「这次
        改完，**所有**轮次的读法都没变」—— 条数翻几倍、绝大多数是绿的。

        为什么不做成「重跑一遍派活」：重跑花钱、且不可复现，断言只能写松，
        写松就等于绿得没有意义。这里钉的是「同一份 steps 的读法没漂」。
        """
        from ..services import dispatch_observation

        include_ok = any(part.strip() == "--all" for part in rest)
        where = " ".join(part for part in rest
                         if part.strip() != "--all").strip()
        receipt = dispatch_observation.export_eval(
            self.app, where or None, include_ok=include_ok
        )
        if not receipt.get("ok"):
            self._say(
                f"没能生成回归模块：{receipt.get('reason') or '原因不明'}"
            )
            return
        self._say(
            f"回归模块已写到 {receipt['path']}\n"
            f"  看了 {receipt['count']} 轮，留下 {receipt['kept']} 条"
            f"（其中失败 {receipt['failed']} 条）。\n"
            "  它钉的是「同一份步骤清单的读法没漂」，不是「这类活派得更好了」"
            "—— 后者要真跑一遍，属于 M3 边界任务集。\n"
            "  要让它进 CI，把文件挪到 tests/ 下（生成器本身不进测试目录）。"
        )

    def _say_audit_section(self) -> None:
        """审批留痕：每条等你批的请求最后怎么了（V1.92）。

        这一段的全部意义在于**把「没人看」从「拒绝」里拆出来**。拆之前
        两者都是 ``decision='deny'``，而它们该导致的后果完全相反：
        前者要改的是提议内容，后者要改的是打扰方式。
        """
        from ..services.approval import ApprovalStore

        rep = ApprovalStore(
            self.app.conn, clock=self.app.clock.now
        ).evidence()
        if rep.total == 0:
            self._say("审批留痕：这段时间没有等你批的请求。")
            return
        self._say(
            f"审批留痕（近 {rep.since_days} 天共 {rep.total} 条）\n"
            f"  允许 {rep.allow}　明确拒绝 {rep.deny}　叫停 {rep.stop}\n"
            f"  点了但已过期 {rep.late}　没人看 {rep.timeout}　还挂着 {rep.open}"
        )
        if rep.timeout:
            self._say(
                "  ↑「没人看」不是拒绝 —— 卡放到过期，你根本没看见它。"
            )
        recent = [e for e in rep.entries if e.outcome != "open"][:5]
        if recent:
            label = {
                "allow": "允许", "deny": "拒绝", "stop": "叫停",
                "late": "过期后才点", "timeout": "没看", "open": "挂着",
            }
            self._say("\n  最近几条：")
            for e in recent:
                span = (
                    f"　等了 {_readable_span(e.waited_seconds)}"
                    if e.waited_seconds is not None else ""
                )
                self._say(
                    f"    {e.asked_at.strftime('%m-%d %H:%M')}　"
                    f"{label.get(e.outcome, e.outcome)}　{e.subject}{span}"
                )

    def _say_delegation_section(self) -> None:
        """执行层履历：派了多少、成了多少、反复失败在哪。"""
        from ..services.feedback import feedback_report

        tasks = [t for t in self.app.task_repo.list_all() if t.is_open]
        if not tasks:
            self._say("\n还没有未结束的事务 —— 没有可统计的委派。")
            return
        ids = [t.id for t in tasks]
        titles = {t.id: t.title for t in tasks}
        rep = feedback_report(
            ids,
            lambda tid: self.app.record_repo.list_for_task(tid),
            lambda tid: titles.get(tid, ""),
        )
        rate = rep.success_rate
        rate_text = "没真跑过" if rate is None else f"{rate:.0%}"
        self._say(
            f"\n未结束事务 {rep.total} 条 —— 其中派过的 "
            f"{rep.total - rep.never} 条\n"
            f"  成功 {rep.succeeded}　执行期失败 {rep.failed}　"
            f"派发前被拒 {rep.refused}　没派过 {rep.never}\n"
            f"  成功率 {rate_text}"
            + (
                "（分母只算真跑过的：派发前被拒不算失败）"
                if rate is not None else ""
            )
        )
        if rep.top_reasons:
            self._say("\n反复出现的错因（原样引用，不归类）：")
            for reason, n in rep.top_reasons:
                self._say(f"  {n} 次　{reason}")
        if rep.error_kinds:
            # 上面那段是**原话**，按文本聚类 —— 同一类错误因细节不同会聚成
            # N 条，计数因此失去意义。这一段是**类别**（从
            # ``task_records.error_kind`` 列读，schema v29），回答的是
            # 「这类错我犯过几次」。
            #
            # 两段并存：原话给人判断「引擎到底说了什么」，类别给人看
            # 「哪一类在反复发生」。只留前者就看不出模式，只留后者就
            # 没法自己核对。
            self._say("\n引擎错误的类别（按类别计次）：")
            for kind, n in rep.error_kinds:
                label = {
                    "quota": "额度耗尽",
                    "auth": "凭据问题",
                    "model_gone": "模型不可用",
                    "context": "上下文超限",
                    "tool": "工具失败",
                    "upstream": "上游故障",
                }.get(kind, kind)
                self._say(f"  {n} 次　{label}")
        if rep.verdicts:
            self._say("\n产出验收：")
            for verdict, n in rep.verdicts:
                label = {
                    "accepted": "已验收",
                    "revised": "圈改重做过（>=2 版）",
                }.get(verdict, verdict)
                self._say(f"  {label}　{n} 条")

    def _say_dispatch_gap_section(self) -> None:
        """没派出去的委派，**各自卡在哪一步**（12.11.3 / V1.94）。

        为什么需要这一段：资格判定是三个条件的合取（有项目路径 / 是 active /
        没派过或上次失败），不满足就**静默跳过**。于是「我建了委派它怎么
        不动」的答案只存在于代码里 —— 这与 v1.36 那次「文档承诺了重派、
        守卫禁止它」是同一类毛病：系统知道原因，但不说。

        全部都在正常轨道上时**一个字不占**：没有卡点就没有版面。
        措辞里不带「建议」，与本章其余各段同源。
        """
        from ..services.delegate import dispatch_blocker
        from ..storage.repos import LeaseRepo

        leases = LeaseRepo(self.app.conn).all()
        now = self.app.clock.now()
        rows: list[tuple[str, str]] = []
        ready = 0
        for task in self.app.task_repo.list_all():
            if not task.project_path or not task.is_open:
                continue
            why = dispatch_blocker(
                task,
                self.app.record_repo.list_for_task(task.id),
                lease=leases.get(task.id),
                now=now,
            )
            if why:
                rows.append((task.title, why))
            else:
                # 够格 = 下一次扫派会派它。**不列进「卡住」**（它没卡住），
                # 但也不该彻底沉默：执行器没在跑时，它同样永远不会开始 ——
                # 而「我建了委派它怎么不动」问的正是这一格。
                ready += 1
        if not rows and not ready:
            return
        if rows:
            self._say(f"\n没派出去的 {len(rows)} 条（各自卡在哪一步）：")
            for title, why in rows[:8]:
                self._say(f"  {title} —— {why}")
            if len(rows) > 8:
                self._say(f"  …还有 {len(rows) - 8} 条")
        if ready:
            lead = "　" if rows else "\n"
            self._say(
                f"{lead}够格待派 {ready} 条 —— 执行器下一次扫到就会派；"
                "它没在跑就不会自己开始。"
            )

    def _say_revision_section(self) -> None:
        """改版差异：圈改的时候**实际动了哪几行**（V1.92）。

        这是「人改了什么」唯一能算出来的地方 —— 审批卡上只有同意/拒绝，
        没有「改一下」；真正的改动发生在 :meth:`revise`，而它**永远产生
        新版本、旧版不删**，于是两版摆在一起就能算差。

        只报增删行数与几行样本，**不做语义解释**（「他大概想更简洁」是
        替他讲动机）。样本裁到 60 字，避免一条长段落把整屏吃掉。
        """
        from ..services.feedback import revision_drift

        rows: list[tuple[str, str, int, int, object]] = []
        for task in self.app.task_repo.list_all():
            versions = self.app.artifacts.list_for_task(task.id)
            for prev, cur in zip(versions, versions[1:]):
                drift = revision_drift(prev.content, cur.content)
                if drift.added == 0 and drift.removed == 0:
                    continue
                rows.append(
                    (task.id, task.title, prev.version, cur.version, drift)
                )
        if not rows:
            return
        self._say("\n改版差异（圈改时实际动了什么）：")
        for task_id, title, v_from, v_to, drift in rows[-5:]:
            self._say(
                f"  {title}（{task_id[:8]}）v{v_from}→v{v_to}："
                f"+{drift.added} 行 / -{drift.removed} 行"
            )
            for sign, line in drift.samples:
                text = line.strip()
                if not text:
                    continue
                self._say(f"    {sign} {text[:60]}")

    def _cmd_all(self, args: list[str]) -> None:
        mode = args[0] if args else "open"
        if mode not in ("open", "closed", "all"):
            raise FreeAgentError("用法：/all [open|closed|all]")
        tasks = self.app.task_repo.list_all()
        if mode == "open":
            tasks = [t for t in tasks if t.is_open]
        elif mode == "closed":
            tasks = [t for t in tasks if not t.is_open]
        now, today = self.app.clock.now(), self.app.clock.today()
        scored = score_and_sort(
            tasks,
            now,
            today,
            dependents_of=self.app.task_repo.count_dependents,
            energy_windows=self.app.energy_windows,
        )
        self._say(render.render_all(scored, self._names(), scope=mode))

    def _cmd_roles(self, args: list[str]) -> None:
        """默认只列活跃角色 —— 原则 5：静置的不该一直占屏。"""
        show_all = "all" in args
        roles = self.app.roles.list_roles(include_inactive=show_all)
        self._say(render.render_roles(roles, self._names()))
        if not show_all:
            hidden = len(self.app.roles.list_roles(include_inactive=True)) - len(roles)
            if hidden:
                self._say(f"（另有 {hidden} 个静置角色，/roles all 一并查看）")

    def _cmd_role(self, args: list[str]) -> None:
        if not args:
            self._usage("/role")
            return
        role = self._require_role(args[0])
        self._say(render.render_role_detail(role, self.app.roles.tasks_in(role.id), self._names()))

    # ---- 其它 ---- #
    def _cmd_llm(self, args: list[str]) -> None:
        """查看当前智能层。**绝不打印 API Key。**"""
        config = self.app.config
        self._say(f"当前智能层：{self.app.llm_name}")
        if config is None:
            self._say("（未加载配置）")
            return
        for key, value in config.describe().items():
            self._say(f"  {key}：{value}")
        if isinstance(self.app.llm, DeepSeekProvider):
            self._say("  兜底：规则层（模型失败时自动降级）")
        else:
            self._say("  说明：没配置 API Key，当前是纯规则推断。")
            self._say("       设 DEEPSEEK_API_KEY 环境变量后重启即可接真实模型。")
        degraded = getattr(self.app.llm, "degraded_reason", None)
        if degraded:
            self._say(f"  最近降级：{degraded}")

    def _cmd_agents(self, args: list[str]) -> None:
        """``/agents`` —— 有哪些执行器可用、装了没、能不能派（设计文档 11.10.2）。

        **只看不派。** 刻意不给「派一个」的参数：本命令是探针，
        而探针一旦能顺手派出去，就有了「点错就跑」的形状
        （11.10.5：绝不自动触发委派）。

        列的是**注册表里登记的全部**执行器，不是「装了的那几个」——
        没装的也要列出来并说清为什么不可用，否则用户会以为
        「没列出 = 本仓不支持」，而那与「装了但没验过」是两件不同的事。

        函数内导入：探针要跑一次 ``--version``（起进程），
        那是**有代价**的操作，不该在模块导入期就发生。
        """
        from ..services.executor_probe import probe_all, render_probes

        self._say(render_probes(probe_all()))

    def _cmd_openmos(self, args: list[str]) -> None:
        """``/openmos`` —— 业务系统接通了没有、能查哪些报表（架构文档 §5.1 / §8）。

        **只读一次目录，不查任何业务数据。** 这条命令回答的是「这条边界通不通」，
        而查数要带 principal、要花对面一次 SQL。拿它当健康检查，比拿一张真报表
        当探针便宜，也不会在对面留一条无意义的查询记录。

        目录的读法**复用** :class:`services.openmos_mcp.CatalogTools` ——
        MCP 工具与这里必须是同一份读取逻辑。各写一份的漂移症状是
        「对话里查得到、``/openmos`` 却说没有」。

        没接（两个环境变量都没设）时**说清这是正常的**，不报错 ——
        否则每次敲 ``/openmos`` 都像出了故障。
        """
        client = self.app.openmos
        if client is None:
            self._say("这个部署没接业务系统（OpenMOS）：OPENMOS_BASE_URL 与")
            self._say("OPENMOS_TOKEN 都没设。这不是故障 —— 接上之后这里会列报表。")
            return

        from ..services.openmos import OpenMosError
        from ..services.openmos_mcp import PRINCIPAL_ENV, CatalogTools

        principal = (os.environ.get(PRINCIPAL_ENV) or "").strip()
        if not principal:
            # 环境变量没设就问身份表：`/link` 已经把「飞书这张脸」和
            # `mos:49` 绑成同一个人了，没必要再让用户抄一遍工号
            # —— 抄一遍就是第二个真源，两边一改就漂。
            principal = self._sole_mos_alias()
        if not principal:
            # 与 CatalogTools 同一条理由：不带 principal 的查询等于让对面猜
            # 「你是谁」，而猜错的方向永远是少过滤。这里提前说清，省一次往返。
            self._say(
                f"接了业务系统，但不知道以谁的身份查：{PRINCIPAL_ENV} 没设，"
                "身份表里也没有唯一的 mos 脸。"
            )
            self._say(f"  两种治法：设 {PRINCIPAL_ENV}=mos:1 再试；")
            self._say("  或先 /link feishu:ou_xxx mos:49 <依据> 把两张脸接上。")
            return

        try:
            entries = CatalogTools(client, principal).entries()
        except (OpenMosError, ValidationError) as exc:
            log.warning("【_cmd_openmos】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"连不上业务系统：{exc}")
            status = getattr(exc, "status", None)
            if status in (401, 403):
                self._say("  401/403 多半是 OPENMOS_TOKEN 与 OpenMOS 的")
                self._say("  X-Internal-Token 不一致，或该 principal 无权看目录。")
            else:
                self._say("  检查 OpenMOS 起没起、OPENMOS_BASE_URL 对不对。")
            return

        if not entries:
            # 空目录不是「连通了」——它更可能是对面没登记任何报表，
            # 或这次 principal 看不到任何一张。两种都要人去看。
            self._say(f"连通了，但以 {principal} 的身份看到 0 张报表。")
            self._say("  这通常意味着 OpenMOS 侧没有登记目录，或这个身份没有任何报表权限。")
            return

        who = self._who_is(principal)
        self._say(f"业务系统已连通，以 {principal}{who} 的身份可查 {len(entries)} 张报表：")
        for i, spec in enumerate(entries[:10], 1):
            code = str(spec.get("code") or "?")
            title = str(spec.get("title") or "")
            self._say(f"  {i:2d}. {code:<24} {title}")
        if len(entries) > 10:
            self._say(f"  …… 其余 {len(entries) - 10} 张由引擎在对话里按需查询。")

    def _cmd_link(self, args: list[str]) -> None:
        """``/link`` —— 一个人的几张脸绑到一起（架构文档 §10 Step 0）。

        只有一句要记住：**同一个人有几张脸，这个事实只能有一处答案。**
        飞书的 ``ou_xxx``、OpenMOS 的 ``mos:49``、以后还有手机号，说的可能
        是同一个人；不绑起来，后续每次查业务数据都只能靠猜「你是谁」——
        而猜错的方向永远是少过滤。

        不带参数 = 列出所有人和他们的脸。**这一步先做，再做绑定**：
        不先看清楚表里已经有什么，就可能把两张本该分开的脸并成一个人。

        **依据必须由人给，这里不替你编。** ``user_links.evidence`` 是
        NOT NULL 且服务层拒绝空白 —— 「他们是同一个人」是一个断言，
        将来要回答「当初凭什么把他们并成一个」只能靠这一句。所以没给
        依据就拒绝，并给出写法示例，而不是塞一句 "cli" 了事。
        """

        principal = self.app.principal
        if principal is None:  # 理论上 build_app 一定装配；显式挡住而不是 AttributeError
            self._say("身份表没装配，这条命令用不了。")
            return

        argv = [a for a in args if a.strip()]
        if not argv:
            self._say_identity_roster(principal)
            return
        if len(argv) < 3:
            self._say("用法：/link <已有的脸> <要加的脸> <依据>")
            self._say("  /link feishu:ou_xxx mos:49 飞书 open_id 与 OpenMOS 的 users.id=49 同名")
            self._say("  /link            列出所有人和他们的脸")
            return

        alias_a, alias_b = argv[0], argv[1]
        evidence = " ".join(argv[2:]).strip()
        try:
            # 第一张脸不存在就建人 —— 与白名单建人的口径一致（显示名留空，
            # 不拿标识冒充名字）。已存在则原样返回，后续 link 挂第二张。
            user, created = principal.ensure(
                alias_a, evidence=f"手工登记（/link）：{evidence}"
            )
            if created:
                self._say(f"{alias_a} 表里没有，先为他建了人（显示名暂空）。")
            was_there = any(
                ln.alias_id == alias_b for ln in principal.aliases(user.id)
            )
            principal.link(user.id, alias_b, evidence=evidence, linked_by="cli:/link")
        except ConflictError as exc:
            # 不静默搬 —— 自动合并会把两个人混成一个，而混错之后查询照常
            # 返回、答案是别人的，没有任何症状（模块文档「为什么不自动合并」）。
            log.warning("【_cmd_link】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"绑不了：{exc}")
            self._say("  确认是同一个人的话，先看 /link 里现在挂在谁名下，再决定合不合。")
            return
        except (ValidationError, NotFoundError, FreeAgentError) as exc:
            log.warning("【_cmd_link】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"没绑成：{exc}")
            if isinstance(exc, ValidationError) and "kind:value" in str(exc):
                self._say("  两张脸都要带通道前缀：feishu:ou_xxx / mos:49 / phone:138xxxx")
            return

        if was_there:
            self._say(f"{alias_b} 本来就在他名下，没有重复添加。")
        else:
            self._say("已绑成同一个人：")
        for ln in principal.aliases(user.id):
            mark = "（主标识）" if ln.alias_id == user.primary_alias else ""
            self._say(f"  · {ln.alias_id}{mark}")
        self._say(f"依据：{evidence}")
        self._say("要拆开可以让我 unlink；两个人被并错要分开，得先看当初的依据。")

    def _cmd_name(self, args: list[str]) -> None:
        """``/name`` —— 补录 / 更正一个人的显示名。

        绑脸（``/link``）回答「哪几张脸是同一个人」；本命令回答「这个人
        怎么称呼」。显示名留在身份表，答话时优先用它认对面；没登记过的
        脸不建人，依据必填，改名留一条可追溯记录。
        """

        principal = self.app.principal
        if principal is None:  # 理论上 build_app 一定装配；显式挡住而不是 AttributeError
            self._say("身份表没装配，这条命令用不了。")
            return

        argv = [a for a in args if a.strip()]
        if len(argv) < 3:
            self._say("用法：/name <脸> <显示名> <依据>")
            self._say("  /name feishu:ou_xxx 范里 本人自报")
            self._say("  先 /link 把脸登记进表；只认已经在表里的脸")
            return

        alias, display_name = argv[0], argv[1]
        evidence = " ".join(argv[2:]).strip()
        try:
            user = principal.rename_by_alias(
                alias,
                display_name,
                evidence=evidence,
                linked_by="cli:/name",
            )
        except ConflictError as exc:
            log.warning("【_cmd_name】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"改不了：{exc}")
            return
        except NotFoundError as exc:
            log.warning("【_cmd_name】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"找不到：{exc}")
            self._say("  这张脸还没登记进身份表，先 /link 绑进来；这里不替你建人。")
            return
        except (ValidationError, FreeAgentError) as exc:
            log.warning("【_cmd_name】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"没改成：{exc}")
            if isinstance(exc, ValidationError) and "kind:value" in str(exc):
                self._say("  脸要带通道前缀：feishu:ou_xxx / mos:49 / phone:138xxxx")
            return

        self._say(f"已记为：{user.display_name}")
        for ln in principal.aliases(user.id):
            mark = "（主标识）" if ln.alias_id == user.primary_alias else ""
            self._say(f"  · {ln.alias_id}{mark}")
        self._say(f"依据：{evidence}")
        self._say("改名留了记录；要再改一次，直接给新称呼和依据即可。")

    def _who_is(self, alias: str) -> str:
        """把 ``mos:49`` 翻成「（范里）」。没登记就返回空串 —— **不编名字**。

        输出里带上名字，Step 0 的验收才**看得见**：同一个人用飞书问一句、
        用这个命令问一句，两处显示的是同一个名字。
        """

        try:
            user = self.app.principal.resolve(alias)
        except Exception:  # noqa: BLE001 - 认不出人只是少一段注解
            return ""
        if user is None or not user.display_name:
            return ""
        return f"（{user.display_name}）"

    def _sole_mos_alias(self) -> str:
        """身份表里**唯一**那张 mos 脸；没有或有多个都返回空串。

        为什么「唯一」才算：多个人时替谁查都不对，而错的 principal 不会
        报错 —— 对面照常返回数据，只是答案是别人权限范围内的。这种错
        没有任何症状，所以宁可拒绝也不猜。
        """

        holders: list[str] = []
        for user in self.app.principal.everyone():
            for link in self.app.principal.aliases(user.id):
                if link.kind == "mos":
                    holders.append(link.alias_id)
        return holders[0] if len(holders) == 1 else ""

    def _say_identity_roster(self, principal: PrincipalService) -> None:
        """``/link`` 的只读面：谁在表里、各自有哪几张脸。"""

        everyone = principal.everyone()
        if not everyone:
            self._say("身份表还是空的。")
            self._say("  飞书桥接启动时会把白名单里的 open_id 登记成「人」；")
            self._say("  也可以现在就用 /link 建第一个：")
            self._say("  /link feishu:ou_xxx mos:49 依据写在这里")
            return
        total = sum(len(principal.aliases(u.id)) for u in everyone)
        self._say(f"共 {len(everyone)} 个人、{total} 张脸：")
        for u in everyone:
            name = u.display_name or "（未填显示名）"
            self._say(f"  {name}  [{u.kind}]")
            for ln in principal.aliases(u.id):
                mark = "（主）" if ln.alias_id == u.primary_alias else ""
                self._say(f"    · {ln.alias_id}{mark}")

    def _ask_turns(self, question: str) -> str:
        """``/ask`` 带的那段流水（V1.294）；空则空串。

        为什么 ``/ask`` 也要对话流水：一句「它用的是哪个框架」里的「它」，
        在这个进程里指的是**上一轮说过的话**。此前 ``/ask`` 只带记忆，
        执行器对「它」一无所知，只能反问或者猜 —— 猜错的那次，用户会以为
        是它不懂代码，其实是没把上下文给它。

        为什么只带流水：``/ask`` 问一句就走、不落库、不问审批。把焦点、
        待归属、事务标题一起塞过去，等于告诉它「你正在办这些事」，而它办不了
        也不该办。抬头由 :func:`turns_text` 写明「只用来理解指代，不是待办」。
        """
        try:
            snapshot = self._context_snapshot(question)
        except Exception as exc:  # noqa: BLE001 - 上下文读不到不该拦着问答
            log.info("【/ask】上下文读不出来，按不带流水处理：%s", exc)
            return ""
        return turns_text(snapshot)

    def _cmd_ask(self, args: list[str]) -> None:
        """``/ask [hermes] <问题>`` —— 把一句话交给执行器，把答复拿回来（设计文档 11.10.6）。

        **和 ``/delegate`` 的区别**：那是「把一件事做掉」，这是「问一句」。
        所以不落库、不进今天视图、不产出 artifact、**不问任何审批**。

        可选的首个 token ``hermes`` 保留但**已停用**（V1.83）：``/ask hermes``
        会直接报「hermes 执行器已停用」，不再分派 —— 因为 hermes 的审批闸是
        「按模式标记」而非「每动作确认」，拦不住未标记的 file/terminal，不能当
        受控执行器（见 11.10.8）。知识问答统一走默认的 opencode。

        「不问审批」的前提是「**改不了**」：opencode 由 ``services/ask.py``
        传入的**只读权限配置**强制（不是靠执行器自觉）。

        函数内导入：``ask_executor`` 会起一个**真进程**，那是本文件导入期
        绝不该发生的事。

        V1.97 起会**带上用户记下的 core 记忆**（global 作用域 —— 3.7.6
        注入点①的落地）：执行器不再对你的约定一无所知。块自带「可能过期，
        以当前为准」的定性；一条都没记时不注入、也不打印。

        V1.99 起注入集**按问题的相关度选**（不再一律取最新 N 条）：
        相关度命中就说带了几条相关的；落空就说「相关度没命中，带了最近的
        几条」；相关度那条腿本身坏了也明说（按时间倒序带，不装作按相关度）。
        三种说法都在 :class:`CoreBlock` 的 ``leg`` 里，日志同值可复核。
        """
        executor = "opencode"
        if args and args[0] == "hermes":
            # V1.83 停用：hermes 不再当执行器用。不悄悄改走 opencode ——
            # 用户点了名字就是想要 hermes，报清「已停用」并给出路，比
            # 换到别的执行器更诚实（fail-closed + 说得清原因）。
            self._say("hermes 执行器已停用（V1.83）。它的审批闸是「按模式标记」"
                      "而非「每动作确认」，拦不住未标记的文件/终端操作，不能当"
                      "受控执行器。知识问答请用 `/ask`（默认 opencode，值守 "
                      "全控）。代码保留作接缝，若 hermes 修好审批可重新启用。")
            return
        question = " ".join(args).strip()
        if not question:
            self._say("用法：/ask [hermes] <问题>。例如：/ask 这个项目是干什么的？")
            return

        import pathlib

        from ..services.ask import ask_executor, knowledge_boundary
        from ..services.opencode_server import OpenCodeServer

        def make_server(p, c, **kw):
            # 只 opcode 一个执行器（hermes 已停用，V1.83）。``command`` 参数
            # （ask_executor 传入的 ``executor``）就是这里的 ``c``。
            return OpenCodeServer(project=p, executable=c, apply_gate=True, **kw)

        project = pathlib.Path.cwd()
        self._say(f"（问的是这个目录：{project}，执行器 {executor}）")
        # V1.97：把用户记下的 core 记忆带给执行器（3.7.6 注入点①的落地）。
        # 只取 global 作用域 —— /ask 没有事务上下文，判不出「命中角色」；
        # 角色作用域的记忆走 12.10.10 的委派简报（conventions(role_ids)）。
        # 定性（「可能过期，以当前为准」）由 core_block 自带，这里不另拼。
        # 空记忆不注入、也不打印：用户问的是问题，不是记忆状态，而
        # 「什么都没记」不存在被误当作「注入了」的余地。
        # V1.99：把问题本身当查询词 —— 注入集按相关度选，不一律取最新。
        block = self.app.memory.core_block(consumer="/ask", query=question)
        turns = self._ask_turns(question)
        if block.text:
            # 三种 leg 三种说法：选法不同，告诉用户的话就不同 ——
            # 「按相关度选的」与「只是最近写的」混成一句，等于让自己猜。
            if block.leg == "bm25":
                note = (
                    f"（带上了你记下的记忆里与这个问题相关的 {block.selected} 条，"
                    "可能过期，以当前为准"
                )
            elif block.leg == "tail":
                note = (
                    f"（带上了你记下的记忆里最近的 {block.selected} 条"
                    "——相关度没命中，可能过期，以当前为准"
                )
            else:
                note = "（带上了你记下的记忆，可能过期，以当前为准"
            if block.degraded_reason:
                # 相关度没走成必须说：否则「按相关度选的」会被当成真的。
                note += f"；{block.degraded_reason}"
            if block.truncated:
                note += f"；还有 {block.extra} 条未带上，用 /memory list 看全部"
            self._say(note + "）")
        if turns:
            # 带了流水就要说：否则「它怎么知道我指的是哪个」这件事无迹可查，
            # 而这条正是 /ask 之前最常被误解的一处。
            carried = len([ln for ln in turns.splitlines()[1:] if ln.strip()])
            self._say(f"（带上了最近 {carried} 句对话，只用来理解指代，不是待办）")
        outcome = ask_executor(
            question,
            project=project,
            command=executor,
            make_server=make_server,
            model=(self.app.config.model if self.app.config else None),
            # 只把文本交给执行器 —— CoreBlock 的 leg/selected 是给我们自己
            # 看的（措辞与日志），执行器不需要知道这批是怎么选出来的。
            # V1.294：再带上最近几句对话（只取流水，不带记忆 / 焦点 / 待归属 /
            # 事务 —— 那几样是「办事」的语境，而 /ask 只问一句、不改任何东西）。
            context="\n\n".join(part for part in (block.text, turns) if part),
        )
        if outcome.ok:
            self._say("")
            self._say(outcome.text or "（它没给出文字答复。）")
            # V1.104：答复之后立刻给凭据档（11.10.9）。放在**后面**是有意的 ——
            # 先看答案再看「这个答案站在什么上」，否则人会拿一行标注代替阅读。
            self._say("")
            self._say(
                render.render_boundary(
                    knowledge_boundary(outcome.evidence, project)
                )
            )
            return
        self._say("")
        self._say(f"没答成：{outcome.reason}")
        if outcome.partial:
            self._say("")
            self._say("已拿到的部分：")
            self._say(outcome.partial)
        for note in outcome.notes:
            self._say(note)
        # 失败也给：**半截答复照样有凭据问题** —— 它读没读过东西，与
        # 「答没答完」是两件事。没有证据就是「猜想」，这个结论不会因为
        # 中途失败而变。
        self._say("")
        self._say(
            render.render_boundary(knowledge_boundary(outcome.evidence, project))
        )

    def _cmd_tick(self, args: list[str]) -> None:
        digest = self.app.reminders.due()
        text = render.render_digest(digest)
        if not text:
            # 安静窗口内「有提醒但不推」与「真没有提醒」必须分得开（9.8）：
            # 都回一句「没有到点的提醒」会让用户以为窗口没生效。
            note = digest.quiet_note()
            self._say(note if note else "没有到点的提醒")
            return
        try:
            self._say(text)
        except Exception:
            # 先说再认领（8.2）：说失败 = 没送达，退坑下一轮立刻再推 ——
            # 不退的话坑会卡到超时重占（V1.234 占坑契约）。
            self.app.reminders.release(digest)
            raise
        # 确认放在 _say 之后。占坑在 due() 里已完成，这里补审计。
        self.app.reminders.acknowledge(digest)

    # ---- 恢复出厂 ---------------------------------------------------- #
    def _cmd_reset_data(self, args: list[str]) -> None:
        """清空全部事务数据。角色脉络与配置保留；强制先备份。

        口令是**位置参数**而不是第二问 input()：一行命令自己带着凭据，
        比「先问一句再问一句」更不容易被顺手敲过；而口令不对时打印
        将要删什么（说明）而不是执行 —— 无口令调用的正确结果是说明书。
        """
        from .services.reset import (
            RESET_PHRASE,
            ResetRefused,
            db_path_of,
            reset_factory,
        )

        if not args or "".join(args) != RESET_PHRASE:
            n = len(self.app.task_repo.list_all())
            self._say(
                f"这将清空全部 {n} 条事务及其记录/产物（角色脉络、配置、"
                f"Key 全部保留），并**先自动备份**。\n"
                f"确认请输入：/reset-data {RESET_PHRASE}"
            )
            return
        try:
            result = reset_factory(
                db_path_of(self.app.conn), confirmed=True
            )
        except ResetRefused as exc:
            log.warning("【_cmd_reset_data】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(f"没有执行：{exc}")
            return
        self._say(
            "已清空。删除：" +
            "，".join(f"{k} {v} 条" for k, v in result.deleted.items() if v) +
            f"\n备份在：{result.backup}\n{result.restore_hint}"
        )

    # ---- 角色管理 ---- #
    def _cmd_role_add(self, args: list[str]) -> None:
        if not args:
            self._usage("/role-add")
            return
        name = args[0]
        note = " ".join(args[1:]).strip() or None
        existing = self._match_role(name)
        if existing is not None and existing.name == name:
            updated = self.app.roles.set_note(existing.id, note)
            self._say(f"已更新「{updated.name}」的备注：{note}")
        else:
            created = self.app.roles.create(name, note=note)
            self._say(
                f"已建角色「{created.name}」"
                + (f"，备注：{note}（用于角色推断）" if note else "")
            )

    def _cmd_role_rename(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/role-rename")
            return
        role = self._require_role(args[0])
        updated = self.app.roles.rename(role.id, " ".join(args[1:]))
        self._say(f"「{role.name}」已改名为「{updated.name}」")
    def _cmd_role_silence(self, args: list[str]) -> None:
        if not args:
            self._usage("/role-silence")
            return
        role = self._require_role(args[0])
        # 命令叫「静置」，所以默认是静置；on 表示恢复活跃。
        flag = args[1] if len(args) > 1 else "off"
        if flag not in ("on", "off"):
            raise FreeAgentError("用法：/role-silence <名字> [on|off]   省略=on 恢复，off=静置")
        updated = self.app.roles.set_active(role.id, flag == "on")
        state = (
            "活跃（重新出现在默认列表）"
            if updated.active
            else "静置（数据保留，不再出现在默认列表）"
        )
        self._say(f"「{updated.name}」现在是 {state}")

    def _cmd_role_dod(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/role-dod")
            return
        role = self._require_role(args[0])
        dod = " ".join(args[1:])
        updated = self.app.roles.set_default_definition_of_done(
            role.id, None if dod == "off" else dod
        )
        self._say(
            f"「{updated.name}」的默认完成标准："
            f"{updated.default_definition_of_done or '（已清空）'}"
        )

    def _cmd_role_del(self, args: list[str]) -> None:
        if not args:
            self._usage("/role-del")
            return
        role = self._require_role(args[0])
        count = len(self.app.roles.tasks_in(role.id))
        if count:
            raise FreeAgentError(
                f"「{role.name}」下还有 {count} 条事务，不能删。"
                f"先 /merge {role.name} <别的角色>，或用 /move 逐条改归属。"
            )
        self.app.roles.delete(role.id)
        self._say(f"已删除角色「{role.name}」")

    #: 「每周X」里 X 的中文数字 → ISO 星期（1=周一 … 7=周日）。
    _CARE_WEEKDAY = {
        "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7,
    }

    def _parse_cadence(self, tokens: list[str]) -> str:
        """把「每周六 / 每月1号」翻成规范串（``weekly:6`` / ``monthly:1``）。

        缺省 = **每周一**（weekly:1）——「周期性关心」总得有个周期，默认
        每周一次是低频不扰的起点；用户可随时显式改。解析失败抛错，
        不静默猜（fail-closed）。
        """
        s = "".join(tokens).strip()
        if not s:
            return "weekly:1"
        if s.startswith("每周"):
            v = s[2:]
            if v in self._CARE_WEEKDAY:
                return f"weekly:{self._CARE_WEEKDAY[v]}"
            if v.isdigit() and 1 <= int(v) <= 7:
                return f"weekly:{int(v)}"
            raise FreeAgentError(f"「每周」后请给 一~日 或 1-7（收到：{s}）")
        if s.startswith("每月"):
            v = s[2:].replace("号", "")
            if v.isdigit() and 1 <= int(v) <= 31:
                return f"monthly:{int(v)}"
            raise FreeAgentError(f"「每月」后请给 1-31 号（收到：{s}）")
        raise FreeAgentError(f"节奏只支持「每周X」或「每月X号」（收到：{s}）")

    def _cmd_care(self, args: list[str]) -> None:
        """人生角色关注面（11.24 / V1.68）。

        无参 → 列出所有角色的关注面；``/care done <序号>`` → 记「看过了」
        （推到下周期）；``/care <角色> <关注面> [每周X|每月X号]`` → 记一条。
        """
        if not args:
            cares = [
                render.CareDue(area=a, role_name=self.app.roles.get(a.role_id).name)
                for a in self.app.care.list()
            ]
            self._say(render.render_cares(cares))
            return
        if args[0] == "done":
            if len(args) < 2:
                self._usage("/care")
                return
            try:
                index = int(args[1])
            except ValueError as exc:
                log.warning("【_cmd_care】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._usage("/care")
                return
            try:
                area = self.app.care.done(index)
            except NotFoundError as exc:
                log.warning("【_cmd_care】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                self._say(
                    f"没有第 {index} 条关注面（当前共 {self.app.care.count()} 条）"
                )
                return
            self._say(
                f"已记「{area.text}」看过了，推到下个周期 —— "
                f"{area.next_due.isoformat()} 再看。关注面不是待办，不会做完就消失。"
            )
            return
        if len(args) < 2:
            self._usage("/care")
            return
        role = self._require_role(args[0])
        text = args[1]
        cadence = self._parse_cadence(args[2:])
        try:
            area = self.app.care.add(role.id, text, cadence)
        except (ValidationError, NotFoundError) as exc:
            log.warning("【_cmd_care】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            self._say(str(exc))
            return
        self._say(
            f"已给「{role.name}」记关注面：{area.text}（"
            f"{render._cadence_label(area.cadence)} 起，{area.next_due.isoformat()} 该看）"
        )

    def _cmd_task_del(self, args: list[str]) -> None:
        """硬删一条事务（记录/产物/角色归属一起没，找不回来）。

        **两道确认做成「同一命令敲两次」而不是 input() 再问一句**：命令层
        有三个通道（终端、WEB 对话、飞书），只有终端有 stdin——在命令里
        嵌 input() 会把 WEB 的请求线程挂死在等输入上。第一次调用只说后果
        与出路、不碰库，任何通道都跑得动；而「手滑连敲两次同样带 confirm
        的命令」比「顺手点掉一个弹窗」难得多。

        第一调就解析 id：id 都不存在时，说明书话术没有意义——直接说找不到。
        """
        if not args:
            self._usage("/task-del")
            return
        task_id = self._resolve_id(args[0])
        if len(args) >= 2 and args[1] == "confirm":
            task = self.app.tasks.delete_task(task_id)
            self._say(f"已删除事务「{task.title}」（记录与产物一并消失）")
            return
        task = self.app.tasks.get(task_id)
        self._say(
            f"这将**彻底删除**「{task.title}」：事务、记录、产物、角色归属"
            "一起消失，找不回来。\n"
            f"确认请再输一次：/task-del {args[0]} confirm"
        )

    def _cmd_merge(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/merge")
            return
        src = self._require_role(args[0])
        dst = self._require_role(args[1])
        report = self.app.roles.merge(src.id, dst.id)
        if report.absorbed:
            self._say(f"「{report.source_name}」已经并入「{report.target_name}」了。")
            return
        self._say(
            f"「{report.source_name}」已并入「{report.target_name}」，"
            f"重指向 {len(report.moved_tasks)} 条事务（原数据保留，可回看）"
        )

    # ---- 建事务 ---- #
    # ---- 会话（设计文档 §〇.10.6 / V1.243）---- #
    def _session_where(self) -> tuple[str, str]:
        """当前这句话落在**哪个位置**（通道 + 位置键）。

        位置键是**话题/主线**，不是投递地址（见 :class:`_ChannelCtx`）。
        「这个位置现在指着哪条会话」由绑定表回答。
        终端没有 ``channel_ctx``，用 ``("terminal", "terminal:local")``：
        与 V1.238 起落库的形状一致，改格式会让老流水对不上号。
        """
        ctx = self.channel_ctx
        if ctx is None:
            return CHANNEL_TERMINAL, "terminal:local"
        return ctx.channel, (ctx.conversation_key or ctx.chat_id)

    def _recent_turns(self) -> Any:
        """这条线最近的聊天流水（V1.406）—— 给「昨天我们说到哪儿了」用。

        取数与 ``_build_context`` 同源（同一条会话、同一本流水），只是**长度
        不一样**：上下文只要最近六轮够它听懂指代，复盘要跨天，所以读 400 条。
        读不到返回 ``None``（不是空元组）：那两种结论在答复里是两句话，
        混成一个就等于用「昨天没说话」盖住一次接线失误。
        """
        store = getattr(self.app, "conversations", None)
        if store is None:
            return None
        channel, key = self._session_where()
        try:
            conv = store.by_key(channel, key)
            if conv is None:
                return ()
            return store.recent(conv.id, limit=400)
        except Exception as exc:  # noqa: BLE001 - 兜住是为了说「读不到」
            log.warning(
                "【_recent_turns】读不到流水（%s）：%s",
                type(exc).__name__, exc, exc_info=True,
            )
            return None

    def _build_context(self, text: str = "") -> str:
        """组装这条线的近期对话，供模型理解指代 / 省略；读不到返回空串。

        上下文只改善「听懂」，不改写库闸门；账本没启用 / 没绑会话 /
        流水为空都返回空串，门面不为读数失败陪葬。

        V1.293 起取数抽到 :meth:`_context_snapshot`，这里只负责渲染 ——
        `/context` 看的是**同一次组装**的结果，不另拼一份给人看的版本
        （两份渲染一漂，人看到的那份就成了摆设）。
        """
        return render_context(self._context_snapshot(text))

    def _context_snapshot(self, text: str = "") -> Any:
        """这一轮会送进模型的上下文快照（含裁剪痕迹），取数口径只有这一处。

        - ``pending`` 是这条线当前待归属的那句（等角色答案的记事原句）；
        - ``focus`` 是「现在在等什么」的状态注解（V1.283）：同一句「工作」在等
          归属答复时是答案、空闲时是一条新事务。**状态先于内容**，不靠模型从
          流水里倒推；待填简报态顺带把项目名与已说的那半句带上，省得它从头问；
        - ``memory`` 是 global 作用域、按 ``text`` 相关度选出的 core 记忆，
          并汇总上一轮引用事务的归属角色，把角色约定一并召回；空记忆不注入。
        """
        channel, external_key = self._session_where()
        pending = self._pending.text if self._pending is not None else ""
        # 对面是谁：飞书通道带 open_id 交身份表归一称呼；终端 / Web 单用户
        # 没有发言人标识就不传，认不出不编名字。
        principal_alias = self._principal_alias()
        return assemble_snapshot(
            self.app,
            channel=channel,
            external_key=external_key,
            query=text,
            item_ids=self._last_items,
            pending=pending,
            consumer="repl",
            principal_alias=principal_alias,
            focus=self._focus_note(),
        )

    def _focus_note(self) -> str:
        """把当前焦点说成一句模型能直接用的状态注解；空闲返回空串。

        只复述**已经存在的状态**，不新判语义：BRIEF / ANSWER 的判定仍由
        :meth:`focus` 那一处（与飞书同一把尺子）。待填简报带上项目名与已说的
        那半句 —— 模型据此接着往下问，而不是把用户刚说的话当成另一件事。
        """
        state = self.focus()
        if state.focus is Focus.BRIEF:
            project, brief = self._pending_delegate or (None, "")
            parts = ["等你补委派简报"]
            if project:
                parts.append(f"项目「{project}」")
            said = (brief or "").strip()
            if said:
                parts.append(f"已说到「{said[:FOCUS_BRIEF_CHARS]}」")
            return "；".join(parts)
        if state.focus is Focus.ANSWER:
            return "等你回答上面那条待归属的事"
        return ""

    def _principal_alias(self) -> str:
        """这条消息对面的身份脸；终端 / Web 单用户返回空串。"""
        ctx = self.channel_ctx
        if (
            ctx is not None
            and ctx.channel == CHANNEL_FEISHU
            and ctx.sender_open_id
        ):
            return f"feishu:{ctx.sender_open_id}"
        return ""

    def _speaker(self) -> str:
        """对面的已知称呼；认不出返回空串，不编名字。供招呼接起带上身份。"""
        alias = self._principal_alias()
        if not alias:
            return ""
        return resolve_speaker(self.app, alias)

    def _session_rows(self, log, *, include_archived: bool = False) -> list:
        """最近看得到的几条会话（新→旧，最多 :data:`SESSION_LIST`）。

        **列表与 ``use`` / ``archive`` 用同一份计算**：序号是「这一刻这一屏的
        第几条」，不是持久 id。两者各算一次就会出现「照着序号敲过去却是
        另一条」—— 那种错不报异常，只会答非所问。同理 ``include_archived``
        由 :attr:`_session_scope` 决定而不是各子命令自己决定：用户看的是
        `/session list all` 那一屏，`archive 10` 就该认那一屏的第 10 条。

        **不按通道过滤**（V1.247）：会话是**对象**，位置只是「现在看着哪一条」。
        按通道筛掉别人的行，会出现「切过去之后它从列表里消失」—— 于是切错了
        也回不来。代价是列表里多了通道标签，这一点如实换来「切得回来」。
        """
        return log.list_recent(limit=200, include_archived=include_archived)[
            :SESSION_LIST
        ]

    def _scope_rows(self, log) -> list:
        """按上一次 `list` 打印的那一屏取行 —— 序号因此永远对得上。"""
        return self._session_rows(log, include_archived=self._session_scope == "all")

    def _is_push_channel(self) -> bool:
        """这一轮是不是从**推送通道**（飞书）来的 —— 能不能挂按钮卡。"""
        ctx = self.channel_ctx
        return ctx is not None and ctx.channel in PUSH_CHANNELS

    def _session_buttons(self, rows, cur) -> tuple[tuple[str, str, str], ...]:
        """把这一屏会话折成按钮：``(文案, 命令, 会话id)``（V1.251）。

        按钮带的是**会话 id**（不是序号）—— 卡片发出去到用户点下来之间，
        列表可能已经变了（新来一句话就把顺序顶掉）。序号是「那一刻那一屏的
        第几条」，只对当场看着的人成立；id 什么时候点都对得上。

        只挂前 :data:`SESSION_CARD_ITEMS` 条：一屏八个按钮谁都不看，
        而剩下的仍在上面的正文里，用 ``/session use <序号>`` 够得着。
        """
        out = []
        for i, conv in enumerate(rows[:SESSION_CARD_ITEMS], 1):
            title = (conv.title or "(未命名)")[:20]
            mark = "（现在）" if cur is not None and conv.id == cur.id else ""
            cmd = "/session"
            out.append((f"{i}. {title}{mark}", cmd, conv.id))
        return tuple(out)

    def _cmd_session(self, args: list[str]) -> None:
        """会话：看、开新的、切回去、改名（§〇.10.6）。

        **为什么命令叫 ``/session`` 而不是设计稿里的 ``/new`` / ``/sessions``**：
        ``/new`` 在本仓早就被「新建事务」占着（``/new <角色> | <描述>``），
        再挂一个同名命令就是**静默覆盖**——那正是 V1.x 里 ``/plan`` 撞名的
        老坑。一个命名空间 + 子命令既躲开撞名，也把「会话」这件事说成
        一件事，而不是三个散落的动词。
        """
        log = getattr(self.app, "conversations", None)
        if log is None:
            self._say("这个入口没有会话账本（未启用流水）。")
            return
        channel, key = self._session_where()
        sub = (args[0].lower() if args else "")
        # `/session 3` 与 `/session use 3` 同义：人看着一屏编号，手就会直接敲数字。
        # 少一层「用法」提示，代价是完全没有的 —— 数字不可能是一个子命令名。
        if sub.isdigit():
            args = ["use", sub]
            sub = "use"
        elif _SESSION_ID_RE.match(sub) and sub not in _SESSION_SUBS:
            # `/session <会话id前缀>`：会话抽屉卡上的按钮就走这条（V1.251）。
            # 只认十六进制与连字符，且**先排掉所有子命令名** —— 否则哪天
            # 加一个叫 `deadline` 的子命令，它会被这里当成 id 吞掉。
            args = ["use", sub]
            sub = "use"

        if sub in ("", "list", "ls"):
            # `all` 是**另一屏**（含已归档），会改掉 `_session_scope`：
            # 之后 `use` / `archive` 的序号继续按这一屏算。
            scope = "all" if (len(args) > 1 and args[1].lower() == "all") else "recent"
            self._session_scope = scope
            rows = self._session_rows(log, include_archived=scope == "all")
            cur = log.by_key(channel, key)
            head = "会话（含已归档" if scope == "all" else "会话（最近"
            out = [f"{head} {len(rows)} 条，新→旧）："]
            for i, conv in enumerate(rows, 1):
                mark = " ←现在" if cur is not None and conv.id == cur.id else ""
                arch = ("（已归档 " + conv.archived_at[:16].replace("T", " ") + "）"
                        if conv.archived_at else "")
                out.append(
                    f"  {i}. [{CHANNEL_LABELS.get(conv.channel, conv.channel)}]"
                    f" {conv.title or '(未命名)'}{arch}"
                    f" · {conv.updated_at[:16].replace('T', ' ')}{mark}"
                )
            if not rows:
                out.append("  （还没有会话，说一句话就有第一条）")
            # 推送通道（飞书）**不印命令**（V1.251）：这一屏下面会跟一张
            # 按钮卡，每行一枚「切到这条」。把「用法：/session use <序号>」
            # 再印一遍，就是把已经能点的东西写成拼写课（V1.231/235 同一条）。
            # 终端没有卡片，命令提示在那里仍是唯一的选择，照旧打印。
            if self._is_push_channel():
                self._last_suggestions = self._session_buttons(rows, cur)
                self._last_suggestions_note = "会话（点一条切过去）："
            elif scope == "all":
                out.append(
                    "用法：/session unarchive <序号> 恢复 · /session list 回到默认屏"
                )
            else:
                out.append(
                    "用法：/session new [标题] 开新的 · /session use <序号> 切回去"
                    " · /session archive <序号> 收起来 · /session list all 含已归档"
                )
            self._say("\n".join(out))
            return

        if sub in ("new", "n"):
            title = " ".join(args[1:]).strip()
            conv = log.reopen(channel, key, title=title)
            # 新线不该继承旧线的指代：`_last_items` / `_pending` / `_plan`
            # 都是「刚才那句话」的状态。清在这里、由通道层回收 Repl
            # （见 `ChannelService._run` 对 `_session_reset` 的处理）。
            # **盘上那条线的状态不动**（v43）：它属于线，不属于位置。
            self.switch_conversation()
            self._session_reset = True
            self._say(
                f"已开新会话「{conv.title or '(未命名)'}」。"
                "旧会话没删，/session list 还能切回去。"
            )
            return

        if sub in ("use", "switch", "resume"):
            if len(args) < 2:
                self._usage("/session use <序号>")
                return
            target = args[1].strip()
            conv = None
            # **先试序号，超界再试 id 前缀**，不靠 ``isdigit()`` 抢先分流
            # （与 :meth:`_cmd_nudge` 同一条坑）：会话 id 是纯 hex，可能整段
            # 都是数字，``isdigit()`` 判真后直接当序号，就会把合法 id 判成越界
            # 的第 N 条，走不到 id 前缀分支。判据是试过之后哪种解释成立。
            if target.isdigit():
                rows = self._scope_rows(log)
                number = int(target)
                if 1 <= number <= len(rows):
                    conv = rows[number - 1]
            if conv is None:
                # 看着不像 id 前缀（太短 / 不是十六进制）→ 仍是用法提示。
                # 「甲」这类输入给一句「没有 id 以 甲 开头的会话」会把人引到
                # 一个不存在的方向上 —— 他其实是想敲序号。
                if len(target) < 4 or _SESSION_ID_RE.match(target) is None:
                    if target.isdigit():
                        # 纯数字但序号超界：报序号越界，而不是丢一句用法。
                        self._say(
                            f"没有第 {target} 条（现在这一屏一共 "
                            f"{len(self._scope_rows(log))} 条）。"
                            "/session list 看一遍再敲。"
                        )
                    else:
                        self._usage("/session use <序号>")
                    return
                # 会话 id 前缀（V1.251）。卡片按钮带的是 id 而不是序号 ——
                # 卡片发出去到点下来之间列表可能已经变了，序号会指到别人
                # 那条线上，而且**不报错**（V1.243 那条「序号必须是同一份
                # 计算」在跨消息场景下的必然延伸）。
                hits = [
                    c for c in log.list_recent(limit=200, include_archived=True)
                    if c.id.startswith(target)
                ]
                if not hits:
                    if target.isdigit():
                        self._say(
                            f"没有第 {target} 条（现在这一屏一共 "
                            f"{len(self._scope_rows(log))} 条），"
                            "也不匹配任何会话 id。/session list 看一遍再敲。"
                        )
                    else:
                        self._say(
                            f"没有 id 以 {target} 开头的会话。/session 看一遍。"
                        )
                    return
                if len(hits) > 1:
                    # 前缀撞上了多条：**不猜**。猜错就是把用户扔到另一条线上，
                    # 而下一句会答非所问 —— 那种错只能靠「它怎么怪怪的」察觉。
                    self._say(
                        f"以 {target} 开头的会话有 {len(hits)} 条，"
                        "再给几位。/session 看一遍全 id。"
                    )
                    return
                conv = hits[0]
            if conv.archived_at:
                # 能切过去，但要先说一句：否则用户切到一条归档线之后
                # /session list 里找不到它，会以为「切失败了」。
                self._say(f"「{conv.title or '(未命名)'}」已归档，仍切过去了；"
                          "/session unarchive 可以把它放回来。")
            log.bind(channel, key, conv.id)
            # 接上**这条线**的状态，而不是把它清空：盘上那行就是它自己
            # 上次留下的「在等什么」。不接的话，下一句进来会把空状态写回
            # 去，等于把这条线等你回答的那句话抹掉。
            waiting = self.switch_conversation()
            self._session_reset = True
            out = [f"切到「{conv.title or '(未命名)'}」"
                   f"· [{CHANNEL_LABELS.get(conv.channel, conv.channel)}]"
                   f" {conv.external_key}"]
            if waiting:
                out.append(f"  这条还有一句在等你答：{waiting}")
            # 摆出这条线最后几句**原文**，不替它总结：流水是账本，
            # 让用户自己认「是不是这条」比任何摘要都准。
            for turn in log.recent(conv.id, limit=4):
                who = "我" if turn.role == "user" else "你"
                out.append(f"  {who}：{turn.text}")
            if len(out) == 1:
                out.append("  （这条还没说过话）")
            self._say("\n".join(out))
            return

        if sub in ("rename", "title"):
            title = " ".join(args[1:]).strip()
            cur = log.by_key(channel, key)
            if cur is None:
                self._say("这个位置还没有会话。")
                return
            if not title:
                self._usage("/session rename <新标题>")
                return
            log.rename(cur.id, title)
            self._say(f"已改名为「{title}」。")
            return

        if sub in ("archive", "hide") or sub in ("unarchive", "restore"):
            want_archive = sub in ("archive", "hide")
            if len(args) < 2 or not args[1].isdigit():
                self._usage("/session archive <序号>" if want_archive
                            else "/session unarchive <序号>")
                return
            rows = self._scope_rows(log)
            idx = int(args[1])
            if idx < 1 or idx > len(rows):
                self._say(
                    f"没有第 {idx} 条（现在这一屏一共 {len(rows)} 条）。"
                    "/session list 看一遍再敲。"
                )
                return
            conv = rows[idx - 1]
            name = conv.title or "(未命名)"
            if want_archive:
                if conv.archived_at:
                    self._say(f"「{name}」已经在归档里了。")
                    return
                log.archive(conv.id)
                cur = log.by_key(channel, key)
                # 正被绑定的那条被收起来时，位置得先挪走：否则这个位置
                # 指着一条默认列表里看不见的线，用户下一次 `/session list`
                # 会看到「现在」标记消失了，而没有任何一句话解释它去哪了。
                if cur is not None and cur.id == conv.id:
                    fresh = log.reopen(channel, key)
                    self.switch_conversation()
                    self._session_reset = True
                    self._say(
                        f"已归档「{name}」。它原来正被这里指着，"
                        f"所以这里先开了一条新的（「{fresh.title or '(未命名)'}」）。"
                        "要看它 /session list all，再 unarchive <序号> 放回来。"
                    )
                    return
                self._say(
                    f"已归档「{name}」—— 流水一句没删。"
                    "要看它 /session list all，再 unarchive <序号> 放回来。"
                )
                return
            if not conv.archived_at:
                self._say(f"「{name}」本来就没归档。")
                return
            log.unarchive(conv.id)
            self._say(f"已把「{name}」放回列表。")
            return

        self._usage(
            "/session [list [all]|new [标题]|use <序号>|rename <标题>"
            "|archive <序号>|unarchive <序号>]"
        )

    def forget_references(self) -> None:
        """丢掉「刚才那句话」的指代状态。切会话/开新会话时必须调。

        不清的后果是**静默错答**：新会话第一句说「第二个」，而
        ``_last_items`` 还是上一条线的 —— 它不会报错，只会答错人。

        **公开名**而不是 ``_forget_references``（V1.244）：Web 的会话写口
        （``web/endpoints_sessions_write.py``）换完绑定也要清一次，跨模块
        伸手进私有名要不得。
        """
        self._last_items = []
        self._named_items = []
        self._pending = None
        self._plan = []
        self._last_plan_confirm = ()
        self._mode = MODE_BUILD
        # **盘上那条线的状态不动**（v43）：状态属于**会话**，不属于位置。
        # 从前这里还 `_drop_state()` —— 那是位置口径留下的动作，后果是
        # 「切走再切回来，等你回答的那句话已经没了」，而这恰恰是跨端
        # 续聊要的东西。丢掉的是**内存里**「刚才那句」的指代，仅此而已。
        #
        # `_state_loaded` 复位：下一个位置（或下一次进入）要重新读盘，
        # 否则刚切到的那条线读的是上一条线的「已读过」状态。
        self._state_loaded = False

    def switch_conversation(self) -> str:
        """换到「这个位置现在指着的那条线」：清本地的指代，接上它的状态。

        返回那条线**正在等回答的那句话**（没有就空串）—— 调用方把它说出来，
        用户才知道「这条线刚才停在半路」。

        为什么必须是「清 + 接」一步：只清，等于把切换当成放弃（切回来接不上）；
        只接，会把上一条线的「等谁回答」带到新线上（**静默错答**，V1.243 记的
        那个坑）。所以顺序是先清、再从盘上读。
        """
        self.forget_references()
        self.restore_state()
        self.restore_plan()
        pending = self._pending
        return pending.text if pending is not None else ""

    # -- 待答状态的落盘（V1.246 / §〇.10.10）--------------------------------- #
    def _state_store(self):
        """待答状态存储。**每次现取**，理由同 :meth:`_plan_store`。"""
        from ..services.repl_state import ReplStateStore

        return ReplStateStore(self.app.conn)

    def _state_key(self, *, create: bool = False) -> str:
        """这条消息属于哪条**会话**（会话 id，v43 起作键）。

        三步：位置（通道 + 位置键）→ 绑定表 → 会话 id。

        ``create`` 决定「位置还没有绑定时要不要顺手建一条」：

        * 读（`restore_state`）与「清空状态」都**不建** —— 不建就不会出现
          「刚打开就有一条（未命名）会话」这种脏行：说一句话才会真有会话，
          那是 `_note` 的活；
        * 只有在**有东西要记**（在等的追问 / 指代）时才建，因为第一句话就
          可能以一句追问收尾 —— 那条状态必须当场落盘，否则重启即丢。

        四种情况返回空串 = **不存不读**：终端（没有 ``channel_ctx``，进程
        活着就是会话活着）、没有会话账本的 App（老测试）、位置还没绑定、
        解析失败 —— 最后一种的失败方向是「不写」，因为写错行比不写更贵。
        """
        ctx = self.channel_ctx
        if ctx is None or ctx.channel == CHANNEL_TERMINAL:
            return ""
        log = getattr(self.app, "conversations", None)
        if log is None:
            return ""
        channel, key = self._session_where()
        try:
            with self.app.lock:
                if create:
                    return log.open(channel, key).id
                bound = log.by_key(channel, key)
                return bound.id if bound is not None else ""
        except Exception:  # noqa: BLE001 - 解析不出会话就不落盘
            return ""

    def restore_state(self) -> bool:
        """从盘上读回「这条线在等什么」。**只读一次**，有得恢复返回 True。

        三条纪律：

        1. **终端不存不读**（没有会话账本位置）—— 终端进程活着就是会话活着，
           退出即结束，没有「重启后接着答」这件事可说；
        2. **内存里已有的不覆盖**：常驻 Repl 手里是更新的事实，回读只会把
           用户刚说的话冲掉；
        3. **读不到、读坏了都当没有**，不抛 —— 「没在等什么」是正常状态。
        """
        if self._state_loaded:
            return False
        self._state_loaded = True
        key = self._state_key()
        if not key:
            return False
        try:
            saved = self._state_store().load(key)
        except Exception:  # noqa: BLE001 - 读不回状态不该拦住说话
            return False
        if saved is None:
            return False
        restored = False
        if saved.pending_text and self._pending is None:
            # `role_guesses` 刻意留空：它只用于**生成那句追问的选项**，
            # 而追问已经问出去了；答案靠 `_match_role` 现查（存下来反而
            # 会给出一个已改名的旧选项）。
            self._pending = _Pending(saved.pending_text, saved.pending_kind, ())
            restored = True
        if saved.last_items and not self._last_items:
            self._last_items = list(saved.last_items)
            restored = True
        if saved.named_items and not self._named_items:
            self._named_items = list(saved.named_items)
            restored = True
        return restored

    def _persist_state(self) -> None:
        """把待答状态写盘。**静默失败**，理由同 :meth:`_persist_plan`。

        不是每次都建会话（见 :meth:`_state_key` 的 ``create``）：有东西要记
        才建；空状态只在**这条线已经存在**时才写 —— 那一笔是在清旧值
        （刚答完那句追问，盘上不该还留着它），而不是在造一条空会话。
        """
        pending = self._pending
        key = self._state_key(
            create=(
                pending is not None
                or bool(self._last_items)
                or bool(self._named_items)
            )
        )
        if not key:
            return
        try:
            # **持进程级锁**（理由见 :meth:`_persist_plan`）：这一句在每条
            # 消息之后都会跑，正是最容易与别人交错的那个 commit。
            with self.app.lock:
                self._state_store().save(
                    key,
                    pending_text=pending.text if pending is not None else "",
                    pending_kind=pending.kind if pending is not None else "",
                    last_items=tuple(self._last_items),
                    named_items=tuple(self._named_items),
                )
        except Exception as exc:  # noqa: BLE001 - 存不上退化成「本进程内有效」
            log.warning("【_persist_state】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass

    def _cmd_new(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/new")
            return
        role_name, desc = args[0], " ".join(args[1:])
        if desc.startswith("|"):
            desc = desc[1:].strip()
        if not desc:
            self._say("描述不能为空：/new <角色> | <描述>")
            return
        self._create(desc, "action", [role_name], dedupe=False)

    def _create_delegation(
        self, raw_project: str, role_name: str, requirement: str
    ):
        """委派事务的**唯一**创建入口。命令与自然语言都走它。

        ## 为什么不写两份

        白名单闸门、脉络归属、``delegate_chat_id`` / ``delegate_requested_by``
        的来源——每一条都是**安全或闭环**的一部分。抄第二份就等于给其中
        一条漏掉的路径开了个口子。所以 :meth:`_cmd_delegate` 与自然语言那条
        都在这里汇合。

        返回 **4 元组** ``(task, err, role, by_default)``：成功时后两项有值，
        失败时前两项有值。**四个位置在两条路上都要填** —— 少填一个，
        走那条路的调用方就会在解包时炸，而那恰恰是最该被测的错误路径
        （实测：「白名单外的项目被拒」那条测试就是这么红的）。

        **不抛异常** —— 调用点是「说一句话」，抛异常会变成一句没人懂的栈。
        """
        from ..services.delegate import check_project_allowed
        from ..services.opencode_projects import authorized_names

        caps = self.app.chat.capabilities
        policy = self.app.config.delegate_policy()
        try:
            project = check_project_allowed(
                policy, raw_project,
                # 只列**已授权**的项目名：列未授权的会让人去试、然后撞闸门，
                # 而撞闸门的感觉是「这功能坏了」。
                known_names=authorized_names(policy.projects),
                # 项目**名**也认 —— 译出来的路径照常过白名单，准入权不变
                # （见 services/delegate.py 里 aliases 的说明）。
                aliases=tuple(zip(
                    caps.labels() if caps else (),
                    caps.projects if caps else (),
                )),
            )
        except FreeAgentError as exc:
            return None, str(exc), None, False

        role = self._match_role(role_name)
        if role is None:
            # 自然语言那句「没说归属哪条脉络」不该逼用户去 /role-add ——
            # 有第一条就用它，并在回话里说清用了哪条。
            existing = self.app.roles.list_roles()
            if role_name and len(existing) > 1:
                return None, (
                    f"「{role_name}」不是现有脉络。你有：" +
                    "、".join(r.name for r in existing)
                ), None, False
            if not existing:
                return None, (
                    "还没有任何脉络，委派需要归属到一条 —— 先 /role-add 建一个。"
                ), None, False
            role = existing[0]
            chosen_by_default = True
        else:
            chosen_by_default = False

        task = self.app.tasks.create(
            requirement,
            [role.id],
            kind=TaskKind.ACTION,
            intent=f"在 {project} 里完成：{requirement}",
            project_path=str(project),
            origin=ORIGIN_SELF,
            # 从**能推送的**通道发起的，才记下是哪个会话 —— 执行器靠它把结果
            # 推回去，闭环才合得上。
            #
            # ⚠️ ``channel_ctx`` 存在**不等于**有地方可推（设计文档 11.11.2）。
            # WEB 是请求-响应通道，它的 ``chat_id`` 是个常量 ``"web"`` 而不是
            # 会话 ID —— 写进这个语义为「往哪儿发消息」的列，就是**在库里存了
            # 一条假地址**。执行器那侧会拿着它去发消息，症状是打出一条指向
            # 错误方向的「缺少 FEISHU_APP_ID」（实测，2026-10-09）。
            #
            # 所以判据是**通道能不能推**，而不是**有没有 channel_ctx**。
            # 终端（``None``）与 WEB 都落 ``None``：结果只进产物链，
            # 由各自的前端拉取 —— 那是它们的正确送达方式，不是降级。
            delegate_chat_id=(
                self.channel_ctx.chat_id
                if self.channel_ctx
                and self.channel_ctx.channel in PUSH_CHANNELS
                else None
            ),
            # 「谁发起的」—— 与上面那个「发到哪」取自**同一个** channel_ctx，
            # 所以两者天然一致：不会出现「A 发起的、
            # 结果却推给 B 的会话」。终端发起时 channel_ctx 是 None。
            #
            # 刻意**不**跟着上面那条一起收窄：那是「往哪儿推」（推送能力），
            # 这是「谁发起的」（身份，11.9.7 的「只有发起人能批」要用）。
            # WEB 侧的 ``sender_open_id`` 是空串，于是落库仍是 ``None`` ——
            # 结果相同，但**理由不同**，写下来免得将来有人以为这里漏了。
            delegate_requested_by=(
                (self.channel_ctx.sender_open_id or None)
                if self.channel_ctx else None
            ),
        )
        return task, None, role, chosen_by_default

    def _cmd_delegate(self, args: list[str]) -> None:
        """建一条**委派**事务：交给 opencode 在指定项目里完成。

        刻意放在终端而不是界面上。委派链路的终点是本地代码执行，
        所以「谁能创建委派」必须是显式动作，而不是表单里的一个字段。
        """
        from ..services.delegate import check_project_allowed
        from ..services.opencode_projects import authorized_names

        raw_project, role_name, requirement = parse_delegate_args(args)
        if not raw_project or not role_name or not requirement:
            self._usage("/delegate")
            self._say(
                "格式：/delegate <项目名或绝对路径> | <角色> | <需求>\n"
                "例：  /delegate myapp | 工作项目A | 加个邮箱登录\n"
                "（`|` 只是分隔符，敲不敲都行；也可用空格分隔）\n"
                "项目名指你在设置里授权过的那些（" +
                "、".join(self.app.chat.capabilities.labels()
                          if self.app.chat.capabilities else ()) + "）"
            )
            return

        task, err, role, by_default = self._create_delegation(
            raw_project, role_name, requirement
        )
        if err:
            self._say(f"[拒绝] {err}")
            return

        self._say(f"已建委派事务 {task.id[:8]}")
        self._say(f"  项目：{task.project_path}")
        self._say(f"  脉络：{role.name}" + ("（你没指定，用的第一条）" if by_default else ""))
        self._say("")
        self._say("它现在是「待办」，执行器不会碰它。")
        # ⑩ 委派隐私的正面声明（重写版附录 B·10）：委派**不隔离** —— 真跑时
        # 会在该项目里以你的执行器配置运行（默认 ``plugins=inherit``，加载你配的
        # 插件 / MCP / 技能，它们在项目里跑会读到项目内容）。这句话必须放在
        # 「确认要派的话」之前：用户是在看到它之后才决定要不要 /start 的。
        self._say("  ⚠️ 委派不隔离：真跑时会在该项目里以你的执行器配置运行"
                  "（默认加载你配的插件 / MCP / 技能）。只把可信项目交给它。")
        self._say(f"确认要派的话：/start {task.id[:8]}")
        self._say("然后另开一个终端跑：python -m freeagent.delegate --dry-run")
        # 让通道层（飞书）能发一张动作卡：否则用户看到「确认要派的话：
        # /start ab12」却还得**手打这条命令**—— 而 11.9.8 说的「点一下即可」
        # 就没兑现。终端不读这个字段，所以这里设了也无副作用。
        # 三元组 (id, title, state_label)：V1.61 起桥接用第三项做卡上
        # 「当前状态」文案，today 卡传事务实际状态，委派卡传这句。
        self._last_task_action = (task.id, task.title, "待办（执行器不会碰它）")

    def _card_task(self, task) -> None:
        """把这**一条**事务记成本轮「动作卡」的挂载点（飞书 bridge 读，终端不读）。

        为什么要有它（V1.208）：动作卡原来只在 ``/today`` 与 ``/task`` 后面出现，
        可「只讲一条事务」的命令远不止这两条 —— 看完 ``/brief`` 想开工、
        记完 ``/note`` 想收尾，都还得出入手打 ``/start <id>``。**凡是这一轮
        只讲这一条的命令，都该顺手把三个按钮挂上。**

        只挂**未结束**的事务：DONE / DROPPED 上「开始做 / 做完啦 / 等会再做」
        三个按钮全都没有意义，发了就是噪音（与 ``/task`` 的口径一致）。

        读不出来 / 已结束就**静默不设**：这是省一次交互的附加物，缺了它命令
        本身照样成立，不该反过来把命令带崩。
        """
        if task is None or not getattr(task, "is_open", False):
            return
        self._last_task_action = (
            task.id, task.title, STATE_LABELS[task.state],
        )

    def _cmd_task(self, args: list[str]) -> None:
        if not args:
            self._usage("/task")
            return
        view = self.app.restore.open_task(self._resolve_id(args[0]))
        self._say(render.render_task(view, self._names()))
        # V1.66：飞书点开单条事务，带它自己的动作卡（同 today 卡，见 11.23）。
        # 只对**未结束**的事务发：DONE / DROPPED 的按钮（start/done/pause）没有
        # 意义，发了就是噪音。open_task 可能 mark_resumed（改了状态），
        # 所以用返回的 view.task（最新那条）。
        self._card_task(view.task)

    # ---- 状态与调度 ---- #
    def _cmd_start(self, args: list[str]) -> None:
        self._transition(args, "/start", lambda tid: self.app.tasks.start(tid))

    def _cmd_pause(self, args: list[str]) -> None:
        self._transition(args, "/pause", lambda tid: self.app.tasks.pause(tid))

    def _cmd_done(self, args: list[str]) -> None:
        self._transition(args, "/done", lambda tid: self.app.tasks.complete(tid))

    def _cmd_drop(self, args: list[str]) -> None:
        self._transition(args, "/drop", lambda tid: self.app.tasks.drop(tid))

    def _transition(
        self, args: list[str], cmd: str, action: Callable[[str], object]
    ) -> None:
        if not args:
            self._usage(cmd)
            return
        task = action(self._resolve_id(args[0]))  # type: ignore[arg-type]
        self._say(f"{task.title} → {task.state.label}")  # type: ignore[attr-defined]

    def _cmd_kind(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/kind")
            return
        task_id = self._resolve_id(args[0])
        key = args[1].lower()
        kind = KIND_ALIASES.get(key) or KIND_ALIASES.get(args[1])
        if kind is None:
            raise FreeAgentError("形状只能是 action/wait/reminder（或 动作/等候/提醒）")
        waiting = None
        if kind is TaskKind.WAIT:
            target_tokens, contact_name = _split_relation(args[2:])
            target = " ".join(target_tokens).strip()
            if not target:
                current = self.app.tasks.get(task_id)
                if current.waiting_on is None:
                    raise FreeAgentError(
                        "改成等候类要说在等什么：/kind <id> wait 客户回复"
                    )
                # 保留原有的 contact_id：只是换形状，不该把人挂掉。
                target = current.waiting_on.who_or_what
                contact_id = current.waiting_on.contact_id
            else:
                contact_id = (
                    self.app.promise.contact(contact_name).id if contact_name else None
                )
            waiting = WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=target,
                since=self.app.clock.now(),
                contact_id=contact_id,
            )
        task = self.app.tasks.set_kind(task_id, kind, waiting_on=waiting)
        self._say(f"{task.title} → {task.kind.label}｜{task.state.label}")

    def _cmd_wait(self, args: list[str]) -> None:
        """``/wait <id> <等谁> [关系=名字]``。

        ``关系=`` 是可选的（11.19）：给了就把这条等候**挂到关系对象上**，
        于是「我跟张总之间有几笔在等的事」能聚合出来（20.1.5 说的正是
        这件事）。不给也能记 —— 记一句「在等对方回话」不该先被要求
        建一个人。
        """
        if len(args) < 2:
            self._usage("/wait")
            return
        target_tokens, contact_name = _split_relation(args[1:])
        target = " ".join(target_tokens).strip()
        if not target:
            raise FreeAgentError(
                "要说在等什么：/wait <id> <等谁>  [关系=名字]"
            )
        contact_id = None
        if contact_name:
            contact_id = self.app.promise.contact(contact_name).id
        task = self.app.tasks.block(
            self._resolve_id(args[0]),
            WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=target,
                since=self.app.clock.now(),
                contact_id=contact_id,
            ),
            reason="放一放",
        )
        tail = f"，已挂到关系对象「{contact_name}」" if contact_name else ""
        self._say(
            f"已放一放：{task.title}（等 {task.waiting_on.who_or_what}{tail}）"  # type: ignore[union-attr]
        )

    def _cmd_followup(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/followup")
            return
        task_id = self._resolve_id(args[0])
        raw = " ".join(args[1:])
        if raw == "off":
            task = self.app.tasks.set_followup(task_id, None)
            self._say(f"{task.title}：已取消跟进时间")
            self._card_task(task)
            return
        moment = self._parse_moment(raw)
        task = self.app.tasks.set_followup(task_id, moment)
        self._say(f"{task.title}：{moment:%Y-%m-%d %H:%M} 该跟进")
        self._card_task(task)

    def _parse_moment(self, raw: str) -> datetime:
        """把「明天下午三点」「3天后」这类文本解析成时刻。"""
        today = self.app.clock.today()
        day = parse.parse_date_expr(raw, today)
        clock_time = parse.parse_time_expr(raw, day or today)
        if clock_time is not None:
            return clock_time if day is None else clock_time.replace(
                year=day.year, month=day.month, day=day.day
            )
        if day is not None:
            return datetime.combine(day, time(9, 0))
        raise FreeAgentError(f"看不懂的时间：{raw}")

    def _cmd_move(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/move")
            return
        task_id = self._resolve_id(args[0])
        role = self._require_role(" ".join(args[1:]))
        task = self.app.tasks.move_to_role(task_id, role.id)
        self._say(f"{task.title} 现在只属于「{role.name}」")

    def _cmd_unrole(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/unrole")
            return
        task_id = self._resolve_id(args[0])
        role = self._require_role(" ".join(args[1:]))
        task = self.app.tasks.remove_role(task_id, role.id)
        names = "、".join(self._names().get(r, "?") for r in task.role_ids)
        self._say(f"{task.title} 现在的角色：{names}")

    def _cmd_dod(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/dod")
            return
        task_id = self._resolve_id(args[0])
        dod = " ".join(args[1:])
        task = self.app.tasks.set_definition_of_done(
            task_id, None if dod == "off" else dod
        )
        self._say(f"{task.title} 的完成标准：{task.definition_of_done or '（清空）'}")

    def _cmd_pin(self, args: list[str]) -> None:
        if not args:
            self._usage("/today-pin")
            return
        task_id = self._resolve_id(args[0])
        if len(args) == 1:
            today = self.app.clock.today()
            task = self.app.tasks.schedule(task_id, today)
            self._say(f"{task.title} 已排到 {today}")
            return
        if args[1] in ("off", "none", "-"):
            task = self.app.tasks.unschedule(task_id)
            self._say(f"{task.title} 已移出排期（状态仍为 {task.state.label}）")
            return
        day = self._parse_day(" ".join(args[1:]))
        task = self.app.tasks.schedule(task_id, day)
        self._say(f"{task.title} 已排到 {day}")

    def _parse_day(self, raw: str) -> date:
        day = parse.parse_date_expr(raw, self.app.clock.today())
        if day is not None:
            return day
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise FreeAgentError(f"看不懂的日期：{raw}") from exc

    def _cmd_note(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/note")
            return
        task = self.app.tasks.note(self._resolve_id(args[0]), " ".join(args[1:]))
        self._say(f"已记：{task.title}")
        self._card_task(task)

    # ---- 记忆（设计文档 3.7）---- #
    def _cmd_remember(self, args: list[str]) -> None:
        """``/remember <内容>`` —— 记一条全局偏好。

        刻意是 ``/memory add 偏好`` 的**快捷方式**而不是第二套实现：
        两者都调同一个 :meth:`MemoryService.add`（12.1.1 一份能力一份实现）。
        """
        if not args:
            self._usage("/remember")
            return
        entry = self.app.memory.add(" ".join(args), kind="偏好", source_ref="user")
        self._say(f"记住了（偏好）：{entry.content}")

    # ---- 服务对象（设计文档 3.4 / 〇.10.46，V1.289）---- #
    def _cmd_subject(self, args: list[str]) -> None:
        """``/subject`` —— 现在服务的是谁、这台机器上还有谁、怎么切。

        只报告，不切换。切换换的是**库**：进程里的连接、已装配的服务、
        缓存都指在旧库上，在这里改个内存变量只会得到「界面说换了、数据还是
        老库」——那是最坏的一种假象，比不支持切换坏得多。所以这里给的是
        **操作路径**（设环境变量 + 重启），不是假装能切。
        """
        if args and args[0] == "archive":
            return self._cmd_subject_archive(args[1:])
        # 库路径以**正在用的连接**为准，不以环境变量为准：真跑着的这份数据
        # 在哪个文件上，才是用户问这个问题时想知道的事。
        from ..services.reset import db_path_of  # 局部导入：只这条命令用

        try:
            current_db = db_path_of(self.app.conn)
        except Exception as exc:  # noqa: BLE001 - 拿不到就当未知，不编一个路径出来
            log.warning("【_cmd_subject】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            current_db = None
        home = current_db.parent if current_db is not None else None
        name = subject.current()
        self._say(f"当前对象：{name}")
        if current_db is not None:
            self._say(f"数据文件：{current_db}")
        known: tuple[str, ...] = ()
        if home is not None:
            try:
                known = subject.list_subjects(home)
            except OSError as exc:
                log.warning("【_cmd_subject】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                known = ()
        others = [k for k in known if k != name]
        if others:
            self._say("这台机器上还有：" + "、".join(others))
        elif known:
            self._say("这台机器上只服务过这一个对象。")
        else:
            # 库不在「默认对象」的位置上（例如 --db 指到别处），说不出还有谁
            self._say("这台机器上没有别的对象目录。")
        self._say("")
        self._say("切换：设环境变量 STEWARD_SUBJECT=<名字> 后重启，不设 = 默认对象。")
        self._say("新对象从空库开始，旧账仍在原库 —— 切回去就看得见，没有删。")
        self._say("归档不再用的对象：/subject archive <名字>（先看一眼后果再加 confirm）。")

    def _cmd_subject_archive(self, args: list[str]) -> None:
        """``/subject archive <名字> [confirm]`` —— 把旧对象的库挪进 ``archive/``。

        《秘书成长演进路线》3.4 列的三件事里，「隔离」V1.288 做了、「切换」V1.289
        给了操作路径，**「重置」一直缺**：``subject.archive_path`` 写完就没人调
        过，是个悬空能力。这一刀把它接上。

        三条边界，每条都踩在「不可逆」上：

        - **不能归档当前对象**：进程正连着那份库（Windows 上还开着文件句柄），
          强挪会得到「界面正常、写入全丢」这种最坏的结果。要归档就先切走。
        - **归档不是删除**：挪到 ``<home>/archive/<对象>-<时间戳>.db``，文件还在，
          想回头挖老账时它就在那儿。真正删档该是文件管理器里的事，不该由一条
          聊天命令代劳。
        - **不带 ``confirm`` 只摆后果**：说清哪个文件会挪到哪儿、清单会少谁、
          旧账没删。挪一个库是「一次操作的不可逆」，只摆不做的成本几乎为零。
        """
        if not args:
            self._usage("/subject")
            return
        raw = args[0]
        confirm = len(args) > 1 and args[1] == "confirm"
        try:
            name = subject.normalize(raw)
        except ValueError as exc:
            raise FreeAgentError(str(exc)) from exc

        from ..services.reset import db_path_of  # 局部导入：同 `/subject`

        try:
            current_db = db_path_of(self.app.conn)
        except Exception as exc:  # noqa: BLE001 - 拿不到库就不敢动文件
            raise FreeAgentError(f"读不出当前数据文件，先不动：{exc}") from exc
        home = current_db.parent
        live = subject.current()
        if name == live:
            raise FreeAgentError(
                f"「{name}」正是现在服务着的对象，进程还开着它的库 —— 先切走"
                "（设 STEWARD_SUBJECT 后重启）再归档它"
            )
        known = subject.list_subjects(home)
        if name not in known:
            listed = "、".join(known) if known else "（没有）"
            raise FreeAgentError(
                f"这台机器上没有叫「{name}」的对象库 —— 现有：{listed}"
            )
        src = subject.db_path(home, name)
        stamp = self.app.clock.now().strftime("%Y%m%d-%H%M%S")
        dest = subject.archive_path(home, name, stamp)
        if not confirm:
            self._say(
                f"会把 {src} 挪到 {dest}；之后本机对象清单里没有「{name}」了"
                "（现在还有：" + "、".join(known) + "）"
            )
            self._say(
                "文件不删，只是挪走 —— 想再让这个对象上岗，把它挪回去即可。"
                "确认就再敲一遍并在末尾加 confirm。"
            )
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        final = dest
        seq = 2
        while final.exists():  # 同一分钟内归档两次：加序不覆盖
            final = dest.with_name(f"{dest.stem}-{seq}{dest.suffix}")
            seq += 1
        src.rename(final)
        self._say(f"已归档「{name}」：{final}")
        self._say("旧账还在那个文件里，没有删；要恢复就把它挪回原位置。")

    def _cmd_context(self, args: list[str]) -> None:
        """``/context`` —— 这一轮到底送了什么进模型（V1.293）。

        回答的是真机上最常见的那句疑问：「它怎么没接住我上一句」。V1.282 把
        裁剪记进了 ``【上下文】`` 日志，但用户看不到日志，于是只能猜 —— 是模型
        不行，还是那句话压根没送进去。

        三条口径：**同一次组装**（走 :meth:`_context_snapshot`，不另拼一份
        给人看的版本 —— 两份渲染一漂，看到的就是假的）、**先说裁了什么再说
        全文**（裁剪才是解释「没接住」的那条线索）、**原样输出**（这里不走
        ``_say`` 之外的加工，看到什么就是模型收到什么）。
        """
        if args:
            self._usage("/context")
            return
        snapshot = self._context_snapshot()
        digest = context_digest(snapshot)
        if not digest:
            self._say(
                "这一轮不送上下文 —— 这条线还没有对话流水，或账本没启用。"
                "（上下文只改善「听懂」，不影响记账。）"
            )
            return
        self._say(digest)
        self._say("")
        self._say(render_context(snapshot))
        self._say("")
        self._say(
            "以上是这一轮真会送进模型的文字（同一份组装）。"
            "裁剪只说明句子没带上，不说明模型用不好 —— 两件事分开看。"
        )

    def _cmd_memory(self, args: list[str]) -> None:
        """``/memory`` 命令族。子命令：list / add / add-role / search / stats /
        review / edit / del。

        与 ``/remember`` 共用同一个 :class:`MemoryService` —— 这里只做参数解析
        与呈现，不重复任何写入逻辑。
        """
        sub = args[0] if args else "list"
        rest = args[1:]

        if sub == "list":
            return self._memory_list(rest)
        if sub == "add":
            return self._memory_add(rest)
        if sub == "add-role":
            return self._memory_add_role(rest)
        if sub == "search":
            return self._memory_search(rest)
        if sub == "stats":
            return self._memory_stats(rest)
        if sub == "review":
            return self._memory_review(rest)
        if sub == "edit":
            return self._memory_edit(rest)
        if sub == "del":
            return self._memory_del(rest)
        if sub == "merge":
            return self._memory_merge(rest)
        self._usage("/memory")

    def _memory_list(self, args: list[str]) -> None:
        scope = None
        if args:
            want = args[0]
            if want == "global":
                scope = GLOBAL_SCOPE
            else:
                role = self.app.roles.get_by_name(want)
                scope = role_scope(role.id)
        entries = self.app.memory.list_all(scope=scope)
        if not entries:
            # 空也要明说 —— 与 /week 空分区同一条纪律。
            self._say("还没记过任何东西。用 /remember <内容> 记一条。")
            return
        self._say(f"记过 {len(entries)} 条：")
        for e in entries:
            self._say(f"  [{e.kind}·{self._memory_scope_name(e.scope)}] {e.content}"
                      f"  ({e.id[:8]})")

    def _memory_add(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/memory")
            return
        kind = args[0]
        entry = self.app.memory.add(
            " ".join(args[1:]), kind=kind, source_ref="user"
        )
        self._say(f"记住了（{entry.kind}）：{entry.content}")

    def _memory_add_role(self, args: list[str]) -> None:
        if len(args) < 3:
            self._usage("/memory")
            return
        role = self.app.roles.get_by_name(args[0])
        entry = self.app.memory.add(
            " ".join(args[2:]),
            kind=args[1],
            scope=role_scope(role.id),
            source_ref="user",
        )
        self._say(f"记住了（{role.name}·{entry.kind}）：{entry.content}")

    def _memory_search(self, args: list[str]) -> None:
        if not args:
            self._usage("/memory")
            return
        result = self.app.memory.retrieve(" ".join(args), consumer="/memory search")
        # 来源说明**永远**打出来（含空结果）—— 与知识检索同一条：不只列结果。
        self._say(f"检索：{result.describe_sources()}")
        for h in result.hits:
            e = h.entry
            self._say(f"  [{e.kind}·{self._memory_scope_name(e.scope)}] {e.content}"
                      f"  （{h.via_label}）")
        # 在线腿（V1.105）：本地关键词空手、且用户配了端点时才有话要说。
        # **单列一块**，不与上面的本地条目混排 —— 两类证据可信度不同。
        online = render.render_online_leg(result.online)
        if online:
            self._say(online)

    def _memory_stats(self, args: list[str]) -> None:
        """``/memory stats [天数]`` —— 记忆的**使用留痕**（V1.98 / 3.7）。

        回答的是「哪条记忆好久没用过了」：记过什么由 ``/memory list`` 说，
        用过什么只有留痕知道。没有留痕就没有框架凝练的原料 ——
        V1.96 的教训：没有计数的规律不可反驳。

        **不自动建议删除**：计数 0 只说明这段没人用，不说明它错了
        （3.7.5 的不自动 consolidation 在这里同样成立）。删不删是人决定。
        """
        days = DEFAULT_USAGE_DAYS
        if args:
            raw = args[0]
            if not raw.isdigit() or int(raw) <= 0:
                raise FreeAgentError(
                    f"天数要写正整数（比如 /memory stats 30），收到 {raw!r}"
                )
            days = int(raw)
        report = self.app.memory.usage_report(days=days)
        if not report.rows:
            self._say("还没记过任何记忆 —— 用 /remember 或 /memory add 记一条。")
            return
        head = f"记忆留痕（近 {report.days} 天）：检索 {report.retrievals} 次 · 注入 {report.injections} 次"
        if report.last_event_at is not None:
            head += f" · 最近一次 {report.last_event_at.strftime('%m-%d %H:%M')}"
        self._say(head)
        if report.degraded_reason:
            # 「读不到」与「没有」必须能区分 —— 否则 0 次会被当成真相。
            self._say(f"（{report.degraded_reason}，下面的计数不可信）")
        used, stale = report.used, report.stale
        # 清单有上限（V1.297）：记忆上百条时，一屏到底的输出没人读得完，
        # 而「读不完」的结果就是把整段滑过去 —— 连上面那行摘要一起被滑掉。
        # 只裁**显示**，不裁数据：超出的报数并给出处。
        if used:
            self._say(f"用过的（{len(used)} 条）：")
            for row in used[:STATS_LIST_CAP]:
                self._say(
                    f"  [{row.entry.kind}·{self._memory_scope_name(row.entry.scope)}]"
                    f" {row.entry.content} —— 检索 {row.retrievals} ·"
                    f" 注入 {row.injections} · 最近"
                    f" {row.last_event_at.strftime('%m-%d') if row.last_event_at else '—'}"
                )
            if len(used) > STATS_LIST_CAP:
                self._say(
                    f"  …还有 {len(used) - STATS_LIST_CAP} 条用过的，按使用次数排在后面"
                    "（/memory list 看全部）"
                )
        if stale:
            self._say(f"近 {report.days} 天没用过的（{len(stale)} 条）：")
            for row in stale[:STATS_LIST_CAP]:
                when = (
                    f"上次 {row.last_event_at.strftime('%m-%d')}"
                    if row.last_event_at else "从未被检索或注入"
                )
                self._say(
                    f"  [{row.entry.kind}·{self._memory_scope_name(row.entry.scope)}]"
                    f" {row.entry.content} —— {when}"
                )
            if len(stale) > STATS_LIST_CAP:
                self._say(
                    f"  …还有 {len(stale) - STATS_LIST_CAP} 条同样久没用过"
                    "（/memory list 看全部）"
                )
        if not used:
            self._say(
                "（这段时间里没有任何记忆被检索或注入过 —— 要么没在用 /memory search"
                " 与 /ask，要么注入口没带上它。）"
            )
        # 在线腿开关放在最后：它是「我到底开了什么」的交代，不是这次统计的
        # 一部分。开着就说发往哪；关着就说关着 —— 否则人会以为「本地搜不到
        # 就是真没有」，而它默认是不开的。
        self._say(self._online_leg_status())

    def _online_leg_status(self) -> str:
        """在线腿现在是开是关（V1.105 / 3.7.9）。

        放在 ``/memory stats`` 里而不是检索输出里：检索时没开就说一句
        「未启用」是噪声（每搜一次一次），而这个地方本来就是「记账与诊断」
        —— 人会来这里查「我到底开了什么」。
        """
        from ..services.online_leg import ONLINE_URL_ENV, OnlineSearchConfig

        cfg = OnlineSearchConfig.from_env()
        if not cfg.enabled:
            return (
                "在线检索：未启用（默认关闭 —— 本仓默认不联网）。"
                f"要开就配 {ONLINE_URL_ENV}，见使用说明书。"
            )
        if cfg.error:
            return f"在线检索：配置有问题 —— {cfg.error}"
        return (
            f"在线检索：已启用，本地关键词空手时发往 {cfg.host}"
            "（查询原文会离开本机）"
        )

    def _memory_review(self, args: list[str]) -> None:
        """``/memory review [天数]`` / ``/memory review confirm <id>...``
        （V1.100 / 3.7.8）。

        回答的是「该整理了吗」：core 要小才有效，而记下来的东西只变多。
        V1.98 的留痕让「好久没用」成为事实，但**事实不产生动作** ——
        没有人会主动翻 ``/memory stats``，所以候选要自己找上门。

        候选两条口径：**好久没动静**（窗口内没被检索/注入/确认过，连写下
        来都超窗）与**内容相近**（bigram Jaccard ≥ 0.5 的对子 —— 只说相近，
        不说冲突：可能记重了，也可能一条改了另一条没改，分诊留给人）；
        V1.102 再加**只差一处**（首尾极像、中间岔开 —— 改口最可能长这样）。

        **只摆不动**：不自动删、不自动 consolidation（3.7.5 纪律在此原样
        成立）。动作只有两个且都由人发起：``/memory review confirm <id>``
        与既有的 ``/memory del``（一份能力一份实现，不另造删的口子）。
        V1.291 起每组相近 / 只差一处之后另给一行**干跑版** ``/memory merge``
        （见 ``_merge_hint``）：摆动作不等于做动作，敲下去仍一条不删。
        """
        if args and args[0] == "confirm":
            return self._memory_review_confirm(args[1:])
        days = DEFAULT_REVIEW_DAYS
        if args:
            raw = args[0]
            if not raw.isdigit() or int(raw) <= 0:
                raise FreeAgentError(
                    f"天数要写正整数（比如 /memory review 30），收到 {raw!r}"
                )
            days = int(raw)
        report = self.app.memory.review_candidates(days=days)
        if report.degraded_reason:
            # 读不出来 ≠ 没有候选。说清楚**哪一组**判断不了 —— 两组字面关系
            # 与留痕无关，照摆在下面（V1.102）；一句「判断不了」把它们也
            # 藏起来，等于故障时二次惩罚。
            self._say(
                f"（{report.degraded_reason}，判断不了哪些好久没动静；"
                "「内容相近」「只差一处」两组只看正文，不受影响）"
            )
        elif not report.candidates and not report.near_duplicates \
                and not report.minimal_pairs:
            # 空也要明说 —— 与 /week 空分区、/memory list 空库同一条纪律。
            if report.total == 0:
                self._say(
                    "还没记过任何记忆 —— 用 /remember 或 /memory add 记一条。"
                )
            else:
                self._say(
                    f"近 {report.days} 天没有待整理的候选 —— {report.total} 条"
                    "记忆在窗口内都有过动静（记下 / 检索 / 注入 / 确认）。"
                )
            return
        parts = []
        if report.candidates:
            parts.append(f"{len(report.candidates)} 条好久没动静")
        if report.near_duplicates:
            parts.append(f"{len(report.near_duplicates)} 组内容相近")
        if report.minimal_pairs:
            parts.append(f"{len(report.minimal_pairs)} 对只差一处")
        if not parts:
            # 走到这里只可能是降级分支（非降级的空集合在上面已早退）：
            # 原因已经在上一行说过了，再打一行「（共 N 条）」的空摘要
            # 只是噪音。
            return
        self._say(
            f"记忆 review（近 {report.days} 天）：{' · '.join(parts)}"
            f"（共 {report.total} 条）"
        )
        if report.candidates:
            self._say(f"好久没动静的（{len(report.candidates)} 条，最旧在前）：")
            for row in report.candidates:
                e = row.entry
                # 给**完整 id**：confirm 与 del 都按全 id 认（不搞前缀匹配，
                # 那是任务侧的另一套规矩）。摆出来就要能照着敲。
                self._say(
                    f"  [{e.kind}·{self._memory_scope_name(e.scope)}] {e.content}"
                    f"  ({e.id})\n"
                    f"    —— 最后一次动静"
                    f" {row.last_attention_at.strftime('%m-%d')}，"
                    f"{report.days} 天没被检索/注入/确认"
                    f"\n    —— 还留着：/memory review confirm {e.id}"
                )
        if report.near_duplicates:
            self._say(
                f"内容相近的（{len(report.near_duplicates)} 组）—— 相近不一定"
                "是冲突：可能记重了，也可能一条改了另一条没改："
            )
            for pair in report.near_duplicates:
                for e in (pair.left, pair.right):
                    self._say(
                        f"  [{e.kind}·{self._memory_scope_name(e.scope)}]"
                        f" {e.content}  ({e.id})"
                    )
                self._say(
                    f"    —— 相近度 {pair.similarity:.0%}（bigram 重合），"
                    "留哪条、怎么改，你定"
                )
                hint = self._merge_hint(pair.left, pair.right)
                if hint:
                    self._say(hint)
        if report.minimal_pairs:
            self._say(
                f"只差一处的（{len(report.minimal_pairs)} 对）—— 同一个框架、"
                "不同的取值，改口最可能长这样："
            )
            for pair in report.minimal_pairs:
                for e in (pair.left, pair.right):
                    self._say(
                        f"  [{e.kind}·{self._memory_scope_name(e.scope)}]"
                        f" {e.content}  ({e.id})"
                    )
                self._say(
                    f"    —— 只差{self._minimal_diff_label(pair)}，"
                    f"首尾重合 {pair.overlap:.0%}；哪条算数、要不要合，你定"
                )
                hint = self._merge_hint(pair.left, pair.right)
                if hint:
                    self._say(hint)
        self._say(
            "确认还留着：/memory review confirm <id>（可一次多条）"
            "；删掉：/memory del <id>；收拢：照上面那行合并命令敲一遍。"
            "候选只是摆出来 —— 绝不自动删。"
        )
        if report.near_duplicates or report.minimal_pairs:
            # 这一句是给「两条都要留」那种情况留的出口（V1.299）：下面两段
            # 的确认记录此前接不上，成对的两条都说「留着」也照样天天问。
            self._say(
                "成对的两条若都要留着：把它们的 id 一次都 confirm 掉，"
                "这一对就退一个窗口不再提（同一条纪律：窗口过后仍没动静还会回来）。"
            )

    def _merge_hint(self, left: Any, right: Any) -> str:
        """给一对相近记忆配一行**可以照着敲**的合并命令（V1.291）。

        为什么要配这一行：V1.290 做了 ``/memory merge``，但 review 屏上只有
        「留哪条、你定」—— 看得见问题、拿不到动作，中间隔着一长串 id 手抄。
        发现与处理之间每多一步手动搬运，实际处理率就掉一截。

        两个刻意的选择：

        - 摆的是**不带 confirm 的那一版**：它是只列后果的干跑，敲下去不会
          删任何东西。摆「带 confirm 的完整命令」等于把一个不可逆操作做成
          复制粘贴就能执行 —— 那正是 3.7.5 担心的「自动 consolidation」。
        - **保留项取较新的那条**（``updated_at`` 晚者）：用户后记的通常是他
          修正后的说法；当然仍要他看一眼 —— 这行只是草稿。
        - 类别或范围不同时**不给命令**，只说明为什么不能合（``merge`` 会拒），
          否则摆一条敲下去必然报错的命令，比不给更糟。
        """
        if left.kind != right.kind or left.scope != right.scope:
            return "    （两条的类别或归属不同，不能合并 —— 只能改或删其中一条）"
        keep, drop = (
            (left, right)
            if (left.updated_at or left.created_at)
            >= (right.updated_at or right.created_at)
            else (right, left)
        )
        return (
            f"    合并试算（不会删任何东西）："
            f"/memory merge {keep.id} {drop.id}\n"
            f"    确认就这么办，在末尾加 confirm"
        )

    def _memory_review_confirm(self, args: list[str]) -> None:
        """``/memory review confirm <id> [<id>...]`` —— 确认还留着。

        一次确认多条：队列的意义就是成批 triage，一条一条敲会把
        「整理一下」变成十轮操作。某条没找到时报错并点名那一条
        （前面的已经生效 —— 与其它批量操作同一条语义）。
        """
        if not args:
            self._usage("/memory")
            return
        for entry_id in args:
            entry = self.app.memory.confirm(entry_id)
            if entry is None:
                raise FreeAgentError(f"没找到这条记忆：{entry_id}")
            self._say(
                f"确认留着：{entry.content}"
                "（退出本轮候选；窗口过后仍没被用过，它还会再出现）"
            )
        if len(args) >= 2:
            # 一次性把这些都说成「留着」时，顺带交代对子的效果（V1.299）：
            # 它们之间若本来成对，那一对也不会再提 —— 否则用户只是看见
            # 某一段「凭空少了两条」，会怀疑是不是被删了。
            self._say(
                f"这 {len(args)} 条都记下了「还留着」；"
                "它们之间若本来是一对（内容相近 / 只差一处），那一对也不再提。"
            )
        self._review_receipt()

    def _review_receipt(self) -> None:
        """处理完一处之后报一句「还剩几处」（V1.301）。

        ``/memory review`` 是一个**清单式**的屏：摆出待整理的东西，人在上面
        逐条 triage。可这里此前没有收尾——确认了几条、合并了一对，屏一关就
        不知道进度了，只能再敲一遍 review 自己数。真实的整理之所以能推下去，
        靠的正是「又少了一条」这个反馈；没有它，清单看起来永远一样长。

        三条边界：

        * **只用同一份统计**（:meth:`MemoryService.review_candidates`）：
          另算一份就会与 review 屏的数字对不上，而对不上的数字比没有更糟。
        * **零候选说「清了」**：不说数字，因为「剩 0 处」听起来像还有事没办。
        * **算不出来不许拦动作**：确认 / 合并已经生效，回执只是附言；
          统计坏了就如实说判不了，绝不因此回滚或报错。
        """
        try:
            report = self.app.memory.review_candidates()
        except Exception as exc:  # noqa: BLE001 - 回执不为统计陪葬
            log.info("【记忆】剩余待整理数读不出来：%s", exc)
            self._say("（还剩几处这次判不了：统计读不出来。）")
            return
        if report.degraded_reason:
            self._say(f"（还剩几处这次判不了：{report.degraded_reason}）")
            return
        count = (
            len(report.candidates)
            + len(report.near_duplicates)
            + len(report.minimal_pairs)
        )
        if not count:
            self._say("记忆清单清了（这三组现在都空）。")
            return
        self._say(f"还剩 {count} 处待整理 —— /memory review 接着看。")

    @staticmethod
    def _minimal_diff_label(pair: MemoryMinimalPair) -> str:
        """「只差一处」那处差在哪：两边都有就写成对照，一边空就说多出什么。

        一边为空不是数据错误 —— 它正是「一条是另一条的延长 / 截短」那种
        常见形状（「回复先给结论」vs「回复先给结论，再给细节」），
        写成「↔」会读成「这里换了个说法」，反而不准。
        """
        if pair.left_diff and pair.right_diff:
            return f"「{pair.left_diff}」↔「{pair.right_diff}」"
        if pair.right_diff:
            return f"右边多出「{pair.right_diff}」"
        return f"左边多出「{pair.left_diff}」"

    def _memory_edit(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/memory")
            return
        entry = self.app.memory.edit(args[0], " ".join(args[1:]))
        if entry is None:
            raise FreeAgentError(f"没找到这条记忆：{args[0]}")
        self._say(f"改好了：{entry.content}")

    def _memory_merge(self, args: list[str]) -> None:
        """``/memory merge <保留id> <id>... [confirm]`` —— 把近义记忆收拢成一条。

        为什么必须有 ``confirm``：这是**不可逆的删除**（内容并进来、其余行没了），
        而 ``/memory review`` 列出的候选里，近义不等于重复。不带 confirm 时
        **只摆后果**：会并成一句什么、删掉哪几条 —— 让人看完再决定。
        """
        if len(args) < 2:
            self._usage("/memory")
            return
        confirmed = args[-1].lower() == "confirm"
        ids = args[:-1] if confirmed else args
        keep_id, drop_ids = ids[0], ids[1:]
        if not drop_ids:
            self._usage("/memory")
            return
        keep = self.app.memory.get(keep_id)
        if keep is None:
            raise FreeAgentError(f"没找到这条记忆：{keep_id}")
        drops = []
        for drop_id in drop_ids:
            entry = self.app.memory.get(drop_id)
            if entry is None:
                raise FreeAgentError(f"没找到这条记忆：{drop_id}")
            drops.append(entry)
        if not confirmed:
            self._say("要收拢成一条：")
            self._say(f"  留 「{keep.kind}·{self._memory_scope_name(keep.scope)}」"
                      f" {keep.content}  ({keep.id[:8]})")
            for entry in drops:
                self._say(f"  删 「{entry.kind}·{self._memory_scope_name(entry.scope)}」"
                          f" {entry.content}  ({entry.id[:8]})")
            self._say("")
            self._say("确认就这么办，再发一次并在末尾加 confirm。")
            return
        merged = self.app.memory.merge(keep_id, [e.id for e in drops])
        if merged is None:  # 理论上不会：上面已经查过存在
            raise FreeAgentError(f"没找到这条记忆：{keep_id}")
        self._say(f"收拢好了（{len(drops) + 1} 条并成 1 条）：{merged.content}")
        self._review_receipt()

    def _memory_del(self, args: list[str]) -> None:
        if not args:
            self._usage("/memory")
            return
        if not self.app.memory.delete(args[0]):
            raise FreeAgentError(f"没找到这条记忆：{args[0]}")
        self._say("删掉了。")

    def _memory_scope_name(self, scope: str) -> str:
        """把 ``role:<id>`` 换成角色名，呈现时更好读。"""
        if scope == GLOBAL_SCOPE:
            return "全局"
        rid = scope.split(":", 1)[1]
        return self._names().get(rid, rid)


    def _cmd_redispatch(self, args: list[str]) -> None:
        """``/redispatch <id> [原因]`` —— 让一条委派可以重新派发。

        刻意**不**做成「``/note`` 的特殊写法」：``/note`` 没有任何校验，
        而这条要挡三种不许重派的情形（正在跑 / 已完成 / 还没派过）。
        混进 ``/note`` 的话，「用错入口就静默无效」又回来了 ——
        而那正是原来那句「可以 /note 记下原因后重派」的病根。
        """
        if not args:
            self._usage("/redispatch")
            return
        task = self.app.tasks.reset_delegation(
            self._resolve_id(args[0]), " ".join(args[1:])
        )
        self._say(f"已标记重派：{task.title}")
        self._say("执行器下次扫到就会再派一次（它是独立进程，不会立刻跑）。")

    def _cmd_brief(self, args: list[str]) -> None:
        """``/brief <id>`` —— 看这条委派**实发的那份**简报（V1.103）。

        为什么需要它：简报是执行器唯一收到的输入，而人此前看不到它、
        也不知道自己「说够没说够」。象限就是那个答案的依据 ——
        它只说「哪一侧手里有材料」，不评判该不该派。

        预览与实发共用 ``assemble_brief``（外层 delegate 模块）：解析刚拼好
        的文本去反推象限是拿文案当契约（11.9.12），而各收集一份零件则
        必然漂移。这里只排版，不收集。
        """
        if not args:
            self._usage("/brief")
            return
        # 局部导入：外层 ``freeagent.delegate`` 会拖进 subprocess / 审批链，
        # 终端启动不该为一条预览付这份加载成本（同 ``_cmd_delegate`` 的写法）。
        from ..delegate import assemble_brief

        task_id = self._resolve_id(args[0])
        task = self.app.tasks.get(task_id)
        assembled = assemble_brief(self.app, task)
        self._say(render.render_brief(assembled.text, assembled.quadrant, task.id))
        self._card_task(task)

    def _cmd_pair(self, args: list[str]) -> None:
        """``/pair <配对码>`` —— 核销码，把对方写进飞书白名单。

        码从哪儿来：给 bot 发一条**私聊**，它会回一张带配对码的卡。

        刻意**不在终端生成码** —— 终端不知道对方的 ``open_id``，生成不出
        能用的码。能生成码的地方是桥接（它看得见发消息的人）。

        它与「白名单失败关闭」**不冲突**：配对解决的是「怎么拿到
        open_id」，而白名单为空仍然拒绝启动飞书通道。
        """
        # 函数内导入：``feishu.pairing_cmd`` 属于通道侧，而本文件是核心 CLI
        # —— 顶层导入会让「不装飞书通道」这件事在**导入期**就变成硬依赖。
        # 该模块只依赖 stdlib（secret_store / config 都不 import lark_oapi），
        # 所以这里导入不会把 ``lark-oapi`` 拖进来。
        from ..feishu.pairing_cmd import pair_command

        if not args:
            self._say(
                "用法：/pair <配对码>。\n"
                "码从哪儿来：给 bot 发一条私聊，它会回一张带配对码的卡。\n"
                "（群里不会发 —— 群里发卡等于向全群确认「这里有个 bot」。）"
            )
            return
        # home 取 ``app.config.home``：它跟着 ``--db`` 走，所以配对写进的
        # feishu.env 与桥接读的是**同一份**。取错目录的症状是「配对说成功了，
        # 但还是进不来」—— 而那正是本次要治的病。
        home = self.app.config.home if self.app.config is not None else None
        self._say(pair_command(self.app.conn, args[0], home=home))

    # ---- 草稿与助手产出 ---- #
    def _cmd_draft(self, args: list[str]) -> None:
        if not args:
            self._usage("/draft")
            return
        task_id = self._resolve_id(args[0])
        task = self.app.tasks.get(task_id)
        instruction = " ".join(args[1:]).strip()
        content = self.app.llm.draft(render.to_task_ref(task), instruction)
        artifact = self.app.artifacts.create_draft(task_id, task.title, content)
        self._say(f"已出草稿 version {artifact.version}（{task.title}）")
        self._say("")
        for line in content.splitlines():
            self._say(f"  {line}")
        self._say("")
        self._say(f"  圈改后 /revise {task_id[:8]} <新内容>，满意就 /accept {task_id[:8]}")
        self._card_task(task)

    def _cmd_revise(self, args: list[str]) -> None:
        if len(args) < 2:
            self._usage("/revise")
            return
        task_id = self._resolve_id(args[0])
        self._card_task(self.app.tasks.get(task_id))
        content = " ".join(args[1:])
        if self.app.artifacts.current(task_id) is None:
            raise FreeAgentError(
                f"还没有草稿可改，先 /draft {args[0]}"
            )
        artifact = self.app.artifacts.revise(task_id, content)
        self._say(f"已产生 version {artifact.version}（旧版保留，可回看）")
        for line in content.splitlines()[:20]:
            self._say(f"  {line}")

    def _cmd_artifact(self, args: list[str]) -> None:
        if not args:
            self._usage("/artifact")
            return
        task_id = self._resolve_id(args[0])
        self._card_task(self.app.tasks.get(task_id))
        versions = self.app.artifacts.list_for_task(task_id)
        if not versions:
            self._say("这条事务还没有草稿。/draft 起一个骨架。")
            return
        if len(args) > 1:
            try:
                wanted = int(args[1])
            except ValueError as exc:
                raise FreeAgentError("版本号必须是整数") from exc
            match = next((a for a in versions if a.version == wanted), None)
            if match is None:
                raise FreeAgentError(
                    f"没有 version {wanted}（现有 1..{versions[-1].version}）"
                )
            self._say(render.render_artifact(match))
            return
        self._say(render.render_artifact_list(versions))

    def _cmd_accept(self, args: list[str]) -> None:
        if not args:
            self._usage("/accept")
            return
        task_id = self._resolve_id(args[0])
        self._card_task(self.app.tasks.get(task_id))
        if len(args) > 1:
            try:
                wanted = int(args[1])
            except ValueError as exc:
                raise FreeAgentError("版本号必须是整数") from exc
            artifact = self.app.artifact_repo.get_by_version(task_id, wanted)
            if artifact is None:
                raise FreeAgentError(f"没有 version {wanted}")
        else:
            artifact = self.app.artifacts.current(task_id)
            if artifact is None:
                raise FreeAgentError("还没有草稿可采纳，先 /draft")
        accepted = self.app.artifacts.accept(artifact.id)  # type: ignore[union-attr]
        self._say(f"已采纳 version {accepted.version}")  # type: ignore[union-attr]
        # 验收是人看执行器产出的时刻 —— 该沉淀的「世界的事实」（11.9.11）
        # 在这里最清楚。只提示不代记：写库必须显式（EXPLICIT_ONLY），
        # 静默替人记一条约定和静默挂关系账是同一种越权。
        if accepted.model:  # type: ignore[union-attr]
            self._say(
                "验收里如果有该沉淀为约定的（如项目禁用某库、客户不接受某类改动），"
                "用 /memory add 约定 <内容> 记下来 —— 约定会进以后的委派简报。"
            )

    def _cmd_steps(self, args: list[str]) -> None:
        if not args:
            self._usage("/steps")
            return
        task = self.app.tasks.get(self._resolve_id(args[0]))
        steps = self.app.llm.split_steps(render.to_task_ref(task))
        self._say(f"{task.title} 拆成 {len(steps)} 步（只拆，不排序）：")
        for index, step in enumerate(steps, start=1):
            self._say(f"  {index}. {step}")
        self._card_task(task)

    def _cmd_plan(self, args: list[str]) -> None:
        if not args:
            self._usage("/plan")
            return
        task = self.app.tasks.get(self._resolve_id(args[0]))
        self._card_task(task)
        now, today = self.app.clock.now(), self.app.clock.today()
        from freeagent.services.sorting import score_task

        scored = score_task(
            task,
            now,
            today,
            dependents=self.app.task_repo.count_dependents(task.id),
            energy_windows=self.app.energy_windows,
        )
        if not scored.signals:
            self._say(f"{task.title}：没有命中任何提示信号，何时做由你决定。")
            return
        for sig in scored.signals:
            self._say(f"  · {sig.reason}（权重 {sig.weight}）")
        text = self.app.llm.suggest_schedule(
            render.to_task_ref(task), render.to_signal_refs(scored)
        )
        self._say("")
        self._say(render.render_suggestion(text))


def _force_utf8_streams() -> None:
    """把标准输入输出切到 UTF-8。

    中文 Windows 的控制台默认 OEM 代码页（GBK）。交互式输入时 Python 走
    console API 通常没问题，但一旦 stdin 被**重定向**（管道、文件）就会按
    locale 解码而报 ``UnicodeDecodeError``。这里统一重配。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError) as exc:  # pragma: no cover - 极少数不可重配的流
            log.warning("【_force_utf8_streams】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass


#: 飞书桥接的单实例锁端口（与 ``feishu.bridge.DEFAULT_LOCK_PORT`` 同值）。
#:
#: 刻意在这里写死一个常量、而不是 import bridge —— 宿主检查（每天 9:00
#: 那条计划任务）不该把 lark SDK 拖进来：没装 SDK 的机器上，一个「看看桥接
#: 在不在」的检查不该因为 import 失败而崩掉。
FEISHU_LOCK_PORT = 8771


def _feishu_bridge_running(port: int = FEISHU_LOCK_PORT) -> bool:
    """桥接在跑吗（V1.318）。**用锁端口探，不去 connect。**

    ``feishu.bridge.PortLock`` 只 bind 不 listen（见那边的注释：排他性靠
    ``bind`` 就成立了）。所以「能连上」判不了 —— 要用它的反面：
    **自己 bind 一下**。绑得上说明没人占，也就是没在跑；绑不上说明
    锁被一个活进程握着。

    判不出来（比如权限异常）时返回 ``True``：宁可漏报，也不要在日志里
    天天喊一句假的「桥接挂了」—— 喊多了就没人看了。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", int(port)))
    except OSError:
        return True
    except Exception:  # noqa: BLE001 —— 见 docstring 最后一句
        return True
    finally:
        try:
            sock.close()
        except OSError as exc:
            log.warning("【_feishu_bridge_running】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass
    return False


def run_due(app, *, out=None, verbose: bool = False) -> int:
    """宿主一次性检查（V1.308）：把到期的常设指令跑一遍，然后退出。

    **这是「定期产出」的触发口**，由系统计划任务调（一天一次足够）。
    服务里仍然没有线程、没有定时器 —— 谁决定「现在该跑」永远在宿主那边。

    三件事刻意如此：

    * **只跑该跑的**：``is_due`` 为真才跑；同一周期重复调用不会重复交账
      （``last_period`` 幂等键）。
    * **静默的照样记账、只是不出声**：``quiet_when`` 命中且没东西可报时
      落 ``last_run_at``，屏幕上一句「静默」都不出 —— 但账上有，所以
      「这一天查过了」可查。
    * **摘要行永远有一句**：宿主日志里要能看出「今天跑过、跑了几条」。
      没有这一行，日志空着就等于「没跑」与「跑了没变化」分不出来。

    返回码：0 正常（含「没有到期」）；2 = 这一台没装常设指令。
    """
    say = print if out is None else out
    # 掉线可见（V1.318）：桥接没在跑时「飞书发消息没人回」是**没有征兆**的，
    # 而这条每天 9:00 的计划任务本来就写日志 —— 顺手把这件事说清楚，
    # 比另立一个监控进程便宜得多。在跑就一个字不说（静默原则）。
    if not _feishu_bridge_running():
        say(
            "飞书桥接：没在跑 —— 现在飞书里发消息收不到回复。"
            "启动：tools\\run_feishu.bat（或让计划任务「FreeAgent feishu-bridge」拉起）。"
        )
    # 承诺临期（V1.319）：每天 9:00 这条本来就会出声，顺手把「24 小时内
    # 要兑现的承诺」也说一句 —— 放在 standing 之前，因为它跟常设指令是否
    # 装配无关，不该被后面那句 return 2 截掉。
    due_promise = promise_due_line(app)
    if due_promise:
        say(due_promise)
    waiting_due = waiting_due_line(app)
    if waiting_due:
        say(waiting_due)
    # 晨报抬头（V1.322；V1.326 起文案与 Web 共用 services/hints）：
    # 每天 9:00 这条是「主动上门」的唯一时刻，先说清今天到底有多少事。
    # **只报 TodayView 已有的数**，不另算逾期；空的一天不说话（静默契约）。
    brief = brief_line(app)
    if brief:
        say(brief)
    # 「先看哪件」（V1.328）：报数回答不了「先干哪个」，而早上真正要的是
    # 一句能照着动的判断。判据直接来自 AdvisorService（与 /today 同源），
    # 这里只管打印 —— 不新造优先级。
    first_look = first_look_line(app)
    if first_look:
        say(first_look)
    # 上门汇报（V1.334）：9:00 这条是「主动进门」的另一个时刻。与终端开工
    # 共用 ``daily_digests`` 的当天坑位 —— 先说过的那个出口说，另一个安静，
    # 一天只敲一次门。零候选/占不上坑时它自己返回空串。
    written = upfront_line(app)
    if written:
        say(written)
    svc = getattr(app, "standing", None)
    if svc is None:
        say("这一台装配里没有接常设指令（App.standing 为空）。")
        return 2
    active = svc.active()
    due = [o for o in active if svc.is_due(o)]
    if not due:
        if verbose:
            say(f"没有到期的常设指令（活跃 {len(active)} 条，都交过这一期）。")
        return 0
    handed = quiet = 0
    for order in due:
        report = svc.run(order.id, via="host")
        if report.skipped:  # 竞态：另一个进程刚交过。如实说，不重复出账。
            if verbose:
                say(report.headline())
            continue
        handed += 1
        if report.quiet:
            quiet += 1
            if verbose:
                say(report.headline())
            continue
        say(report.headline())
        for line in report.lines:
            say(line)
    say(
        f"run-due：到期 {len(due)} 条，交账 {handed - quiet} 条"
        f"，静默 {quiet} 条。"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """入口。``--db <path>`` 可指定数据库文件。"""
    _force_utf8_streams()
    args = list(sys.argv[1:] if argv is None else argv)
    # 宿主一次性检查（V1.308）：`steward run-due` —— 非交互，跑完就退。
    # 放在最前面：它不该起 REPL、也不该等用户输入。
    host_run = bool(args) and args[0] == "run-due"
    verbose = "--verbose" in args
    db_path: Path | None = None
    if "--db" in args:
        index = args.index("--db")
        if index + 1 >= len(args):
            print("用法：--db <path>")
            return 2
        db_path = Path(args[index + 1])
    if host_run:
        app = build_app(db_path)
        try:
            return run_due(app, verbose=verbose)
        finally:
            app.close()
    repl = Repl(build_app(db_path))
    # 12.11.2 / V1.39：每日滚动备份。三个进程入口各调**一行**，逻辑只在
    # services 层一份（:func:`daily_backup`：当日一次、留 7 份、失败自己
    # 记日志不抛）。从**活连接**问路径（``db_path_of``）而不是重新解析 --
    # -- 显式 --db 时重新解析可能得到另一个文件，备份就备到别的库上了。
    from ..services.reset import daily_backup, db_path_of
    try:
        daily_backup(db_path_of(repl.app.conn))
    except Exception as exc:  # noqa: BLE001 - 备份失败绝不挡住主流程
        log.warning("【main】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        print(f"⚠ 今日备份没能执行（{exc}）；功能不受影响，明天会再试。")
    try:
        repl.run()
    finally:
        repl.app.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
