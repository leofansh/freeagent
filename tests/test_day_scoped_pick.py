"""不许按「那天 + 半天只剩一件」替用户认目标（V1.492 撤掉 V1.481 的按天兜底）。

原则：拿不准就明说认不出、把候选摆出来让用户指一条；改错比多问一句贵。
此前「取消明天下午的会」靠按天兜底自动认了「下午跟财务对报价单」，
「取消明天的合同会」自动认了「跟张总过一下合同」—— 看着聪明，但那是猜。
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


class TestNoGuessByDay:
    def test_取消明天下午的会_不猜(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("取消明天下午的会")
            assert reply.kind.value in ("cannot", "clarify"), reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert len(titles) == 3, titles
        finally:
            app.close()

    def test_取消明天的合同会_不猜(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("取消明天的合同会")
            assert reply.kind.value in ("cannot", "clarify"), reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert len(titles) == 3, titles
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

    def test_点了名命中仍是照改不误(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("取消跟张总过一下合同")
            assert reply.kind.value == "recorded", reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert "跟张总过一下合同" not in titles, titles
            assert len(titles) == 2, titles
        finally:
            app.close()