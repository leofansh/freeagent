"""上下午词只配给紧邻它的那个钟点（V1.381）。

真机原话（2026-12-15，Web 探针第三批）::

    我：明天十点我有别的安排，把张总那个挪到下午四点
    她：「明天上午十点跟张总碰头聊合同和报价」明天没变，10:00 改到 22:00 了。

句首的「十点」拿到了后文「下午」的那 +12，人说的下午四点成了晚上十点。
"""

from __future__ import annotations

from datetime import date, datetime

from freeagent.cli.parse import parse_time_expr

DAY = date(2026, 12, 16)


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 16, hour, minute)


class TestMeridiemBelongsToNearestClock:
    def test_two_times_in_one_sentence_do_not_mix(self) -> None:
        text = "明天十点我有别的安排，把张总那个挪到下午四点"
        assert parse_time_expr(text, DAY) == _at(10)

    def test_nearest_meridiem_wins(self) -> None:
        text = "早上八点开个碰头，下午四点再见一次"
        assert parse_time_expr(text, DAY) == _at(8)

    def test_meridiem_after_the_clock_does_not_apply(self) -> None:
        # 「十点」后面才出现「下午」，不能反过来染到前面那个钟点
        assert parse_time_expr("十点先开个短会，下午再细聊", DAY) == _at(10)

    def test_plain_afternoon_still_works(self) -> None:
        assert parse_time_expr("下午四点", DAY) == _at(16)
        assert parse_time_expr("明天下午三点给张总打电话", DAY) == _at(15)
        assert parse_time_expr("晚上八点提醒我", DAY) == _at(20)
        assert parse_time_expr("中午十二点吃饭", DAY) == _at(12)
        assert parse_time_expr("8点半开会", DAY) == _at(8, 30)

    def test_clock_without_any_meridiem_stays_as_is(self) -> None:
        assert parse_time_expr("明天十点开会", DAY) == _at(10)