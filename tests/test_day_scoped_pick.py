"""点名某天（可带半天）的改动：「取消明天下午的会」「取消明天的合同会」（V1.481）。

真机：这些句子一律落到「认不出你说的是哪件」列三件 —— 可明天下午只有一件，
「合同」也只有一条。判据层层收：那天 → 半天 → 字面最长公共片段；任一层
剩下不是恰好一条就不挑。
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
    app.chat.respond("明天下午跟财务对报价单")
    return app


class TestDayScopedPick:
    def test_取消明天下午的会(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("取消明天下午的会")
            assert reply.kind.value == "recorded", reply.text
            assert "下午跟财务对报价单" in reply.text, reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert "下午跟财务对报价单" not in titles
            assert "跟张总过一下合同" in titles
        finally:
            app.close()

    def test_取消明天的合同会(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("取消明天的合同会")
            assert reply.kind.value == "recorded", reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert "跟张总过一下合同" not in titles
            assert "下午跟财务对报价单" in titles
        finally:
            app.close()

    def test_同一天两件又不分半天就不猜(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("取消明天的会")
            assert reply.kind.value in ("cannot", "clarify"), reply.text
            assert len(app.tasks.list_open()) == 3
        finally:
            app.close()