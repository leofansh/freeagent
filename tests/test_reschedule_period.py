"""「把跟张总的会挪到下午」——只给了半天、没给钟点（V1.468）。

此前 `_clock_in_text` 返回 None，接着 `needs_when` 成立 → 反问「改到哪天？
说个日子就行」—— 他说的是几点，被问的是哪天，答非所问。现在按半天的
起始钟点落下去，并在回执里**说清是按几点算的**（估了不说与猜错一样难查）。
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
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("明天下午三点跟财务对报价单")
    app.chat.respond("下周一交项目预算")
    return app


class TestReschedulePeriod:
    def test_挪到下午不再反问哪一天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("把跟张总的会挪到下午")
            assert reply.kind.value == "recorded", reply.text
            assert "14:00" in reply.text, reply.text
            assert "按下午 14 点算的" in reply.text, reply.text
            hit = [t for t in app.tasks.list_open() if "张总" in t.title][0]
            assert hit.scheduled_for.isoformat() == "2026-12-17"
            assert hit.due_time.strftime("%H:%M") == "14:00"
        finally:
            app.close()

    def test_换了天又说半天就按那天下午落(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把交项目预算挪到周五下午")
            assert reply.kind.value == "recorded", reply.text
            assert "按下午 14 点算的" in reply.text, reply.text
            hit = [t for t in app.tasks.list_open() if "预算" in t.title][0]
            assert hit.scheduled_for.isoformat() == "2026-12-18"
            assert hit.due_time.strftime("%H:%M") == "14:00"
        finally:
            app.close()

    def test_原来的下午不是在说新时间(self, tmp_path: Path) -> None:
        # 反面：「把下午的会挪到明天」里的「下午」说的是原来那条，不是新时间。
        from freeagent.services.chat import _after_move_period

        assert _after_move_period("把下午的会挪到明天") is None
        assert _after_move_period("把明天下午跟财务对报价单挪到周一") is None
        assert _after_move_period("把跟财务对报价单挪到下午") == ("下午", 14)

        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("把跟财务对报价单挪到周一")
            assert reply.kind.value == "recorded", reply.text
            assert "按" not in reply.text, reply.text
            hit = [t for t in app.tasks.list_open() if "财务" in t.title][0]
            assert hit.scheduled_for.isoformat() == "2026-12-21"
            assert hit.due_time.strftime("%H:%M") == "15:00"
        finally:
            app.close()

    def test_既没日子也没半天仍问日子(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("把跟张总的会推迟")
            assert reply.kind.value == "clarify", reply.text
            assert "改到哪天" in reply.text, reply.text
        finally:
            app.close()