"""交期过了还没动的那件，今天这屏要说出来（V1.413）。

「周三前给财务」在库里，到了周四它就两头都漏：不在今天视图（排期是别的
日子）、也不在「快到期」那一格（那里只看今天到后天）。漏掉这一种，正是
「不漏事」里最贵的一类 —— 交期过了没人提，就等于没交期。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _build(db: Path, when: datetime) -> App:
    app = build_app(db, clock=FrozenClock(when), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 材料")
    return app


def _with_due(app: App, title: str, day: datetime, *, schedule: date | None) -> None:
    role = app.roles.list_roles()[0].id
    task = app.tasks.create(title, [role])
    app.tasks.set_due_time(task.id, day)
    if schedule is not None:
        app.tasks.schedule(task.id, schedule)


class TestTheOverdueOne:
    def test_交期过了不在屏上也要提(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "给财务的报价单", datetime(2026, 12, 15, 23, 59), schedule=None)
            _with_due(app, "跟张总对预算", datetime(2026, 12, 17, 15, 0), schedule=date(2026, 12, 17))

            text = app.chat.respond("今天该做什么").text

            assert "给财务的报价单" in text, text
            assert "就该交了" in text, text
        finally:
            app.close()

    def test_今天空着也要提(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "给财务的报价单", datetime(2026, 12, 15, 23, 59), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "没有排进来的事务" in text, text
            assert "给财务的报价单" in text, text
        finally:
            app.close()

    def test_已经排在今天的不再念一遍(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "给财务的报价单", datetime(2026, 12, 15, 23, 59), schedule=date(2026, 12, 17))

            text = app.chat.respond("今天该做什么").text

            assert "就该交了" not in text, text
        finally:
            app.close()

    def test_只提最久的那一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 17, 9, 0))
        try:
            _with_due(app, "给财务的报价单", datetime(2026, 12, 15, 23, 59), schedule=None)
            _with_due(app, "把合同发给张总", datetime(2026, 12, 16, 23, 59), schedule=None)

            text = app.chat.respond("今天该做什么").text

            assert "给财务的报价单" in text, text
            assert "把合同发给张总" not in text.split("（顺序")[0].replace("没有排进来的事务", ""), text
        finally:
            app.close()