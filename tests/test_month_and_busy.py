"""「这个月有什么安排」（V1.478）+「这周哪天最忙」（V1.479）。

真机：前者落进今天视图（「今天就一件…」）—— 屏幕上看着像答对了，确实有事，
只是他问的是一个月；后者落进周视图清点，而「哪天」要的是那一天。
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
    app.chat.respond("今天上午十点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    app.chat.respond("下周一交项目预算")
    return app


class TestMonthView:
    def test_这个月有安排(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("我这个月有什么安排")
            assert reply.kind.value == "answer", reply.text
            assert "这个月" in reply.text, reply.text
            assert "有 4 件" in reply.text, reply.text
            assert "交项目预算" in reply.text, reply.text
        finally:
            app.close()

    def test_下个月空着也直说(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("下个月有什么安排")
            assert reply.kind.value == "answer", reply.text
            assert "下个月" in reply.text, reply.text
            assert "没有排进来的事" in reply.text, reply.text
        finally:
            app.close()


class TestBusyWeek:
    def test_这周哪天最忙(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("这周哪天最忙")
            assert reply.kind.value == "answer", reply.text
            assert "最忙的是明天" in reply.text, reply.text
            assert "2 件" in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
        finally:
            app.close()

    def test_下周最忙也答(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("下周哪天最忙")
            assert reply.kind.value == "answer", reply.text
            assert "最忙的是下周一" in reply.text, reply.text
            assert "交项目预算" in reply.text, reply.text
        finally:
            app.close()

    def test_哪天都不忙(self, tmp_path: Path) -> None:
        app = build_app(
            tmp_path / "e.db",
            clock=FrozenClock(WED),
            energy_windows=EnergyWindows(),
        )
        try:
            reply = app.chat.respond("这周哪天最忙")
            assert reply.kind.value == "answer", reply.text
            assert "哪天都不忙" in reply.text, reply.text
        finally:
            app.close()