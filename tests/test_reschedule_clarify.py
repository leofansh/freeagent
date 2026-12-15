# -*- coding: utf-8 -*-
"""含糊的改期要问一句（V1.374）。

真机探针第 10 句：「刚才说的那个会改到四点」。这句的动作清楚（改期），
对象含糊（「那个会」不是库里任何一条）。原先它掉进松指代：`那个` 接住
上一屏唯一那条，于是**被当成问进展**，回一句「明天下午三点给张总打
电话聊合同，到点提醒你」。

用户听到的像是「已经改好了」，四点到点什么都不会发生 —— 与 V1.344
「不许承诺不存在的提醒」同族，只是这次承诺的是**不存在的改动**。

钉三件事：问一句、库不动、明确的改期仍照常改。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 9, 0)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _seed(app: App, title: str, at: str) -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, date.fromisoformat(at[:10]))
    app.tasks.set_reminder_time(task.id, datetime.fromisoformat(at))
    return task.id


class TestVagueNounConflicts:
    """「那个会」对不上「打电话」时才算冲突（V1.374）。"""

    def test_a_noun_that_is_not_in_the_title_conflicts(self) -> None:
        from freeagent.services.chat import _vague_noun_conflicts

        assert _vague_noun_conflicts(
            "刚才说的那个会改到四点", "明天下午三点给张总打电话聊合同"
        )

    def test_a_plain_reschedule_is_not_a_conflict(self) -> None:
        from freeagent.services.chat import _vague_noun_conflicts

        assert not _vague_noun_conflicts("改到周五", "写销售周报")
        assert not _vague_noun_conflicts("把周报改到周四", "写销售周报")

    def test_a_noun_that_matches_the_title_is_not_a_conflict(self) -> None:
        from freeagent.services.chat import _vague_noun_conflicts

        assert not _vague_noun_conflicts(
            "那个报价单改到周四", "周五前把报价单发给张总"
        )

    def test_the_deictic_at_the_end_is_not_a_conflict(self) -> None:
        """「把…那个改到周五」是把指称放句尾，不是名词冲突（金标实测）。"""
        from freeagent.services.chat import _vague_noun_conflicts

        assert not _vague_noun_conflicts(
            "把给张总回电话那个改到周五", "明天下午三点给张总回电话"
        )


class TestItAsksInsteadOfGuessing:
    def test_a_vague_reschedule_asks_which_one(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            task_id = _seed(
                app,
                "明天下午三点给张总打电话聊合同",
                "2026-12-16T15:00",
            )
            reply = app.chat.respond(
                "刚才说的那个会改到四点", context_ids=[task_id]
            )
            assert reply.kind == ChatReplyKind.CLARIFY
        finally:
            app.close()

    def test_and_the_library_does_not_move(self, tmp_path: Path) -> None:
        """最重要的一半：没听懂就不许动库。"""
        app = _build(tmp_path / "b.db")
        try:
            task_id = _seed(
                app,
                "明天下午三点给张总打电话聊合同",
                "2026-12-16T15:00",
            )
            app.chat.respond("刚才说的那个会改到四点", context_ids=[task_id])
            task = app.tasks.get(task_id)
            assert task.reminder_time == datetime(2026, 12, 16, 15, 0)
            assert task.due_time in (None, "15:00")
        finally:
            app.close()

    def test_a_named_reschedule_still_moves(self, tmp_path: Path) -> None:
        """反面：点名了那一条，就该真改 —— 别把这道闸做成「改期一律问」。"""
        app = _build(tmp_path / "c.db")
        try:
            task_id = _seed(
                app,
                "给张总打电话聊合同",
                "2026-12-16T15:00",
            )
            reply = app.chat.respond(
                "给张总打电话聊合同改到明天四点", context_ids=[task_id]
            )
            assert reply.kind != ChatReplyKind.CLARIFY
            task = app.tasks.get(task_id)
            assert task.reminder_time is not None and task.reminder_time.hour == 16
        finally:
            app.close()