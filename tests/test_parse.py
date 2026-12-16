"""中文时间表达解析测试。"""

from __future__ import annotations

from datetime import date, datetime, time

import pytest

from freeagent.cli.parse import (
    RecurringSpec,
    parse_date_expr,
    parse_recurrence,
    parse_time_expr,
)

TODAY = date(2026, 9, 26)  # 周六


@pytest.mark.parametrize(
    "text,expected",
    [
        ("今天要交", date(2026, 9, 26)),
        ("今日要交", date(2026, 9, 26)),
        ("昨天催过了", date(2026, 9, 25)),
        ("昨日催过了", date(2026, 9, 25)),
        ("明天要交", date(2026, 9, 27)),
        ("后天要交", date(2026, 9, 28)),
        ("大后天要交", date(2026, 9, 29)),
        ("3天后交", date(2026, 9, 29)),
        ("三天后交", date(2026, 9, 29)),   # V1.391 中文数字也认
        ("十天后交", date(2026, 10, 6)),
        ("2026-10-05 交", date(2026, 10, 5)),
        ("2026/10/05 交", date(2026, 10, 5)),
        # 2026-09-26 是周六，本周 = 09-21..09-27，下周 = 09-28..10-04
        ("下周一交", date(2026, 9, 28)),
        ("下周二交", date(2026, 9, 29)),
        ("下周日交", date(2026, 10, 4)),
        # 裸「周X」：本周内优先；「周六」就是今天；「周日」是明天（仍属本周）
        ("周六交", date(2026, 9, 26)),
        ("周日交", date(2026, 9, 27)),
        # 裸「周五」已过（昨天），顺延一周
        ("周五交", date(2026, 10, 2)),
    ],
)
def test_parse_date(text, expected):
    assert parse_date_expr(text, TODAY) == expected


def test_no_date_returns_none():
    assert parse_date_expr("写个周报", TODAY) is None
    assert parse_date_expr("", TODAY) is None


def test_invalid_iso_date_returns_none():
    assert parse_date_expr("2026-13-45 交", TODAY) is None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("下午三点提醒", time(15, 0)),
        ("上午9点提醒", time(9, 0)),
        ("晚上8点半", time(20, 30)),
        ("15:00 提醒", time(15, 0)),
        ("15：30 提醒", time(15, 30)),
        ("中午12点", time(12, 0)),
        ("夜里11点", time(23, 0)),
    ],
)
def test_parse_time(text, expected):
    got = parse_time_expr(text, TODAY)
    assert got is not None
    assert got.time() == expected
    assert got.date() == TODAY


def test_no_time_returns_none():
    assert parse_time_expr("下周再说", TODAY) is None


def test_out_of_range_hour_returns_none():
    assert parse_time_expr("99:00", TODAY) is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("十", 10), ("一", 1), ("九", 9),
        ("十一", 11), ("十九", 19),
        ("二十", 20), ("三十", 30), ("九十", 90),
        ("二十三", 23), ("三十五", 35),
        ("9", 9), ("15", 15),
    ],
)
def test_chinese_numerals(raw, expected):
    from freeagent.cli.parse import _cn_number

    assert _cn_number(raw) == expected


def test_cn_number_rejects_nonsense():
    from freeagent.cli.parse import _cn_number

    assert _cn_number("零一") is None
    assert _cn_number("猫") is None


@pytest.mark.parametrize(
    "text,expected",
    [
        # 「上周X」= 上一自然周的第 X 天（V1.355）。此前被认成「本周X」——
        # 那是**未来**的日子，而说话人指的是过去。
        ("上周三", date(2026, 9, 16)),
        ("上个星期三", date(2026, 9, 16)),
        ("改到上周五", date(2026, 9, 18)),
        # 对照组：不带「上」的仍然按本周算，已过则顺延（既有行为）。
        ("周三", date(2026, 9, 30)),
        ("下周三", date(2026, 9, 30)),
    ],
)
def test_last_week_is_behind_us(text, expected):
    assert parse_date_expr(text, TODAY) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        # 往前的日子此前没登记（V1.355）：一句「改到前天」解析不出日子，
        # 过去日那道闸就认不出来 —— Web 实测正是从这一格漏过去的。
        ("前天", date(2026, 9, 24)),
        ("大前天", date(2026, 9, 23)),
        ("改到前天", date(2026, 9, 24)),
        ("改到大前天", date(2026, 9, 23)),
    ],
)
def test_the_days_before_yesterday(text, expected):
    assert parse_date_expr(text, TODAY) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        # 「每天八点提醒我」—— 重复词 + 钟点 + 提醒意图，三样齐了才算（V1.358）。
        ("每天早上八点提醒我看日报", RecurringSpec("daily", "08:00", ())),
        ("每天 8:30 提醒我吃药", RecurringSpec("daily", "08:30", ())),
        # 没说钟点：给 09:00，回执会把钟点说出来，用户能当场纠。
        ("每天提醒我喝水", RecurringSpec("daily", "09:00", ())),
        # 每周X：星期几必须留住，否则「每周三」会变成「每天」。
        ("每周三下午三点提醒我跟产品对需求", RecurringSpec("weekly", "15:00", (3,))),
        ("每星期五上午十点提醒我写周报", RecurringSpec("weekly", "10:00", (5,))),
        # 工作日 = 每周五天的 weekly（V1.362）。三种说法都认。
        ("工作日早上九点提醒我看日报", RecurringSpec("weekly", "09:00", (1, 2, 3, 4, 5))),
        ("周一到周五下午六点提醒我复盘", RecurringSpec("weekly", "18:00", (1, 2, 3, 4, 5))),
        ("每个工作日九点提醒我打卡", RecurringSpec("weekly", "09:00", (1, 2, 3, 4, 5))),
        # 「星期三」的「天」不是「每天」：认错就成了一条天天响的闹钟。
        ("每星期三下午三点提醒我跟产品对需求", RecurringSpec("weekly", "15:00", (3,))),
    ],
)
def test_a_recurring_reminder_is_read(text, expected):
    assert parse_recurrence(text, TODAY) == expected


@pytest.mark.parametrize(
    "text",
    [
        # 陈述日常，不是叫我定闹钟 —— 少了这道闸，「我每天都在写周报」
        # 会被落成一条每天九点响的提醒。
        "我每天都在写周报",
        # 每周X 却没给钟点：不拿 09:00 硬套，宁可问一句。
        "每周三提醒我跟产品对需求",
        # 工作日照样要钟点（V1.362）：道理同上。
        "工作日提醒我看日报",
        # 没有重复词。
        "明天下午三点提醒我开会",
        # 「经常」不是周期。
        "经常提醒我自己喝水",
    ],
)
def test_a_recurring_reminder_is_not_guessed(text):
    assert parse_recurrence(text, TODAY) is None

