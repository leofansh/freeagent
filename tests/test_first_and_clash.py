"""「明天最要紧的是什么」只答那一天（V1.476）+「明天有没有撞车」（V1.477）。

V1.476 真机：「明天最要紧的是什么」被答成今天那件的「先动这件」——
屏幕上完全看不出答错了（它确实是第一顺位，只是不是明天的）。
V1.477 真机：「明天有没有撞车」落到澄清卡。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import _CLASH_ASK_RE
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算")
    app.chat.respond("今天下午三点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    return app


class TestFirstOnDay:
    def test_明天最要紧只答明天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天最要紧的是什么")
            assert reply.kind.value == "answer", reply.text
            assert "明天" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
        finally:
            app.close()

    def test_今天仍走全局第一顺位(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("今天最要紧的是什么")
            assert reply.kind.value == "answer", reply.text
            assert "明天先动" not in reply.text, reply.text
        finally:
            app.close()

    def test_那天没事就直说(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("后天最要紧的是什么")
            assert reply.kind.value == "answer", reply.text
            assert "没有排进来的事" in reply.text, reply.text
        finally:
            app.close()


class TestClashAsk:
    def test_没撞车就说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("明天有没有撞车")
            assert reply.kind.value == "answer", reply.text
            assert "没有撞车" in reply.text, reply.text
            assert "2 件排在不同钟点" in reply.text, reply.text
        finally:
            app.close()

    def test_同刻两件念出撞车(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天下午三点跟张总对预算")
            reply = app.chat.respond("明天有没有冲突")
            assert reply.kind.value == "answer", reply.text
            assert "有撞车" in reply.text, reply.text
            assert "15:00" in reply.text, reply.text
            assert "跟财务对报价单" in reply.text, reply.text
            assert "跟张总对预算" in reply.text, reply.text
        finally:
            app.close()

    def test_夹带别的不归这条路(self) -> None:
        assert _CLASH_ASK_RE.search("明天有没有撞车") is not None
        assert _CLASH_ASK_RE.search("会不会冲突") is not None
        assert _CLASH_ASK_RE.search("把跟张总的冲突那件事取消") is None