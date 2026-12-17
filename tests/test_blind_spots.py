# -*- coding: utf-8 -*-
"""盲区主动出口 + 否决落账（V1.502）。

乔哈里窗落到 CEO 与秘书上：秘书看得到、老板没问的事（盲区）要主动开口，
但只一件、带一个能按的动作；老板说「这件事不用再提醒我了」，就记成偏好，
下次同一区域不再提 —— 否决也要落账，否则同一句话每次收工都念一遍。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 16, 18, 0)


def _build(db: Path, when: datetime = NOW) -> App:
    app = build_app(db, clock=FrozenClock(when), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 材料 合同")
    return app


def _due_wait(app: App):
    role = app.roles.list_roles()[0].id
    return app.tasks.create(
        "等张总回合同", [role], kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            kind=WaitingKind.PERSON, who_or_what="张总",
            since=datetime(2026, 12, 10, 9, 0),
            follow_up_at=datetime(2026, 12, 16, 9, 0),
        ),
    )


def _overdue(app: App):
    role = app.roles.list_roles()[0].id
    task = app.tasks.create("给财务的报价单", [role])
    app.conn.execute(
        "UPDATE tasks SET due_time = ? WHERE id = ?",
        ("2026-12-16T12:00:00", task.id),
    )
    app.conn.commit()
    return app.tasks.get(task.id)


class TestBlindSpotOut:
    def test_收工主动带一句等候(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            _due_wait(app)
            reply = app.chat.signoff("今天就这样，我先走了")
            assert reply is not None
            assert "你可能想知道" in reply.text, reply.text
            assert "张总" in reply.text and "等张总回合同" in reply.text, reply.text
            assert reply.suggestions and reply.suggestions[0] == "催一下张总", reply.suggestions
        finally:
            app.close()

    def test_没有可说的就不硬凑(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.signoff("今天就这样")
            assert reply is not None
            assert "你可能想知道" not in reply.text, reply.text
        finally:
            app.close()

    def test_没到跟进日的等候不冒出来(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            role = app.roles.list_roles()[0].id
            app.tasks.create(
                "等财务回话", [role], kind=TaskKind.WAIT,
                waiting_on=WaitingOn(
                    kind=WaitingKind.PERSON, who_or_what="财务",
                    since=datetime(2026, 12, 15, 9, 0),
                    follow_up_at=datetime(2026, 12, 20, 9, 0),
                ),
            )
            reply = app.chat.signoff("今天就这样")
            assert reply is not None
            assert "你可能想知道" not in reply.text, reply.text
        finally:
            app.close()

    def test_今日屏也带一句盲区(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 16, 9, 30))
        try:
            _due_wait(app)
            reply = app.chat.respond("今天该做什么")
            assert "你可能想知道" in reply.text, reply.text
        finally:
            app.close()

    def test_逾期也能当盲区说_但回来时不重复(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db", datetime(2026, 12, 16, 14, 0))
        try:
            _overdue(app)
            sign = app.chat.signoff("今天就这样")
            assert sign is not None and "你可能想知道" in sign.text, sign.text
            back = app.chat.returned("我回来了")
            assert back is not None
            assert "逾期" in back.text and "你可能想知道" not in back.text, back.text
        finally:
            app.close()


class TestDismissLedger:
    def test_说了不用再提就落账_下次不再提(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            task = _due_wait(app)
            reply = app.chat.respond("这件事不用再提醒我了", context_ids=(task.id,))
            assert reply.kind.value == "answer", reply.text
            assert "不再主动提" in reply.text, reply.text
            refs = [e.source_ref for e in app.memory.list_all()]
            assert f"blind:{task.id}" in refs, refs
            again = app.chat.signoff("今天就这样")
            assert again is not None and "你可能想知道" not in again.text, again.text
        finally:
            app.close()

    def test_别在提这事了也认(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "g.db")
        try:
            task = _due_wait(app)
            reply = app.chat.respond("别再提这事了", context_ids=(task.id,))
            assert "不再主动提" in reply.text, reply.text
            assert app.chat._dismissed_blind_ids() == {task.id}
        finally:
            app.close()

    def test_指不到哪一件就问_不落账(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "h.db")
        try:
            reply = app.chat.respond("这件事不用再提醒我了", context_ids=())
            assert reply.kind.value == "clarify", reply.text
            assert not [e for e in app.memory.list_all()
                        if (e.source_ref or "").startswith("blind:")]
        finally:
            app.close()

    def test_重复说不再记第二条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "i.db")
        try:
            task = _due_wait(app)
            app.chat.respond("这件事不用再提醒我了", context_ids=(task.id,))
            again = app.chat.respond("这件事不用再提醒我了", context_ids=(task.id,))
            assert "本来就不主动提了" in again.text, again.text
            hits = [e for e in app.memory.list_all()
                    if (e.source_ref or "") == f"blind:{task.id}"]
            assert len(hits) == 1
        finally:
            app.close()

    def test_问句不算免提(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "j.db")
        try:
            task = _due_wait(app)
            got = app.chat._blind_dismiss("这件事不用再提醒我了？", (task.id,))
            assert got is None
        finally:
            app.close()

    def test_光秃秃不用提醒不归盲区管(self, tmp_path: Path) -> None:
        """「不用提醒」是撤掉某件事的提醒时间（mutate），不能被盲区吞掉。"""
        app = _build(tmp_path / "k.db")
        try:
            task = _due_wait(app)
            assert app.chat._blind_dismiss("不用提醒", (task.id,)) is None
            assert app.chat._blind_dismiss("取消提醒", (task.id,)) is None
        finally:
            app.close()