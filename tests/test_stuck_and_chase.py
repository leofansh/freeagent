"""「有哪些事拖太久了」「有没有该催的人」（V1.452）。

两句都是看库的老账：前者数「记下来几天了」，后者数「等了几天」。真机里
都落到澄清卡（「我没把握 —— 你是要记一件事，还是想看点什么？」）—— 一个
秘书被问「有什么拖着」，答「你想记什么」，等于承认自己不看账。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain.models import WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 供应商")
    return app


def _task(app: App, said: str) -> str:
    created = app.chat.respond(said)
    assert created.task_id is not None, created.text
    return created.task_id


def _waiting(app: App, said: str, who: str, *, since: datetime, follow: datetime) -> str:
    task_id = _task(app, said)
    with app.lock:
        app.tasks.set_kind(
            task_id,
            "wait",
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=who,
                since=since,
                follow_up_at=follow,
            ),
        )
    return task_id


class TestStuck:
    def test_挂了几天的事报出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            task_id = _task(app, "明天把供应商名单整理出来")
            with app.lock, app.conn:
                app.conn.execute(
                    "UPDATE tasks SET created_at = ? WHERE id = ?",
                    ((WED - timedelta(days=8)).isoformat(timespec="seconds"), task_id),
                )
            reply = app.chat.respond("有哪些事拖太久了")
            assert "供应商名单" in reply.text, reply.text
            assert "挂了 8 天" in reply.text, reply.text
        finally:
            app.close()

    def test_两天的还算正常节奏(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            task_id = _task(app, "明天把供应商名单整理出来")
            with app.lock, app.conn:
                app.conn.execute(
                    "UPDATE tasks SET created_at = ? WHERE id = ?",
                    ((WED - timedelta(days=2)).isoformat(timespec="seconds"), task_id),
                )
            reply = app.chat.respond("有哪些事拖太久了")
            assert "没有拖着的" in reply.text, reply.text
        finally:
            app.close()


class TestChaseList:
    def test_跟进日到了就该催(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            _waiting(
                app,
                "明天把报价单发给财务",
                "财务",
                since=WED - timedelta(days=3),
                follow=WED - timedelta(hours=1),
            )
            reply = app.chat.respond("有没有该催的人")
            assert "该催" in reply.text, reply.text
            assert "财务" in reply.text, reply.text
            assert "等了 3 天" in reply.text, reply.text
        finally:
            app.close()

    def test_还没到催的时候也说清口径(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            _waiting(
                app,
                "明天把报价单发给财务",
                "财务",
                since=WED,
                follow=WED + timedelta(days=2),
            )
            reply = app.chat.respond("有没有该催的人")
            assert "还没到该催的时候" in reply.text, reply.text
            assert "12-18" in reply.text, reply.text
        finally:
            app.close()

    def test_没在等谁就直说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("有没有该催的人")
            assert "没有在等谁回话" in reply.text, reply.text
        finally:
            app.close()