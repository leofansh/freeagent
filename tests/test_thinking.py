# -*- coding: utf-8 -*-
"""事务思维卡（V1.503）：四类复杂问句换骨架，日常事务不动。

钉住四件事：
* 只认四类明显在问判断的句子，普通记账 / 查询 / 收工不被错认；
* 裁决提示只在那一轮附卡，不改变 JSON 契约，且明令禁止把术语写进回话；
* ``missing_parts`` 拦「完全没按骨架」的答案，不误伤合格答案；
* 缺了重问一遍（只一遍），还缺就把「没按骨架答全」告诉老板，不静默。
"""
from __future__ import annotations

from datetime import datetime

from freeagent.app import build_app
from freeagent.services import thinking
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import build_messages


class TestJudge:
    def test_四类都能认出来(self):
        assert thinking.judge("要不要接这个单") == "决策"
        assert thinking.judge("这个项目该怎么推进") == "规划"
        assert thinking.judge("报价单为什么一直没有进展") == "排查"
        assert thinking.judge("三件事先做哪件") == "排序"

    def test_日常事务不被错认(self):
        for say in (
            "今天该做什么", "记一下明天下午三点跟张总开会", "有什么提醒",
            "把给张总回电话改到周五", "今天就这样，我先走了", "我回来了",
            "这件事不用再提醒我了", "给张总回电话标完成",
        ):
            assert thinking.judge(say) is None, say

    def test_决策优先于其他类(self):
        assert thinking.judge("要不要做，先做哪件") == "决策"


class TestPrompt:
    def test_复杂问句才附卡(self):
        system, _ = build_messages(
            "要不要接这个单", today=__import__("datetime").date(2026, 12, 14),
            open_tasks=[], roles=["工作"],
        )
        assert "像是在问「决策」" in system
        assert "如果做砸了" in system
        assert "不改变 JSON 格式" in system
        assert "不许把「第一性原理" in system
        assert '"move"' in system  # 输出契约没坏

    def test_日常句不附卡(self):
        system, _ = build_messages(
            "今天该做什么", today=__import__("datetime").date(2026, 12, 14),
            open_tasks=[], roles=["工作"],
        )
        assert "像是在问" not in system
        assert "思考骨架" not in system and "如果做砸" not in system

    def test_重问时点出缺什么(self):
        system, _ = build_messages(
            "要不要接这个单", today=__import__("datetime").date(2026, 12, 14),
            open_tasks=[], roles=["工作"], again="没提风险 / 代价这类思考依据",
        )
        assert "上一遍这几处不行" in system
        assert "没提风险" in system


class TestMissingParts:
    def test_空回答与光秃秃回答都不合格(self):
        assert thinking.missing_parts("决策", "")
        assert len(thinking.missing_parts("决策", "接吧")) == 2

    def test_合格回答不误伤(self):
        good = (
            "如果做砸，最可能卡在回款。建议先小批量试，代价是多花两周。"
            "我最不确定的是对方真实预算。"
        )
        assert thinking.missing_parts("决策", good) == []
        assert thinking.missing_parts("规划", "第一步先做样，第二步交给财务，卡点在预算。") == []
        assert thinking.missing_parts("排查", "已知周三交了，未知对方是否收到；可能是漏看，先查邮箱。") == []
        assert thinking.missing_parts("排序", "先做周报，因为周五截止；其余明天看。") == []

    def test_不是四类就不管(self):
        assert thinking.missing_parts("闲聊", "") == []


class _SeqLLM:
    """替身：按顺序吐出多份裁决，记录每次看到的 system。"""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.seen: list[str] = []

    def can_plan_turn(self) -> bool:
        return True

    def plan_turn(self, system: str, user: str):
        self.seen.append(system)
        return self.payloads[min(len(self.seen) - 1, len(self.payloads) - 1)]

    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess
        return ClassificationResult(
            kind="action", role_guesses=(RoleGuess("工作", 0.9),), need_clarification=False,
        )

    def refine_title(self, text: str) -> str:
        return text


def _wire(tmp_path, payloads):
    app = build_app(tmp_path / "t.db", clock=FrozenClock(datetime(2026, 12, 16, 9, 0)))
    app.roles.create("工作", note="")
    llm = _SeqLLM(payloads)
    app.chat._llm = llm
    app.chat.plan_mode = True
    return app, llm


class TestRetryOnce:
    def test_第一遍缺骨架就带着缺项重问(self, tmp_path):
        good = {
            "move": "reply",
            "reply": "如果做砸，最可能卡在回款。建议小批量试，代价是多花两周。我最不确定的是预算。",
            "confidence": 0.8,
        }
        app, llm = _wire(tmp_path, [{"move": "reply", "reply": "接吧", "confidence": 0.8}, good])
        try:
            reply = app.chat.respond("要不要接这个单")
            assert len(llm.seen) == 2, llm.seen
            assert "像是在问「决策」" in llm.seen[0]
            assert "上一遍这几处不行" in llm.seen[1]
            assert "回款" in reply.text, reply.text
            assert "没按骨架答全" not in reply.text, reply.text
        finally:
            app.close()

    def test_还缺就如实告诉老板(self, tmp_path):
        thin = {"move": "reply", "reply": "接吧", "confidence": 0.8}
        app, llm = _wire(tmp_path, [thin, thin])
        try:
            reply = app.chat.respond("要不要接这个单")
            assert len(llm.seen) == 2
            assert "没按骨架答全" in reply.text, reply.text
        finally:
            app.close()

    def test_普通事务不重问也不附卡(self, tmp_path):
        show = {"move": "today", "confidence": 0.9}
        app, llm = _wire(tmp_path, [show])
        try:
            app.chat.respond("今天该做什么")
            assert len(llm.seen) == 1
            assert "像是在问" not in llm.seen[0]
        finally:
            app.close()

    def test_复杂问句但不是reply不触发重问(self, tmp_path):
        show = {"move": "today", "confidence": 0.9}
        app, llm = _wire(tmp_path, [show])
        try:
            app.chat.respond("三件事先做哪件")
            assert len(llm.seen) == 1
        finally:
            app.close()