"""「今天没做完的都挪到明天」—— 收工语问的那一句终于有答案（V1.418）。

收工的回执末尾问「手上这 N 件要不要今晚先排一下」，而此前**没有任何一句话
能回答它**：「都挪到明天」落到逐条改期，`pick_target` 挑一条，剩下的留在
原地，回执只报了一条 —— 看着像全挪了。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import RESCHEDULE, plan_mutation
from freeagent.services.sorting import EnergyWindows

TODAY = datetime(2026, 12, 16, 9, 0)
TOMORROW = date(2026, 12, 17)


def _build(db: Path, now: datetime = TODAY) -> App:
    app = build_app(db, clock=FrozenClock(now), energy_windows=EnergyWindows())
    app.roles.create("工作项目", note="财务 材料 报价 预算 复盘 季度")
    return app


class TestAllOfThemMove:
    def test_今天没做完的都挪到明天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat._record("今天上午把材料给财务", ["今天上午把材料给财务"])
            app.chat._record("今天下午把报价单给财务", ["今天下午把报价单给财务"])
            reply = app.chat.respond("今天没做完的都挪到明天")
            left = [t for t in app.tasks.list_open() if t.scheduled_for == TODAY.date()]
            assert left == [], [t.title for t in left]
            moved = [t for t in app.tasks.list_open() if t.scheduled_for == TOMORROW]
            assert len(moved) == 2, [t.title for t in moved]
            assert "2 件" in reply.text, reply.text
        finally:
            app.close()

    def test_明天以后的不许动(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat._record("今天上午把材料给财务", ["今天上午把材料给财务"])
            app.chat._record("下周一上午把季度复盘写完", ["下周一上午把季度复盘写完"])
            app.chat.respond("都挪到明天")
            later = [
                t
                for t in app.tasks.list_open()
                if t.scheduled_for is not None and t.scheduled_for > TOMORROW
            ]
            assert len(later) == 1, [t.title for t in later]
        finally:
            app.close()

    def test_没有可挪的就说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("都挪到明天")
            assert "不用挪" in reply.text, reply.text
        finally:
            app.close()

    def test_没给日子就问一句(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat._record("今天上午把材料给财务", ["今天上午把材料给财务"])
            reply = app.chat.respond("都往后挪")
            assert reply.kind.value == "clarify", reply.kind
        finally:
            app.close()

    def test_一句一件的话不许被当成一批(self) -> None:
        plan = plan_mutation("把周报改到明天", TODAY.date())
        assert plan is not None and plan.action == RESCHEDULE
        assert not plan.bulk
        plan = plan_mutation("今天没做完的都挪到明天", TODAY.date())
        assert plan is not None and plan.bulk
        assert plan.when == TOMORROW

    def test_收工那句话之后能接着挪(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db", datetime(2026, 12, 16, 20, 0))
        try:
            app.chat._record("今天上午把材料给财务", ["今天上午把材料给财务"])
            closing = app.chat.respond("今天就这样，我先走了")
            assert "手上还有 1 件" in closing.text, closing.text
            moved = app.chat.respond("都挪到明天")
            assert moved.kind.value == "recorded", moved.text
            assert not [
                t
                for t in app.tasks.list_open()
                if t.scheduled_for == TODAY.date()
            ]
        finally:
            app.close()