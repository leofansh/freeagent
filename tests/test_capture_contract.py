"""同一句话，两个入口，落成**同一条**事务（设计文档 §〇.9.4 / V1.237）。

守的是什么
----------
一条**实测出来**的分歧：同一句「明天下午三点给张总打电话」，

- 在飞书/终端里（``Repl._create``）落成 ``due_time=15:00``；
- 在 Web 里（``ChatService._record``）落成 ``reminder_time=15:00``。

两条都回「已记下」，点开不是一回事：前者的截止时间是 15:00，后者会在
15:00 弹一个提醒、且没有截止时间。这类分歧不抛异常、不写日志。

现在两边都走 :func:`freeagent.services.capture.capture_task`，这里钉三件事：

1. **落库字段逐个相同**（不是「大概一样」—— 逐字段比）；
2. 时间怎么落的三条规则本身（提醒写提醒、动作写截止、没说哪天算今天）；
3. ``intent`` 与 ``waiting_on`` 这些容易只在一边有的东西也在一条路上。
"""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskKind
from freeagent.services.capture import (
    _drop_remind_words,
    _strip_when_prefix,
    capture_task,
    guess_intent,
    guess_wait_target,
    has_actionable_subject,
)
from freeagent.services.clock import FrozenClock
from freeagent.services.llm.provider import ClassificationResult, RoleGuess
from freeagent.services.sorting import EnergyWindows

#: 两个入口都要认得同一句 —— 带具体钟点，正是此前分歧的形态。
SENTENCE = "明天下午三点给张总打电话"


def _build(db: Path, clock: FrozenClock) -> App:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    # 规则型分类靠 note 里的词认脉络 —— 建两条，其中一条能接住这句话。
    app.roles.create("工作项目A", note="销售 周报 客户")
    app.roles.create("跑腿杂项", note="打电话 张总 联系 客户")
    return app


def _fields(app: App, task) -> tuple:
    """一条事务里**两个入口都该一样**的那几列。

    比的是脉络**名字**不是 id —— 两个库里的 UUID 天生不同，比 id 等于
    比「是不是同一个库」。
    """
    names = {r.id: r.name for r in app.roles.list_roles()}
    return (
        task.title,
        task.kind,
        task.scheduled_for,
        task.due_time,
        task.reminder_time,
        task.intent,
        task.waiting_on.who_or_what if task.waiting_on else None,
        tuple(sorted(names.get(rid, "?") for rid in task.role_ids)),
    )


class TestSameSentenceSameTask:
    def test_web_and_repl_land_identically(self, tmp_path: Path, clock) -> None:
        web = _build(tmp_path / "web.db", clock)
        cli = _build(tmp_path / "cli.db", clock)
        try:
            reply = web.chat.respond(SENTENCE)
            assert reply.kind.name == "RECORDED", reply.text
        finally:
            web_tasks = [_fields(web, t) for t in web.tasks.list_all()]
            web.close()

        out = io.StringIO()
        Repl(cli, out=out).handle(SENTENCE)
        assert "已记下" in out.getvalue(), out.getvalue()
        try:
            cli_tasks = [_fields(cli, t) for t in cli.tasks.list_all()]
        finally:
            cli.close()

        assert len(web_tasks) == 1
        assert web_tasks == cli_tasks, (
            "同一句话在两个入口落成了两条不一样的事务："
            f"web={web_tasks} cli={cli_tasks}"
        )

    def test_the_clock_lands_as_due_not_as_reminder(self, tmp_path, clock) -> None:
        """分歧的正中央：说「下午三点」而形状是动作 —— 那是截止，不是提醒。"""
        app = _build(tmp_path / "a.db", clock)
        try:
            app.chat.respond(SENTENCE)
            task = app.tasks.list_all()[-1]
            assert task.due_time == datetime(2026, 9, 27, 15, 0)
            assert task.reminder_time is None, "动作的「三点」是截止时间，不该落成提醒"
        finally:
            app.close()


class _KindLLM:
    """替身：把事务形状钉成给定 kind、归到指定脉络；标题原样。

    量的是「模型判出形状之后，落格分 due / reminder 对不对」，不调真模型，
    也不依赖规则兜底恰好把动作句认成动作。
    """

    def __init__(self, kind: str, role_name: str) -> None:
        self._kind = kind
        self._role = role_name

    def classify(self, text, role_hints):
        return ClassificationResult(
            kind=self._kind,
            role_guesses=(RoleGuess(self._role, 0.9),),
            need_clarification=False,
        )

    def refine_title(self, text: str) -> str:
        return text


class TestModelPathSlot:
    """模型路径（非规则兜底）的钟点落格。"""

    def test_action_clock_lands_as_due(self, app, roles):
        app.chat._llm = _KindLLM(TaskKind.ACTION.value, roles["work"].name)
        app.chat.respond("明天下午三点给张总打电话")
        task = app.tasks.list_all()[-1]
        assert task.due_time == datetime(2026, 9, 27, 15, 0)
        assert task.reminder_time is None, "动作的「三点」是截止时间，不该落成提醒"

    def test_reminder_clock_lands_as_reminder(self, app, roles):
        app.chat._llm = _KindLLM(TaskKind.REMINDER.value, roles["work"].name)
        app.chat.respond("明天下午三点提醒我给张总打电话")
        task = app.tasks.list_all()[-1]
        assert task.reminder_time == datetime(2026, 9, 27, 15, 0)
        assert task.due_time is None, "提醒的「三点」是叫他的时刻，不该落截止"


class TestTimeRules:
    """时间怎么落 —— 三条规则写在一处，不写在两个入口各一遍。"""

    def _capture(self, app: App, text: str, kind: TaskKind):
        existing = app.roles.list_roles()
        role = existing[0] if existing else app.roles.create("工作项目A")
        return capture_task(
            text,
            kind=kind,
            resolve_roles=lambda: [role.id],
            tasks=app.tasks,
            clock=app.clock,
            llm=app.llm,
            lock=app.lock,
        )

    def test_reminder_without_a_day_means_today(self, app: App) -> None:
        got = self._capture(app, "下午三点提醒我看邮件", TaskKind.REMINDER)
        assert got.reminder == datetime(2026, 9, 26, 15, 0)
        assert got.scheduled == date(2026, 9, 26), "没说哪天 = 今天，否则提醒永不触发"
        assert got.task.reminder_time == got.reminder

    def test_plain_date_only_fills_scheduled(self, app: App) -> None:
        got = self._capture(app, "下周二要交的材料清单", TaskKind.ACTION)
        assert got.scheduled == date(2026, 9, 29)
        assert got.due is None and got.reminder is None

    def test_wait_carries_who(self, app: App) -> None:
        got = self._capture(app, "等张总回复报价", TaskKind.WAIT)
        assert got.waiting_on is not None
        assert got.waiting_on.who_or_what == "张总"
        assert got.task.waiting_on is not None, "WAIT 形状必须落 waiting_on"

    def test_intent_comes_from_the_words_not_the_model(self, app: App) -> None:
        got = self._capture(app, "先理一版需求清单", TaskKind.ACTION)
        assert got.task.intent == "先理一版"


class TestARecurringSentence:
    """「每天 / 每周X + 提醒我」要落成**重复**提醒（V1.358）。

    此前 ``set_reminder_rule()`` 一个调用者都没有 —— 规则、存储、推进逻辑
    都写好了，只有用户的话进不去。于是「每天早上八点提醒我看日报」被记成
    一次性提醒：明天响过就再也不会响，而用户以为自己在办一件长期的事。
    """

    def _capture(self, app: App, text: str):
        role = app.roles.list_roles()[0]
        return capture_task(
            text,
            kind=TaskKind.REMINDER,
            resolve_roles=lambda: [role.id],
            tasks=app.tasks,
            clock=app.clock,
            llm=app.llm,
            lock=app.lock,
        )

    def test_daily_lands_a_rule_and_the_next_slot(self, tmp_path: Path) -> None:
        # 10:00 说「每天八点」：今天八点已经过了，下一次必须是明天八点。
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "每天早上八点提醒我看日报")
            assert got.recurring == "每天 08:00"
            assert got.task.reminder_rule, "规则没落库，等于还是只会响一次"
            assert got.reminder == datetime(2026, 9, 27, 8, 0), (
                "落成「今天八点」就是一个永远不会响的时刻"
            )
            assert got.scheduled == date(2026, 9, 27), "没说哪天：排期跟着下一次走"
        finally:
            app.close()

    def test_daily_before_the_hour_keeps_today(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 9, 26, 6, 30))
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "每天早上八点提醒我看日报")
            assert got.reminder == datetime(2026, 9, 26, 8, 0)
            assert got.scheduled == date(2026, 9, 26)
        finally:
            app.close()

    def test_weekly_keeps_the_weekday(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))  # 周六
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "每周三下午三点提醒我跟产品对需求")
            assert got.recurring == "每周三 15:00"
            assert got.reminder == datetime(2026, 9, 30, 15, 0)
        finally:
            app.close()

    def test_workdays_land_as_five_weekdays(self, tmp_path: Path) -> None:
        """「工作日」= weekly + 周一到周五（V1.362）。

        周六早上说这句话，下一次是**周一**九点 —— 不是周日，也不是今天。
        """
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))  # 周六
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "工作日早上九点提醒我看日报")
            assert got.recurring == "工作日 09:00", got.recurring
            assert got.reminder == datetime(2026, 9, 28, 9, 0)
        finally:
            app.close()

    def test_the_title_is_the_thing_not_the_clock(self, tmp_path: Path) -> None:
        """「每天早上八点提醒我看日报」的标题是「看日报」（V1.358）。

        不剥的话每一屏都读着像念稿子：日期与周期已经在「提醒」那一格说过了。
        """
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "每天早上八点提醒我看周报")
            assert got.task.title == "看周报", got.task.title
            got2 = self._capture(app, "每周三下午三点提醒我跟产品对需求")
            assert got2.task.title == "跟产品对需求", got2.task.title
        finally:
            app.close()

    def test_a_one_shot_reminder_has_no_rule(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            got = self._capture(app, "明天下午三点提醒我开会")
            assert got.recurring is None
            assert got.task.reminder_rule is None
        finally:
            app.close()

    def test_the_receipt_says_daily_not_once(self, tmp_path: Path) -> None:
        """回执必须说「每天 08:00」，不能说成一次性的「08:00 提醒你」。"""
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            reply = app.chat.respond("每天早上八点提醒我写周报")
            assert reply.kind.name == "RECORDED", reply.text
            assert "每天 08:00" in reply.text, reply.text
        finally:
            app.close()

    def test_the_narrow_gate_behind_the_router(self, tmp_path: Path) -> None:
        """路由把「每天提醒我喝水」判成查提醒时，这道闸要把它掰回记事。

        实测那句被裁决成 ``view=reminders``，回答是「接下来没有到点的提醒」：
        用户交代了一件事，收到的却是一句「没有」。
        """
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            assert app.chat._is_recurring_capture("每天晚上九点提醒我复盘")
            assert not app.chat._is_recurring_capture("每天几点提醒我")
            assert not app.chat._is_recurring_capture("我每天都在写周报")
        finally:
            app.close()

    def test_a_reminder_query_is_not_recorded(self, tmp_path: Path) -> None:
        """「每天几点提醒我？」是在问，不是交代 —— 不许落成一条事务。"""
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "a.db", clock)
        try:
            before = len(app.tasks.list_all())
            reply = app.chat.respond("每天几点提醒我")
            assert len(app.tasks.list_all()) == before, reply.text
        finally:
            app.close()


class TestTheSmallHelpers:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("等张总回复", "张总"),
            ("等财务确认报销", "财务"),
            ("等审批", "审批"),
            ("等消息", "对方"),
            ("等", "对方"),
        ],
    )
    def test_wait_target(self, text: str, expected: str) -> None:
        assert guess_wait_target(text) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("先理一版需求清单", "先理一版"),
            ("先出个初稿", "先出个初稿"),
            ("买螺丝", None),
        ],
    )
    def test_intent(self, text: str, expected) -> None:
        assert guess_intent(text) == expected



class TestTheTitleIsTheThingNotTheInstruction:
    """标题是**事情**，不是念一遍指令（V1.391）。

    真机探针里「明天九点提醒我开始」整句进了标题，清单上读作
    「明天九点提醒我开始」—— 提示格已经写了「明天 09:00 提醒你」，
    标题里再说一遍就是同一件事说两遍。
    """

    @pytest.mark.parametrize(
        "raw, want",
        [
            ("明天九点提醒我开始", "明天九点开始"),
            ("提醒我跟产品对需求", "跟产品对需求"),
            ("叫我明天带合同", "明天带合同"),
            ("修窗户螺丝", "修窗户螺丝"),      # 没有提醒词就不碰
        ],
    )
    def test_the_reminder_word_is_dropped(self, raw: str, want: str) -> None:
        assert _drop_remind_words(raw) == want

    def test_an_empty_result_falls_back_to_the_raw_title(self, tmp_path: Path) -> None:
        """整句只有「提醒我」时不许把标题摘空。"""
        clock = FrozenClock(datetime(2026, 9, 26, 10, 0))
        app = _build(tmp_path / "c.db", clock)
        try:
            got = capture_task(
                "明天九点提醒我",
                kind=TaskKind.REMINDER,
                resolve_roles=lambda: (app.roles.list_roles()[0].id,),
                tasks=app.tasks,
                clock=clock,
                llm=app.llm,
                lock=app.lock,
                title="提醒我",
            )
            assert got.task.title.strip()
        finally:
            app.close()


class TestTheDayIsNotPartOfTheTitle:
    """标题开头那串「哪天 + 几点」是位置，不是事情（V1.392）。

    真机原话「明天上午十点跟张总对预算，放到默认脉络里，明天 10:00
    提醒你」—— 同一件事里三次时间，读起来像复述录音。
    """

    @pytest.mark.parametrize(
        "raw, want",
        [
            ("明天上午十点跟张总对预算", "跟张总对预算"),
            ("下周二十点开会", "开会"),
            ("三天后跟设计对一下方案", "跟设计对一下方案"),
            # 「周五前」是截止：V1.488 起整段剥掉（此前为了躲「前把…」整段
            # 不剥，于是标题里留着日期，而「明天下午三点前…」又剥不干净）
            ("周五前把合同发给张总", "把合同发给张总"),
            ("明天下午三点前把周报写完", "把周报写完"),
            # 剥完以「的」开头 —— 那不是时间前缀，是事情的一部分
            ("三点半的飞机", "三点半的飞机"),
        ],
    )
    def test_the_when_prefix_is_dropped(self, raw: str, want: str) -> None:
        assert _strip_when_prefix(raw) == want

    def test_the_stored_title_has_no_date(self, tmp_path: Path) -> None:
        clock = FrozenClock(datetime(2026, 9, 26, 8, 0))
        app = _build(tmp_path / "d.db", clock)
        try:
            got = capture_task(
                "明天上午十点跟张总对预算",
                kind=TaskKind.REMINDER,
                resolve_roles=lambda: (app.roles.list_roles()[0].id,),
                tasks=app.tasks,
                clock=clock,
                llm=app.llm,
                lock=app.lock,
                title="明天上午十点跟张总对预算",
            )
            assert got.task.title == "跟张总对预算"
            # 日期没有丢，只是换了格子说
            assert got.scheduled is not None
            assert got.reminder is not None
        finally:
            app.close()


class TestMissingSubjectIsAskedNotRecorded:
    """剥掉时间 / 提醒壳后没有事项的句子，不许落成空标题事务（V1.516）。

    真机「明天提醒我」记成一条标题就叫「明天」的事务，回执还说「记下了」——
    他第二天以为有一条、其实没有。这类句子该反问「提醒做什么」，而不是记空。
    """

    @pytest.mark.parametrize(
        "text",
        [
            "明天提醒我",
            "下午三点提醒我",
            "提醒我",
            "明天记得提醒我",
            "下午三点叫我",
        ],
    )
    def test_missing_subject_is_not_recordable(self, text: str) -> None:
        assert not has_actionable_subject(text)

    @pytest.mark.parametrize(
        "text",
        [
            "明天提醒我带合同",
            "明天开会",
            "提醒我跟产品对需求",
            "下午三点给张总回电话",
            "等张总回合同条款",
        ],
    )
    def test_has_subject_is_recordable(self, text: str) -> None:
        assert has_actionable_subject(text)

