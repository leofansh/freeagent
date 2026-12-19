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
from datetime import date, datetime, time as clock_time, timedelta
from typing import TYPE_CHECKING, Any

from ..domain import ORIGIN_SELF, TaskKind, WaitingKind, WaitingOn
from .receipt import recurring_words

#: 「哪天之前得完」的截止词（V1.403）。只有带上它，日期才是**交期**；
#: 「周五开会」是那天做，不是那天之前得完。
_DEADLINE_WORDS = ("前", "截止", "为止")

#: 只说了日子没说钟点的交期，落在当天结束前 —— 23:59 是「这一天之内」，
#: 也是数据库里最不容易跟「下午三点」那种精确时刻混淆的值。
_DEADLINE_CLOCK = clock_time(23, 59)

#: 「提醒我周五问一下」没说钟点时补的那个时刻（V1.427）：早上九点。
#: 此前这种句子落成**没有提醒**的待办，回执还老老实实写「没设提醒」——
#: 诚实，但他说的是「提醒我」，一句「没设」等于没听懂。
_DEFAULT_REMINDER_CLOCK = clock_time(9, 0)


def deadline_moment(day: date) -> datetime:
    """「哪天之前得完」落到 ``due_time`` 的那个时刻（V1.412）。

    只说了日子没说钟点的交期都走这一处 —— 钟点是 23:59 这个**占位**，
    念的时候说「周五前」，不说「周五 23:59 截止」。
    """
    return datetime.combine(day, _DEADLINE_CLOCK)

#: 读交期日子时，只看截止词**前面**这么多个字（V1.412）。
_DEADLINE_WINDOW = 10

#: 「上午／下午／晚上」这半句该落在几点（V1.415）。长词在前，先配先得：
#: 「早上」不能被「上」之类截断，所以整张表按词长优先匹配。
#: 值取的是**这个半天的结束时刻**（当成交期读），不是开始时刻 ——
#: 「明天上午给财务」的意思是中午之前给到。
_HALF_DAY_CLOCKS: tuple[tuple[str, clock_time, clock_time], ...] = (
    ("凌晨", clock_time(6, 0), clock_time(5, 0)),
    ("早上", clock_time(12, 0), clock_time(9, 0)),
    ("早晨", clock_time(12, 0), clock_time(9, 0)),
    ("上午", clock_time(12, 0), clock_time(9, 0)),
    ("中午", clock_time(14, 0), clock_time(12, 0)),
    ("下午", clock_time(18, 0), clock_time(14, 0)),
    ("傍晚", clock_time(19, 0), clock_time(17, 0)),
    ("晚上", clock_time(21, 0), clock_time(19, 0)),
    ("半夜", clock_time(23, 59), clock_time(23, 0)),
)


def half_day_clock(text: str, *, reminder: bool = False) -> clock_time | None:
    """「上午／下午／晚上」落在哪个时刻（V1.415）。

    此前这类句子**只有日子没有钟点**：「明天上午把材料给财务」落成了一条
    没有截止的待办，回执说「排到明天」—— 他没说模糊，他说的是上午。
    当成交期读时取这个半天的**末尾**（上午 = 12:00 前），当成提醒读时取
    **开头**（上午 = 9:00 叫他）。句子里有精确钟点（「上午十点」）时由上
    一层先命中，这里不会被用到。
    """
    for word, as_due, as_reminder in _HALF_DAY_CLOCKS:
        if word in text:
            return as_reminder if reminder else as_due
    return None


#: 原话里「叫他一声」的说法（V1.415）。留作判据，当前只被文档引用。
_REMIND_WORDS = ("提醒", "叫我", "别忘", "记得提醒", "到时候说一声")


def _asks_to_be_reminded(text: str) -> bool:
    """原话是不是真的在要一次提醒（V1.415）。

    **当前没有调用者**：V1.415 试过用它把「模型判成提醒、原话却没有提醒
    词」的句子拉回交期那一格，被「后天下午三点把材料发给财务，周五前必须
    给到」那两条老契约挡住 —— 那句话读作三点叫他、周五前得完。留着这条
    判据是为了下一次动那一格时不必重写，改用它之前先读那段注释。
    """
    return any(w in text for w in _REMIND_WORDS)


def _deadline_day(text: str, today: date) -> date | None:
    """交期是**哪天**：只在紧邻截止词的那一小段里找日子。

    此前拿整句去 ``parse_date_expr``，于是「后天下午三点把材料发给财务，
    周五前必须给到」先命中句首的「后天」，交期落成了后天 —— 他明明说的是
    周五前。截止词前面那一段才是交期的日子，所以在那一小段里找；一小段里
    找不到才退回整句（「明天之前」这种窗口里一定有，退路只是保险）。
    """
    from ..cli.parse import parse_date_expr

    best: tuple[int, date] | None = None
    for word in _DEADLINE_WORDS:
        at = text.find(word)
        while at >= 0:
            head = text[max(0, at - _DEADLINE_WINDOW) : at]
            day = parse_date_expr(head, today)
            if day is not None and (best is None or at < best[0]):
                best = (at, day)
            at = text.find(word, at + 1)
    if best is not None:
        return best[1]
    return parse_date_expr(text, today)

if TYPE_CHECKING:  # pragma: no cover - 只给类型用
    from ..domain import Task

__all__ = [
    "Capture",
    "capture_task",
    "deadline_moment",
    "guess_intent",
    "guess_wait_target",
    "same_slot",
    "strip_write_prefix",
]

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


#: 剥掉时间 / 周期 / 「提醒我」壳之后，剩下不足这个长度就视为「没说是什么事」。
_MIN_SUBJECT_CHARS = 2

#: 客气词、提醒壳残留前缀 —— 不是事情本身，剥掉后再数剩下几个字。
_POLITE_PREFIX_RE = re.compile(
    r"^(?:请|麻烦|帮我|帮忙|替我|记得|别忘了|记一下|提醒一下|提醒|叫我|喊我|通知我|一下|这个|那个|一下下)\s*"
)


def has_actionable_subject(text: str) -> bool:
    """剥掉时间、周期、「提醒我」壳之后，这句话还留没留一件要办的事？

    剥壳链与记事标题**同一份**（都在本文件），避免两边各猜一遍漂移。
    缺事项的句子（「明天提醒我」「下午三点提醒我」）不该记一条标题就叫
    「明天」的空事务 —— 回执还说「记下了」，他第二天以为有一条、其实
    没有，比不记更糟。这里只判「有没有事项」，缺了交回路由层反问，不自己落库。
    """
    current = strip_write_prefix(text)
    current = _strip_when_prefix(current)
    current = _drop_remind_words(current)
    current = _strip_recurring_prefix(current)
    for _ in range(2):
        cleaned = _POLITE_PREFIX_RE.sub("", current)
        if cleaned == current:
            break
        current = cleaned
    # 只留汉字 / 字母 / 数字，标点空格语气词都不计入事项长度。
    core = re.sub(r"[^\w一-鿿]", "", current)
    return len(core) >= _MIN_SUBJECT_CHARS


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


#: 等候默认多久问一句（V1.441）。
#:
#: 「把报价单发给财务了，等他们回话」原先落成的等候**没有跟进时刻**，而
#: 该看 / 催办 / 今日提示三处的判据都是「``follow_up_at`` 已过」—— 于是这条
#: 事记进库之后**再也不出现**，只有用户自己想起、并且手敲一次 ``/followup``
#: 才会回来。秘书不会这样：他说「我在等你」的时候，默认两天后会问一句。
_WAIT_FOLLOW_UP_DAYS = 2
#: 问的钟点。九点是他开始干活的时候，不是半夜。
_WAIT_FOLLOW_UP_HOUR = 9


def _default_follow_up(now: datetime) -> datetime:
    """等候的默认跟进时刻：两天后的上午九点。"""
    day = now.date() + timedelta(days=_WAIT_FOLLOW_UP_DAYS)
    return datetime.combine(day, clock_time(_WAIT_FOLLOW_UP_HOUR, 0))


#: 「每天 / 每周三」和「早上八点」这类**时间前缀**（V1.358）。
#: 剥掉它们，标题才是事情本身：「每天早上八点提醒我看日报」→「看日报」。
#: 不剥的话每一屏都是「每天 … 提醒你喝水」—— 日期已经在「提醒」那一格说过了。
_PERIOD_RE = re.compile(
    r"^(?:每周一(?:到|至)周五|周一到周五|周一至周五|工作日|"
    r"每天|每日|天天|每(?:周|星期)\s*[一二三四五六日天1-7])"
)
_CLOCK_NUM = r"\d{1,2}|[〇零一二两三四五六七八九十]{1,3}"
_CLOCK_PREFIX_RE = re.compile(
    rf"^(?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    rf"(?:{_CLOCK_NUM})\s*(?:点|[:：])\s*(?:(?:{_CLOCK_NUM})|半)?\s*分?"
)
_REMIND_PREFIX_RE = re.compile(r"^(?:提醒一下|提醒|叫我|喊我|通知我)\s*(?:我|您)?[，,、 ]*")
#: 剥完之后短于这个长度就不剥 —— 「每天八点提醒我」剥空了，那句原话就是内容。
_MIN_RECURRING_TITLE = 2
#: 句子中间那句「提醒我」（V1.391）。与 ``_REMIND_PREFIX_RE`` 的区别：
#: 那个只管开头（「提醒我跟产品对需求」），这个管任何位置
#: （「明天九点提醒我开始」）。
_INLINE_REMIND_RE = re.compile(
    r"(?:再)?(?:提醒一下|提醒)\s*(?:我|您)|叫我|喊我|通知我"
)
_WEEKDAY_CN = r"[一二三四五六日天]"
_NUM_CN = r"[〇零一二两三四五六七八九十百\d]{1,3}"
#: 标题开头那串「哪天」（V1.392）。与 ``_CLOCK_PREFIX_RE`` 配对使用：
#: 「明天上午十点跟张总对预算」整条进标题，清单上读作「明天上午十点跟
#: 张总对预算」，而回执另一格已经说了「明天 10:00 提醒你」。
#: 「三天后」也算在内 —— 它是日子，不是事情。
_DAY_PREFIX_RE = re.compile(
    rf"^(?:今天|今日|今早|今晚|今儿|明天|明日|明早|明晚|明儿个|明儿|后天|大后天|"
    rf"昨天|昨日|昨早|昨晚|前天|"
    rf"下周{_WEEKDAY_CN}|本周{_WEEKDAY_CN}|这周{_WEEKDAY_CN}|"
    rf"周{_WEEKDAY_CN}|星期{_WEEKDAY_CN}|"
    rf"{_NUM_CN}\s*天(?:之后|以后|后)|"
    rf"{_NUM_CN}\s*(?:周|星期)(?:之后|以后|后)|"
    rf"\d{{1,2}}\s*月\s*\d{{1,2}}\s*[日号])"
)


def _strip_when_prefix(text: str) -> str:
    """剥掉标题开头那串「哪天 + 几点」（V1.392）。

    标题是**事情**；哪天、几点各有一格说过了。真机原话是
    「明天上午十点跟张总对预算，放到默认脉络里，明天 10:00 提醒你」——
    同一件事里出现三次时间，读起来像在复述录音。

    只剥开头、剥两轮（日子 → 钟点），剥完以「的」开头（「三点半的飞机」）
    或太短就整条退回 —— 那不是时间前缀，是事情的一部分。
    """
    current = text.strip()
    for _ in range(3):
        # 第三轮剥「提醒我」这层壳（V1.432）：真机「明早八点提醒我带合同」
        # 剥完日子和钟点，标题剩下「提醒我带合同」—— 那三个字是**壳**，
        # 不是事情；清单上读作「明早八点提醒带合同」，像在复述录音。
        # 只在剥完之后还剩下东西时才剥（``_MIN_RECURRING_TITLE`` 守着），
        # 「提醒我」这一句本身不会变成一个空标题。
        for pattern in (_DAY_PREFIX_RE, _CLOCK_PREFIX_RE, _REMIND_PREFIX_RE):
            match = pattern.match(current)
            if match is None or match.end() == 0:
                continue
            rest = current[match.end():]
            candidate = rest.lstrip("，,、：: 　")
            # 「今天之内把材料给财务」（V1.419 真机）：日子被剥掉，剩下的
            # 「之内」留在标题里，清单上读作「之内把材料给财务」——
            # 那两个字和「前」「为止」是一类，都是时间壳，不是事情。
            #
            # V1.488：此前「周五前把周报写完」整段**不剥**（怕剩「前把…」），
            # 于是标题里留着「周五前」；而「明天下午三点前把周报写完」先剥
            # 明天、再剥三点，剩下来的「前把周报写完」照旧进了标题 —— 同
            # 一件事两种标题。现在把「前 / 为止 / 截止」当壳一起剥掉：
            # 截止在 due_time 那一格已经说了，标题只留事情本身。
            candidate = re.sub(
                r"^(?:之内|以内|以前|之前|前|为止|截止|当天)", "", candidate
            )
            candidate = candidate.lstrip("，,、：: 　")
            if len(candidate) >= _MIN_RECURRING_TITLE:
                current = candidate
    if current.startswith("的"):
        return text
    return current


def _strip_recurring_prefix(text: str) -> str:
    """把「每天八点提醒我」这层壳剥掉，留下事情本身（V1.358）。

    只剥**开头**，且一轮一轮地剥（周期 → 钟点 → 提醒词），每轮剥完再看
    下一轮：「每天早上八点提醒我看日报」要走三步。剥空了就退回原话。
    """
    current = text.strip()
    for _ in range(3):
        for pattern in (_PERIOD_RE, _CLOCK_PREFIX_RE, _REMIND_PREFIX_RE):
            match = pattern.match(current)
            if match and match.end() > 0:
                candidate = current[match.end():].lstrip("，,、：: 　")
                if len(candidate) >= _MIN_RECURRING_TITLE:
                    current = candidate
    return current


#: 「地点在他办公室」这种**显式**地点的说法（V1.428）。
_PLACE_RE = re.compile(
    r"(?:地点|地址|会议室)\s*(?:在|是|定在|设在)\s*(?P<at>[^，,。；;]{2,20})"
)

#: 地点那格最长留多少字：再长就不是地点，是一句话。
_MAX_PLACE = 20


def _fold_place(title: str, spoken: str) -> tuple[str, str]:
    """把「地点在 X」并进标题（V1.428）。返回 ``(标题, 地点)``，没有就是空串。

    只认**显式**那一种写法（``地点 / 会议室`` + ``在 / 是 / 定在``）：
    其余「在哪儿」的说法（「在电话里」「在会上」）都不是地点，从句子里
    猜会把整句读歪。地点已经在标题里就不重复加。
    """
    match = _PLACE_RE.search(spoken or "")
    if match is None:
        return title, ""
    place = match.group("at").strip(" ，,。、")
    if not place or len(place) > _MAX_PLACE:
        return title, ""
    if place in title:
        return title, place
    return f"{title}（{place}）", place


#: 「提前半小时提醒我」这种**提前量**（V1.435）。
#:
#: 真机原话「下周三下午三点评审，提前半小时提醒我」：提醒落在 **15:00**
#: —— 也就是会已经开始了才叫他。提前量不是「几点开会」，是「几点叫我」，
#: 差的是半小时。
#:
#: 判据要求**单位是时长**（分钟/小时）且带提醒对象，所以「把评审提前到两点」
#: 那种改期句（没有时长单位）不会命中 —— 那是改时间，不是提前量。
_LEAD_RE = re.compile(
    r"[，,]?\s*提前\s*(?:半|\d{1,3}|[〇零一二两三四五六七八九十]{1,3})\s*(?:个)?\s*"
    r"(?:小时|钟头|分钟|分)\s*(?:提醒一下|提醒我|提醒|叫我|喊我|通知我)?"
)


def _lead_time(text: str) -> tuple[timedelta, str] | None:
    """这句话里的**提前量**（V1.435）。返回 ``(时长, 剥掉那句之后的原话)``。

    只认「提前 + 时长 + 提醒对象」这一种说法：
    「提前半小时提醒我」「提前 10 分钟叫我」。认不出返回 ``None``。

    为什么不在标题里留一句话、而是把它剥掉：回执已经会说「14:30 提醒你」，
    标题里再带一句「提前半小时」就是同一件事说两遍，而**标题是事情**。
    """
    from ..cli.parse import parse_delay

    found = _LEAD_RE.search(text or "")
    if found is None:
        return None
    delta = parse_delay(found.group(0))
    if delta is None:
        return None
    rest = (text[: found.start()] + text[found.end():]).strip(" ，,、")
    return delta, rest


def _drop_remind_words(text: str) -> str:
    """摘掉标题里那句「提醒我」（V1.391）。

    「明天九点提醒我开始」原来整个进了标题，清单上读作「明天九点提醒我
    开始」—— 像在念指令，不像一件事。提醒这件事回执另一格已经说过
    （「明天 09:00 提醒你」），标题里再来一遍就是同一件事说两遍。

    只摘**「提醒我 / 叫我 / 喊我 / 通知我」这一串**，不碰「别忘了我」这类
    语义还带着东西的说法；摘完太短就退回原样。
    """
    cleaned = _INLINE_REMIND_RE.sub("", text)
    cleaned = re.sub(r"[，,、]\s*[，,、]+", "，", cleaned)
    return cleaned.strip(" ，,、")


def _recurring_phrase(rule: Any, _hhmm: str = "") -> str:
    """回执里那句周期说法 —— 实现在 ``services.receipt.recurring_words``。

    放在 receipt 是因为**要说的不只是记事回执**：「有什么提醒」那一屏也要
    把「每天 08:00」说出来，两份实现必然漂移。
    """
    return recurring_words(rule)


@dataclass(frozen=True, slots=True)
class Capture:
    """一句话落成的那条事务，连同回执要用的几个事实。"""

    task: Task
    scheduled: date | None
    due: datetime | None
    reminder: datetime | None
    waiting_on: WaitingOn | None
    #: 重复提醒的人话说法（「每天 08:00」「每周三 09:00」），没有就是 ``None``。
    #: 回执要用它替掉「一次性的 8 点提醒」—— 这两句说反了，用户会以为只说了一次。
    recurring: str | None = None
    #: 这句话落下来的其实是一条**已经在册上的**事（V1.383）。
    duplicate: bool = False


#: 「周五前必须给到」这类**只说了交期**的半句（V1.412）。
#:
#: 一句话记两件事的机制（``plan.also``）会把它当成第二件：真机里
#: 「后天下午三点把材料发给财务，周五前必须给到」于是落了**两条**，
#: 第二条叫「周五前必须给到」—— 清单上多一行看不懂的话，而真正的
#: 交期反倒没落在前一条上。判据收得窄：日子/钟点 + 截止词 + 收尾动词，
#: 句末就结束（后面还带着别的内容就不是「只说交期」了）。
_DEADLINE_ONLY_RE = re.compile(
    r"^(?:(?:今天|明天|后天|大后天|本周|这周|下周|周|星期|礼拜)[一二三四五六日天]?"
    r"|(?:今天|明天|后天|大后天|本周|这周|下周)"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号])?(?:上午|下午|晚上|中午)?"
    r"\s*(?:之前|以前|前|截止|为止)"
    r"\s*(?:必须|一定|务必要?|要|得)?\s*(?:给到|交给|交到|交|完成|做完|办完|搞定|发出去)"
    r"\s*[他她你]?\s*[。.!！]?$"
)


def is_deadline_only(text: str) -> bool:
    """这半句是不是**只说了一个交期**（不是一件独立的事）。

    「周五前必须给到」「明天之前交」→ 是；「周五前把报价单发出去」→ 不是
    （带着自己的宾语，是另一件事）。
    """
    return bool(_DEADLINE_ONLY_RE.match((text or "").strip()))


def same_slot(tasks: Any, task: Any, moment: Any = None) -> Any:
    """同一天、同一个钟点上是不是已经有别的事（V1.392）。

    只判**同一刻**（截止与提醒都算「那一刻」），不判「那天太挤」，也不给
    调度建议 —— 撞车该挪哪一件只有老板自己能定。判据窄是刻意的：多报一句
    「你那天有三件事」就变成念报表。

    放在 ``capture`` 而不是某个服务里，是因为**说话的地方有两处**：模型
    那条路（``chat._record_facts`` 的事实表）和模板那条路（``receipt_line``）。
    两份实现必然漂移 —— 模板那条不说，用户换个通道就再也听不到这句话。
    """
    if moment is None:
        moment = getattr(task, "due_time", None) or getattr(
            task, "reminder_time", None
        )
    if moment is None:
        return None
    moment = moment.replace(second=0, microsecond=0)
    for other in tasks.list_open():
        if getattr(other, "id", None) == getattr(task, "id", None):
            continue
        for other_moment in (
            getattr(other, "due_time", None),
            getattr(other, "reminder_time", None),
        ):
            if other_moment is not None and other_moment.replace(
                second=0, microsecond=0
            ) == moment:
                return other
    return None


def _norm_title(title: str) -> str:
    """比「说的是不是同一件事」时用的标题形状（V1.383）。

    老板把同一句话连说两遍，第二遍常多一个字：尾巴上的语气词、多一个
    句号、中间多一个空格。这三样都不改变说的是哪件事 —— 但不该因此就
    认成另一条，屏上会变成两行一模一样的话，而他要动手去删。
    """
    stripped = "".join(
        ch for ch in title if not ch.isspace() and ch not in "。，、；！？：·…—-—"
    )
    return stripped.rstrip("啊呀吧呢哦嘛哈啦咯呗")


#: 主干判等的最小长度（V1.409）。六个字以内太少：「开会」「发财务」都可能
#: 是另一件事的开头，认成一件就是把两件事合成一行。
_STEM_MIN = 8


def _shares_the_stem(one: str, other: str) -> bool:
    """两条标题是不是**同一句的两个版本**（一条只是另一条的前半截）。

    第八批真机：「把报价单发给财务，周五前必须给到」在册上，转头又说
    「把报价单发给财务」—— 逐字相等比不出来，于是长出了第二条，屏上两行
    几乎一样的话。差的那半截是**截止补充**，不是另一件事。

    只认前缀、且短的那条要够长：错认成一件会让用户觉得「我说的它没听见」，
    比多一条更糟。
    """
    if len(one) > len(other):
        one, other = other, one
    return len(one) >= _STEM_MIN and other.startswith(one)


def _same_open_task(
    tasks: Any,
    title: str,
    scheduled: date | None,
    reminder: datetime | None,
) -> Task | None:
    """未结束的事里有没有**同一件**（同日 + 同题）（V1.383）。

    判据收得窄，错认的代价比漏认高得多（漏一次只是多一条，认错一次会
    让用户觉得「我说的它没听见」）：

    * 只比**未结束**的 —— 上周做完的那条同名事，今天再提就该是新的一条；
    * 日期必须同（都说不出日子时也算同）；
    * 标题去掉空白、标点、尾语气词之后**完全相等**，不做模糊匹配。
    """
    want = _norm_title(title)
    if not want:
        return None
    for task in tasks.list_open():
        earlier_day = getattr(task, "scheduled_for", None)
        there = _norm_title(task.title or "")
        exact = there == want
        if not exact and not _shares_the_stem(there, want):
            continue
        # 日子对不上时只有一种情形仍算同一件：新句**说不出日子**、而两条
        # 标题是同一句的两个版本（V1.409）。其余一律不强认 —— 同名不同日
        # 本来就是一新的件。
        if earlier_day != scheduled:
            if not (scheduled is None and not exact):
                continue
        # 一条带提醒、一条不带：仍是同一件事，用户只是这次说漏了钟点。
        earlier = getattr(task, "reminder_time", None)
        if reminder is not None and earlier is not None and earlier != reminder:
            continue
        return task
    return None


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
    dedupe: bool = True,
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
    - 只说了日期 → ``scheduled_for``，进今天视图；
    - 说了「每天 / 每周X」→ 落成**重复规则**，``reminder_time`` 由规则
      算下一次（V1.358）。

    ## ``dedupe`` 只拦「口语里重复说」（V1.383）

    去重防的是老板重说一遍（没听清、怕漏、手滑）。**显式命令不算**：
    ``/new 跑腿 | 买牛奶`` 说两遍就是要建两条 —— 那是他指着要新建，
    被合并掉等于「我说的它没做」。所以命令层传 ``dedupe=False``。
    """
    from ..cli.parse import (
        parse_date_expr,
        parse_delay,
        parse_recurrence,
        parse_time_expr,
        strip_delay_frame,
    )

    task_kind = kind if isinstance(kind, TaskKind) else TaskKind(kind)

    # 「记一件事：……」这类**说话的开场白**不该进标题（V1.336）。
    # 真机上它是这么出现的：点按钮「记一件事」→ 回一句「记一件事：周五前把
    # 合同发给张总」→ 库里那条事务就叫「记一件事：周五前把合同发给张总」。
    # 收在这一处而不是各入口各剥一遍：三个入口都从这里进（V1.237）。
    text = strip_write_prefix(text)

    # 时长必须**在剥标题之前**读（V1.371 踩过：先剥、后读，剥完只剩
    # 「看日报」，于是这句话不再有时长，提醒那一格空着落下 —— 而回执
    # 照样说「记下了」）。
    delay = parse_delay(text)
    spoken = text  # 剥过标题的 text 已经没有「提醒我」了，判形状要用原话
    # 有提醒形状的时长句，时间会被写进 ``reminder_time``，标题里就不必再说
    # 一遍。没有提醒形状的（「十分钟后开会」）**必须留着** —— 那条待办没有
    # 时间字段，剥掉之后「十分钟后」这个信息就真没了（V1.371 实测返修）。
    delay_is_a_reminder = delay is not None and any(
        word in spoken for word in ("提醒我", "叫我", "喊我", "通知我", "再提醒")
    )

    today = clock.today()

    # 「提前半小时提醒我」是**提前量**，不是「几点开会」（V1.435）。
    # 必须在 ``refine_title`` 之前剥：模型的标题就是从这句话改写的，
    # 剥在后面等于剥给模型看不见 —— 真机标题于是成了「评审提前」。
    lead = _lead_time(text)
    if lead is not None:
        text = lead[1] or text

    # 重复句的**时间前缀不进标题**（V1.358）：日期与周期已经在「提醒」
    # 那一格说清楚了，标题里再写一遍就成了「每天八点提醒你喝水」这种念稿子。
    # 必须在 ``refine_title`` 之前剥 —— 模型的标题是从这句话里改写的，
    # 剥在后面等于剥给模型看不见。
    spec = parse_recurrence(text, today)
    if spec is not None:
        bare = _strip_recurring_prefix(text)
        if bare and bare != text:
            text = bare
    elif delay_is_a_reminder:
        # 相对时长那一类同样不念稿子（V1.371）：回执会写「11:00 提醒你」，
        # 标题里再来一句「十分钟后提醒看日报」就是同一件事说两遍。
        # 实测原话：「记下了，十分钟后提醒你看日报，排在今天，今天 12:53
        # 提醒你」—— 老板听到的是三个时间点。
        bare = strip_delay_frame(text)
        if len(bare) >= 2:
            text = bare

    # ── 锁外：网络 ────────────────────────────────────────────────────
    resolved_title = title if title is not None else llm.refine_title(text)
    # 模型的标题偶尔把「提醒我」照抄进来（它读的就是原话）；标题是**事情**，
    # 提醒另有一格，所以这里再摘一遍（V1.391）。
    bare_title = _drop_remind_words(resolved_title)
    if len(bare_title) >= _MIN_RECURRING_TITLE:
        resolved_title = bare_title
    # 「地点在他办公室」这一句要跟着事情走（V1.428）：真机原话
    # 「下周二上午十点和张总开会，地点在他办公室」—— 记下来的标题只有
    # 「和张总开会」，地点整个丢了，那天到了楼下还得回头翻微信。
    # 只认**显式**的「地点/会议室 + 在/是/定在」：这条形没有歧义；
    # 从句子里猜「在哪儿」会猜错（「在电话里」「在会上」都不是地点）。
    resolved_title, place = _fold_place(resolved_title, spoken)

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
            follow_up_at=_default_follow_up(clock.now()),
        )

    # 重复提醒（V1.358）：「每天早上八点提醒我看日报」若只说成一次性提醒，
    # 明天响过就再也不会响，而用户以为自己在办一件长期的事。
    rule = None
    recurring: str | None = None
    if spec is not None:
        from .recurrence import RecurrenceRule, local_zone_name

        rule = RecurrenceRule(
            kind=spec.kind,
            time=spec.time,
            timezone=local_zone_name(),
            weekdays=spec.weekdays,
        )
        recurring = _recurring_phrase(rule)

    due = None
    reminder = None
    parsed_time = parse_time_expr(text, scheduled or today)
    if parsed_time is not None:
        if task_kind is TaskKind.REMINDER or rule is not None:
            # 带重复的一句话必定是提醒（「每天八点提醒我」哪怕模型判成
            # 动作，用户的意思也是到点叫他），所以规则在时按提醒落。
            #
            # 曾试过「原话里没有提醒词就不认提醒格」（V1.415 草案），被
            # 两条老契约测试挡住：「后天下午三点把材料发给财务，周五前必须
            # 给到」读作三点叫他、周五前得完。同一句话两种读法都通，改动
            # 面却铺到全部记事路径 —— 撤掉，只留半天那一刀。
            reminder = parsed_time
        else:
            due = parsed_time
    if lead is not None and reminder is not None:
        # 「提前半小时提醒我」：提醒落在**会前**，不是会开始的那一刻
        # （V1.435）。原来 15:00 的会、15:00 才叫他，等于没提前。
        reminder = reminder - lead[0]
    elif lead is not None and due is not None:
        # 这句话的形状是「截止」而不是「提醒」，但一句「提前半小时提醒我」
        # 就是明说要叫 —— 提前量在，「叫他的时刻」就该落下（截止仍留着）。
        reminder = due - lead[0]
    if rule is None:
        # 「周五前必须给到他」里的**交期**（V1.403）。此前它只落成排期，
        # 于是「今天该做什么」永远看不到它 —— 到周五才发现还没动，那时
        # 已经晚了。有截止词才是截止：「周五开会」是那天做，「周五前给他」
        # 是那天之前得完。
        #
        # V1.412 起**不再要求「句子里没有钟点」**：真机「后天下午三点把材料
        # 发给财务，周五前必须给到」两个时刻都有，旧判据（``parsed_time is
        # None``）让整句的交期丢掉，回执写着「排在后天，没设截止」——
        # 他明明说了周五前，而那条事务从此没有交期。两个时刻落在两格：
        # 钟点是**叫他的时刻**，日子是**得办完的那天**。
        if any(w in text for w in _DEADLINE_WORDS):
            day = _deadline_day(text, today)
            if day is not None and day >= today:
                if parsed_time is None:
                    due = datetime.combine(day, _DEADLINE_CLOCK)
                elif parsed_time.date() < day:
                    # 钟点比交期早：钟点搬去「叫他的时刻」，交期归那一格。
                    reminder = parsed_time
                    due = datetime.combine(day, _DEADLINE_CLOCK)
                elif due is None:
                    # 钟点落在交期那天，但它自己进了「提醒」那一格（模型把
                    # 这句判成提醒）：交期仍然要单独落下，否则「什么时候交」
                    # 只能答「到点会提醒你」，交期又丢了。
                    due = datetime.combine(day, _DEADLINE_CLOCK)
                # 钟点本来就落在交期那天：``due`` 已经停在那天，不必再盖
                # 一层 23:59 —— 他说的三点就是三点。
    if parsed_time is None and rule is None and scheduled is not None:
        # 半天粒度（V1.415）：「明天上午给财务」只有日子没有钟点，此前落成
        # 一条没有截止的待办，回执说「排到明天」—— 他说的是上午，不是随便
        # 哪一刻。**两格都填**：交期取半天末尾（上午 = 12:00 前），提醒取
        # 半天开头（上午 = 09:00 叫他）。真机第一次只填了提醒那一格
        # （模型把这类句子判成 reminder），回执成了「明天 09:00 提醒你」——
        # 那回答的是「什么时候叫」，他问的是「什么时候得给完」。
        half_due = half_day_clock(text)
        if half_due is not None and (
            due is None
            or (due.date() == scheduled and due.time() == _DEADLINE_CLOCK)
        ):
            due = datetime.combine(scheduled, half_due)
        if task_kind is TaskKind.REMINDER and reminder is None:
            half_reminder = half_day_clock(text, reminder=True)
            if half_reminder is not None:
                reminder = datetime.combine(scheduled, half_reminder)
    if task_kind is TaskKind.REMINDER and reminder is None and scheduled is not None:
            # 「提醒我周五问一下李总」（V1.427）：只说了哪一天、没说几点。
            # 补早上九点，**而且回执要念出来** —— 猜一个时刻可以，悄悄猜
            # 不行。已经过去的那一天（「提醒我今天」）不补：那时补出来的
            # 是个永远不会响的时刻，回执会替它说谎。
            guess = datetime.combine(scheduled, _DEFAULT_REMINDER_CLOCK)
            if guess > clock.now():
                reminder = guess
    if parsed_time is None and rule is None and reminder is None:
        # 「十分钟后提醒我看日报」（V1.369）。这类句子没有钟点，这里过去
        # 认不出来，于是它落成一条**没有时间的待办**：回执说「还没排日子」，
        # 而用户听到的是「十分钟后会叫我」—— 说了做不到，比不记更糟。
        #
        # 两个条件都要：有时长、有**提醒形状**。「十分钟后开会」没有提醒
        # 形状，它只是在描述以后的事，落成待办就是对的。
        if delay_is_a_reminder:
            reminder = clock.now() + delay
            if scheduled is None:
                scheduled = reminder.date()
    if rule is not None:
        # 有规则时，**下一次由规则算**，不用 parse 出来那个时刻：早上十点
        # 说「每天八点」，parse 给的是「今天八点」—— 一个已经过去、永远
        # 不会响的时刻。规则知道跳过今天。
        reminder = rule.next_after(clock.now())
        if parse_date_expr(text, today) is None and default_day is None:
            # 原话没说哪天（「每天八点提醒我看日报」）：排期就跟着下一次走，
            # 今天已过点就落在明天，别让它挂在今天这一屏上装样子。
            scheduled = reminder.date()

    # 标题开头那串「日子 + 钟点」剥掉（V1.392）：排期与提醒两格已说完。
    # 周期那一路已经在上面剥过（``_strip_recurring_prefix``），不重复。
    if spec is None and (scheduled is not None or reminder is not None):
        bare = _strip_when_prefix(resolved_title)
        if bare != resolved_title and len(bare) >= _MIN_RECURRING_TITLE:
            resolved_title = bare
    if scheduled is None and task_kind is TaskKind.REMINDER and reminder is not None:
        scheduled = reminder.date()
    if scheduled is None and reminder is not None:
        scheduled = reminder.date()
    if scheduled is None and due is not None and due.date() <= today:
        # 只说了钟点、钟点落在今天（V1.446）：「下午三点见客户」此前落成
        # ``scheduled_for=None`` + ``due_time=今天 15:00``，回执写着「还没排
        # 日子，今天不用惦记它，15:00 前截止」—— 前半句和后半句自相矛盾；
        # 更糟的是它**不进今天那一屏**，于是「我接下来该干什么」答「今天没有
        # 排进来的事务」，紧接着又补一句「还有「下午三点见客户」今天就要交，
        # 它没排在清单里」。同一屏自己打自己的脸。
        #
        # 判据只看「钟点落在今天或更早」：交期在将来、日子没说的话，仍按
        # 「没排日子」处理（「周五前给他」那种是交期，不是排期）。
        scheduled = due.date() if due.date() < today else today

    # ── 锁内：角色解析 + 建事务的三条语句 ─────────────────────────────
    with lock:
        # **同一件事说两遍不该变成两条**（V1.383）。放在锁内是因为
        # 「查重 → 建」必须是一个原子动作：两条消息同时到（手滑重复发）
        # 时，锁外查重会双双查空、双双建出 —— 症状正好是这个 bug 本身。
        same = None
        if dedupe:
            same = _same_open_task(tasks, resolved_title, scheduled, reminder)
        if same is not None:
            return Capture(
                task=same,
                scheduled=getattr(same, "scheduled_for", None),
                due=getattr(same, "due_time", None),
                reminder=getattr(same, "reminder_time", None),
                waiting_on=getattr(same, "waiting_on", None),
                duplicate=True,
            )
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
        if rule is not None:
            # 装规则顺便把 ``reminder_time`` 对齐到下一次（V1.357 修好的
            # 就是这条路：naïve 时刻原先是直接抛异常的）。放在 create
            # 之后而不是之前：规则要挂在已有的事务上。
            task = tasks.set_reminder_rule(task.id, rule)
            reminder = task.reminder_time

    return Capture(
        task=task,
        scheduled=scheduled,
        due=due,
        reminder=reminder,
        waiting_on=waiting_on,
        recurring=recurring,
    )
