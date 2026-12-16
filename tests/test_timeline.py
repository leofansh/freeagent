# -*- coding: utf-8 -*-
"""「那条后来怎么了」（V1.401）。

隔一晚回来问「报价单怎么样了」，要听的是**中间发生过什么**：
周三记下、周四挪到期、昨天标了一轮做完。

此前「进展」答的是一屏字段（意图 / 状态 / 完成标准 / 在等 / 下一步）——
那是现在长什么样，不是经过。三条克制钉在下面：

* 提醒响过、顺延这类天天发生的事件不念（念了就是噪音）；
* 内容里的 ISO 日期一个字都不念（``排期：未排 → 2026-12-17`` 是给我看的）；
* 只有一条「记下」时不念（那等于「它还在」，没有信息量）。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _backdate(app: App, task_id: str, record_type: str, day: datetime) -> None:
    """把某一类记录的时间挪到过去（造「跨天」的账）。"""
    app.conn.execute(
        "UPDATE task_records SET ts=? WHERE task_id=? AND type=?",
        (day.isoformat(" "), task_id, record_type),
    )
    app.conn.commit()


class TestRoutineIsNotAStory:

    def test_opening_it_five_times_does_not_fill_the_note(self, tmp_path: Path) -> None:
        """每次打开都落一条「恢复上下文」，摘要被挤成同一件事的复印件。

        真机症状：问「进展怎么样」，回一屏
        「进度：12 月 16 日 16:07 恢复上下文；12 月 16 日 16:07 恢复上下文…」
        —— 五行全是一句话。源头在 ``_NOTE_WORTHY`` 收了 ``RESUME``。
        """
        app = _build(tmp_path / "f.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            for _ in range(5):
                app.restore.open_task(task.id)
            app.tasks.rebuild_progress_note(task.id)

            note = app.restore.open_task(task.id).progress_note or ""

            assert "恢复上下文" not in note, note
        finally:
            app.close()

    def test_a_dirty_note_is_cleaned_on_the_way_out(self, tmp_path: Path) -> None:
        """旧库里已经写脏的缓存，显示时也要剔掉（别让用户为一行缓存翻库）。"""
        app = _build(tmp_path / "g.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.conn.execute(
                "UPDATE tasks SET progress_note=? WHERE id=?",
                ("12-16 16:07 恢复上下文；12-16 16:08 记下", task.id),
            )
            app.conn.commit()

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "恢复上下文" not in reply.text, reply.text
            assert "记下" in reply.text, reply.text
        finally:
            app.close()


class TestTheLine:

    def test_it_says_what_happened_in_between(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.schedule(task.id, date(2026, 12, 22))
            app.tasks.start(task.id)
            _backdate(app, task.id, "created", datetime(2026, 12, 15, 10, 0))
            _backdate(app, task.id, "schedule_change", datetime(2026, 12, 16, 10, 0))

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "经历" in reply.text, reply.text
            assert "记下" in reply.text and "排到 12 月 22 日" in reply.text, reply.text
            assert "12 月 15 日" in reply.text, reply.text
        finally:
            app.close()

    def test_no_raw_iso_dates(self, tmp_path: Path) -> None:
        """``2026-12-17`` 这种形状一个字都不许漏到脸上。"""
        app = _build(tmp_path / "b.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.schedule(task.id, date(2026, 12, 22))
            app.tasks.start(task.id)
            _backdate(app, task.id, "created", datetime(2026, 12, 15, 10, 0))

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "2026-" not in reply.text, reply.text
        finally:
            app.close()

    def test_a_single_record_is_not_a_story(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("刚记下的一条", [_role(app)])

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "经历" not in reply.text, reply.text
        finally:
            app.close()

    def test_reminders_are_not_part_of_the_story(self, tmp_path: Path) -> None:
        """提醒响过不念 —— 每天响一次，念出来就是一串噪音。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.schedule(task.id, date(2026, 12, 18))
            app.tasks.note(task.id, "财务说周五前给")
            _backdate(app, task.id, "created", datetime(2026, 12, 15, 10, 0))
            app.conn.execute(
                "INSERT INTO task_records (id, task_id, ts, type, content, seq) "
                "VALUES (?,?,?,?,?,?)",
                ("r-remind", task.id, "2026-12-17 09:00:00", "reminder_fired", "", 99),
            )
            app.conn.commit()

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "提醒" not in reply.text, reply.text
            assert "记了一笔" in reply.text, reply.text
        finally:
            app.close()

    def test_a_labelled_note_is_not_read_as_two_colons(self, tmp_path: Path) -> None:
        """``完成标准：财务签收`` 不许读成「记了一笔：完成标准：财务签收」。"""
        app = _build(tmp_path / "h.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.set_definition_of_done(task.id, "财务签收")
            _backdate(app, task.id, "created", datetime(2026, 12, 15, 10, 0))

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "记了一笔：完成标准" not in reply.text, reply.text
            assert "定了算完的标准：「财务签收」" in reply.text, reply.text
        finally:
            app.close()

    def test_the_status_change_reads_as_a_sentence(self, tmp_path: Path) -> None:
        """``待办 → 进行中`` 不许原样印，要变成一句人话。"""
        app = _build(tmp_path / "e.db", datetime(2026, 12, 18, 9, 0))
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.start(task.id)
            _backdate(app, task.id, "created", datetime(2026, 12, 15, 10, 0))

            reply = app.chat._answer_progress_for(app.tasks.get(task.id))

            assert "→" not in reply.text.split("经历")[-1], reply.text
            assert "从「" in reply.text and "变成「" in reply.text, reply.text
        finally:
            app.close()