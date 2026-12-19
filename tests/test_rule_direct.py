# -*- coding: utf-8 -*-
"""定向约定问询（V1.518）：「报价单该发给谁」答已定规矩，不落到事务状态。"""

from __future__ import annotations

from freeagent.app import App


def _remember(app: App, content: str, kind: str = "约定") -> None:
    app.memory.add(content, kind=kind, source_ref="test")


class TestRuleDirectAsk:
    def test_问句命中对应规矩回喂(self, app: App, roles) -> None:
        _remember(app, "报价单一律发给财务")
        reply = app.chat.respond("报价单该发给谁")
        assert "财务" in reply.text, reply.text
        assert reply.kind.value == "answer"

    def test_没有相关规矩如实说没定过(self, app: App, roles) -> None:
        _remember(app, "报价单一律发给财务")
        reply = app.chat.respond("合同该发给谁")
        assert "还没定过" in reply.text, reply.text
        assert reply.kind.value == "clarify"

    def test_不相干规矩不被配到一起(self, app: App, roles) -> None:
        _remember(app, "张总的事先看")
        reply = app.chat.respond("报价单该发给谁")
        assert "张总" not in reply.text, reply.text
        assert "还没定过" in reply.text, reply.text

    def test_去向疑问不被记成待办(self, app: App, roles) -> None:
        _remember(app, "报价单一律发给财务")
        before = len(app.tasks.list_all())
        app.chat.respond("报价单该发给谁")
        assert len(app.tasks.list_all()) == before
