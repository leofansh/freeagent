"""挑目标时「时间词不是名字」+「按天兜底不许越过名字」（V1.483）。

真机：「帮我把周报的截止改到周五」——
  1. 关键词里的「周五」拿去比标题，撞上「这周五前把跟张总的合同条款逐条过完」；
  2. 改期时把那条标题里的「周五」改成了「后天」。
两处都改：纯时间词不参与挑目标；按天兜底只在「带了半天」或「名字对得上」
时才认 —— 有名字问不到就如实说哪件，不退到那天碰巧一件。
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
    app.chat.respond("这周五前把跟张总的合同条款逐条过完")
    return app


class TestTimeWordIsNotAName:
    def test_周报没记着就不许改合同那条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("帮我把周报的截止改到周五")
            assert reply.kind.value in ("cannot", "clarify"), reply.text
            task = next(iter(app.tasks.list_open()))
            assert task.title == "把跟张总的合同条款逐条过完", task.title
            assert task.scheduled_for.isoformat() == "2026-12-18", task.scheduled_for
        finally:
            app.close()

    def test_名字对得上照旧改(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把合同条款改到周日")
            assert reply.kind.value == "recorded", reply.text
            task = next(iter(app.tasks.list_open()))
            assert task.scheduled_for.isoformat() == "2026-12-20", task.scheduled_for
        finally:
            app.close()