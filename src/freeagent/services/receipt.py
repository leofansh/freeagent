"""记完一件事，回执怎么说。

**为什么单独成文件（V1.338）**：同一句话在飞书里回的和在 Web 里回的不是一段
文字 —— Web 走 :meth:`ChatService._record`，飞书走 :meth:`Repl._create`，两份
实现各自拼句子。V1.335–337 把 Web 那份改成了人话，飞书那边仍在念：

    已记下：周五前把合同发给张总
      形状 动作｜状态 待办｜角色 工作
      已排到 2026-12-18
      提到 张总，可挂关系账（/contact 张总）
      id=21a533f2729d4a9c8e9fddb9dad1729b

「形状」「id=」「/contact」这三样，用户一样也用不上；日期还是库里格式。
**两份实现是这件事反复复发的原因**，所以把这一句话收在这一处，两个入口都调它
（终端另有详细块，见 ``Repl._create`` 的注释 —— 终端要 id 去敲命令）。
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

__all__ = ["receipt_line", "recurring_words", "speak_day", "space_before"]

_WEEKDAY_WORD = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日"}

#: 「这一天之内」的截止占位（V1.403）：只说日子没说钟点时用它。
_DAY_END = time(23, 59)


def recurring_words(rule: Any) -> str:
    """重复规则说人话：「每天 08:00」「每周三 09:00」（V1.358）。

    **不带时区**。``RecurrenceRule.describe()`` 写成「每天 08:00
    （Shanghai）」，那是配置排查看的；用户要确认的是「它到底几点叫我」。
    """
    hhmm = rule.time[:5]
    if rule.kind == "daily":
        return f"每天 {hhmm}"
    if tuple(rule.weekdays) == (1, 2, 3, 4, 5):
        # 「每周一、周二、周三、周四、周五 09:00」没人这么说话（V1.362）。
        return f"工作日 {hhmm}"
    days = "、".join(f"周{_WEEKDAY_WORD[d]}" for d in rule.weekdays)
    return f"每{days} {hhmm}"


def speak_day(day: date, today: date) -> str:
    """日期说人话：「今天 / 明天 / 后天 / 周五 / 下周一 / 12 月 18 日」。

    **为什么不一律写月日（V1.389）**：真机上记三件事，回执念的是
    「排到 12 月 18 日」「排到 12 月 21 日」—— 老板心里想的是「后天」
    「下周一」。月日要他去换算，而换算这一步本该是我做的。
    只有**一眼看不出是哪天**的时候才退回月日（两周以外、更早的过去）。
    """
    delta = (day - today).days
    if delta == 0:
        return "今天"
    if delta == 1:
        return "明天"
    if delta == 2:
        return "后天"
    if delta == 3:
        return "大后天"
    if delta == -1:
        return "昨天"
    if delta == -2:
        return "前天"
    # 同一周内还没到周末：说周几最省事（「周五」比「12 月 18 日」好认）。
    week_span = 6 - today.weekday()  # 距本周日还有几天
    if 0 < delta <= week_span:
        return f"周{_WEEKDAY_WORD[day.isoweekday()]}"
    if week_span < delta <= week_span + 7:
        return f"下周{_WEEKDAY_WORD[day.isoweekday()]}"
    return f"{day.month} 月 {day.day} 日"


def space_before(words: str) -> str:
    """日期词前面要不要一个空格（V1.389）。

    「改到周五」「改到后天」不加，「改到 12 月 18 日」要加 —— 中文里只有
    阿拉伯数字开头才需要那一格。**原先按词表判断**（只放行今天/明天/昨天），
    于是新增的「后天」「下周一」全被塞进了空格：「改到 下周一了」。
    """
    return " " if words[:1].isdigit() else ""


def _scheduled_phrase(day: date, today: date) -> str:
    words = speak_day(day, today)
    return f"排到{space_before(words)}{words}"


def already_had_line(
    *,
    title: str,
    today: date,
    scheduled: date | None = None,
    reminder: datetime | None = None,
    waiting_on: Any = None,
) -> str:
    """「这条已经在册上了」怎么说（V1.383）。**两个入口共用这一份。**

    老板把同一句话重说一遍，多半是**不确定记没记上** —— 一句「已经记下
    了」正好回答那个不确定。但不能只说这一句：得把**哪天、几点**摆出来，
    他才判断得出是不是同一件（同名不同日是新事，本来就不该去重）。

    也**不许**装成刚记下的：那会让他以为多了一条，去屏上找时找不到。
    """
    when = ""
    if reminder is not None:
        when = f"{speak_day(reminder.date(), today)} {reminder:%H:%M}"
    elif scheduled is not None:
        when = speak_day(scheduled, today)
    tail = f"（{when}）" if when else ""
    if waiting_on is not None:
        who = getattr(waiting_on, "who_or_what", "")
        if who:
            return f"「{title}」已经在册上了{tail}，在等{who}。不用再记一遍。"
    return f"「{title}」已经在册上了{tail}，不用再记一遍。"


def receipt_line(
    *,
    title: str,
    today: date,
    role_names: str = "",
    waiting_on: Any = None,
    scheduled: date | None = None,
    due: datetime | None = None,
    reminder: datetime | None = None,
    recurring: str | None = None,
    clash_title: str = "",
) -> str:
    """一句话回执：**先说记成了什么**，再一句人话讲清时间与归属。

    顺序是有讲究的：用户要确认的永远是「它把我那句记成什么了」，所以标题在最前；
    其余（哪个脉络、排到哪天、什么时候提醒）是次要信息，跟在破折号后面。

    ``recurring``（V1.358）是「每天 08:00」这样的说法，有它时**顶掉**
    「08:00 提醒你」：同一句里两句话都说「八点」，一句说天天、一句说一次，
    读的人只会记住后一句 —— 而那正是错的。
    """
    clean = (title or "").strip().rstrip("。")
    bits: list[str] = []
    if role_names:
        bits.append(role_names)
    if waiting_on is not None:
        who = getattr(waiting_on, "who_or_what", "") or ""
        bits.append(f"在等 {who}".strip())
        # 等候**必须有跟进时刻**，而且要说出来（V1.441）：该看 / 催办 / 今日
        # 提示三处的判据都是「跟进时刻已过」，所以一条没有跟进时刻的等候
        # 记进库之后**再也不会出现**。默认两天后问一句 —— 但不说出来，就成
        # 了替他做主且不告诉他。
        follow = getattr(waiting_on, "follow_up_at", None)
        if follow is not None:
            when = speak_day(follow.date(), today)
            bits.append(f"{when} {follow:%H:%M} 我问你一句".lstrip())
    # 提醒就落在排期那一天时，「排到 X，X 10:00 提醒你」是同一个日子说两遍
    # （V1.389）。只说提醒那一句 —— 它把日子和钟点一起说清了。
    day_said_elsewhere = reminder is not None and scheduled == reminder.date()
    if scheduled is not None and not day_said_elsewhere:
        bits.append(_scheduled_phrase(scheduled, today))
    elif scheduled is None and waiting_on is None:
        # 必须明说：不说的话用户记完再问「今天该做什么」看不到它，会再记一遍。
        # 说人话（V1.367）：「这一屏」是界面里的词，老板不看界面结构，他要
        # 知道的是「今天要不要惦记这件事」。
        #
        # 等候不说这句（V1.441）：「在等财务，后天九点我问你一句，还没排日子，
        # 今天不用惦记它」—— 后半句和前半句互相打脸。等候不是「没排期」，
        # 是**卡在别人手上**，它本来就不该进今天的排期。
        bits.append("还没排日子，今天不用惦记它")
    if due is not None:
        # 说得出是哪天（V1.403）：只说「23:59 前截止」在跨天时等于没说日子，
        # 而 23:59 是我们自己填的「这一天之内」占位 —— 把分钟念出来，用户
        # 会以为他定了一个精确到分钟的截止。
        when = speak_day(due.date(), today)
        if due.time() == _DAY_END:
            bits.append(f"{when}前得完")
        elif due.date() != today:
            bits.append(f"{when} {due:%H:%M} 前截止")
        else:
            bits.append(f"{due:%H:%M} 前截止")
    if recurring:
        bits.append(f"{recurring} 提醒你")
    elif reminder is not None:
        # 跨天要说日子（V1.369）：「两小时后提醒我」在晚上十一点说，落到的是
        # 明天 01:00 —— 只念「01:00 提醒你」会读成今天凌晨，方向反了。
        if reminder.date() != today:
            bits.append(f"{speak_day(reminder.date(), today)} {reminder:%H:%M} 提醒你")
        else:
            bits.append(f"{reminder:%H:%M} 提醒你")
    tail = f" —— {'，'.join(bits)}。" if bits else "。"
    line = f"已记下：{clean}{tail}"
    if clash_title:
        # 那一刻已经有别的事（V1.392）。这一句**不在破折号里**：它是另一件事，
        # 不是这条事务的属性。模板这条路也要说 —— 模型措辞被退回时走的就是
        # 这里，只修模型那条路等于「有人在时秘书会说话，没人在时不说话」。
        line += f"那个点你已经有「{clash_title}」了。"
    return line