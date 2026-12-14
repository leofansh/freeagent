"""答复像人说话，不像查询结果（V1.335）。

来由是用户的一张真机截图 —— 他问「今天有什么安排?」，拿到的是：

    2026-12-14 有 1 件事，按信号排：
    1. 明天下午三点给张总回电话（23 分）—— 排在今天
    （启发式提示，不是评分）

他的评价只有一句：**「感觉还是像个工具，不是和一个智能体在交流」**。
这句话是对的，而且不是文风问题 —— 那三段分别暴露了三件内部事实：

* ``2026-12-14`` 是数据库里的日期，人问的是「今天」；
* 「按信号排」是排序模块的口径名，用户不知道什么叫信号；
* ``（23 分）`` 是打分器的输出。**分数是内部信号**，用户要知道的是
  「哪件先动、为什么」，给个分数等于让他去理解我们的实现。

所以这一刀只改「怎么说」，不动「排什么」：视图、权重、顺序一个字节都不变。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.services.sorting import DISCLAIMER_MARKER as DISCLAIMER_NEEDLE
from freeagent.services.clock import FrozenClock


@pytest.fixture
def app(tmp_path):
    clock = FrozenClock(datetime(2026, 9, 26, 14, 0))
    return build_app(tmp_path / "a.db", clock=clock)


@pytest.fixture
def one(app):
    """今天只有一件 —— 单件不该被编成列表。"""
    role = app.roles.create("工作", note="")
    task = app.tasks.create("给张总回电话", [role.id])
    app.tasks.schedule(task.id, app.clock.today())
    return app


@pytest.fixture
def many(app):
    """今天三件 —— 多件才需要编号。"""
    role = app.roles.create("工作", note="")
    for title in ("给张总回电话", "修窗户螺丝", "写销售周报"):
        task = app.tasks.create(title, [role.id])
        app.tasks.schedule(task.id, app.clock.today())
    return app


class TestOneThing:
    def test_one_thing_is_not_a_list(self, one):
        """只有一件时不分条编号 —— 一条编号列表是报表的形状，不是说话的形状。"""
        text = one.chat.respond("今天有什么安排").text
        assert "今天就一件：" in text
        assert "1." not in text

    def test_no_score_in_the_answer(self, one):
        """分数不进答复。"""
        text = one.chat.respond("今天有什么安排").text
        assert " 分）" not in text and "分，" not in text
        assert "按信号排" not in text

    def test_still_says_it_is_a_heuristic(self, one):
        """免责标记一字不改地留着（12.x 契约：排序必须自报「不是评分」）。"""
        assert DISCLAIMER_NEEDLE in one.chat.respond("今天有什么安排").text


class TestManyThings:
    def test_many_things_are_numbered_with_a_count(self, many):
        text = many.chat.respond("今天有什么安排").text
        assert text.startswith("今天有 3 件")
        assert "\n1. " in text and "\n3. " in text

    def test_each_line_keeps_its_reason(self, many):
        text = many.chat.respond("今天有什么安排").text
        assert "—— " in text, "理由要跟在同一行，不能只留标题"

    def test_disclaimer_is_the_last_line(self, many):
        lines = many.chat.respond("今天有什么安排").text.splitlines()
        assert lines[-1].startswith("（")
        assert DISCLAIMER_NEEDLE in lines[-1]


class TestEmptyDay:
    def test_empty_day_does_not_start_with_an_iso_date(self, app):
        text = app.chat.respond("今天有什么安排").text
        assert text.startswith("今天没有排进来的事务")
        assert "2026-09-26" not in text


class TestWhy:
    def test_why_does_not_lead_with_a_score(self, many):
        reply = many.chat.respond("为什么这条排第一")
        assert "分，来自" not in reply.text
        assert "排在这儿，是因为" in reply.text
        assert DISCLAIMER_NEEDLE in reply.text


class TestDayWords:
    """日期说人话：今天 / 明天 / 昨天 / 具名日期。"""

    def test_today_tomorrow_yesterday(self, app):
        day = app.chat._day_words
        assert day(date(2026, 9, 26)) == "今天"
        assert day(date(2026, 9, 27)) == "明天"
        assert day(date(2026, 9, 25)) == "昨天"

    def test_far_dates_are_named(self, app):
        assert app.chat._day_words(date(2026, 10, 1)) == "10 月 1 日"