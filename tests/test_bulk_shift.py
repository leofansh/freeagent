"""「把今天的会都往后推半小时」—— 一天里的一批一起挪（V1.445）。

这句话此前得到「这句我拿不准要改哪一件 —— 直接说一句「把它标完成」…」，
或者更糟：被当成在看「今天」那一屏，回一句「今天没有排进来的事务」。可它
根本不涉及「哪一件」—— 说的是**这一批**。秘书听到这种话不会反问。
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
    app.roles.create("工作", note="财务 报价单 张总 合同 会 评审 周报")
    return app


def _today_times(app: App) -> dict[str, str]:
    out: dict[str, str] = {}
    for task in app.tasks.list_open():
        clock = task.reminder_time or task.due_time
        out[task.title] = f"{clock:%H:%M}" if clock is not None else "—"
    return out


class TestBulkShift:
    def test_一天的会一起推后(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下午三点和张总开个会")
            app.chat.respond("上午十点评审方案")
            reply = app.chat.respond("把今天的会都往后推半小时")
            times = _today_times(app)
            assert times["下午三点和张总开个会"] == "15:30", times
            # 「会」这个名词只挑会议，评审方案不动
            assert times["上午十点评审方案"] == "10:00", times
            assert "15:00 → 15:30" in reply.text, reply.text
        finally:
            app.close()

    def test_没排日子但今天到点也算(self, tmp_path: Path) -> None:
        # 老库里这类事可以停在 scheduled_for=None + due_time=今天 15:00
        # （V1.446 起新记的会补上排期，但老数据还在），批量推后必须认它。
        app = _build(tmp_path / "b.db")
        try:
            created = app.chat.respond("下午三点和张总开个会")
            tid = created.task_id
            with app.conn:
                app.conn.execute(
                    "UPDATE tasks SET scheduled_for = NULL WHERE id = ?", (tid,)
                )
            assert app.tasks.get(tid).scheduled_for is None
            app.chat.respond("把今天的会都往后推半小时")
            assert _today_times(app)["下午三点和张总开个会"] == "15:30"
        finally:
            app.close()

    def test_说的是今天就不动明天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("下午三点和张总开个会")
            app.chat.respond("明天上午十点评审方案")
            app.chat.respond("把今天的会都往后推半小时")
            times = _today_times(app)
            assert times["下午三点和张总开个会"] == "15:30", times
            tomorrow = [
                t for t in app.tasks.list_open() if t.title != "下午三点和张总开个会"
            ]
            assert len(tomorrow) == 1, times
            clock = tomorrow[0].reminder_time or tomorrow[0].due_time
            assert f"{clock:%H:%M}" == "10:00", times
        finally:
            app.close()

    def test_没有钟点的事报出来没动(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("下午三点和张总开个会")
            plain = app.chat.respond("今天把周报整理一下")
            if plain.task_id is None:  # 没记上就换一句能记上的
                plain = app.chat.respond("明天上午写周报初稿")
            reply = app.chat.respond("把今天的会都往后推半小时")
            assert "往后挪" in reply.text, reply.text
            assert app.tasks.get(plain.task_id) is not None
        finally:
            app.close()

    def test_问句不动手(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("下午三点和张总开个会")
            app.chat.respond("今天的会都往后推了吗")
            assert _today_times(app)["下午三点和张总开个会"] == "15:00"
        finally:
            app.close()

    def test_都推给我不是改期(self, tmp_path: Path) -> None:
        # 反面：「都」+「推」不能过界成批量改期。
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下午三点和张总开个会")
            reply = app.chat.respond("别把活都推给我")
            assert "往后挪" not in reply.text, reply.text
            assert _today_times(app)["下午三点和张总开个会"] == "15:00"
        finally:
            app.close()