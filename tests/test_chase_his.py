"""「王总那边催得紧，先办他那件」要把那一件摆出来，不能问「放到哪条脉络」（V1.450）。

这句在说「那一件往前提」，不是新记一件。此前它落到「放到哪条脉络？」——
一个刚交代过正事的人，被问「这是什么事」。答案不在模型手里：王总名下挂着
哪几件只有库知道。

刻意**不做静默改库**：老板没说要改期，替他把日子挪了，明天那一屏就会少一条
他不知道去哪了的活。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 王总 张总 合同")
    app.chat.respond("明天上午十点跟王总过一下合同")
    return app


class TestChaseHisOne:
    def test_把那一件摆出来并给下一步(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("王总那边催得紧，先办他那件")
            assert "跟王总过一下合同" in reply.text, reply.text
            assert "放到哪条脉络" not in reply.text, reply.text
            assert "挪到今天" in reply.text, reply.text
        finally:
            app.close()

    def test_不静默改库(self, tmp_path: Path) -> None:
        # 只是问了「先办那一件」，期限原封不动（明天还是明天）。
        app = _build(tmp_path / "b.db")
        try:
            before = app.task_repo.list_open()[0].scheduled_for
            app.chat.respond("王总那边催得紧，先办他那件")
            after = app.task_repo.list_open()[0].scheduled_for
            assert before == after, (before, after)
        finally:
            app.close()

    def test_库里没这个人就不硬答(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("张三那边催得紧，先办他那件")
            assert "挂着" not in reply.text, reply.text
        finally:
            app.close()

    def test_单有先办不认(self, tmp_path: Path) -> None:
        # 反面：没有「催得紧」那半句就不是同一句话，不许被这条闸接走。
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("先办他那件")
            assert "挂着" not in reply.text, reply.text
        finally:
            app.close()

    def test_抱怨一句不当成提问(self, tmp_path: Path) -> None:
        # 反面：只有「催得紧」没有「先办他那件」也不认。
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("王总那边催得紧")
            assert "挪到今天" not in reply.text, reply.text
        finally:
            app.close()