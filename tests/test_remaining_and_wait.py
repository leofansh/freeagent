"""「等 X 回话」不许把正在办的事挂起；「还剩什么」问的是没结束的（V1.457）。

真机两处：
- 「等张总回话说合同条款能不能改」把「跟张总过一下合同」改成了等候中 ——
  排期还在，状态却变成「球在对方手里」；
- 「这周还剩什么事没做完」答成「本周没有已结束的事务」—— 答的是相反的格子。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain.models import TaskKind
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 周报")
    return app


class TestWaitDoesNotHijack:
    def test_等回话是记一件新的(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            app.chat.respond("等张总回话说合同条款能不能改")
            keeps = app.tasks.get(made.task_id)
            assert keeps.kind is TaskKind.ACTION, "正在办的事被挂起了"
            assert keeps.waiting_on is None, "正在办的事被挂上「在等谁」"
            waits = [t for t in app.tasks.list_open() if t.kind is TaskKind.WAIT]
            assert len(waits) == 1
        finally:
            app.close()

    def test_显式改口仍动原条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            reply = app.chat.respond("把跟张总过合同改成等张总回话")
            assert reply.kind.value == "recorded", reply.text
            assert app.tasks.get(made.task_id).kind is TaskKind.WAIT
        finally:
            app.close()


class TestRemaining:
    def test_问剩下的是没结束的那几条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("周五前把报价单发给财务")
            reply = app.chat.respond("这周还剩什么事没做完")
            assert reply.kind.value == "answer", reply.text
            assert "合同" in reply.text and "报价单" in reply.text
            assert "没有已结束" not in reply.text
        finally:
            app.close()

    def test_做完了就不算剩(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            app.tasks.complete(made.task_id)
            reply = app.chat.respond("这周还剩什么事没做完")
            assert reply.kind.value == "answer", reply.text
            assert "合同" not in reply.text
        finally:
            app.close()

    def test_空库不编(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("这周还剩什么事")
            assert reply.kind.value == "answer", reply.text
            assert "没有剩的" in reply.text
        finally:
            app.close()