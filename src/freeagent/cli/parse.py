"""输入解析：把中文口语里的时间表达解析成日期/时刻。

只做**输入解析**，属于 CLI 层职责，不含任何业务判断。
刻意保持小而可预测：解析不出来就返回 ``None``，绝不猜。

三处易错点在此处理：
* ``大后天`` 必须先于 ``后天`` 匹配，否则会少一天；
* ``下周三`` 指「下一自然周的周三」，不是「三天后的周三」—— 以周一为周首；
* 中文数字时刻（「下午三点」「8点半」）与阿拉伯数字混用。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import NamedTuple
import logging

log = logging.getLogger(__name__)

__all__ = [
    "RecurringSpec",
    "has_period_word",
    "is_done_count_question",
    "is_fired_question",
    "is_habit_statement",
    "is_recurring_change",
    "is_recurring_skip",
    "is_recurring_stop",
    "is_snooze_request",
    "is_time_change",
    "parse_date_expr",
    "parse_delay",
    "parse_recurrence",
    "parse_time_expr",
    "strip_delay_frame",
]

_WEEKDAY_MAP = {
    "一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6,
    "1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 5, "7": 6,
}

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

_ISO_DATE_RE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
_MONTH_DAY_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
# 「三天后」「3 天后」都算（V1.391）。字符类内联写，因为 ``_NUM`` 在本文件
# 靠下处才定义，而这条正则要先于它出现。
_DAYS_CN_CLASS = "0-9〇零一二两三四五六七八九十"
_N_DAYS_RE = re.compile(rf"([{_DAYS_CN_CLASS}]{{1,3}})\s*天[后之]?后")
_NEXT_WEEKDAY_RE = re.compile(r"下+周\s*([一二三四五六日天1-7])")
#: 「上周三」= **上一自然周**的周三（V1.355）。必须排在 ``_THIS_WEEKDAY_RE``
#: 前面：后者的前瞻只排除「下」，会把「上周三」认成「本周三」—— 那多半
#: 是个**未来**的日子，而用户说的是过去。
_LAST_WEEKDAY_RE = re.compile(r"上(?:个)?(?:周|星期)\s*([一二三四五六日天1-7])")
_THIS_WEEKDAY_RE = re.compile(r"(?<!下)周\s*([一二三四五六日天1-7])")
_MERIDIEM_RE = re.compile(r"(上午|早上|早晨|中午|下午|傍晚|晚上|夜里)")

#: 「每天 / 每日 / 天天」（V1.358）。只认**明确的重复词**，不认「总是」这类
#: 语气词 —— 猜错了会变成天天响的提醒，那是很难受的一种错。
_EVERY_DAY_RE = re.compile(r"每(?:天|日)|天天")
#: 「每周三 / 每星期三」。星期几单独抓，允许「每周三、周五」只认第一个 ——
#: 一句话里两个星期几的复述（「每周一和周三」）先不做，宁可只说一个。
_EVERY_WEEK_RE = re.compile(r"每(?:周|星期)\s*([一二三四五六日天1-7])")
#: 「工作日 / 周一到周五」（V1.362）。这是每周五天的规则，落地就是
#: ``weekly`` + ``(1..5)`` —— 不新造一种 kind：新 kind 要在 recurrence、
#: 措辞、推进三处各写一遍，而它本来就是 weekly 的一个取值。
_WORKDAY_RE = re.compile(
    r"工作日|每周一(?:到|至|~|-)?周五|周一到周五|周一至周五|星期一到星期五"
)
_WORKDAYS = (1, 2, 3, 4, 5)
#: 没给钟点时的默认时刻。「每天提醒我看日报」没说几点，全天才给人添乱
#: 也不合适 —— 早上九点是「上班第一眼」的常识值，回执会把钟点说出来，
#: 用户不同意会当场纠正。
_DEFAULT_RECURRING_TIME = "09:00"
#: 「重复」还得带**提醒意图**才算（V1.358）。「我每天都在写周报」是在陈述
#: 一个事实，不是叫我每天九点喊他 —— 少了这道闸，那句会被落成一条
#: 每天响的提醒。
_REMIND_WORDS = ("提醒", "叫我", "喊我", "通知我")

_NUM = r"[0-9〇零一二两三四五六七八九十]"
_CLOCK_RE = re.compile(
    rf"(?<![\d])({_NUM}{{1,3}})\s*[:：点時时]\s*({_NUM}{{1,3}}|半)?\s*分?"
)

# 长表达必须排在前面：「大后天」不能被「后天」抢先匹配。
_DATE_TOKENS: tuple[tuple[str, int], ...] = (
    ("大后天", 3),
    ("后天", 2),
    # 「明早 / 明晚 / 明儿」都是明天（V1.432）。真机「明早八点提醒我带合同」
    # 这一句一个日期词都认不出，于是**排到当天**、回执照写「明早八点」——
    # 说的人和听的人都在说明天，库里存的是今天。
    ("明儿个", 1),
    ("明早", 1),
    ("明晚", 1),
    ("明儿", 1),
    ("明天", 1),
    ("明日", 1),
    ("今天", 0),
    ("今日", 0),
    ("今早", 0),
    ("今晚", 0),
    ("今儿", 0),
    ("昨天", -1),
    ("昨日", -1),
    ("昨早", -1),
    ("昨晚", -1),
    # 往前的日子此前没登记（V1.355）：一句「改到前天」于是**解析不出日子**，
    # 过去日那道闸就认不出来 —— 实测在 Web 上正好从这一格漏过去。
    # 「大前天」必须排在「前天」前面，否则会少两天。
    ("大前天", -3),
    ("前天", -2),
)


def _cn_number(raw: str) -> int | None:
    """中文数字转 int。

    正确处理：十=10、十一=11、二十=20、二十三=23、三十五=35。
    注意「二十」是 20 而不是 30 —— 尾字为「十」时不做 +10。
    """
    if raw.isdigit():
        return int(raw)
    if raw in _CN_DIGITS:
        return _CN_DIGITS[raw]
    if len(raw) == 2:
        head, tail = raw[0], raw[1]
        if head == "十":  # 十一..十九
            d = _CN_DIGITS.get(tail)
            return 10 + d if d is not None else None
        if tail == "十":  # 二十..九十
            d = _CN_DIGITS.get(head)
            return d * 10 if d is not None else None
    if len(raw) == 3 and raw[1] == "十":  # 二十三..九十五
        a, b = _CN_DIGITS.get(raw[0]), _CN_DIGITS.get(raw[2])
        if a is not None and b is not None:
            return a * 10 + b
    return None


def _week_start(today: date) -> date:
    """本周一。"""
    return today - timedelta(days=today.weekday())


def parse_date_expr(text: str, today: date) -> date | None:
    """从文本里抽出一个日期。抽不出返回 ``None``。"""
    iso = _ISO_DATE_RE.search(text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError as exc:
            log.warning("【parse_date_expr】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            return None

    for token, offset in _DATE_TOKENS:
        if token in text:
            return today + timedelta(days=offset)

    # 「12 月 18 日」（V1.373）。回执里一直在说「12 月 18 日」，而这一层
    # 只认 ISO 与相对日子 —— 于是用户照着回执里的写法说一遍，反而解析不出。
    # 年份取最近的那一次：说「1 月 5 日」时若是 12 月，那是明年。
    month_day = _MONTH_DAY_RE.search(text)
    if month_day:
        month, day = int(month_day.group(1)), int(month_day.group(2))
        for year in (today.year, today.year + 1):
            try:
                candidate = date(year, month, day)
            except ValueError as exc:
                log.warning("【parse_date_expr】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                return None
            if candidate >= today - timedelta(days=1):
                return candidate

    n_days = _N_DAYS_RE.search(text)
    if n_days:
        # 「三天后」也是人话（V1.391）：此前只认阿拉伯数字，「三天后跟设计
        # 对一下方案」被记成「还没排日子」—— 说了日子，秘书不该当没听见。
        count = _cn_number(n_days.group(1))
        if count:
            return today + timedelta(days=count)

    # 「下周X」= 下一个自然周里的第 X 天，不是「最近的 X」
    next_weekday = _NEXT_WEEKDAY_RE.search(text)
    if next_weekday:
        target = _WEEKDAY_MAP[next_weekday.group(1)]
        return _week_start(today) + timedelta(days=7 + target)

    # 「上周X」= 上一自然周里的第 X 天（V1.355）
    last_weekday = _LAST_WEEKDAY_RE.search(text)
    if last_weekday:
        target = _WEEKDAY_MAP[last_weekday.group(1)]
        return _week_start(today) - timedelta(days=7) + timedelta(days=target)

    # 裸「周X」：本周内就用本周，已过则顺延一周（今天不算「已过」）
    this_weekday = _THIS_WEEKDAY_RE.search(text)
    if this_weekday:
        target = _WEEKDAY_MAP[this_weekday.group(1)]
        candidate = _week_start(today) + timedelta(days=target)
        if candidate < today:
            candidate += timedelta(days=7)
        return candidate

    return None


class RecurringSpec(NamedTuple):
    """一句话里的「重复」意图：``("daily", "08:00", ())``。

    刻意不返回 :class:`~freeagent.services.recurrence.RecurrenceRule` ——
    这一层只管**听懂**，时区与合法性校验在 services 那边。每周几用 ISO
    记法（1=周一 … 7=周日）。
    """

    kind: str
    time: str
    weekdays: tuple[int, ...]


def parse_recurrence(
    text: str, today: date, *, require_intent: bool = True
) -> RecurringSpec | None:
    """从原话里认出「每天 / 每周X」，外加钟点（V1.358）。

    「每天早上八点提醒我看日报」如果说不出这件事有重复，它就会落成**一次
    性**提醒 —— 明天响过就再也不会响，而用户以为自己在办一件长期的事。
    这是目前唯一一条通往 ``set_reminder_rule()`` 的路。

    三条克制：

    * **钟点跟着 ``parse_time_expr`` 走**，不另写一套。它已经处理了
      「下午三点」「8 点半」这些说法，两份实现必然分叉。
    * 没说钟点就给 09:00（见 ``_DEFAULT_RECURRING_TIME``），并且回执必须
      把这个钟点说出来，用户才有机会纠。
    * 认不出就返回 ``None``，绝不猜。「经常」「老是」不是周期；
      「我每天都在写周报」这种**陈述**也不算 —— 要有提醒意图词。

    ``require_intent=False``（V1.399）只给「换周期」那条路用：他说的
    「改成每周二早上九点」是在改**已有的**那条提醒，句子里自然没有
    「提醒我」这几个字；把它当成「没有意图」就只能在反问之后无从落库，
    真机里于是被下一句当成改期、把日子挪走而周期没动。
    """
    if require_intent and not any(w in text for w in _REMIND_WORDS):
        return None
    workday = _WORKDAY_RE.search(text)
    weekly = _EVERY_WEEK_RE.search(text)
    daily = _EVERY_DAY_RE.search(text)
    if workday is not None:
        # 「工作日」是每周的五天，落地就是 weekly + (1..5)（V1.362）。
        # 排在 weekly 之前：「周一到周五」里也有「周一」这种片段。
        kind = "weekly"
        weekdays: tuple[int, ...] = _WORKDAYS
    elif weekly is not None:
        target = _WEEKDAY_MAP[weekly.group(1)]
        kind = "weekly"
        weekdays = (target + 1,)  # 0-based → ISO
        # 「每周」本身是重复词，但「每天」不会与它同时出现；顺序上先周后日，
        # 因为「每周三下午三点」里也含「天」（「星期三」的「天」是另一个字）。
    elif daily is not None:
        kind = "daily"
        weekdays = ()
    else:
        return None

    clock = parse_time_expr(text, today)
    if clock is not None:
        hhmm = f"{clock.hour:02d}:{clock.minute:02d}"
    elif kind == "daily":
        hhmm = _DEFAULT_RECURRING_TIME
    else:
        # 每周X 却连钟点都没给：不能拿 09:00 硬套 —— 那等于替用户定了
        # 「每周三九点」。说清规矩、让他补一句，比悄悄定一个强。
        return None
    return RecurringSpec(kind=kind, time=hhmm, weekdays=weekdays)


_STOP_WORDS = ("不用", "不要", "别再", "别", "取消", "停掉", "停了", "停", "撤", "关掉", "去掉")
_CHANGE_WORDS = ("改成", "改到", "改为", "换成", "变成", "调成")
#: 「改**那一条**」得先指得出那一条（V1.399 真机）。
#:
#: 「以后」原先在这张改动词表里，于是「以后每天下午三点提醒我喝水」被当成
#: 「改周会的钟点」—— 回执说「「每周一早上九点提醒开周会」以后每天 15:00
#: 提醒你」，而用户要的是一条新的。判据改成：有改动词，或者「以后」+ 指代。
#: 只有「以后」而不指谁 = 交代一条新的，那条路归 capture。
_POINTER_WORDS = ("这条", "那条", "这个", "那个", "刚才那", "刚才那个")


def has_period_word(text: str) -> bool:
    """这句话里有没有「每天 / 每周X / 工作日」这种周期词（V1.359 / V1.362）。"""
    if _WORKDAY_RE.search(text) is not None:
        return True
    return _EVERY_DAY_RE.search(text) is not None or _EVERY_WEEK_RE.search(text) is not None


def is_recurring_stop(text: str) -> bool:
    """「不用每天提醒了」「取消每周三的提醒」—— 要把规则**停掉**（V1.359）。

    只看词面，不看语义深浅：周期词 + 停用词就认。认错的代价可控 ——
    调用方**定不到目标就什么都不做**（不猜），所以「别每天加班了」这种
    陈述句最多落回模型，不会被当成取消指令执行。
    """
    if not has_period_word(text):
        return False
    return any(w in text for w in _STOP_WORDS)


def is_recurring_change(text: str) -> bool:
    """「改成每周一早上九点」「以后每天八点提醒我」—— 要**换规则**（V1.359）。

    同样只认词面：周期词 + 改动词。真正落不落，看能不能定到那条已经
    带规则的事务 —— 定不到就当普通一句话交给模型，不硬改。
    """
    if not has_period_word(text):
        return False
    if any(w in text for w in _CHANGE_WORDS):
        return True
    # 「以后」单独出现只说明他交代的是**往后一直这样**，不代表要动库里那条；
    # 得再有一个指代词，才够得着「改那一条」（V1.399）。
    return "以后" in text and any(w in text for w in _POINTER_WORDS)


def parse_time_expr(text: str, day: date) -> datetime | None:
    """从文本里抽出一个时刻（日期部分由 ``day`` 给出）。

    上下午词只对**紧邻它**的那个钟点生效（V1.381）。原先二者各搜各的
    （取全句第一个上下午词 + 全句第一个钟点），一句话里出现两个时间
    就会错配 —— 实测「明天十点我有别的安排，把张总那个挪到下午四点」
    被解析成 **22:00**：句首的「十点」拿到了后文「下午」的 +12。改期
    于是把张总那件挪到了晚上十点，回执还理直气壮地说「10:00 改到
    22:00 了」。人说的是下午四点。
    """
    clock = _CLOCK_RE.search(text)
    if clock is None:
        return None
    # 往前看 8 个字找上下午词，取最近的一个；同一子句里正常就 1–3 个字
    # （「明天下午三点」「早上八点半」「晚上 8 点」）。
    window = text[max(0, clock.start() - 8) : clock.start()]
    nearby = _MERIDIEM_RE.findall(window)
    marker = nearby[-1] if nearby else None
    hour = _cn_number(clock.group(1))
    if hour is None:
        return None
    raw_minute = clock.group(2)
    if raw_minute is None:
        minute = 0
    elif raw_minute == "半":
        minute = 30
    else:
        parsed = _cn_number(raw_minute)
        if parsed is None:
            return None
        minute = parsed

    if marker is not None:
        if marker in ("下午", "傍晚", "晚上", "夜里") and hour < 12:
            hour += 12
        elif marker == "中午" and hour < 12:
            hour = 12
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return datetime.combine(day, time(hour=hour, minute=minute))


_SKIP_WORDS = ("这次", "这一次", "那一回", "跳过", "先别", "暂时别", "下次别")
_REMIND_ISH = ("提醒", "叫", "喊", "通知")


_HABIT_MARKS = ("在", "都", "总是", "老是", "习惯")


def is_habit_statement(text: str) -> bool:
    """「我每天都在写周报」—— 在说**情况**，不是在交代一件事（V1.361）。

    这句话里有周期词，所以它一路滑到记事，被记成一条事务，标题还就是
    「每天都在写周报」（Web 实测）。它不是提醒（没有提醒意图词），也不是
    待办 —— 用户是在陈述自己的作息。

    判据刻意留一道口子：说了「记」或「提醒」就不算陈述（「记一下：每天
    写周报」是要记），问句也不算（「我每天都在写周报，算重复吗？」）。
    """
    if not has_period_word(text):
        return False
    if any(w in text for w in _REMIND_WORDS) or "记" in text:
        return False
    if text.strip().endswith(("吗", "？", "?")):
        return False
    return any(w in text for w in _HABIT_MARKS)


def is_recurring_skip(text: str) -> bool:
    """「明天这次别叫了」「这周先别提醒我」—— 跳过**最近这一次**（V1.361）。

    这一句和「停用」是两件事：停用把规则卸掉，跳过只是这一次不响，周期
    还在。所以判据里**必须有周期词的反面** —— 带「每天 / 每周」的一律归
    停用或换周期，否则「不用每天提醒了」会被当成跳过（明天不响、后天照响，
    而用户以为已经停了）。
    """
    if has_period_word(text):
        return False
    if "跳过" in text:
        return True
    if not any(w in text for w in _REMIND_ISH):
        return False
    return any(w in text for w in _SKIP_WORDS)


def is_time_change(text: str, today: date) -> bool:
    """「改成八点半」—— 只动钟点，周期和日子都不动（V1.360）。

    和另外两句的分界**必须靠日期**：

    * 「改成每周一早上九点」有周期词 → 换周期（``is_recurring_change``）；
    * 「改到明天下午三点」有日期 → 改期（``plan_mutation`` 的活）；
    * 「改成八点半」既没周期词也没日期 → 只动钟点。

    判据里那两个「没有」是关键。少了日期那一项，「改到明天下午三点」会
    被这里接走 —— 那条事务的日子没变，用户说的却是换一天。
    """
    if not any(w in text for w in _CHANGE_WORDS):
        return False
    if has_period_word(text):
        return False
    if parse_date_expr(text, today) is not None:
        return False
    return parse_time_expr(text, today) is not None


#: 数次数：几次 / 几回 / 几天 / 多少次。**必须与「还剩几天」分开**。
_COUNT_RE = re.compile(r"(几次|几回|几天|多少次|多少回|多少天)")
#: 「还剩几天」问的是将来的期限，不是过去做了几次。
_LEFT_RE = re.compile(r"(还剩|还剩几|还有几|剩几|要几天|多久)")
#: 「X **了** 几次 / 几天」—— 汉语里那个「了」就是「做过」。
#: 这一条比动词表重要得多：「打卡了几天」「读了几天」动词无穷，
#: 而结构只有这一个。
_COUNT_DONE_RE = re.compile(r"了\s*(几次|几回|几天|多少次|多少回|多少天)")
#: 没有「了」时的动词痕迹（「这周完成几次」「本月看了几次」）。
_COUNT_DONE_MARKS = ("做了", "做完", "完成", "办了", "弄完", "搞完", "搞定", "看了", "练了")


def is_done_count_question(text: str) -> bool:
    """这句在问「某个定期的事，做过几次」吗（V1.364）？

    为什么单独长一个判定，不走「问句 → 模型选视图」：答案在
    ``task_records`` 里，是**按类型数行数**。模型看不见记录表，
    让它答只能得到一个像样的数字 —— 这正是 V1.363 那条
    「裁决所需的信息在库里，就别问模型」的第四次兑现。

    三段都要过，缺一段就交回正常理解层：

    1. 有计数词（「几次/几天/多少次」）；
    2. 有做过的痕迹（「做了/完成/看了」）或点名了一条带规则的事；
    3. 不是问**还剩**多久（「这个月还剩几天」是期限，不是成绩）。

    第 2 段里那个「点名」由 chat 侧补：``这周日报几次`` 这种省略
    写法的动词被省掉了，但标题在库里点得着，那时按点名算。
    """
    if not _COUNT_RE.search(text):
        return False
    if _LEFT_RE.search(text):
        return False
    if _COUNT_DONE_RE.search(text):
        return True
    return any(w in text for w in _COUNT_DONE_MARKS)


#: 「十分钟」「半小时」「一个小时」「二十分钟」—— 一个数量 + 一个时间单位。
#:
#: 两条刻意的收紧：
#: * 「半」单列 —— 它不带数字，却是最常说的那个（「半小时」）；
#: * 单位只认「分钟」不认「分」—— 「八点十分提醒我」指的是钟点，
#:   把那个「分」当单位就会解析成「延后十分钟」（时间方向整个反了）。
_DELAY_RE = re.compile(r"(半|" + _NUM + r"{1,3}|\d+)\s*(?:个)?\s*(小时|钟头|分钟)")
#: 「过一会儿」「等一下」这种没给量的说法 —— 认得出来，但**不替他定**多少。
_VAGUE_DELAY = ("一会儿", "一会", "等下", "等一会", "稍后", "回头")
#: 延后句里必须有个提醒对象，否则「十分钟后开会」也会被接走。
_SNOOZE_MARKS = ("提醒", "叫我", "喊我", "通知我", "再叫")


def parse_delay(text: str) -> timedelta | None:
    """「十分钟 / 半小时 / 一个钟头」→ 时长；没给量返回 ``None``（V1.365）。

    返回 ``None`` 有两种情形，调用方要分开处理：句子**没提量**
    （「过一会儿」）时该问一句多久；**不是延后句**时压根不该走到这里。
    """
    found = _DELAY_RE.search(text)
    if not found:
        return None
    raw, unit = found.group(1), found.group(2)
    if raw == "半":
        amount = 0.5
    else:
        number = _cn_number(raw)
        if number is None:
            return None
        amount = float(number)
    if amount <= 0:
        return None
    minutes = amount * 60 if unit in ("小时", "钟头") else amount
    return timedelta(minutes=minutes)


def is_snooze_request(text: str) -> bool:
    """这句是「这一次晚点再叫我」吗（V1.365）？

    延后与另外三件事的分界（四个去向，缺一个就表达不了「我今天先不看，
    但别取消」）：

    * **做完**：这件事这一下不需要了；
    * **跳过**：这一次不要了，下一次照旧；
    * **改时间**：以后都改到那个点；
    * **延后**：还是它，只是晚一点 —— 句子形态是「时长 + 再叫我」。

    三段都要过：有提醒对象、有时长（或那个含糊的「一会儿」）、不是问句。
    「十分钟后提醒我」与「十分钟后开会」只差一个对象词，所以对象词是硬条件。
    """
    if not any(w in text for w in _SNOOZE_MARKS):
        return False
    compact = text.strip().rstrip("。！!")
    if compact.endswith("吗") or compact.endswith("？") or compact.endswith("?"):
        return False
    if compact.endswith("多久") or "多久" in compact:
        return False
    if _DELAY_RE.search(text):
        return True
    return any(w in text for w in _VAGUE_DELAY)


#: 延后句的「壳」：时长、`再`、`之后`、提醒动词。剥掉它们，剩下的才是
#: **宾语** —— 「十分钟后再提醒我**看日报**」的宾语是「看日报」。
_DELAY_FRAME = (
    "提醒我",
    "提醒一下我",
    "一声",
    "一下",
    "叫我",
    "喊我",
    "通知我",
    "再提醒",
    "再叫",
    "再喊",
    "再通知",
    "之后再",
    "以后",
    "之后",
    "过一会儿",
    "一会儿",
    "一会",
    "等下",
    "等一会",
    "稍后",
    "回头",
)


def strip_delay_frame(text: str) -> str:
    """把延后句的壳剥掉，只留宾语（V1.370）。

    用来回答一个问题：**这句话在说「还是那件事，晚点」，还是在说一件新事？**
    实测的那句是「两小时后提醒我给张总回电话」—— 它跟延后只差一个词，可
    它要的是一条新提醒。此前它被当成延后、定到了库里唯一那条带提醒的
    「看日报」上，于是回了「本来就在 12:51 叫你，不用再往后推」，而
    **那件事根本没记下来**。用户以为记下了。

    剥不干净不算错（剩下的文字只会让「是不是同一件事」更保守地判成
    不是），但**不许把宾语剥掉** —— 剥掉了就等于每句都算延后。
    """
    rest = _DELAY_RE.sub("", text)
    for word in _DELAY_FRAME:
        rest = rest.replace(word, "")
    # 单字的「再」只在剥完壳之后处理：它是延后的语气，不是宾语的一部分。
    rest = rest.replace("再", "")
    for word in ("分钟", "小时", "钟头", "个", "后", "，", "。", "！", "!", "？", "?", " "):
        rest = rest.replace(word, "")
    return rest.strip()


#: 「已经响过的那一次」的痕迹（V1.368）。这些词一出现，句子问的是**过去**，
#: 而 ``_REMINDER_WORDS`` 那条路只看未来 —— 于是「刚才提醒我什么」会被答成
#: 「接下来 14:30 有个会」，答非所问还不报错。
_PAST_REMINDER_MARKS = (
    "提醒过", "叫过", "响过", "刚才提醒", "刚刚提醒", "刚提醒", "之前提醒",
    "漏了", "漏掉", "错过", "没看见", "没看到", "没听见", "没听到", "没注意",
)
#: 没有「提醒」二字也在问同一件事的说法（「我今天漏了什么」）。
#: 只收**本身就指漏掉**的词，不收「没做」—— 那是清单，不是提醒。
_PAST_REMINDER_LOOSE = ("漏了", "漏掉", "错过", "没看见", "没听到", "没听见")


def is_fired_question(text: str) -> bool:
    """这句在问**已经响过**的提醒吗（V1.368）？

    与「有什么提醒」（``_REMINDER_WORDS``，看未来）是两件事，必须先分开：
    前者问「刚才那条说的什么」，后者问「接下来还有什么」。

    **祈使句一律不接**：「十分钟后再提醒我」「记得提醒我交表」里有「提醒」，
    但它们是要新设一条提醒，不是来查旧账的 —— 交给正常理解层。
    """
    compact = text.strip()
    if not compact:
        return False
    if not any(word in compact for word in _PAST_REMINDER_MARKS):
        return False
    # 带「再 / 以后 / 记得 / 帮我」的是在下单，不是在回忆。
    if any(word in compact for word in ("再提醒", "再叫", "以后", "记得", "帮我提醒")):
        return False
    # 过去标记里已经有「漏/错过/没看见」这几类时，「提醒」二字可以缺席。
    if any(word in compact for word in _PAST_REMINDER_LOOSE):
        return True
    return any(word in compact for word in ("提醒", "叫我", "叫", "响"))
