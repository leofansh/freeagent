# -*- coding: utf-8 -*-
"""规矩要记得住、要进每一轮、要能撤（V1.399）。

用户问的是「开发完成了吗」，答案是「记忆还缺」——它记不住「以后报价单
一律发给财务」，每次都要重说。这一条不是话术问题，是能力缺口。

四个必须钉住的地方：

1. **存得对**：「以后…」存成一条规矩，而不是一条永远不完成的待办；
2. **进得去每一轮**：事实不变、措辞不歪，但模型得看见这是他定的规矩；
3. **列得出来**：「你记住了什么」要说得出，且是他说过的话；
4. **撤得掉**：序号与列举共用同一份计算 —— 两处各算一次会「照着序号
   说过去、删掉的是别人那条」，而且不报错。
"""

from __future__ import annotations

from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from datetime import datetime

NOW = datetime(2026, 12, 16, 9, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


class TestSayingItOnce:

    def test_a_standing_note_is_stored_not_as_a_task(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")

        reply = app.chat.respond("以后报价单一律发给财务")

        assert "记下了" in reply.text
        assert "报价单一律发给财务" in reply.text
        assert app.tasks.list_open() == [], "规矩不是待办，不许建事务"
        stored = [e.content for e in app.memory.list_all()]
        assert "报价单一律发给财务" in stored

    def test_saying_it_twice_does_not_store_twice(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        app.chat.respond("以后报价单一律发给财务")
        reply = app.chat.respond("以后报价单一律发给财务")

        assert "早就记着了" in reply.text
        assert len(app.memory.list_all()) == 1

    def test_a_reminder_is_not_a_rule(self, tmp_path: Path) -> None:
        """「以后每天三点提醒我」是提醒，不是规矩 —— 不许存成规矩。"""
        app = _build(tmp_path / "c.db")

        app.chat.respond("以后每天下午三点提醒我喝水")

        assert [e for e in app.memory.list_all() if e.kind in ("约定", "偏好")] == []

    def test_a_note_is_not_a_rule(self, tmp_path: Path) -> None:
        """「记一下：明天十点跟张总对预算」是记事，句首也有「记一下」。"""
        app = _build(tmp_path / "d.db")

        app.chat.respond("记一下：明天上午十点跟张总对预算")

        assert [e for e in app.memory.list_all() if e.kind in ("约定", "偏好")] == []
        assert len(app.tasks.list_open()) == 1

    def test_a_rule_stated_as_one_command_is_stored(self, tmp_path: Path) -> None:
        """「记一条规矩：…」「定个规矩：…」也是交代规矩，不是待办。"""
        app = _build(tmp_path / "d2.db")

        app.chat.respond("记一条规矩：报价单定稿后先发财务复核，再给客户")
        reply = app.chat.respond("定个规矩：发票月底前必须交财务")

        assert app.tasks.list_open() == [], "规矩不是待办，不许建事务"
        stored = [e.content for e in app.memory.list_all()]
        assert "报价单定稿后先发财务复核，再给客户" in stored
        assert "发票月底前必须交财务" in stored
        assert "记下了" in reply.text


class TestItShowsUpInEveryTurn:

    def test_the_rule_reaches_the_model(self, tmp_path: Path) -> None:
        """规矩要进 ``_plan_turn`` 的提示 —— 否则「记住」等于没记。"""
        app = _build(tmp_path / "e.db")
        app.chat.respond("以后张总的事优先")

        seen: list[str] = []

        class Spy:
            def can_plan_turn(self) -> bool:
                return True

            def plan_turn(self, system: str, user: str) -> dict:
                seen.append(system)
                return {"move": "clarify", "reply": "哪一条？", "confidence": 0.9}

        app.chat._llm = Spy()
        app.chat._plan_turn("随便问一句", context_ids=(), context="", speaker="")

        assert seen, "模型该被调用一次"
        assert "张总的事优先" in seen[0]
        assert "他定过的规矩" in seen[0]


class TestListingAndForgetting:

    def test_listed_in_the_order_they_were_told(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        app.chat.respond("以后报价单一律发给财务")
        app.chat.respond("以后张总的事优先")

        reply = app.chat.respond("你记住了什么")

        assert "1. 报价单一律发给财务" in reply.text
        assert "2. 张总的事优先" in reply.text

    def test_forgetting_uses_the_same_numbering(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "g.db")
        app.chat.respond("以后报价单一律发给财务")
        app.chat.respond("以后张总的事优先")

        reply = app.chat.respond("忘掉第 1 条")

        assert "忘掉了" in reply.text
        assert "报价单一律发给财务" in reply.text
        rest = [e.content for e in app.memory.list_all()]
        assert rest == ["张总的事优先"], "删的必须是列举里第 1 条"

    def test_forgetting_a_task_is_not_our_business(self, tmp_path: Path) -> None:
        """「忘掉第 2 条事务」说的是事务 —— 不许被规矩那条路吃掉。"""
        app = _build(tmp_path / "h.db")
        app.chat.respond("以后报价单一律发给财务")

        reply = app.chat.respond("忘掉第 2 条事务")

        assert "忘掉了" not in reply.text
        assert len(app.memory.list_all()) == 1, "规矩一条都不该少"