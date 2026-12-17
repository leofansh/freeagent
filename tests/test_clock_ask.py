"""「今天几号」「现在几点」（V1.469）。

真机：「今天几号」被答成一屏**今天的事务清单**（撞上 `今天` 那个视图词），
问的是日期、答的是一堆事；「现在几点」落到澄清卡（「你是要记一件事，还是
想看点什么？」）。秘书连今天几号都答不上来，别的账也就没人信了。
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
    app.roles.create("工作", note="客户 张总 合同")
    app.chat.respond("今天下午三点跟客户开会")
    return app


class TestClockAsk:
    def test_今天几号答日期不答清单(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("今天几号")
            assert reply.kind.value == "answer", reply.text
            assert "2026 年 12 月 16 日" in reply.text, reply.text
            assert "星期三" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
        finally:
            app.close()

    def test_现在几点答钟点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("现在几点")
            assert reply.kind.value == "answer", reply.text
            assert "09:00" in reply.text, reply.text
            assert "记一件事" not in reply.text, reply.text
        finally:
            app.close()

    def test_明天几号按明天算(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("明天几号")
            assert "12 月 17 日" in reply.text, reply.text
            assert "星期四" in reply.text, reply.text
        finally:
            app.close()

    def test_夹带正事的不抢(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("这个星期五要交什么")
            assert "今天该做什么" not in reply.text, reply.text
            assert "跟客户开会" in reply.text or "星期五" in reply.text, reply.text
        finally:
            app.close()