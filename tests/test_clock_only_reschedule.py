"""只改钟点的改期不许被 tidy 抢走；关键词带「的会」尾巴也认得出（V1.489）。

真机：「把跟张总过一下合同的会改到上午十点」→ 落 `_answer_tidy`
（「「把跟张总捋一遍」这件事我做不了」），因为 `把…过一下` 命中了 tidy，
而用户要的是挪钟点；「把合同的会改到下午两点」→ pick_target 拿整串
「合同的会」比标题比不中，答「认不出是哪件」。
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
    app.chat.respond("明天上午十点跟张总过一下合同")
    return app


class TestClockOnlyReschedule:
    def test_把过一下的会改到钟点_不被tidy抢走(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("把跟张总过一下合同的会改到上午十一点")
            assert reply.kind.value == "recorded", reply.text
            assert "做不了" not in reply.text, reply.text
            task = next(iter(app.tasks.list_open()))
            assert task.due_time is not None and task.due_time.hour == 11, task.due_time
        finally:
            app.close()

    def test_关键词带的后缀也认得出(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把合同的会改到下午两点")
            assert reply.kind.value == "recorded", reply.text
            task = next(iter(app.tasks.list_open()))
            assert task.due_time is not None and task.due_time.hour == 14, task.due_time
        finally:
            app.close()

    def test_明天的会改钟点_不许按新钟点误认旧事(self, tmp_path: Path) -> None:
        """「改到上午十一点」里的「上午」是新钟点，不是旧事所在的半天（V1.490）。"""
        app = build_app(
            tmp_path / "d.db", clock=FrozenClock(WED), energy_windows=EnergyWindows()
        )
        try:
            app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算 周报")
            app.chat.respond("明天上午十点给张总回电话")
            reply = app.chat.respond("把明天的会改到上午十一点")
            assert reply.kind.value in ("cannot", "clarify"), reply.text
            task = next(iter(app.tasks.list_open()))
            assert task.due_time.hour == 10, task.due_time
        finally:
            app.close()

    def test_tidy_本职照旧(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("把报价单和合同捋一遍")
            assert reply.kind.value == "cannot", reply.text
            assert "捋一遍" in reply.text, reply.text
        finally:
            app.close()