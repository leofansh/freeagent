"""报不在的两种说法（V1.455）：句尾挂「帮我干点什么」、以及「别给我排事」。

真机两处：
- 「明天出差，帮我把行程理一下」记成「出差，帮把行程理一下」—— 那半截不是
  那天的属性，而且「我」被清洗摘掉后连原话都不是了；
- 「下周二到周四在外地，别给我排事」落进澄清卡 —— 黑名单里有「排」，
  可「别给我排事」正是报不在最常见的说法。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 出差 行程 日程")
    return app


class TestAwayNote:
    def test_不把要动手的半句记进不在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天出差，帮我把行程理一下")
            assert reply.kind.value == "recorded", reply.text
            away = app.away.on(date(2026, 12, 17))
            assert away is not None
            assert away.note == "出差", away.note
            assert "行程" not in away.note
            # 但回执要把「这半句我做不了」说出来，否则他以为已经理过了
            assert "做不了" in reply.text
        finally:
            app.close()

    def test_别给我排事也是报不在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("下周二到周四在外地，别给我排事")
            assert reply.kind.value == "recorded", reply.text
            days = [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)]
            assert all(app.away.on(day) is not None for day in days)
            assert "做不了" not in reply.text
        finally:
            app.close()

    def test_在外地不留残片(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天在外地")
            away = app.away.on(date(2026, 12, 17))
            assert away is not None and away.note == "在外地", away
        finally:
            app.close()

    def test_让我排日程不是报不在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天帮我排一下日程")
            assert app.away.on(date(2026, 12, 17)) is None
        finally:
            app.close()

    def test_改口照旧能撤(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天出差")
            assert app.away.on(date(2026, 12, 17)) is not None
            app.chat.respond("明天不出差了")
            assert app.away.on(date(2026, 12, 17)) is None
        finally:
            app.close()