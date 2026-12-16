# -*- coding: utf-8 -*-
"""重复提醒能停，也能换（V1.359）。

V1.358 让「每天八点提醒我」进得了库，但**只进得出不来**：用户说
「不用每天提醒了」得到的是「没找到你说的那一条」，说「改成每周一」
被 ``plan_mutation`` 认成改期、只挪了日子、周期原样留着。规则一旦落下，
用户就失去了对它说话的能力 —— 这是比「设不上」更难受的一种半成品。

这一刀要钉住四件事：

* 停用是**连提醒一起停**：留着明天八点那一次等于没听懂；
* 换周期要**写在规则上**，不是只改一次 ``reminder_time``；
* 定位**不许猜**：好几条带规则的、又没点名，就什么都别动；
* 认不出的句子**不许被这两条闸接走**（「我每天都在写周报」是陈述）。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskState
from freeagent.cli.parse import (
    has_period_word,
    is_habit_statement,
    is_recurring_change,
    is_recurring_skip,
    is_recurring_stop,
)
from freeagent.services.clock import FrozenClock
from freeagent.services.recurrence import RecurrenceRule, parse_rule


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _daily(app: App, title: str, time: str = "08:00") -> None:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.set_reminder_rule(
        task.id, RecurrenceRule(kind="daily", time=time, timezone="Asia/Shanghai")
    )


class TestStoppingARecurringReminder:
    """「不用每天提醒了」= 规则卸掉，那次提醒也一起取消。"""

    def test_it_takes_the_rule_and_the_single_reminder_away(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            task = app.tasks.list_open()[0]
            assert task.reminder_rule and task.reminder_time is not None

            reply = app.chat.respond("不用每天提醒我了")
            after = app.tasks.get(task.id)
            assert after.reminder_rule is None, "规则还在，明天八点照响"
            assert after.reminder_time is None, (
                "只清规则会留着那一次 —— 用户说的是「不用提醒了」，"
                "明天还响一次等于没听懂"
            )
            # 说了做了，就得说清做了什么。
            assert "一起取消" in reply.text
            assert "?" not in reply.text and "？" not in reply.text
        finally:
            app.close()

    def test_it_finds_the_one_the_sentence_names(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            _daily(app, "喝水", "09:00")
            app.chat.respond("不用每天提醒我看日报了")
            rules = {
                t.title: parse_rule(t.reminder_rule) for t in app.tasks.list_open()
            }
            assert rules["写日报"] is None, "点名的这条没停"
            assert rules["喝水"] is not None, "没点名的也被停了 —— 这是改坏数据"
        finally:
            app.close()

    def test_it_refuses_to_guess_between_two_rows(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            _daily(app, "喝水", "09:00")
            app.chat.respond("不用每天提醒了")
            rules = [parse_rule(t.reminder_rule) for t in app.tasks.list_open()]
            assert all(r is not None for r in rules), (
                "两条都带规则又没点名：停哪一条都是猜"
            )
        finally:
            app.close()

    def test_a_statement_is_not_a_stop(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            assert app.chat.recurring_move("我每天都在写周报") is None
            assert app.tasks.list_open()[0].reminder_rule is not None
        finally:
            app.close()


class TestChangingThePeriod:
    """「改成每周一早上九点」= 换在规则上，而不是只挪一次时间。"""

    def test_the_rule_becomes_the_new_period(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))  # 周一
        try:
            _daily(app, "跟产品对需求")
            app.chat.respond("改成每周三下午三点提醒我跟产品对需求")
            task = app.tasks.list_open()[0]
            rule = parse_rule(task.reminder_rule)
            assert rule is not None, "规则被清掉了 —— 他要的是换，不是停"
            assert (rule.kind, rule.time, rule.weekdays) == (
                "weekly",
                "15:00:00",
                (3,),
            )
            assert task.reminder_time == datetime(2026, 12, 16, 15, 0)
        finally:
            app.close()

    def test_the_receipt_says_both_the_old_and_the_new(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            reply = app.chat.respond("改成每周一早上九点提醒我写日报")
            assert "每周一 09:00" in reply.text
            assert "原来每天 08:00" in reply.text, "不说原来是什么，用户没法确认改对了"
        finally:
            app.close()

    def test_nothing_to_change_means_nothing_happens(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            app.tasks.create("写日报", [_role(app)])
            assert app.chat.recurring_move("改成每周一早上九点") is None, (
                "库里没有周期可改 —— 不能凭空给它安一个"
            )
            assert app.tasks.list_open()[0].reminder_rule is None
        finally:
            app.close()


class TestRetimingOnly:
    """「改成八点半」只动钟点（V1.360）：周期不动，日子不动。"""

    def test_it_moves_the_hour_and_keeps_the_period(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            app.chat.respond("改成八点半提醒我")
            task = app.tasks.list_open()[0]
            rule = parse_rule(task.reminder_rule)
            assert rule is not None
            assert (rule.kind, rule.time) == ("daily", "08:30:00")
            assert task.reminder_time == datetime(2026, 12, 15, 8, 30)
        finally:
            app.close()

    def test_a_weekly_rule_keeps_its_weekday(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            task = app.tasks.create("跟产品对需求", [_role(app)])
            app.tasks.set_reminder_rule(
                task.id,
                RecurrenceRule(
                    kind="weekly", time="15:00", timezone="Asia/Shanghai", weekdays=(3,)
                ),
            )
            app.chat.respond("改成早上九点")
            rule = parse_rule(app.tasks.list_open()[0].reminder_rule)
            assert rule is not None
            assert (rule.kind, rule.time, rule.weekdays) == ("weekly", "09:00:00", (3,))
        finally:
            app.close()

    def test_a_day_change_is_not_a_time_change(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            # 「改到明天下午三点」是改期，日子要变，周期那句不该接走它。
            assert app.chat.recurring_move("改到明天下午三点") is None
            task = app.tasks.list_open()[0]
            assert task.reminder_time == datetime(2026, 12, 15, 8, 0)
        finally:
            app.close()


class TestSkippingJustThisOne:
    """「明天这次别叫了」只跳过最近这一次，周期还在（V1.361）。"""

    def test_the_rule_survives_and_the_slot_moves_on(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")  # 下一次：12-15 08:00
            app.chat.respond("明天这次别叫了")
            task = app.tasks.list_open()[0]
            assert task.reminder_rule is not None, "跳过不该把规则卸掉"
            assert task.reminder_time == datetime(2026, 12, 16, 8, 0), (
                "跳过一次就得推到再下一次，不能原地不动（那等于没跳）"
            )
        finally:
            app.close()

    def test_a_one_off_reminder_is_just_cleared(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            task = app.tasks.create("给张总回电话", [_role(app)])
            app.tasks.set_reminder_time(task.id, datetime(2026, 12, 14, 15, 0))
            reply = app.chat.respond("下午这次别叫了")
            after = app.tasks.get(task.id)
            assert after.reminder_time is None
            assert after.state.value == "inbox" or after.state is not None
            assert "事务还在" in reply.text, "一次性的跳过要说清不是把事撤了"
        finally:
            app.close()

    def test_a_stop_is_not_a_skip(self) -> None:
        assert not is_recurring_skip("不用每天提醒我了")
        assert is_recurring_skip("明天这次别叫了")
        assert is_recurring_skip("这周先别提醒我")
        assert is_recurring_skip("跳过明天那次")


class TestWHENTheSentenceNamesTheKind:
    """「不用每天提醒了」里已经说了周期种类，就不该再问（V1.361）。"""

    def test_daily_word_picks_the_daily_rule(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            _daily(app, "写日报")
            other = app.tasks.create("跟产品对需求", [_role(app)])
            app.tasks.set_reminder_rule(
                other.id,
                RecurrenceRule(
                    kind="weekly", time="15:00", timezone="Asia/Shanghai", weekdays=(3,)
                ),
            )
            reply = app.chat.respond("不用每天提醒我了")
            rules = {
                t.title: parse_rule(t.reminder_rule) for t in app.tasks.list_open()
            }
            assert rules["写日报"] is None, "说的就是「每天」，daily 那条该停"
            assert rules["跟产品对需求"] is not None
            assert "写日报" in reply.text
        finally:
            app.close()


class TestAHabitIsNotATodo:
    """「我每天都在写周报」是在说情况，不该记成事务（V1.361 实测返修）。"""

    def test_it_does_not_land_in_the_database(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            reply = app.chat.respond("我每天都在写周报")
            assert app.tasks.list_open() == [], "陈述被记成了一条事务"
            assert "没记成任务" in reply.text
        finally:
            app.close()

    def test_a_real_capture_still_lands(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 14, 9, 0))
        try:
            app.chat.respond("每天早上八点提醒我写周报")
            assert len(app.tasks.list_open()) == 1
        finally:
            app.close()

    def test_the_words(self) -> None:
        assert is_habit_statement("我每天都在写周报")
        assert not is_habit_statement("记一下：我每天都在写周报")
        assert not is_habit_statement("我每天都在写周报，算重复吗？")
        assert not is_habit_statement("每天早上八点提醒我写周报")


class TestFinishingThisOccurrence:
    """带周期的一条「标完成」是**这一次**完成，不是整条结束（V1.363）。

    用户每天看一份日报，每天说一次「标完成」。旧行为是置成 DONE ——
    第二天八点不再响，而他以为这件事还天天在叫他。
    """

    def test_it_stays_open_and_moves_on(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            _daily(app, "看日报")  # 下一次 12-16 08:00
            reply = app.chat.respond("把看日报标完成")
            task = app.tasks.list_open()[0]
            assert task.state is not TaskState.DONE, "整条被结束了，明天不会再响"
            assert task.reminder_time == datetime(2026, 12, 17, 8, 0)
            assert task.scheduled_for == date(2026, 12, 17)
            assert "还会叫你" in reply.text, reply.text
        finally:
            app.close()

    def test_a_one_off_still_ends(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 15, 9, 0))
        try:
            task = app.tasks.create("给张总回电话", [_role(app)])
            app.chat.respond("把给张总回电话标完成")
            assert app.tasks.get(task.id).state is TaskState.DONE
        finally:
            app.close()


class TestTheWords:
    """词面那一层：认得准，也认得窄。"""

    def test_period_words(self) -> None:
        assert has_period_word("每天八点")
        assert has_period_word("每周三下午")
        assert not has_period_word("下周")

    def test_stop_sentences(self) -> None:
        assert is_recurring_stop("不用每天提醒我了")
        assert is_recurring_stop("取消每周三的提醒")
        assert is_recurring_stop("别再每天叫我了")
        assert not is_recurring_stop("我不想每天都加班")  # 陈述，不是指令

    def test_change_sentences(self) -> None:
        assert is_recurring_change("改成每周一早上九点")
        assert is_recurring_change("以后这条每天八点半提醒我")
        assert not is_recurring_change("每天早上八点提醒我看日报")  # 这是新建

    def test_a_fresh_rhythm_is_not_a_change(self) -> None:
        """「以后每天下午三点提醒我喝水」是交代一条新的，不是改那条周会（V1.399）。

        真机实测：库里有「每周一早上九点提醒开周会」，这句话被 ``recurring_move``
        认成「换规则」，于是把**周会**改成每天 15:00，喝水一个字都没落地 ——
        而回执说得头头是道。根因是 ``_CHANGE_WORDS`` 里有「以后」：新建与改旧
        共用同一个引导词，词面上分不开。
        """
        assert not is_recurring_change("以后每天下午三点提醒我喝水")
        assert not is_recurring_change("以后每周一早上九点提醒我开周会")

class TestTheChangeThatWaitsForItsSubject:
    """「改成每周二早上九点」+「看日报那条」= 一件，不是两件（V1.399）。

    真机实测：库里有两条周期（喝水、看日报），第一句按设计反问「哪一条」，
    第二句「看日报那条」里**没有时间词**，于是模型把它当成一句新的改期，
    把 ``scheduled_for`` 挪到了下周二，而周期规则一个字没动 —— 回执说
    「改到下周二」，库里仍是每天 08:30。半截改，两边都不报错。

    「改哪条周期」这个意图只能留在**看得见库**的那一层。它只活一轮：
    紧接着的下一句没有认出那条线，就作废。
    """

    def test_the_question_keeps_the_new_rhythm(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "w.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "提醒喝水", "15:00")
            _daily(app, "提醒看日报", "08:30")
            reply = app.chat.respond("改成每周二早上九点")
            assert "是哪一条" in reply.text, reply.text
            assert "每周二" in reply.text, "反问里要把刚才那个节奏说出来"
            # 一条都不许动。
            for task in app.tasks.list_open():
                assert task.reminder_rule and "daily" in task.reminder_rule
        finally:
            app.close()

    def test_the_next_sentence_lands_the_change(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "x.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "提醒喝水", "15:00")
            _daily(app, "提醒看日报", "08:30")
            app.chat.respond("改成每周二早上九点")
            reply = app.chat.respond("看日报那条")

            daily = [t for t in app.tasks.list_open() if t.title == "提醒看日报"][0]
            rule = parse_rule(daily.reminder_rule or "")
            assert rule is not None and rule.kind == "weekly", daily.reminder_rule
            assert rule.weekdays == (2,), rule.weekdays
            assert rule.time.startswith("09:00"), rule.time
            assert daily.scheduled_for == date(2026, 12, 22), (
                "屏上算哪天看的是 scheduled_for：不同步，问「明天有什么」"
                "仍会把它算进去"
            )
            assert "每周二" in reply.text, reply.text
            water = [t for t in app.tasks.list_open() if t.title == "提醒喝水"][0]
            assert water.reminder_rule and "daily" in water.reminder_rule
        finally:
            app.close()

    def test_a_shelled_title_still_lands(self, tmp_path: Path) -> None:
        """真机的标题带壳：「每天八点半提醒看日报」，而人只说「看日报那条」。

        ``_shares_enough`` 对带壳标题要求「共享 ≥ 一半」或「连续 4 字」，
        3 个字的「看日报」两条都不满足 —— 于是明明只剩两条可选还是认不出，
        这一句落回模型，被当成一次新的改期（日期挪走、周期没动）。
        候选是**我们自己刚摆出来的**，所以该按「共享得最多」挑。
        """
        app = _build(tmp_path / "s.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "每天下午三点提醒喝水", "15:00")
            _daily(app, "每天八点半提醒看日报", "08:30")
            app.chat.respond("改成每周二早上九点")
            app.chat.respond("看日报那条")

            daily = [t for t in app.tasks.list_open() if "看日报" in t.title][0]
            rule = parse_rule(daily.reminder_rule or "")
            assert rule is not None and rule.kind == "weekly", daily.reminder_rule
            water = [t for t in app.tasks.list_open() if "喝水" in t.title][0]
            assert water.reminder_rule and "daily" in water.reminder_rule
        finally:
            app.close()

    def test_the_intent_does_not_survive_a_stranger(self, tmp_path: Path) -> None:
        """隔了一句不相干的话，再说「看日报那条」不该突然改周期。"""
        app = _build(tmp_path / "y.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "提醒喝水", "15:00")
            _daily(app, "提醒看日报", "08:30")
            app.chat.respond("改成每周二早上九点")
            app.chat.respond("今天有什么安排")
            app.chat.respond("看日报那条")

            daily = [t for t in app.tasks.list_open() if t.title == "提醒看日报"][0]
            assert "daily" in (daily.reminder_rule or ""), "旧的意图不许隔轮生效"
        finally:
            app.close()


def test_the_model_does_not_get_to_take_it(tmp_path: Path) -> None:
    """有模型时，这一句也**不许**先交给它（真机就是这么错的）。

    上一句是规则层问的，这一句也只有规则层接得住。测试用一个「什么都
    想改成 reschedule」的替身：若这道闸排在模型之后，日期会被挪走、
    周期不动 —— 正是真机那个半截改。
    """

    class ReschedulesEverything:
        def plan_turn(self, *args, **kwargs):
            return {"move": "reschedule", "day": "tuesday", "reply": "改到下周二"}

        def classify(self, *args, **kwargs):  # pragma: no cover - 不该被叫到
            raise AssertionError("这一句不该走到分类")

    app = _build(tmp_path / "z.db", datetime(2026, 12, 16, 9, 0))
    try:
        _daily(app, "提醒喝水", "15:00")
        _daily(app, "提醒看日报", "08:30")
        app.chat.respond("改成每周二早上九点")
        app.chat._llm = ReschedulesEverything()
        app.chat.respond("看日报那条")

        daily = [t for t in app.tasks.list_open() if t.title == "提醒看日报"][0]
        rule = parse_rule(daily.reminder_rule or "")
        assert rule is not None and rule.kind == "weekly", (
            "模型抢走了这一句：规则没动、日期被挪 —— 真机那个半截改"
        )
    finally:
        app.close()


class TestTheOnlyCandidateIsNotAlwaysTheOne:
    """唯一候选 ≠ 就是它（V1.391）。

    真机：「每天八点提醒我看日报」，再说「把设计那个改到十点半」—— 库里只有
    日报带规则，于是被改成 10:30。用户点的是另一件（没规则的），日报被改，
    两边都不报错。
    """

    def test_a_named_other_task_is_not_touched(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "看日报", "08:00")
            app.tasks.create("跟设计对方案", [_role(app)])
            app.chat.respond("把设计那个改到十点半")
            daily = [t for t in app.tasks.list_open() if t.title == "看日报"][0]
            assert daily.reminder_rule is not None
            assert "08:00" in daily.reminder_rule, daily.reminder_rule
        finally:
            app.close()

    def test_without_a_name_the_only_candidate_still_moves(self, tmp_path: Path) -> None:
        """没有指代名词时单候选照旧能用（「改成十点半」）。"""
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            _daily(app, "看日报", "08:00")
            app.chat.respond("改成十点半")
            daily = [t for t in app.tasks.list_open() if t.title == "看日报"][0]
            assert daily.reminder_rule is not None
            assert "10:30" in daily.reminder_rule, daily.reminder_rule
        finally:
            app.close()

