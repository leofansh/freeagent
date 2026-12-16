"""「地点在他办公室」要跟着事情走（V1.428）。

真机原话「下周二上午十点和张总开会，地点在他办公室」记下来的标题只有
「和张总开会」—— 地点整个丢了，那天到了楼下还得回头翻记录。只认**显式**
那一种写法（地点/地址/会议室 + 在/是/定在），从别的「在…」里猜会读歪。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 张总 合同 开会")
    return app


class TestThePlace:
    def test_显式地点并进标题(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周二上午十点和张总开会，地点在他办公室")
            task = app.tasks.list_all()[0] if hasattr(app.tasks, "list_all") else None
            titles = [t.title for t in app.tasks.list_open()]
            assert titles, titles
            assert any("他办公室" in t for t in titles), titles
        finally:
            app.close()

    def test_没有显式地点就不加括号(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周二上午十点和张总开会")
            titles = [t.title for t in app.tasks.list_open()]
            assert titles and "（" not in titles[0], titles
        finally:
            app.close()

    def test_在会上不是地点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周二上午十点在会上跟张总过预算")
            titles = [t.title for t in app.tasks.list_open()]
            assert titles and "（" not in titles[0], titles
        finally:
            app.close()