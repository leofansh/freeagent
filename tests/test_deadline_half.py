"""一句话里的「交期半句」：不建第二条，交期落到第一件，回执说出来（V1.412）。

模型会把「后天下午三点把材料发给财务，周五前必须给到」拆成两段交出来
（``plan.also``）。后半段不是第二件事，是前半段的**交期**。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(TODAY), energy_windows=EnergyWindows())
    app.roles.create("工作项目", note="财务 材料 报价")
    return app


class TestTheDeadlineHalfSentence:
    def test_不建第二条_交期落到第一件_回执说要得完(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat._record(
                "后天下午三点把材料发给财务，周五前必须给到",
                ["周五前必须给到"],
            )
            all_tasks = app.tasks.list_all()
            titles = [t.title for t in all_tasks]
            assert len(all_tasks) == 1, titles
            task = all_tasks[0]
            assert task.due_time is not None, "交期没落上"
            assert task.due_time.date() == date(2026, 12, 18), task.due_time
            # 事实表里要有这一格，话里也要说出来
            said = " ".join(f"{label} {value}" for label, value in reply.facts)
            assert "前得完" in said or "截止" in said, reply.facts
            assert any(w in reply.text for w in ("前得完", "截止")), reply.text
        finally:
            app.close()

    def test_交期半句认不出日子时要说出来(self, tmp_path: Path) -> None:
        """认不出哪天就不许装成落上了 —— 但要留痕，不许静默。"""
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat._record("把材料发给财务", ["截止之前"])
            assert app.tasks.list_all()[0].due_time is None
            assert "记下了" in reply.text
        finally:
            app.close()