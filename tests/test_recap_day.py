"""「昨天我交代了什么」要答昨天（V1.393）。

第五批真机探针（空库 → 记一条周会 → 问这句）读到的是：

    » 昨天我交代了什么     (route=all)
    还没结束的有 1 件：
    · 下周一　每周一早上九点提醒开周会

那条周会是**今天**建的。日期错（把今天算成昨天）、口径错（问「交代了
什么」答「还没结束的有几件」），而句子读起来完全正常 —— 这类错用户
不会回头核。

根因有两层：① ``_RECAP_POINTERS`` 只有「刚才/刚刚」，这句落进
``_ALL_WORDS``；② 就算规则层认了，模型那边也会先把它判成
``show scope=all``，于是 ``_run_plan`` 直接渲染，走不到规则链。

这一组钉住：词表认了、窗口按词算、模型判成 all 时也答那天的账。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.chat import _RECAP_POINTERS, _recap_window
from freeagent.services.dialogue import parse_plan

_TODAY = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(_TODAY))
    app.roles.create("工作", note="预算 材料 财务 张总 李总 周会")
    return app


class TestTheWindowFollowsTheWord:
    def test_yesterday_and_the_day_before_are_recognised(self) -> None:
        assert "昨天" in _RECAP_POINTERS
        assert "前天" in _RECAP_POINTERS

    def test_the_window_is_one_whole_day(self) -> None:
        label, start, end = _recap_window("昨天我交代了什么", _TODAY.date())
        assert label == "昨天"
        assert end - start == timedelta(days=1)
        assert start.date() == (_TODAY - timedelta(days=1)).date()

    def test_just_now_stays_today(self) -> None:
        label, _start, _end = _recap_window("刚才我说了什么", _TODAY.date())
        assert label == "今天"


class TestItAnswersThatDay:
    def test_yesterday_empty_does_not_borrow_today(self, tmp_path: Path) -> None:
        """今天记的不能算成昨天的交代 —— 这正是探针里那条错。"""
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("以后每周一早上九点提醒我开周会")
            reply = app.chat.respond("昨天我交代了什么")
            assert "开周会" not in reply.text, reply.text
            assert "昨天" in reply.text, reply.text
        finally:
            app.close()

    def test_the_model_plan_also_answers_that_day(self, tmp_path: Path) -> None:
        """模型判成 ``show scope=all`` 时，也得答那天的账。

        模型看不见 ``tasks.created_at``，它答「还没结束的有几件」不是偷懒
        而是没有别的数据可用。所以这个判据要在 ``_run_plan`` 里就拦住。
        """
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("以后每周一早上九点提醒我开周会")
            plan = parse_plan({"move": "show", "scope": "all"}, open_tasks=[])
            assert plan is not None
            reply = app.chat._run_plan(plan, "昨天我交代了什么", (), "范里")
            assert reply is not None
            assert "开周会" not in reply.text, reply.text
            assert "昨天" in reply.text, reply.text
        finally:
            app.close()

    def test_today_still_shows_what_was_just_recorded(self, tmp_path: Path) -> None:
        """「刚才我说了什么」照旧答今天 —— 扩了指针不能把原来那句弄坏。"""
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("刚才我交代了什么")
            assert "跟张总对预算" in reply.text, reply.text
            assert "今天" in reply.text, reply.text
        finally:
            app.close()