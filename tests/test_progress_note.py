"""报进展要记在案，不许反问「你是想记下来还是查进展」（V1.420）。

真机原话「报价单那事做到一半了」被答成那句反问 —— 一句话里既有事也有
进展，没有歧义。秘书该做的是记下「它走到哪儿了」，往后问起答得出。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import plan_progress
from freeagent.services.sorting import EnergyWindows


def _build(db: Path, when: datetime) -> App:
    app = build_app(db, clock=FrozenClock(when), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 材料 报价单 周报 预算")
    return app


def _task(app: App, title: str, *, schedule: date | None = None):
    role = app.roles.list_roles()[0].id
    task = app.tasks.create(title, [role])
    if schedule is not None:
        app.tasks.schedule(task.id, schedule)
    return task


class TestTheRecognizer:
    """判据是纯规则：句尾那几种说法 + 前面那半截是事。"""

    def test_做到一半算进展(self) -> None:
        plan = plan_progress("报价单那事做到一半了")
        assert plan is not None
        assert plan.keywords == "报价单"
        assert plan.content == "做到一半了"

    def test_卡在哪也算进展(self) -> None:
        plan = plan_progress("把报价单发给财务这件事卡在法务")
        assert plan is not None
        assert plan.keywords == "报价单发给财务"
        assert plan.content == "卡在法务"

    def test_问进度不是报进展(self) -> None:
        # 「进度到哪了」是查，交给查询那条路；这里认了就会替他把账记一笔
        assert plan_progress("报价单进度到哪了") is None

    def test_平铺直叙的记事不算进展(self) -> None:
        assert plan_progress("明天上午把材料给财务") is None
        assert plan_progress("把报价单发给财务") is None


class TestTheReply:
    def test_记在案并说清记成了什么(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 16, 9, 0))
        try:
            task = _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            reply = app.chat.respond("报价单那事做到一半了")
            assert reply.kind.value == "recorded", reply.text
            assert "做到一半" in reply.text
            assert "把报价单发给财务" in reply.text
            assert task.id == reply.task_id
            after = app.tasks.get(task.id)
            assert "做到一半" in (after.progress_note or "")
        finally:
            app.close()

    def test_进展进了流水问得到(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db", datetime(2026, 12, 16, 9, 0))
        try:
            _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            app.chat.respond("报价单那事做到一半了")
            said = app.chat.respond("把报价单发给财务到哪一步了")
            assert "一半" in said.text, said.text
        finally:
            app.close()

    def test_没认出来是哪条就问一句不硬记(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db", datetime(2026, 12, 16, 9, 0))
        try:
            _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            reply = app.chat.respond("报销那事做到一半了")
            assert reply.kind.value != "recorded", reply.text
            after = app.tasks.list_open()
            assert all("报销" not in (t.progress_note or "") for t in after)
        finally:
            app.close()

    def test_上一屏只有一条也不许挂到他名下(self, tmp_path: Path) -> None:
        # 真机（V1.420）：上一屏只有「把报价单发给财务」，他说「报销那事做到
        # 一半了」，第一版退到「只有一条就用它」，进展被记到了报价单上。
        app = _build(tmp_path / "e.db", datetime(2026, 12, 16, 9, 0))
        try:
            task = _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            reply = app.chat.respond(
                "报销那事做到一半了", context_ids=(task.id,)
            )
            assert reply.kind.value != "recorded", reply.text
            after = app.tasks.get(task.id)
            assert "一半" not in (after.progress_note or ""), after.progress_note
        finally:
            app.close()

    def test_不许多建一条叫做到一半的待办(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 16, 9, 0))
        try:
            _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            before = len(app.tasks.list_all())
            app.chat.respond("报价单那事做到一半了")
            assert len(app.tasks.list_all()) == before
        finally:
            app.close()