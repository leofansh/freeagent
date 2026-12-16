"""「张总说明天来不了，改到后天」要认得这是**张总那一件**（V1.453）。

真机里它答「没找到你说的那一条」：关键词是整句「张总说明天来不了」，标题
里当然没有那一串，而库里只有一条跟张总有关的事。改期是动库，所以这条
兜底**必须唯一**、且只在名词那两轮全空时才用。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)
THU = date(2026, 12, 17)
FRI = date(2026, 12, 18)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 王总 合同 报价单")
    return app


class TestPickByName:
    def test_客户改期认得那一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            created = app.chat.respond("明天上午十点跟张总过一下合同")
            assert created.task_id is not None, created.text
            reply = app.chat.respond("张总说明天来不了，改到后天")
            assert reply.kind.value == "recorded", reply.text
            assert app.tasks.get(created.task_id).scheduled_for == FRI
        finally:
            app.close()

    def test_不牵动别人的日子(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            other = app.chat.respond("明天下午三点跟王总谈报价单")
            assert other.task_id is not None, other.text
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("张总说明天来不了，改到后天")
            assert app.tasks.get(other.task_id).scheduled_for == THU
        finally:
            app.close()

    def test_一个人名下两件就不猜(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("明天下午三点跟张总谈报价单")
            reply = app.chat.respond("张总说明天来不了，改到后天")
            assert reply.kind.value != "recorded", reply.text
            assert "改到后天" not in reply.text or "说" in reply.text
        finally:
            app.close()

    def test_没点名的改期不瞎动(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            created = app.chat.respond("明天上午十点跟张总过一下合同")
            assert created.task_id is not None
            reply = app.chat.respond("改到后天")
            assert reply.kind.value != "recorded", reply.text
            assert app.tasks.get(created.task_id).scheduled_for == THU
        finally:
            app.close()