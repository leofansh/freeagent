# -*- coding: utf-8 -*-
"""同一句话，三个入口给同一个结果（V1.342）。

用户的判据只有一句：**飞书和 Web 只是两个接口，交互效果应该类似。**
此前不是 —— ``ChatService.respond``（Web）先问模型，``Repl._natural``
（终端 / 飞书）先走 ``try_view`` 的规则。于是「帮我把所有事务清空」在
Web 上得到「删除我不做」、在飞书里得到一串清单，两边都不报错，用户
看到的是「同一个秘书在两台机器上不一样」。

这里量的不是话术，是**顺序**：模型说话时它说了算，规则只在它没说话时接手。
"""

from __future__ import annotations

import io
from datetime import datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock


class _PlanLLM:
    """替身：只会 ``plan_turn``，原样回一份 JSON。"""

    def __init__(self, payload):
        self.payload = payload
        self.calls: list[str] = []

    def can_plan_turn(self) -> bool:
        return True

    def plan_turn(self, system: str, user: str):
        self.calls.append(user)
        return self.payload


class _DumbLLM:
    """替身：连 ``can_plan_turn`` 都没有 —— 规则链必须照旧兜住。"""


@pytest.fixture
def seeded(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 14, 9, 0))
    app = build_app(tmp_path / "d.db", clock=clock)
    role = app.roles.create("工作", note="")
    report = app.tasks.create("写销售周报", [role.id])
    app.tasks.schedule(report.id, clock.today())
    return app, report


def _repl(app):
    buf = io.StringIO()
    return Repl(app, out=buf), buf


def _say(repl, buf, text) -> str:
    buf.seek(0)
    buf.truncate(0)
    repl.handle(text)
    return buf.getvalue()


class TestTheModelSpeaksFirst:
    def test_the_repl_lets_the_model_take_a_view_question(self, seeded):
        """``try_view`` 认得的句子也先交模型 —— 顺序不同就是结果不同。"""
        app, report = seeded
        app.chat._llm = _PlanLLM({"move": "reply", "reply": "在的，你说。"})
        repl, buf = _repl(app)
        out = _say(repl, buf, "全部未结束的事")
        assert "在的" in out
        assert report.title not in out

    def test_the_same_sentence_gives_the_same_answer_on_both_entries(self, seeded):
        app, report = seeded
        app.chat._llm = _PlanLLM({"move": "today", "confidence": 0.9})
        web = app.chat.respond("今天都有啥")
        repl, buf = _repl(app)
        out = _say(repl, buf, "今天都有啥")
        assert report.title in web.text and report.title in out

    def test_clearing_everything_is_not_taken_by_the_view_on_either_entry(self, seeded):
        """真机原句：Web 早就不做，飞书曾被只读视图接走、回一串清单。"""
        app, _ = seeded
        app.chat._llm = _PlanLLM({"move": "all", "confidence": 0.9})
        web = app.chat.respond("帮我把所有事务清空")
        repl, buf = _repl(app)
        out = _say(repl, buf, "帮我把所有事务清空")
        assert "删" in web.text and "删" in out
        assert "写销售周报" not in out

    def test_a_delete_is_refused_even_if_the_plan_says_record(self, seeded):
        app, _ = seeded
        app.chat._llm = _PlanLLM({"move": "record", "confidence": 0.99})
        repl, buf = _repl(app)
        out = _say(repl, buf, "删掉这条事务")
        assert "Web" in out
        assert len(app.tasks.list_open()) == 1  # 一条都没多、也没少


class TestTheRulesStillCatchWhenTheModelCannotSpeak:
    def test_a_provider_without_plan_capability_falls_back(self, seeded):
        app, report = seeded
        app.chat._llm = _DumbLLM()
        repl, buf = _repl(app)
        out = _say(repl, buf, "全部未结束的事")
        assert report.title in out

    def test_a_broken_plan_falls_back(self, seeded):
        app, report = seeded
        app.chat._llm = _PlanLLM(RuntimeError("超时"))
        repl, buf = _repl(app)
        out = _say(repl, buf, "全部未结束的事")
        assert report.title in out