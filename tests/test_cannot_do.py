"""「帮我回一下」做不了，就直说做不了（V1.447）。

此前这三句都落到澄清卡 ——「我没把握 —— 你是要记一件事，还是想看点什么？」。
用户听到的不是「这件事我做不了」，而是「它没听懂」，于是换个说法再试一遍，
问三遍都得不到一句真话。V1.381 已经为「帮我准备/帮我订」立过这道闸，只是
动词表没覆盖沟通这一类。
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
    app.roles.create("工作", note="财务 张总 合同 房租")
    return app


class TestCannotDo:
    def _says_cannot(self, app: App, text: str) -> None:
        reply = app.chat.respond(text)
        assert reply.kind.value == "cannot", reply.text
        assert "做不了" in reply.text, reply.text
        assert "我没把握" not in reply.text, reply.text

    def test_回邮件做不了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            self._says_cannot(app, "这个邮件帮我回一下")
        finally:
            app.close()

    def test_打电话做不了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            self._says_cannot(app, "帮我给张总打个电话")
        finally:
            app.close()

    def test_发微信做不了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            self._says_cannot(app, "帮我回他微信")
        finally:
            app.close()

    def test_帮我记的事不被这条闸吞掉(self, tmp_path: Path) -> None:
        # 反面：带「记」的是记事，归原路（这里会走到问脉络那一格）。
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("帮我记一下明天交房租")
            assert "做不了" not in reply.text, reply.text
        finally:
            app.close()

    def test_帮我看看是问不是做(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("帮我看看明天有什么安排")
            assert "做不了" not in reply.text, reply.text
        finally:
            app.close()