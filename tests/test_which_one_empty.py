"""改的时候认不出「哪一件」不许说「没有未结束的事」（V1.465）。

真机「周四的会推到周五」→「没找到你说的那一条 —— 现在没有未结束的事，
或者这句里认不出是哪件」—— 库里五条都还开着。没有候选有两种情形，得分开
说：库里真空 vs 认不出是哪件（把手上的摆出来让他指一条）。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    return app


class TestWhichOneEmpty:
    def test_认不出就念手上的_不说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("周四的会推到周五")
            assert "没有未结束的事" not in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
        finally:
            app.close()

    def test_空库才说没有可改的(self, tmp_path: Path) -> None:
        app = build_app(
            tmp_path / "b.db", clock=FrozenClock(WED), energy_windows=EnergyWindows()
        )
        try:
            app.roles.create("工作", note="合同 报价单")
            reply = app.chat.respond("把周报标完成")
            assert "没有可改的" in reply.text or "还没" in reply.text, reply.text
        finally:
            app.close()

    def test_认不出时给的是换个说法的出路(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("周四的会推到周五")
            assert reply.kind.value == "cannot", (reply.kind, reply.text)
            assert "认不出你说的是哪件" in reply.text, reply.text
            assert "换个说法" in reply.text, reply.text
        finally:
            app.close()