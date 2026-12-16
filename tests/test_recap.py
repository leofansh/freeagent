"""「刚才我说了几件事」—— 交代过的事要能摆回来（V1.390）。

守的是什么
----------
真机一段连续对话（``tools/probe_secretary_chat.py``）：聊了两句、记了三件，
再问「刚才我说了几件事」，答的是

    刚才您只说了「今天好累」「你帮我盯着点」「明天几点有空」，
    没提具体要办的事。您指的是哪几件？

它读的是**最近三条对话**（还都是闲聊），而三件都在库里。这句话对老板的
意思是「我交代的你接住了吗」—— 答案是库里今天新建的那几条，不是窗口。
所以这句必须自己答；交给模型，它只会照着窗口说「你没提具体的事」。

反面同样重要：三条近似句各有专门出口，不许被这里截走 ——
「刚才说的那个改到四点」是改期、「刚才说的事还有几件没做」问未完成、
「刚才提醒我什么」查送达账。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.domain import TaskKind
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)


@pytest.fixture()
def app(tmp_path: Path):
    clock = FrozenClock(datetime(2026, 12, 16, 9, 0))
    built = build_app(tmp_path / "r.db", clock=clock, energy_windows=EnergyWindows())
    built.roles.create("工作", note="合同 报价单 预算")
    try:
        yield built
    finally:
        built.close()


def _three(app: App) -> None:
    for line in (
        "明天上午十点跟张总碰头，聊合同和报价",
        "后天下午三点把报价单发给财务",
    ):
        app.chat.respond(line)


class TestItPutsThemBack:
    def test_the_errands_come_back(self, app):
        _three(app)
        reply = app.chat.respond("刚才我说了几件事")
        assert "2 件" in reply.text, reply.text
        assert "张总" in reply.text and "报价单" in reply.text

    def test_each_line_says_its_day_once(self, app):
        _three(app)
        text = app.chat.respond("刚才我说了几件事").text
        for line in text.splitlines()[1:]:
            assert line.count("明天") <= 1 and line.count("后天") <= 1, line

    def test_nothing_recorded_says_so_plainly(self, app):
        """一句都没记的时候不许编 —— 也不许把闲聊说成「交代过」。"""
        app.chat.respond("今天好累")
        reply = app.chat.respond("刚才我说了什么")
        assert "还没记下" in reply.text, reply.text

    def test_a_dropped_one_is_still_counted(self, app):
        """放下不等于没说过 —— 少报一件，等于抹掉自己刚做的事。"""
        _three(app)
        target = [t for t in app.tasks.list_all() if "张总" in t.title][0]
        app.tasks.drop(target.id)
        text = app.chat.respond("刚才我说了几件事").text
        assert "2 件" in text, text
        assert "已放下" in text, text


class TestItDoesNotStealNeighbours:
    def test_a_move_with_a_pointer_is_still_a_move(self, app):
        """「刚才说的那个会改到四点」是改期（V1.374）—— 不许答成一份清单。"""
        _three(app)
        reply = app.chat.respond("刚才说的那个会改到下午四点")
        assert "都记下了" not in reply.text, reply.text

    def test_how_many_left_is_not_a_recap(self, app):
        """「刚才说的事还有几件没做」问的是未完成（V1.385），不是回顾。"""
        _three(app)
        reply = app.chat.respond("刚才说的事还有几件没做")
        assert "都记下了" not in reply.text
        assert "没弄完" in reply.text or "没做" in reply.text or "2" in reply.text

    def test_what_rang_goes_to_the_fired_ledger(self, app):
        """「刚才提醒我什么」查的是送达账（V1.368），不许被回顾截走。"""
        _three(app)
        reply = app.chat.respond("刚才提醒我什么")
        assert "都记下了" not in reply.text
        assert "提醒过" in reply.text

    def test_plain_chat_is_not_a_recap(self, app):
        """没有回指词 / 没有问数量，就不该接 —— 「今天好累」不是回顾。"""
        _three(app)
        reply = app.chat.respond("今天好累")
        assert "都记下了" not in reply.text


class TestOtherDaysAreNotToday:
    def test_yesterday_is_not_listed(self, app):
        """昨天记的今天不算「刚才交代的」—— 但也不该说成「一件都没记」。

        直接写库造一条「12-14 建的、排在今天」的事：``created_since`` 看的是
        建库时间，不是排期日 —— 两者混用会把它漏掉或错列。
        """
        role = app.roles.list_roles()[0].id
        old = app.tasks.create(
            "上周就交代的事", [role], kind=TaskKind.ACTION, scheduled_for=TODAY
        )
        app.conn.execute(
            "UPDATE tasks SET created_at = '2026-12-14T09:00:00' WHERE id = ?",
            (old.id,),
        )
        app.conn.commit()
        _three(app)
        text = app.chat.respond("刚才我说了什么").text
        assert "上周就交代的事" not in text
        assert "2 件" in text