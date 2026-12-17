"""「这周还几天」「谁欠我东西没给」「我欠谁的回话」（V1.482）。

真机：前一句被周视图吞成清点清单；后两句落进澄清。判据：
- 剩几天 → 直接算日子（周 / 月），不列清单；
- 「谁欠我」→ 等候中那批（球在对方手里）；
- 「我欠谁」→ 库里没记这一向，老实说答不了。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算 周报")
    app.chat.respond("等张总回话说合同条款能不能改")
    app.chat.respond("明天上午十点跟张总过一下合同")
    return app


class TestDaysLeft:
    def test_这周还几天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("这周还几天")
            assert reply.kind.value == "answer", reply.text
            assert "还有 4 天" in reply.text, reply.text
            assert "跟张总过一下合同" not in reply.text, reply.text
        finally:
            app.close()

    def test_本月还剩几天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("本月还剩几天")
            assert reply.kind.value == "answer", reply.text
            assert "还有 15 天" in reply.text, reply.text
        finally:
            app.close()


class TestWhoOwesMe:
    def test_谁欠我东西没给(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("谁欠我东西没给")
            assert reply.kind.value == "answer", reply.text
            assert "在等回话" in reply.text, reply.text
            assert "张总" in reply.text, reply.text
        finally:
            app.close()

    def test_我欠谁的回话老实说没记(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("我欠谁的回话")
            assert reply.kind.value == "answer", reply.text
            assert "没记" in reply.text, reply.text
        finally:
            app.close()