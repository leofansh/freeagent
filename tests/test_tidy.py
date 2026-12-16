"""「把报价单和时间捋一遍」不许记成待办（V1.462）。

真机回执是「已记下：把报价单和时间捋一遍 —— 工作，还没排日子，今天不用
惦记它」。挂在他名下的是一句**对我说的话**，而他以为我已经去理了。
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
    return app


class TestTidy:
    def test_捋一遍不许落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("把报价单和时间捋一遍")
            assert reply.kind.value == "cannot", (reply.kind, reply.text)
            assert app.tasks.list_open() == [], [
                t.title for t in app.tasks.list_open()
            ]
        finally:
            app.close()

    def test_说清做不了哪一步(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把明天的会和报价单对一下")
            assert "做不了" in reply.text, reply.text
            assert "提醒" in reply.text, reply.text
        finally:
            app.close()

    def test_单个东西理一下不被抢(self, tmp_path: Path) -> None:
        # 反面：「把周报理一下」只有一个对象，更像「记一条：整理周报」。
        # 这里只钉「没被整理闸抢走」（它原本走澄清，那是另一条路的账）。
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("把周报理一下")
            assert "做不了" not in reply.text, reply.text
        finally:
            app.close()

    def test_带记字的仍是记事(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("记一下把报价单和时间捋一遍")
            assert reply.kind.value == "recorded", (reply.kind, reply.text)
        finally:
            app.close()