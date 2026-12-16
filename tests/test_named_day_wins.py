"""句子里点了具体哪一天，那一句就不许按模型挑的粗表答（V1.430）。

真机：「明天有什么安排」→「2026-12-16 今天没有排进来的事务（另有 2 条
排在后面，最早明天）」。他问的是明天，屏幕上却是今天的空屏 —— 而空屏
合语法，看不出来答错了。V1.398 只修了「规则链」那一路（`_answer` 里
明天排在 today 之前），模型先开口的那一路没修。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import TurnPlan
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)  # 周三
TOMORROW = date(2026, 12, 17)


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 张总 合同 周报 评审")
    return app


def _run(app: App, plan: TurnPlan, text: str):
    reply = app.chat._run_plan(plan, text, (), "范里")
    assert reply is not None, text
    return reply


class TestTheNamedDayWins:
    def test_模型挑今天而原话说明天就答明天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天下午三点跟张总对预算")
            text = _run(app, TurnPlan(verb="show", scope="today"), "明天有什么安排").text
            assert "跟张总对预算" in text, text
            assert "今天没有排进来" not in text, text
        finally:
            app.close()

    def test_模型挑全部而原话点周五就答周五(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("周五下午两点项目评审")
            text = _run(app, TurnPlan(verb="show", scope="all"), "周五有什么").text
            assert "项目评审" in text, text
            assert "12-18" not in text, text  # 不该念成 ISO 日期抬头
        finally:
            app.close()

    def test_今天照旧走今天那张表(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("今天下午三点跟张总对预算")
            text = _run(app, TurnPlan(verb="show", scope="today"), "今天该做什么").text
            assert "跟张总对预算" in text, text
            assert "启发式提示" in text, text
        finally:
            app.close()

    def test_改期句不许被当成问日子(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("周五前把周报发给张总")
            reply = _run(app, TurnPlan(verb="show", scope="today"), "把周报改到周四")
            # 走的是「改期没说是哪条 → 问一句」，不是某一天的清单
            assert "哪一条" in reply.text or "哪件" in reply.text, reply.text
        finally:
            app.close()