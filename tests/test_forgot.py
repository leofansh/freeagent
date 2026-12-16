"""「有什么我忘了交代的」答得出来（V1.461）。

真机这句落澄清卡：「我没把握 —— 你是要记一件事，还是想看点什么？」——
秘书被问「我漏了什么」，该说的是**手上还欠着的那几格**。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    return app


class TestForgot:
    def test_三格都答得出(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("把报价单理一下")
            app.chat._record("等张总回话说条款能不能改", ["等张总回话说条款能不能改"])
            reply = app.chat.respond("有什么我忘了交代的")
            assert "悬着" in reply.text, reply.text
            assert "还没排日子" in reply.text, reply.text
            assert "等张总" in reply.text, reply.text
        finally:
            app.close()

    def test_都排好了就说没有漏(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("有什么我忘了交代的")
            assert "没有漏下" in reply.text, reply.text
        finally:
            app.close()

    def test_交代真事不许被抢成提问(self, tmp_path: Path) -> None:
        # 反面：「我忘了交代张总改期」是在交代一件真事，不是问「我漏了什么」。
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("我忘了交代张总改期")
            assert "悬着" not in reply.text, reply.text
        finally:
            app.close()

    def test_没提醒的今明两件也说出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("有什么我忘了交代的")
            assert "没设提醒" in reply.text, reply.text
        finally:
            app.close()

    def test_过了点没动的仍归漏了那条路(self, tmp_path: Path) -> None:
        # 「有什么漏了的」问的是过了点还没动的（V1.375），不是「我欠着什么」。
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("有什么漏了的吗")
            assert "悬着" not in reply.text, reply.text
        finally:
            app.close()