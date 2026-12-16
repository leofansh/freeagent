"""「合同谈到第二条了」要落成一条进展（V1.459）。

真机里这句既没落库也没回执：`plan_progress` 的尾巴只认「做到一半 / 推进到 /
卡在」，不认「谈到第二条」—— 于是「合同那事什么情况」永远没有内容可答，
而模板里明明写着「记了一笔」。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import RecordType
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import plan_progress
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    return app


class TestTalkProgress:
    def test_谈到第几条算进展(self) -> None:
        plan = plan_progress("合同谈到第二条了")
        assert plan is not None, "「谈到第二条」没被认成进展"
        assert plan.keywords == "合同"
        assert "第二条" in plan.content

    def test_真有日子的是记事(self) -> None:
        # 反面：「明天跟张总谈到合同」是记事，不是报进展。
        assert plan_progress("明天跟张总谈到合同") is None

    def test_落库并念得出(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            made = app.chat.respond("明天上午十点跟张总过一下合同")
            assert made.task_id is not None
            app.chat.respond("合同谈到第二条了")
            notes = [
                r
                for r in app.tasks.records_of(made.task_id)
                if r.type is RecordType.NOTE
            ]
            assert len(notes) == 1
            assert "第二条" in notes[0].content
            reply = app.chat.respond("合同那事现在什么情况")
            assert "第二条" in reply.text, reply.text
        finally:
            app.close()

    def test_对不上就说不该编(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("季度复盘谈到一半了")
            assert "对上号" in reply.text or "哪一条" in reply.text, reply.text
        finally:
            app.close()