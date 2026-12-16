"""「明天有什么」要答明天（V1.393）。

原先词表里只有「今天」，「明天上午有什么」于是掉进 ``_route`` 末尾那个
兜底（``inferred=True``）—— 答的是**今天**。空库时最刺眼：

    问：明天上午有什么
    答：今天没有排进来的事务。

一句话里两个日子，用户只会记住「没有」。

这一组钉住四件事：
1. 明天有安排 → 答明天的那几件，日期说法是「明天」；
2. 明天空、今天有事 → 答明天空，**不**把今天的事端出来充数；
3. 带「安排」也算问明天（「明天有什么安排」的「安排」原先会被 today 抢走）；
4. 记事句里的「明天」不许被当成提问。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.chat import _TOMORROW_ASKS, _TOMORROW_WORDS


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(datetime(2026, 12, 16, 8, 30)))
    app.roles.create("工作", note="预算 材料 财务 张总 李总")
    return app


class TestTomorrowIsAnotherDay:
    def test_it_lists_the_day_asked_about(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("明天上午有什么")
            assert "跟张总对预算" in reply.text, reply.text
            assert "今天" not in reply.text, reply.text
        finally:
            app.close()

    def test_empty_tomorrow_does_not_borrow_today(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("今天下午三点把材料发给财务")
            reply = app.chat.respond("明天有什么")
            assert "把材料发给财务" not in reply.text, reply.text
            assert "明天" in reply.text, reply.text
        finally:
            app.close()

    def test_the_word_arrange_does_not_steal_it(self, tmp_path: Path) -> None:
        """「安排」在 ``_TODAY_WORDS`` 里 —— 明天这一句必须排在它前面。"""
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("明天有什么安排")
            assert "跟张总对预算" in reply.text, reply.text
            assert "今天" not in reply.text, reply.text
        finally:
            app.close()

    def test_capture_sentences_are_not_questions(self, tmp_path: Path) -> None:
        """「明天上午十点跟张总对预算」照旧是记事 —— 不许被当成查明天。"""
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("明天上午十点跟张总对预算")
            assert reply.kind.value == "recorded", reply.text
            assert len(app.tasks.list_open()) == 1
        finally:
            app.close()

    def test_the_word_tables_stay_closed_sets(self) -> None:
        """两个词表都是封闭集 —— 「明天」不靠包含别的词才成立。"""
        assert "明天" in _TOMORROW_WORDS
        assert "有什么" in _TOMORROW_ASKS

    def test_several_is_one_sentence_not_a_catalogue(self, tmp_path: Path) -> None:
        """多件时说成一句话，不排 1. 2.（V1.393 真机返修）。

        条目本来就在气泡下面摆着，再说一遍数字列表就是两份清单。
        """
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            app.chat.respond("明天下午三点把材料给李总")
            reply = app.chat.respond("明天有什么")
            assert "1." not in reply.text and "2." not in reply.text, reply.text
            assert "跟张总对预算" in reply.text and "把材料给李总" in reply.text, reply.text
        finally:
            app.close()


class TestTheModelCanSayTomorrowToo:
    """模型那条路也得能答明天（V1.393）。

    规则层改好了，真机照样答今天 —— 因为 ``SCOPES`` 闭集里没有 tomorrow，
    模型最接近的一格只有 today。**闭集缺一格，等于把「答错」写进接口。**
    这三条钉住：闭集有这一格、反推得出这个动作、裁决出来的话能渲染成明天。
    """

    def test_scope_tomorrow_is_in_the_closed_set(self) -> None:
        from freeagent.services.dialogue import SCOPES

        assert "tomorrow" in SCOPES

    def test_the_plan_can_be_rendered(self) -> None:
        from freeagent.services.dialogue import VIEW_PHRASE, parse_plan

        plan = parse_plan({"move": "show", "scope": "tomorrow"}, open_tasks=[])
        assert plan is not None
        assert plan.move == "tomorrow"
        assert plan.scope == "tomorrow"
        phrase = VIEW_PHRASE[plan.move]
        assert any(word in phrase for word in _TOMORROW_WORDS), phrase
        assert any(word in phrase for word in _TOMORROW_ASKS), phrase

    def test_a_model_plan_answers_the_right_day(self, tmp_path: Path) -> None:
        """模型判出 tomorrow 时，渲染出来必须是明天那几件。"""
        from freeagent.services.dialogue import parse_plan

        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            plan = parse_plan({"move": "show", "scope": "tomorrow"}, open_tasks=[])
            assert plan is not None
            reply = app.chat._run_plan(plan, "明天上午有什么", (), "范里")
            assert reply is not None
            assert "跟张总对预算" in reply.text, reply.text
        finally:
            app.close()
