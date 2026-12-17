"""「这周五有什么」别被「这周」抢去答整周；「帮我看看下午」只答今天下午（V1.491）。

真探针：
- 「这周五有什么」→ 周视图三件（「这周」子串抢在 `_answer_named_day` 之前）
- 「下周五有什么」→ 下周视图
- 「帮我看看下午」→ 落到「放到哪条脉络？」（provider 的 _LOOK_AT_TIME_RE 不收半天）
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
    app.chat.respond("明天下午两点跟张总过一下合同")
    app.chat.respond("周五前把周报写完")
    return app


class TestWeekdayNamedDayWins:
    def test_这周五有什么_只答周五(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("这周五有什么")
            assert reply.kind.value == "answer", reply.text
            assert "周报" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
            assert "跟张总过一下合同" not in reply.text, reply.text
        finally:
            app.close()

    def test_下周五有什么_只答下周五(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("下周五有什么")
            assert reply.kind.value == "answer", reply.text
            assert "下周五" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
        finally:
            app.close()

    def test_这周有什么_仍是整周(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("这周有什么")
            assert "跟客户开会" in reply.text and "周报" in reply.text, reply.text
        finally:
            app.close()

    def test_下周有什么_仍是整周(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("下周有什么")
            assert reply.kind.value == "answer", reply.text
            assert "下周一" in reply.text or "下周" in reply.text, reply.text
        finally:
            app.close()


class TestLookAtPart:
    def test_帮我看看下午_只答今天下午(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("帮我看看下午")
            assert reply.kind.value == "answer", reply.text
            assert "脉络" not in reply.text, reply.text
            assert "今天下午" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
        finally:
            app.close()

    def test_帮我看看上午_只答今天上午(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("帮我看看上午")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "跟张总过一下合同" not in reply.text, reply.text
        finally:
            app.close()