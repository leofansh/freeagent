# -*- coding: utf-8 -*-
"""做完留痕：「这周做了几次」答得出来（V1.364）。

V1.363 把周期任务的「标完成」改成了「这一次完成」—— 指针推到下一次，
事务继续活着。那一刀本身是对的，代价却立刻显出来：**这次做完之后，
库里没有任何痕迹**。事务还是那条 open 的行、日子还是那天，只有
``reminder_time`` 悄悄变了。于是「这周我看日报做了几天」只能答「不知道」，
而这是周期任务最自然的一个追问。

这一刀钉四件事：

* 做完落一条 ``occurrence_done``，**原定时刻**写进去（不是「现在」）；
* 只动账，不动状态 —— 事务照样 open、指针照样推到下一次；
* 「这周做了几次」按记录数，**不拿『事务完成了没有』凑数**
  （否则每天的同一件事会被数成七件）；
* 不是计数问句的句子不许被这道闸接走（「这个月还剩几天」问的是期限）。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.parse import is_done_count_question
from freeagent.domain import TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.recurrence import RecurrenceRule


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _daily(app: App, title: str, time: str = "08:00") -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.set_reminder_rule(
        task.id, RecurrenceRule(kind="daily", time=time, timezone="Asia/Shanghai")
    )
    return task.id


class TestTheLog:
    """做完要落一笔，落的是**原定那一次**。"""

    def test_finishing_writes_an_occurrence_record(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")      # 下一次：12-16 08:00
            app.chat.respond("把看日报标完成")
            records = [
                r for r in app.tasks.done_occurrences(datetime(2026, 12, 1))
                if r.task_id == task_id
            ]
            assert len(records) == 1, "这一次做完在库里一点痕迹都没有"
            # 写的是**推进前**那一刻。他十点才点完成，那一次仍是八点那一次。
            assert "2026-12-16 08:00" in records[0].content
        finally:
            app.close()

    def test_the_task_itself_is_untouched(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.chat.respond("把看日报标完成")
            task = app.tasks.get(task_id)
            assert task.state is not TaskState.DONE, "记账不许动状态"
            assert task.reminder_time == datetime(2026, 12, 17, 8, 0)
        finally:
            app.close()

    def test_a_broken_ledger_does_not_stop_the_reminder(
        self, tmp_path: Path
    ) -> None:
        """留痕失败**不许**阻断推进：账少一行是遗憾，提醒停一天是事故。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")

            def boom(*_a, **_k):
                raise RuntimeError("账本坏了")

            app.tasks.note_occurrence_done = boom      # type: ignore[method-assign]
            app.chat.respond("把看日报标完成")
            task = app.tasks.get(task_id)
            assert task.reminder_time == datetime(2026, 12, 17, 8, 0), (
                "记账炸了却把推进也带停了 —— 明天不会响"
            )
        finally:
            app.close()


class TestCountingIt:
    """「这周做了几次」按记录数。"""

    def test_named_task_counts_its_occurrences(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            app.chat.respond("把看日报标完成")
            reply = app.chat.respond("这周我看日报做了几次？")
            assert "1 次" in reply.text, reply.text
            # 12-15 是周二；那一次原定 12-16，但记的是**何时记下**的。
            assert "周二" in reply.text, reply.text
            assert "2026" not in reply.text, "别把 ISO 日期念给用户"
        finally:
            app.close()

    def test_two_tasks_are_listed_one_by_one(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            _daily(app, "打卡", time="09:00")
            app.chat.respond("把看日报标完成")
            app.chat.respond("把打卡标完成")
            reply = app.chat.respond("这周做了几次？")
            assert "看日报" in reply.text and "打卡" in reply.text, reply.text
            assert "2 件" in reply.text, reply.text
        finally:
            app.close()

    def test_nothing_yet_says_so_and_teaches_the_phrase(
        self, tmp_path: Path
    ) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            reply = app.chat.respond("这周我看日报做了几次？")
            assert "还没标过完成" in reply.text, reply.text
            assert "做完了" in reply.text, "拒绝了就要给下一步，不能只说没有"
        finally:
            app.close()

    def test_the_same_day_counts_once(self, tmp_path: Path) -> None:
        """同一天点两次只算一次：第二次会把指针再往后推一天。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            app.chat.respond("把看日报标完成")
            app.chat.respond("把看日报标完成")
            reply = app.chat.respond("这周我看日报做了几次？")
            assert "1 次" in reply.text, reply.text
        finally:
            app.close()

    def test_last_week_is_empty_this_week_is_not(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            app.chat.respond("把看日报标完成")
            this_week = app.chat.respond("这周我看日报做了几次？")
            last_week = app.chat.respond("上周我看日报做了几次？")
            assert "1 次" in this_week.text
            assert "还没标过完成" in last_week.text, "窗口没生效，上周也数到了本周"
        finally:
            app.close()


class TestItDoesNotTakeTheWrongSentence:
    """不是计数问句的，一句都不许接。"""

    def test_a_deadline_question_is_not_a_count(self) -> None:
        assert not is_done_count_question("这个月还剩几天")
        assert not is_done_count_question("离交付还有几天")

    def test_a_plain_question_about_meetings_is_not_a_count(self) -> None:
        assert not is_done_count_question("这个周三有几次会")

    def test_the_count_phrases(self) -> None:
        assert is_done_count_question("这周我看日报做了几次")
        assert is_done_count_question("上周打卡了几天")
        assert is_done_count_question("这个月完成了多少次")

    def test_it_does_not_create_a_task_out_of_the_question(
        self, tmp_path: Path
    ) -> None:
        """模型很容易把这句判成 record —— 那一下会多出一条假事务。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")
            before = len(app.tasks.list_all())
            app.chat.respond("这周我看日报做了几次？")
            assert len(app.tasks.list_all()) == before, "问句被记成了一条事务"
        finally:
            app.close()