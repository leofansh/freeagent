"""「我最近有什么要交的」（V1.470）。

真机落到澄清卡（「你是要记一件事，还是想看点什么？」）—— 截止日子在库里
明明有，问账的话被答成「你想记什么」。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 预算")
    app.chat.respond("今天下午三点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("下周一交项目预算")
    return app


class TestDueList:
    def test_要交的按截止早晚摆出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("我最近有什么要交的")
            assert reply.kind.value == "answer", reply.text
            assert "要交的有" in reply.text, reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "交项目预算" not in reply.text, reply.text  # 没定截止
            # 早的在前
            assert reply.text.index("跟客户开会") < reply.text.index("跟张总过一下合同")
        finally:
            app.close()

    def test_过了期的标已过(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("昨天下午三点把报价单发给财务")
            reply = app.chat.respond("有什么要交的")
            assert "已过" in reply.text, reply.text
            assert "报价单" in reply.text, reply.text
        finally:
            app.close()

    def test_一件都没定截止就说清(self, tmp_path: Path) -> None:
        app = build_app(
            tmp_path / "c.db",
            clock=FrozenClock(WED),
            energy_windows=EnergyWindows(),
        )
        try:
            app.roles.create("工作", note="合同 预算")
            made = app.chat.respond("下周一交项目预算")
            assert made.task_id is not None, made.text
            reply = app.chat.respond("有什么要交的")
            assert "没定截止日子" in reply.text, reply.text
        finally:
            app.close()

    def test_下周要交什么不归这条路(self, tmp_path: Path) -> None:
        from freeagent.services.chat import _DUE_LIST_RE

        assert _DUE_LIST_RE.search("我最近有什么要交的") is not None
        assert _DUE_LIST_RE.search("下周要交什么") is None
        assert _DUE_LIST_RE.search("这个要交的报价单改一下") is None