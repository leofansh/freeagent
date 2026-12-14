"""一句话 → 一条事务：**写库那一段**的唯一实现（设计文档 §〇.9.5）。

## 为什么要有这个模块

Web 与飞书早就是同一个 :class:`~freeagent.cli.app.Repl`（``web/commands.py``
里的 ``_web_repl``），所以「两个理解层」并不在理解，而在**写库**：

- ``Repl._create``（终端 / 飞书）会填 ``due_time``、``intent``、WAIT 的
  ``waiting_on``，还会给「下午三点提醒我」补上日期；
- ``ChatService._record``（Web 的自然语言）只填 ``reminder_time``。

于是同一句话在两个入口落成两条**不一样**的事务，而两边回执都说「已记下」——
看着都对，点开不是一回事。这类分歧不抛异常、不写日志，只有用户自己撞见，
所以不能靠「记得两边一起改」维持，只能让它**只存在一处**。

## 这里只管「落成了什么」

措辞不在这里：终端要打印七八行（形状 / 状态 / 角色 / 在等 / id），Web 的
卡片只有一行还要带结构化条目，飞书还得挂按钮。**一个入口一种说法**是应该的，
所以 :class:`Capture` 只交出事实字段，句子由各入口自己组织。

同理，**角色解析留给调用方**（以 ``resolve_roles`` 传进来）：Web 拒绝替人
新建角色（「我只从已有脉络里选」），终端会把没归属的放进「未分类」——
那是两个入口**有意**不同的地方，不该被这里抹平。但解析必须发生在锁内，
因为「找角色 + 建事务」是三步写入，与 :meth:`_create` 里那段注释同一个理由。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from ..domain import ORIGIN_SELF, TaskKind, WaitingKind, WaitingOn

if TYPE_CHECKING:  # pragma: no cover - 只给类型用
    from ..domain import Task

__all__ = ["Capture", "capture_task", "guess_intent", "guess_wait_target", "strip_write_prefix"]

#: 说话的开场白（V1.336）：剥掉之后剩不到这么长就不剥 —— 「记住」后面
#: 只剩三个字的话，那句开场白很可能就是内容本身。
_MIN_TITLE_AFTER_PREFIX = 4

#: 长词在前：先试「记一件事」，再试「记住」，否则「记一件事」会被剪成
#: 「一件事：……」。冒号/逗号一并吃掉 —— 用户两种都写过。
_WRITE_PREFIXES = ("记一件事", "帮我记一下", "帮我记", "记一下", "记一笔", "记住")


def strip_write_prefix(text: str) -> str:
    """去掉「记一件事：」这类开场白，返回真正要说的事（V1.336）。

    **只在 capture 一处做**：终端 / 飞书 / Web 三个入口都从 ``capture_task``
    进，剥在这里才不会出现「这边干净、那边还是脏标题」。
    """
    raw = (text or "").strip()
    for prefix in _WRITE_PREFIXES:
        if not raw.startswith(prefix):
            continue
        rest = raw[len(prefix):].lstrip("：:，,、 　")
        if len(rest) >= _MIN_TITLE_AFTER_PREFIX:
            return rest
    return raw

#: 说「先理一版」这类话时，把原话记成 intent —— 它是同一件事的起点描述，
#: 比模型回头再猜一遍准。
_INTENT_MARKERS = ("先理一版", "先出个初稿", "先整一版")

#: 「等张总回复」→ 抓「张总」。非贪婪且限长，宁可不抓也不抓进半句话。
_WAIT_TARGET_RE = re.compile(
    r"等([^，。；、]{1,10}?)(?:回复|回|答复|结果|确认|通知|消息)"
)


def guess_intent(text: str) -> str | None:
    """原话里明说了「先出个初稿」这类起点，就把它当 intent。"""
    for marker in _INTENT_MARKERS:
        if marker in text:
            return marker
    return None


def guess_wait_target(text: str) -> str:
    """WAIT 形状「在等谁」——抽不出来就写「对方」，不编名字。"""
    match = _WAIT_TARGET_RE.search(text)
    if match:
        return match.group(1).strip() or "对方"
    if "审批" in text:
        return "审批"
    return "对方"


@dataclass(frozen=True, slots=True)
class Capture:
    """一句话落成的那条事务，连同回执要用的几个事实。"""

    task: Task
    scheduled: date | None
    due: datetime | None
    reminder: datetime | None
    waiting_on: WaitingOn | None


def capture_task(
    text: str,
    *,
    kind: str | TaskKind,
    resolve_roles: Callable[[], Sequence[str]],
    tasks: Any,
    clock: Any,
    llm: Any,
    lock: Any,
    title: str | None = None,
    default_day: date | None = None,
) -> Capture:
    """把一句话落成一条事务。**所有入口都从这里进。**

    ## 锁为什么只盖住后半段

    ``title``（模型改写标题）是**网络往返**，配置 20 秒；而写入是
    ``INSERT tasks`` → ``task_roles`` → ``task_records`` 三条语句。
    锁盖住网络调用，就等于一个人说话时把全库堵住 20 秒。所以锁只盖写入，
    并且要盖**整段序列**：``sqlite3.threadsafety == 3`` 只保证语句级串行，
    两个线程交错时会出现 ``FOREIGN KEY constraint failed``（实测过）。

    ## 时间的落法（两个入口此前不一致的地方）

    - 说了具体钟点、且形状是 REMINDER → ``reminder_time``；
    - 说了具体钟点、别的形状 → ``due_time``（截止时间）；
    - 「下午三点提醒我」没说哪天 → 补成**今天**，否则提醒永远不触发；
    - 只说了日期 → ``scheduled_for``，进今天视图。
    """
    from ..cli.parse import parse_date_expr, parse_time_expr

    task_kind = kind if isinstance(kind, TaskKind) else TaskKind(kind)

    # 「记一件事：……」这类**说话的开场白**不该进标题（V1.336）。
    # 真机上它是这么出现的：点按钮「记一件事」→ 回一句「记一件事：周五前把
    # 合同发给张总」→ 库里那条事务就叫「记一件事：周五前把合同发给张总」。
    # 收在这一处而不是各入口各剥一遍：三个入口都从这里进（V1.237）。
    text = strip_write_prefix(text)

    # ── 锁外：网络 ────────────────────────────────────────────────────
    resolved_title = title if title is not None else llm.refine_title(text)

    today = clock.today()
    scheduled = parse_date_expr(text, today)
    if scheduled is None and default_day is not None:
        # 「明天上午十点跟张总对预算，下午三点把材料发给财务」的第二段里
        # 没有「明天」—— 它继承的是主句那一天（V1.352）。不继承的话，
        # 第二件会落成「今天下午三点」，比不记更糟。
        scheduled = default_day

    waiting_on = None
    if task_kind is TaskKind.WAIT:
        waiting_on = WaitingOn(
            kind=WaitingKind.PERSON,
            who_or_what=guess_wait_target(text),
            since=clock.now(),
        )

    due = None
    reminder = None
    parsed_time = parse_time_expr(text, scheduled or today)
    if parsed_time is not None:
        if task_kind is TaskKind.REMINDER:
            reminder = parsed_time
        else:
            due = parsed_time
    if scheduled is None and task_kind is TaskKind.REMINDER and reminder is not None:
        scheduled = reminder.date()

    # ── 锁内：角色解析 + 建事务的三条语句 ─────────────────────────────
    with lock:
        role_ids = list(resolve_roles())
        task = tasks.create(
            resolved_title,
            role_ids,
            kind=task_kind,
            intent=guess_intent(text),
            scheduled_for=scheduled,
            due_time=due,
            reminder_time=reminder,
            waiting_on=waiting_on,
            origin=ORIGIN_SELF,
        )

    return Capture(
        task=task,
        scheduled=scheduled,
        due=due,
        reminder=reminder,
        waiting_on=waiting_on,
    )