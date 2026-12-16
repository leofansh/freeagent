"""「合同那事现在什么情况」「报价单到哪一步了」（V1.458）。

真机里这两句一句被**记成待办**、一句答「没找到你说的是哪一条。现在也没
排进来的事务」—— 后一句还自相矛盾：库里明明两条都在。秘书被问「那事怎么
样了」，答的应该是那一格：状态、日子、最近一条进展。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 季度 复盘")
    return app


class TestCaseAsk:
    def test_问那件事的情况(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            reply = app.chat.respond("合同那事现在什么情况")
            assert reply.kind.value == "answer", reply.text
            assert "合同" in reply.text
            assert "待办" in reply.text or "办" in reply.text
            assert "没找到" not in reply.text
        finally:
            app.close()

    def test_到哪一步了不落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("周五前把报价单发给财务")
            before = len(app.tasks.list_all())
            reply = app.chat.respond("报价单到哪一步了")
            assert reply.kind.value == "answer", reply.text
            assert "报价单" in reply.text
            assert len(app.tasks.list_all()) == before, "问句不许落库"
        finally:
            app.close()

    def test_有进展就念出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            app.tasks.note(made.task_id, "谈到第二条了")
            reply = app.chat.respond("合同谈得怎么样了")
            assert reply.kind.value == "answer", reply.text
            assert "谈到第二条" in reply.text, reply.text
        finally:
            app.close()

    def test_对不上就说对不上(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("季度复盘那事现在什么情况")
            assert reply.kind.value == "answer", reply.text
            assert "没有跟" in reply.text
        finally:
            app.close()

    def test_建单那条机器话不贴给用户(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("合同那事现在什么情况")
            assert "意图待澄清" not in reply.text, reply.text
            assert "[动作]" not in reply.text, reply.text
        finally:
            app.close()