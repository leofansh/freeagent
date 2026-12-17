# -*- coding: utf-8 -*-
"""长文提待办（V1.504）：邮件 / 纪要 → 候选；明说记下来才落库。"""
from __future__ import annotations

from datetime import datetime

from freeagent.app import build_app
from freeagent.domain import TaskKind
from freeagent.services import digest
from freeagent.services.clock import FrozenClock

MAIL = (
    "主题：Q4 供应商对账\n"
    "各位：\n"
    "1. 请在本周三前把 Q4 对账单发给财务王姐；\n"
    "2. 下周一前回复客户报价单的最终折扣；\n"
    "3. 我们还在等法务回复合同条款；\n"
    "4. 谢谢大家，收到请回复。\n"
)


class _DigestLLM:
    def __init__(self, payload=None, exc: Exception | None = None):
        self.payload = payload
        self.exc = exc
        self.calls: list[tuple[str, str]] = []

    def can_extract_actions(self) -> bool:
        return True

    def extract_actions(self, system: str, user: str):
        self.calls.append((system, user))
        if self.exc is not None:
            raise self.exc
        return self.payload

    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess
        return ClassificationResult(
            kind="action", role_guesses=(RoleGuess("默认脉络", 0.9),), need_clarification=False,
        )

    def refine_title(self, text: str) -> str:
        return text


GOOD = {
    "items": [
        {"title": "把 Q4 对账单发给财务王姐", "due": "2026-12-16 18:00", "waiting_on": ""},
        {"title": "回复客户最终折扣", "due": "", "waiting_on": ""},
        {"title": "等法务回复合同条款", "due": "", "waiting_on": "法务"},
    ]
}


def _app(tmp_path, llm):
    app = build_app(tmp_path / "d.db", clock=FrozenClock(datetime(2026, 12, 14, 9, 0)))
    app.chat._llm = llm
    return app


class TestGate:
    def test_邮件加整理才算(self):
        assert digest.is_digest_request(MAIL + "\n看看这封邮件有什么要办的")
        assert digest.is_digest_request("整理成待办：周三前把合同发给张总，周五前回复报价")
        assert not digest.is_digest_request("我的邮件打不开了")
        assert not digest.is_digest_request("帮我整理一下待办")
        assert not digest.is_digest_request("记一下明天给张总回电话")
        assert not digest.is_digest_request("今天该做什么")

    def test_明说才记(self):
        assert digest.wants_write("把这封邮件整理成待办记下来")
        assert digest.wants_write("整理成待办：周三前发合同")
        assert not digest.wants_write("看看这封邮件有什么要办的")
        assert not digest.wants_write("这段纪要里要办什么")


class TestParseItems:
    def test_正常候选保留(self):
        items, problems = digest.parse_items(GOOD)
        assert [c.title for c in items] == [
            "把 Q4 对账单发给财务王姐", "回复客户最终折扣", "等法务回复合同条款",
        ]
        assert items[0].due == datetime(2026, 12, 16, 18, 0)
        assert items[2].waiting_on == "法务"
        assert problems == []

    def test_时间解不出不丢事只备注(self):
        items, _ = digest.parse_items({"items": [{"title": "交方案", "due": "下周三前"}]})
        assert items[0].title == "交方案" and items[0].due is None
        assert "下周三前" in items[0].note and "时间没听清" in items[0].note

    def test_空标题重复与坏形状都要报(self):
        items, problems = digest.parse_items(
            {"items": [{"title": ""}, {"title": "交方案"}, {"title": "交 方案"}, "x"]}
        )
        assert len(items) == 1
        assert any("没有标题" in p for p in problems)
        assert any("重复" in p for p in problems)
        assert any("不是对象" in p for p in problems)
        assert digest.parse_items({"oops": 1})[0] == []
        assert digest.parse_items([])[1]


class TestChat:
    def test_只看不记_一行不写(self, tmp_path):
        app = _app(tmp_path, _DigestLLM(GOOD))
        try:
            reply = app.chat.respond(MAIL + "\n看看这封邮件有什么要办的")
            assert "还没记" in reply.text
            assert "把 Q4 对账单发给财务王姐" in reply.text
            assert app.tasks.list_open() == []
        finally:
            app.close()

    def test_明说记下来才落库并逐条报(self, tmp_path):
        app = _app(tmp_path, _DigestLLM(GOOD))
        try:
            reply = app.chat.respond(MAIL + "\n把这封邮件整理成待办记下来")
            tasks = app.tasks.list_open()
            assert len(tasks) == 3
            by_title = {t.title: t for t in tasks}
            assert by_title["把 Q4 对账单发给财务王姐"].due_time == datetime(2026, 12, 16, 18, 0)
            assert by_title["等法务回复合同条款"].kind is TaskKind.WAIT
            assert by_title["等法务回复合同条款"].waiting_on.who_or_what == "法务"
            assert "已记下 3 件" in reply.text
            assert len(reply.items) == 3
        finally:
            app.close()

    def test_没有模型如实说一条不记(self, tmp_path):
        app = build_app(tmp_path / "d.db", clock=FrozenClock(datetime(2026, 12, 14, 9, 0)))
        try:
            app.chat._llm = None
            reply = app.chat.respond(MAIL + "\n把这封邮件整理成待办记下来")
            assert "没接上" in reply.text and "一条也没记" in reply.text
            assert app.tasks.list_open() == []
        finally:
            app.close()

    def test_模型报错如实说且不静默(self, tmp_path):
        app = _app(tmp_path, _DigestLLM(exc=RuntimeError("timeout")))
        try:
            reply = app.chat.respond(MAIL + "\n这把封邮件整理成待办记下来")
            assert "没读成" in reply.text and "一条也没记" in reply.text
            assert app.tasks.list_open() == []
        finally:
            app.close()

    def test_空手而归说没认出(self, tmp_path):
        app = _app(tmp_path, _DigestLLM({"items": []}))
        try:
            reply = app.chat.respond(MAIL + "\n把这封邮件整理成待办记下来")
            assert "没认出" in reply.text and app.tasks.list_open() == []
        finally:
            app.close()

    def test_部分条目无法用要报出来(self, tmp_path):
        payload = {"items": [{"title": "交方案"}, {"title": ""}]}
        app = _app(tmp_path, _DigestLLM(payload))
        try:
            reply = app.chat.respond(MAIL + "\n把这封邮件整理成待办记下来")
            assert len(app.tasks.list_open()) == 1
            assert "没办成的" in reply.text and "没有标题" in reply.text
        finally:
            app.close()