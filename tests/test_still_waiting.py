"""「还没回话」是状态，不是一件新事（V1.442）。

跟进时刻到了，我问他一句，他答「财务还没回」。此前这句话走记事：库里多出
一条叫「财务还没回」的待办，而真正在等的那条继续停在「跟进日已过」上 ——
明天再问一遍，后天再问一遍，每次他都得回一句，每次库里多一条。这不是秘书，
这是闹钟。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path, now: datetime = WED) -> App:
    app = build_app(db, clock=FrozenClock(now), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 报价单 张总 合同")
    return app


def _waiting(app: App, title: str = "把报价单发给财务", who: str = "财务") -> str:
    created = app.chat.respond(f"明天{title}")
    assert created.task_id is not None, created.text
    with app.lock:
        app.tasks.set_kind(
            created.task_id,
            "wait",
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=who,
                since=WED,
                follow_up_at=WED,
            ),
        )
    return created.task_id


class TestStillWaiting:
    def test_还没回就顺延不新建(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            _waiting(app)
            before = len(app.tasks.list_all())
            app.chat.respond("财务还没回话")
            assert len(app.tasks.list_all()) == before
            task = app.tasks.get(app.tasks.list_all()[0].id)
            assert task.waiting_on is not None
            assert task.waiting_on.follow_up_at is not None
            assert task.waiting_on.follow_up_at > WED
        finally:
            app.close()

    def test_回执说要挪到哪天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            _waiting(app)
            reply = app.chat.respond("财务还没回话")
            assert "挪到" in reply.text, reply.text
            assert "12 月 18 日 09:00" in reply.text, reply.text
        finally:
            app.close()

    def test_顺延只往后不往前(self, tmp_path: Path) -> None:
        # 跟进时刻还在将来时答一句「还没回」，不能让那个点**变早**。
        app = _build(tmp_path / "c.db")
        try:
            far = datetime(2027, 1, 8, 9, 0)
            task_id = _waiting(app)
            with app.lock:
                app.tasks.set_followup(task_id, far)
            app.chat.respond("财务还没回话")
            after = app.tasks.get(task_id)
            assert after.waiting_on.follow_up_at > far
        finally:
            app.close()

    def test_没有等候就照旧记事(self, tmp_path: Path) -> None:
        # 反面：这句话在没有那条等候时是一条普通交代。
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("报告还没写完，周五前给张总")
            assert reply.kind.value == "recorded", reply.text
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_问句不改跟进时刻(self, tmp_path: Path) -> None:
        # 「财务回话了吗」问的是状态 —— 答案该由问答那条路给，动手就错了。
        app = _build(tmp_path / "e.db")
        try:
            task_id = _waiting(app)
            before = app.tasks.get(task_id).waiting_on.follow_up_at
            reply = app.chat.respond("财务回话了吗")
            assert reply.kind.value != "recorded", reply.text
            after = app.tasks.get(task_id).waiting_on.follow_up_at
            assert after == before
        finally:
            app.close()