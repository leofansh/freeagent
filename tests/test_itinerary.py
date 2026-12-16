"""秘书要能回答「哪天不在 / 行程是什么 / 出差那几天有什么」（V1.456）。

真机三句：
- 「我下周哪天不在」→ 落澄清卡；
- 「帮我把下周的行程列一下」→ 被记成一条叫「把下周的行程列一下」的待办；
- 「出差这几天有什么事要我跟进」→ 落澄清卡。

三句问的都是库里已有的日子，问一句比答一句贵。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 出差 行程 日程")
    return app


class TestItinerary:
    def test_哪几天不在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周二到周四在外地，别给我排事")
            reply = app.chat.respond("我下周哪天不在")
            assert reply.kind.value == "answer", reply.text
            assert "下周二到周四" in reply.text
            assert "在外地" in reply.text
        finally:
            app.close()

    def test_没记出差就直说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("我下周哪天不在")
            assert reply.kind.value == "answer", reply.text
            assert "没有哪天不在" in reply.text
        finally:
            app.close()

    def test_列行程不落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("下周二到周四在外地，别给我排事")
            app.chat.respond("下周五上午十点跟张总过一下合同")
            before = len(app.tasks.list_open())
            reply = app.chat.respond("帮我把下周的行程列一下")
            assert reply.kind.value == "answer", reply.text
            assert "在外地" in reply.text and "合同" in reply.text
            assert len(app.tasks.list_open()) == before, "列行程不该记成待办"
        finally:
            app.close()

    def test_出差那几天有什么(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("下周二到周四在外地，别给我排事")
            app.chat.respond("下周三下午两点给张总回个电话")
            reply = app.chat.respond("出差这几天有什么事要我跟进")
            assert reply.kind.value == "answer", reply.text
            assert "电话" in reply.text
            assert "下周二到周四" in reply.text
        finally:
            app.close()

    def test_这周空着也说得清(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("这周的行程给我过一遍")
            assert reply.kind.value == "answer", reply.text
            assert "空" in reply.text
            assert app.tasks.list_open() == []
        finally:
            app.close()