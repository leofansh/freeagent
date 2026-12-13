"""模型说「拿不准」时，必须**问**而不是**记**（V1.329 守界）。

## 这条口子是怎么漏的

链路两段各看一次意图：

1. ``Repl._natural`` 先 ``resolve_intent`` —— 模型真返回了 ``unknown``；
2. 它随即调 ``app.chat.respond(text)``，而 ``respond`` **自己又分一遍类**
   （规则层兜底是 RECORD）。

于是模型的 ``unknown`` 在第二段被规则层推翻，句子照旧落成一条事务。
**不抛异常、不写日志**，症状只有「它又乱记了一条」—— 和从来没接模型
一模一样。所以修法不是「多问一句」，而是 ``uncertain=True`` 让第二段
**停止重新分类**。

## 这里钉什么

- ``uncertain=True`` 时那句「明天下午三点给张总打电话」**一条都不建**，
  且回的是带选项的澄清；
- 同一句 ``uncertain=False``（Web / 飞书正常路）照旧记 —— 不能顺手把
  主路也改成反问；
- 精确规则不被 ``uncertain`` 冲掉：「你好」仍是问候，「撤回」仍能撤回；
- Repl 这条真路：模型 ``unknown`` → 库里零新增；模型抛异常 → 回落规则，
  行为与从前一致（失败方向两个都保守，但**不是一个**）。
"""

from __future__ import annotations

import io

import pytest

from freeagent.app import App
from freeagent.cli.app import Repl
from freeagent.services.chat import ChatReplyKind
from freeagent.services.llm import RuleBasedProvider
from freeagent.services.llm.provider import IntentGuess, IntentKind

SENTENCE = "明天下午三点给张总打电话"


@pytest.fixture()
def app(tmp_path):
    from freeagent.app import build_app

    a = build_app(tmp_path / "u.db")
    yield a
    a.close()


class TestRespondStopsGuessing:
    def test_uncertain_asks_and_records_nothing(self, app):
        before = len(app.tasks.list_all())
        reply = app.chat.respond(SENTENCE, uncertain=True)
        assert reply.kind is ChatReplyKind.CLARIFY, reply.kind
        assert len(app.tasks.list_all()) == before, (
            "模型已经说拿不准，这里不许再把它记成事务"
        )
        joined = " ".join(reply.suggestions or ())
        assert "记一件事" in joined
        assert any(k in joined for k in ("今天", "全部未结束")), reply.suggestions

    def test_same_sentence_still_records_without_the_flag(self, app):
        """基线：主路行为一点没改 —— 否则这一刀把正常记事也拆了。"""
        before = len(app.tasks.list_all())
        reply = app.chat.respond(SENTENCE)
        assert reply.kind is not ChatReplyKind.CLARIFY, reply.text
        assert len(app.tasks.list_all()) == before + 1

    def test_greeting_is_not_hijacked(self, app):
        """精确规则先走：拿不准的是开放说法，不是「你好」。"""
        reply = app.chat.respond("你好", uncertain=True)
        assert reply.kind is ChatReplyKind.ANSWER, reply.kind
        assert "记下来" in reply.text

    def test_undo_still_undoes(self, app):
        app.chat.respond(SENTENCE)
        before = len(app.tasks.list_all())
        reply = app.chat.respond("撤回", uncertain=True)
        assert reply.kind is not ChatReplyKind.CLARIFY, reply.text
        assert len(app.tasks.list_all()) == before - 1


class _UnknownLLM(RuleBasedProvider):
    """模型的意见就是「拿不准」（``source="model"`` 才算真意见）。

    继承规则实现只为拿 ``classify`` / ``phrase`` 这些无关方法 —— 本测试要
    证明的是那条 ``unknown`` 意见有没有被第二次分类推翻，其余能力不该
    由替身缺方法而失败（那会把「路走到一半炸了」误诊成「修好了」）。
    """

    name = "unknown-stub"
    can_classify_intent = True

    def __init__(self) -> None:
        self.calls: list[str] = []

    def classify_intent(self, text: str, context: str = "") -> IntentGuess:
        self.calls.append(text)
        return IntentGuess(
            kind=IntentKind.UNKNOWN, confidence=0.2, source="model"
        )


class _BrokenLLM(RuleBasedProvider):
    name = "broken-stub"
    can_classify_intent = True

    def classify_intent(self, text: str, context: str = ""):
        raise RuntimeError("模型挂了")


def _repl(tmp_path, llm, *, routing=True) -> tuple[Repl, io.StringIO, App]:
    from dataclasses import replace

    from freeagent.app import build_app

    a = build_app(tmp_path / "r.db", llm=llm)
    # ``Config`` 是 frozen 的：要改开关就换一份，别去改字段。
    # V1.332 起默认开，所以关掉这一路也必须**显式**写 False。
    a.config = replace(a.config, llm_intent_routing=routing)
    buf = io.StringIO()
    return Repl(a, out=buf), buf, a


class TestReplRoute:
    def test_model_unknown_records_nothing(self, tmp_path):
        llm = _UnknownLLM()
        repl, buf, a = _repl(tmp_path, llm)
        try:
            before = len(a.tasks.list_all())
            repl.handle(SENTENCE)
            out = buf.getvalue()
            assert llm.calls, "开关开了、模型有意见能力，就该真问一次"
            assert "没把握" in out, out
            assert len(a.tasks.list_all()) == before, (
                "Repl 的 UNKNOWN 分支必须传 uncertain=True —— "
                "否则 ChatService 重分一次类就把它记下了"
            )
        finally:
            a.close()

    def test_model_failure_falls_back_to_rules(self, tmp_path):
        """模型挂了不等于不能记事：回落规则基线，行为与从前一致。"""
        repl, buf, a = _repl(tmp_path, _BrokenLLM())
        try:
            before = len(a.tasks.list_all())
            repl.handle(SENTENCE)
            assert len(a.tasks.list_all()) == before + 1
            assert "没把握" not in buf.getvalue()
        finally:
            a.close()

    def test_flag_off_never_calls_model(self, tmp_path):
        llm = _UnknownLLM()
        repl, buf, a = _repl(tmp_path, llm, routing=False)
        try:
            repl.handle(SENTENCE)
            assert llm.calls == []
        finally:
            a.close()