"""「明天几点开会」（V1.472）。

真机落到澄清卡（「你是要记一件事，还是想看点什么？」）—— 日子词 + 几点
问的是那一天的排期，`_answer_on_day` 早就能答，只是没人把这句话接过去。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import _DAY_CLOCK_ASK_RE
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    app.chat.respond("今天下午三点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    return app


class TestDayClockAsk:
    def test_明天几点开会答明天的排期(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天几点开会")
            assert reply.kind.value == "answer", reply.text
            assert "10:00" in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
            assert "记一件事" not in reply.text, reply.text
        finally:
            app.close()

    def test_今天几点有会答今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("今天几点开会")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "15:00" in reply.text, reply.text
        finally:
            app.close()

    def test_没说日子按今天算(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("几点开会")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
        finally:
            app.close()

    def test_夹带别的不归这条路(self) -> None:
        assert _DAY_CLOCK_ASK_RE.match("明天几点开会") is not None
        assert _DAY_CLOCK_ASK_RE.match("几点有事") is not None
        assert _DAY_CLOCK_ASK_RE.match("明天几点把合同发给张总") is None