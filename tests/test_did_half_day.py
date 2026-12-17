"""「上午干了什么」要答得出（V1.466）。

问句里有「干了什么」，可窗口认不出「上午」—— `_time_window` 返回 None，
整句落进澄清卡（「你是要记一件事，还是想看点什么」）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 16, 14, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(NOW), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目")
    return app


class TestDidHalfDay:
    def test_上午干了什么答得出(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("上午干了什么")
            assert reply.kind.value != "clarify", (reply.kind, reply.text)
            assert "今天上午" in reply.text, reply.text
        finally:
            app.close()

    def test_下午干了什么带下午的窗口(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("下午做了什么")
            assert "今天下午" in reply.text, reply.text
        finally:
            app.close()

    def test_做了的事归到对应半天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("下午三点跟张总过一下合同")
            done = app.tasks.list_open()[0]
            app.tasks.complete(done.id)   # 钟停在 14:00 → 归下午
            morning = app.chat.respond("上午干了什么")
            afternoon = app.chat.respond("下午干了什么")
            assert "跟张总过一下合同" in afternoon.text, afternoon.text
            assert "跟张总过一下合同" not in morning.text, morning.text
        finally:
            app.close()