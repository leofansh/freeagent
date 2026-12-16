"""「我下午要见客户，准备点什么」答得出（V1.463）。

真机落澄清卡：「我没把握 —— 你是要记一件事，还是想看点什么？」——他没在问
「该记录还是该查」，他在问「我该带什么」。秘书能答三样：这件事排在什么时候、
跟它沾着的还有哪几件、哪一步我做不了。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    app.chat.respond("今天下午三点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    return app


class TestPrepare:
    def test_答得出那件事的排期(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("我下午要见客户，准备点什么")
            assert "跟客户开会" in reply.text, reply.text
            assert "15:00" in reply.text, reply.text
        finally:
            app.close()

    def test_说清哪一步做不了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("明天见张总带什么")
            assert "跟张总过一下合同" in reply.text, reply.text
            assert "写不了" in reply.text, reply.text
        finally:
            app.close()

    def test_没记过就说不该编(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("下周要见供应商，准备点什么")
            assert "没有跟" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
        finally:
            app.close()

    def test_沾着的几件也念出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午跟客户对报价单")
            reply = app.chat.respond("跟客户开会要准备什么")
            assert "沾着" in reply.text, reply.text
            assert "报价单" in reply.text, reply.text
        finally:
            app.close()