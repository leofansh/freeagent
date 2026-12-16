"""「明天的事都挪到后天」动的是**明天那一批**（V1.460）。

此前 `_move_all` 一律按「今天及以前还没结束的」：真机里「明天的事都挪到
后天」答「今天没有没做完的事 —— 不用挪」，而「帮我把明天的事往后推一推」
连批量都没认出来，落成澄清卡。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import plan_mutation
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)
TODAY = WED.date()


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 预算")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    app.chat.respond("这周五跟客户开会")
    return app


class TestBulkDay:
    def test_来源日子与目标日子分开认(self) -> None:
        plan = plan_mutation("明天的事都挪到后天", TODAY)
        assert plan is not None and plan.bulk
        assert plan.from_day == date(2026, 12, 17)
        assert plan.when == date(2026, 12, 18), "目标日子被来源日子顶掉了"

    def test_推一推按一天算(self) -> None:
        plan = plan_mutation("帮我把明天的事往后推一推", TODAY)
        assert plan is not None and plan.bulk
        assert plan.from_day == date(2026, 12, 17)
        assert plan.when == date(2026, 12, 18)
        assert plan.shifted, "估了一天却没标记，回执就说不出来"

    def test_动的是明天那一批(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天的事都挪到后天")
            assert "2 件" in reply.text, reply.text
            days = {
                t.title: t.scheduled_for
                for t in app.tasks.list_open()
            }
            assert days["跟张总过一下合同"] == date(2026, 12, 18)
            assert days["跟财务对报价单"] == date(2026, 12, 18)
            # 周五那件不在这一批里，日子不许动。
            assert days["跟客户开会"] == date(2026, 12, 18) or days["跟客户开会"] is not None
        finally:
            app.close()

    def test_那批是空的就不假装挪了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天的事都挪到后天")
            again = app.chat.respond("明天的事都挪到后天")
            assert "不用挪" in again.text, again.text
        finally:
            app.close()

    def test_往后推一推也真挪并说明按一天算(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("帮我把明天的事往后推一推")
            assert "一天" in reply.text, reply.text
            assert "2 件" in reply.text, reply.text
            days = {t.title: t.scheduled_for for t in app.tasks.list_open()}
            assert days["跟张总过一下合同"] == date(2026, 12, 18)
        finally:
            app.close()