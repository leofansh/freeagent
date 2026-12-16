"""「这两件事哪件更急」要答出一件，不能反问「你是要记一件事还是想看点什么」（V1.448）。

同一句题 V1.381 已经答过（「哪件最急」），只是那次没带「更」。用户换个
说法再问一遍就掉回澄清卡 —— 而库里排得出先后。判据一律带「更」，裸「急」
不收：「这事更急了」是交代状态，不是来问顺序。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path, *, with_tasks: bool = True) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 合同")
    if with_tasks:
        app.chat.respond("明天上午十点跟张总过一下合同")
        app.chat.respond("下午三点见客户")
    return app


class TestWhichIsFirst:
    def test_更急也答一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("这两件事哪件更急")
            assert "先动这件" in reply.text, reply.text
            assert "我没把握" not in reply.text, reply.text
            assert "下午三点见客户" in reply.text, reply.text
        finally:
            app.close()

    def test_哪件更急也答(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("哪件更急")
            assert "先动这件" in reply.text, reply.text
        finally:
            app.close()

    def test_更急一些也答(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("哪个更急一些")
            assert "先动这件" in reply.text, reply.text
        finally:
            app.close()

    def test_更急了是交代状态不是问顺序(self, tmp_path: Path) -> None:
        # 反面：带「更急」但没带疑问框架的那句不许被当成排列问题。
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("这事更急了")
            assert "先动这件" not in reply.text, reply.text
        finally:
            app.close()

    def test_空库不编一件出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db", with_tasks=False)
        try:
            reply = app.chat.respond("这两件事哪件更急")
            assert "先动这件" not in reply.text, reply.text
        finally:
            app.close()