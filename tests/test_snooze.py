# -*- coding: utf-8 -*-
"""延后这一次：「十分钟后再叫我」（V1.365）。

到点提醒响了，人正在开会。他要么做完、要么跳过、要么改时间 —— 这三种
前几刀都有了。最常见的那个反而是缺的：**我现在不方便，晚十分钟**。
没有它，用户只能把这件事当成做完（明天不响了），或者忍着。

这一刀钉五件事：

* 延后写进 ``reminder_snoozes``，**不动** ``reminder_time``
  （那条已经是明天了，动它 = 「延后一次，明天不响了」）+ 到点真会再推；
* 延后交付之后销账，不会每轮都响；
* 每轮都有独立令牌（``snooze:`` 前缀），否则第二次会被当成「已发过」吞掉；
* 没给时长**不替他定**，问一句；
* 「十分钟后开会」这种没有提醒对象的话不许被接走。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.parse import is_snooze_request, parse_delay
from freeagent.domain import TaskState
from freeagent.services.chat import ChatReplyKind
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


class TestTheRequest:
    """词面：认得准，也认得窄。"""

    def test_delays(self) -> None:
        assert parse_delay("十分钟后再提醒我") == timedelta(minutes=10)
        assert parse_delay("半小时后再提醒我") == timedelta(minutes=30)
        assert parse_delay("一个小时后提醒我") == timedelta(hours=1)
        assert parse_delay("二十分钟后叫我") == timedelta(minutes=20)
        assert parse_delay("20 分钟后提醒我") == timedelta(minutes=20)

    def test_a_clock_time_is_not_a_delay(self) -> None:
        """「八点十分」里的「分」是钟点，不是单位 —— 方向整个反了。"""
        assert parse_delay("八点十分提醒我") is None
        assert not is_snooze_request("八点十分提醒我")

    def test_it_needs_a_reminder_object(self) -> None:
        assert is_snooze_request("十分钟后再提醒我")
        assert not is_snooze_request("十分钟后开会")     # 没有对象
        assert not is_snooze_request("十分钟后提醒我吗")  # 问句，不是指令

    def test_a_vague_one_is_recognised_but_not_quantified(self) -> None:
        assert is_snooze_request("过一会儿再叫我")
        assert parse_delay("过一会儿再叫我") is None


class TestTheMove:
    """落库：延后只登记一个时刻，别的都不动。"""

    def test_it_leaves_the_next_run_alone(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")          # 下一次 12-16 08:00
            reply = app.chat.respond("十分钟后再提醒我看日报")
            task = app.tasks.get(task_id)
            assert task.reminder_time == datetime(2026, 12, 16, 8, 0), (
                "延后把明天的排程覆盖了 —— 明天不会响"
            )
            assert task.state is not TaskState.DONE
            assert app.tasks.snooze_of(task_id) == datetime(2026, 12, 15, 9, 10)
            assert "10" in reply.text or "09:10" in reply.text, reply.text
            assert "下一次" in reply.text, "带规则的要说明下一次照样叫你"
        finally:
            app.close()

    def test_a_one_off_can_be_snoozed_too(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task = app.tasks.create(
                "给张总回电话", [_role(app)],
                reminder_time=datetime(2026, 12, 15, 9, 0),
            )
            app.chat.respond("十分钟后再提醒我给张总回电话")
            assert app.tasks.snooze_of(task.id) == datetime(2026, 12, 15, 9, 10)
        finally:
            app.close()

    def test_no_delay_asks_instead_of_guessing(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            reply = app.chat.respond("过一会儿再提醒我看日报")
            assert app.tasks.snooze_of(task_id) is None, "没给时长就替他定了"
            assert "多久" in reply.text, reply.text
        finally:
            app.close()


class TestTheBoundaries:
    """两个边界（V1.366）：延后别压过下一次；别的去向要连带撤掉延后。"""

    def test_it_does_not_push_past_the_next_run(self, tmp_path: Path) -> None:
        """「二十四小时后再叫我」对一条每天八点的事＝「这次就别单独叫了」。

        还照建的话：明天 09:00 响一次延后，后天 08:00 又正点响一次 ——
        同一件事敲了两遍门，而用户以为只加了一句「晚点」。
        """
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")          # 下一次 12-16 08:00
            reply = app.chat.respond("二十四小时后再提醒我看日报")
            assert app.tasks.snooze_of(task_id) is None, (
                "延后压过了下一次，会多敲一次门"
            )
            assert "本来就在" in reply.text, reply.text
            assert app.tasks.get(task_id).reminder_time == datetime(
                2026, 12, 16, 8, 0
            )
        finally:
            app.close()

    def test_a_fired_one_off_can_still_be_snoozed(self, tmp_path: Path) -> None:
        """一次性提醒响过之后，``reminder_time`` 是**过去**那一刻。

        延后到 9:15 正是要它再响一次 —— 这条把「越过下一次」的判据钉在
        「还没到的那一次」上，否则一次性任务的延后会被全部误拒。
        """
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 5))
        try:
            task = app.tasks.create(
                "给张总回电话", [_role(app)],
                reminder_time=datetime(2026, 12, 15, 9, 0),
            )
            app.chat.respond("十分钟后再提醒我给张总回电话")
            assert app.tasks.snooze_of(task.id) == datetime(2026, 12, 15, 9, 15)
        finally:
            app.close()

    def test_finishing_it_clears_the_snooze(self, tmp_path: Path) -> None:
        """做完之后，延后行必须撤掉 —— 否则到期再来一条幽灵提醒。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.chat.respond("十分钟后再提醒我看日报")
            assert app.tasks.snooze_of(task_id) is not None
            app.tasks.complete(task_id)
            assert app.tasks.snooze_of(task_id) is None
        finally:
            app.close()

    def test_skipping_this_one_clears_the_snooze(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.chat.respond("十分钟后再提醒我看日报")
            app.chat.respond("看日报这次别叫了")
            assert app.tasks.snooze_of(task_id) is None, (
                "说了「别叫了」还留着延后 —— 十分钟后照样响"
            )
        finally:
            app.close()

    def test_changing_the_time_clears_the_snooze(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.chat.respond("十分钟后再提醒我看日报")
            app.tasks.set_reminder_time(task_id, datetime(2026, 12, 16, 9, 0))
            assert app.tasks.snooze_of(task_id) is None, (
                "改了时间还留着旧延后 —— 多响一次"
            )
        finally:
            app.close()
    """到点那一侧：延后到期要真的推，推完要销账。"""

    def test_it_fires_when_the_snooze_is_due(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.chat.respond("十分钟后再提醒我看日报")
            app.tasks.snooze(task_id, datetime(2026, 12, 15, 9, 10))
            app.clock.set(datetime(2026, 12, 15, 9, 11))
            digest = app.reminders.due()
            assert [e.task_id for e in digest.entries] == [task_id], (
                "延后到期了却没进提醒 —— 十分钟后他不会被打扰"
            )
            assert digest.entries[0].snoozed
        finally:
            app.close()

    def test_acknowledge_clears_it_without_moving_the_next_run(
        self, tmp_path: Path
    ) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.tasks.snooze(task_id, datetime(2026, 12, 15, 9, 10))
            app.clock.set(datetime(2026, 12, 15, 9, 11))
            digest = app.reminders.due()
            app.reminders.acknowledge(digest)
            assert app.tasks.snooze_of(task_id) is None, "推完没销账，会每轮都响"
            assert app.tasks.get(task_id).reminder_time == datetime(
                2026, 12, 16, 8, 0
            ), "延后交付把周期排程推进了 —— 明天那一次被吃掉"
        finally:
            app.close()

    def test_it_does_not_repeat_every_round(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            app.tasks.snooze(task_id, datetime(2026, 12, 15, 9, 10))
            app.clock.set(datetime(2026, 12, 15, 9, 11))
            app.reminders.acknowledge(app.reminders.due())
            assert app.reminders.due().is_empty, "同一批延后推了两遍"
        finally:
            app.close()

class TestItIsNotAlwaysASnooze:
    """句子里带着一件新事时，这不是延后（V1.370）。

    实测那句：「两小时后提醒我给张总回电话」—— 因为有提醒形状、有时长，
    被当成了延后，定到库里唯一那条带提醒的「看日报」上，回「本来就在
    12:51 叫你」，而**新事一句话都没记下**。
    """

    def test_a_new_errand_is_not_a_snooze(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task_id = _daily(app, "看日报")
            reply = app.chat.respond("两小时后提醒我给张总回电话")
            assert app.tasks.snooze_of(task_id) is None, (
                "把一件新事记成了对『看日报』的延后 —— 新事丢了"
            )
            # 这句的去向只能是「记下来」或「问归哪条脉络」，不能是
            # 「本来就在 X 叫你」—— 那句话等于告诉用户「不用记了」。
            assert "本来就在" not in reply.text, reply.text
            assert reply.kind in (ChatReplyKind.RECORDED, ChatReplyKind.CLARIFY)
        finally:
            app.close()

    def test_naming_the_same_errand_still_works(self, tmp_path: Path) -> None:
        # 同一句话，宾语就是库里那条 —— 该延后还是延后。
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task = app.tasks.create(
                "给张总回电话", [_role(app)],
                reminder_time=datetime(2026, 12, 15, 9, 0),
            )
            app.chat.respond("两小时后提醒我给张总回电话")
            assert app.tasks.snooze_of(task.id) == datetime(2026, 12, 15, 11, 0)
        finally:
            app.close()

    def test_the_bare_form_has_no_errand_in_it(self) -> None:
        """剥壳：剥完是空，就说明这句话只在说「晚点」。
        """
        from freeagent.cli.parse import strip_delay_frame

        assert strip_delay_frame("十分钟后再提醒我") == ""
        assert strip_delay_frame("过一会儿再叫我") == ""
        assert strip_delay_frame("十分钟后提醒我看日报") == "看日报"
        assert strip_delay_frame("两小时后提醒我给张总回电话") == "给张总回电话"

