"""「最近三天有什么安排」「接下来两周有什么」（V1.480）。

真机：落进今天视图（「今天就一件…」）—— 他看着像答对了：确实有事，
只是问的是一段日子。回顾（「最近三天做了什么」）仍走已完成那一路。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算")
    app.chat.respond("今天上午十点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("下周一交项目预算")
    return app


class TestSpanView:
    def test_最近三天有什么安排(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("最近三天有什么安排")
            assert reply.kind.value == "answer", reply.text
            assert "接下来 3 天" in reply.text, reply.text
            assert "有 2 件" in reply.text, reply.text
            assert "交项目预算" not in reply.text, reply.text
        finally:
            app.close()

    def test_接下来两周(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("接下来两周有什么安排")
            assert reply.kind.value == "answer", reply.text
            assert "接下来 2 周" in reply.text, reply.text
            assert "有 3 件" in reply.text, reply.text
            assert "交项目预算" in reply.text, reply.text
        finally:
            app.close()

    def test_回顾仍走已完成那一路(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("最近三天做了什么")
            assert "接下来 3 天" not in reply.text, reply.text
        finally:
            app.close()