# -*- coding: utf-8 -*-
"""话也由模型说：事实不变，只换说法（V1.343）。

裁决解决「做什么」，这一层解决「怎么说」。此前视图一律走模板：

    状态：进行中
    进度：12 月 14 日 08:30 待办 → 进行中；…
    下一步：先说清楚这件事想做到什么程度；先说清楚做到什么程度算完

事实一个没错，但读起来像日志导出 —— 用户说的「像工具」主要出在这里。

这组测试钉的是**边界**，不是话术：谁都能让模型说得好听，难的是让它
不许把事实说错、不许把日期说歪、不许在拿不到时编一句。
"""

from __future__ import annotations

import io
from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import build_speak_messages


class _TalkLLM:
    """甲：会说人话的替身。``said`` 决定它说什么。"""

    def __init__(self, said):
        self.said = said
        self.seen: list[str] = []

    #: 记事要先分脉络 —— 替身给「不用追问，归第一条」的答案。
    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess

        name = role_hints[0].name if role_hints else "工作"
        return ClassificationResult(
            kind="action",
            role_guesses=(RoleGuess(name, 1.0),),
            need_clarification=False,
            clarifying_question=None,
        )

    def can_speak(self) -> bool:
        return True

    def refine_title(self, text: str) -> str:
        return text

    def speak(self, system: str, user: str) -> str:
        self.seen.append(user)
        if isinstance(self.said, Exception):
            raise self.said
        return self.said


class _SilentLLM:
    """乙：连 ``can_speak`` 都没有 —— 一律走模板，行为与从前逐字一致。"""

    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess

        name = role_hints[0].name if role_hints else "工作"
        return ClassificationResult(
            kind="action",
            role_guesses=(RoleGuess(name, 1.0),),
            need_clarification=False,
            clarifying_question=None,
        )

    def refine_title(self, text: str) -> str:
        return text


@pytest.fixture
def seeded(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 14, 9, 0))
    app = build_app(tmp_path / "d.db", clock=clock)
    role = app.roles.create("工作", note="")
    report = app.tasks.create("写销售周报", [role.id])
    app.tasks.schedule(report.id, clock.today())
    return app, report


def _run(app, text) -> str:
    buf = io.StringIO()
    Repl(app, out=buf).handle(text)
    return buf.getvalue()


class TestItSpeaksInsteadOfDumpingFields:
    def test_a_view_comes_back_as_a_sentence(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM("今天就一件：把销售周报写完。")
        assert "把销售周报写完" in _run(app, "今天该做什么")

    def test_the_template_never_leaks_when_it_speaks(self, seeded):
        app, _ = seeded
        app.chat._llm = _TalkLLM("今天就一件：把销售周报写完。")
        out = _run(app, "今天该做什么")
        assert "启发式提示" not in out
        assert "按信号排" not in out

    def test_it_receives_the_facts_not_the_database(self, seeded):
        app, report = seeded
        llm = _TalkLLM("就一件，销售周报。")
        app.chat._llm = llm
        app.chat.respond("今天该做什么")
        assert llm.seen and "写销售周报" in llm.seen[0]
        # 提示词里不许出现命令，否则它会把命令念出来
        assert "/task" not in llm.seen[0]

    def test_the_prompt_has_the_no_field_name_rule(self):
        system, user = build_speak_messages("状态：进行中", asked="进展呢")
        assert "字段名" in system
        assert "不许新增" in system
        assert "进展呢" in user and "状态：进行中" in user


class TestItCannotMakeThingsUp:
    def test_a_number_that_is_not_in_the_facts_is_refused(self, seeded):
        """事实里没有「15:00」，它说了 —— 整句退回模板。"""
        app, _ = seeded
        app.chat._llm = _TalkLLM("今天就一件，销售周报 15:00 前要发出去。")
        out = _run(app, "今天该做什么")
        assert "15:00" not in out
        assert "写销售周报" in out  # 模板仍在，用户仍拿到事实

    def test_a_number_that_is_in_the_facts_passes(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM("就一件，写销售周报，排在今天。")
        app.chat._llm.said = "就一件，写销售周报。"
        out = _run(app, "今天该做什么")
        assert "销售周报" in out

    def test_an_empty_answer_falls_back_to_the_template(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM("   ")
        out = _run(app, "今天该做什么")
        assert report.title in out

    def test_an_exception_falls_back_to_the_template(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM(RuntimeError("超时"))
        out = _run(app, "今天该做什么")
        assert report.title in out

    def test_a_provider_without_speak_keeps_the_template(self, seeded):
        app, report = seeded
        app.chat._llm = _SilentLLM()
        out = _run(app, "今天该做什么")
        assert report.title in out


class TestTheEverydaySentenceIsSpoken:
    """记事是发生最多的一句话：它最该被说顺（V1.344）。"""

    def test_the_receipt_is_spoken_too(self, seeded):
        app, _ = seeded
        # V1.412 起「吞了交期」是一道自检：他说的是「周五前」，回执少了
        # 那个「前」就要被打回（真机上正是这么丢的）。所以这里的话得带上它。
        app.chat._llm = _TalkLLM("记下了，放到工作那边，周五前得完。")
        out = app.chat.respond("记一件事：周五前把合同发给张总").text
        assert "记下了" in out and "放到工作那边" in out

    def test_the_receipt_keeps_its_facts_when_it_cannot_speak(self, seeded):
        app, _ = seeded
        app.chat._llm = _SilentLLM()
        out = app.chat.respond("记一件事：周五前把合同发给张总").text
        assert "已记下" in out and "合同发给张总" in out

    def test_a_receipt_with_an_invented_clock_falls_back(self, seeded):
        app, _ = seeded
        app.chat._llm = _TalkLLM("记下了，九点半提醒你。")  # 事实里没有提醒
        out = app.chat.respond("记一件事：周五前把合同发给张总").text
        assert "九点半" not in out


class TestTheClarifyIsSpoken:
    def test_a_clarify_asks_one_question(self, seeded):
        app, _ = seeded
        app.chat._llm = _TalkLLM("你是想问哪一条的进展？")
        out = app.chat.respond("嗯这个吧").text
        assert "想问哪一条" in out
        assert "我没把握" not in out

    def test_the_clarify_buttons_survive(self, seeded):
        """话由模型说，选项仍由服务端给 —— 否则点下去它自己不认（V1.330）。"""
        app, _ = seeded
        app.chat._llm = _TalkLLM("你是想问哪一条？")
        reply = app.chat.respond("嗯这个吧")
        assert reply.kind.value == "clarify"
        assert reply.suggestions == ("记一件事", "今天该做什么", "全部未结束的事", "都不是")

    def test_a_clarify_falls_back_when_it_cannot_speak(self, seeded):
        app, _ = seeded
        app.chat._llm = _SilentLLM()
        out = app.chat.respond("嗯这个吧").text
        assert "我没把握" in out


class TestWebFindings:
    """Web 上真跑一遍抓到的三处（V1.345）。"""

    def test_a_question_about_when_keeps_the_day(self, seeded):
        """问「什么时候到期」，答里必须有时间 —— 别把「哪天」吞掉。"""
        app, report = seeded
        from datetime import datetime

        app.tasks.set_due_time(report.id, datetime(2026, 12, 18, 18, 0))
        report = app.tasks.get(report.id)
        app.chat._llm = _TalkLLM("写销售周报，到点提醒你。")  # 没有日期
        facts = app.chat._answer_due_for(report)   # 事实那一份有日子
        voiced = app.chat._maybe_voice(facts, asked=f"「{report.title}」什么时候到期")
        assert voiced.text == facts.text          # 丢了日子，退回模板
        assert "月" in voiced.text or "今天" in voiced.text

    def test_an_iso_date_never_reaches_the_user(self, seeded):
        """``2026-12-16`` 是库里的写法，用户不该看见（Web 实测原话）。"""
        app, _ = seeded
        future = app.tasks.create("下周的复盘", [app.roles.list_roles()[0].id])
        from datetime import date

        app.tasks.schedule(future.id, date(2026, 12, 20))
        app.chat._llm = _SilentLLM()
        out = app.chat.respond("今天有什么").text
        assert "2026-" not in out

    def test_a_meta_hint_is_not_read_aloud(self, seeded):
        """「先把这件事想做到什么程度说清楚」是给系统的，不是给用户的。"""
        app, report = seeded
        app.chat._llm = _SilentLLM()
        reply = app.chat.respond(f"「{report.title}」的进展")
        assert "说清楚" not in reply.text


class TestOneHintNotThree:
    def test_the_screen_shows_at_most_one_next_step(self, seeded):
        """「下一步：…；…；…」是内部检查清单，不许印给用户（V1.343）。"""
        app, report = seeded
        app.chat._llm = _SilentLLM()
        out = _run(app, f"「{report.title}」的进展")
        assert "下一步：" not in out or out.count("；") == 0

    def test_voice_mode_can_be_switched_off(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM("我瞎说一句。")
        app.chat.voice_mode = False
        out = _run(app, "今天该做什么")
        assert "我瞎说" not in out and report.title in out
class TestTheFactsAreATable:
    """给模型的原料从「一句话」换成「一张表」（V1.347）。

    一句话要它自己反解出哪个字是日期；一张表里日期就是一个字段的值。
    换原料的直接收益是**校验有了可比的东西** —— 才能查「它说的日子在不在表里」。
    """

    def test_the_model_gets_labelled_fields_not_a_sentence(self, seeded):
        app, report = seeded
        llm = _TalkLLM("就一件，销售周报。")
        app.chat._llm = llm
        app.chat.respond("今天该做什么")
        prompt = llm.seen[0]
        assert "今天：" in prompt or "- 今天：" in prompt
        assert "这一件：" in prompt or "- 这一件：" in prompt

    def test_a_wrong_chinese_day_is_caught(self, seeded):
        """事实说「明天」，它说「后天」—— V1.343 那道闸查不到中文，这一条能。"""
        app, report = seeded
        app.tasks.set_due_time(report.id, datetime(2026, 12, 15, 10, 0))
        report = app.tasks.get(report.id)
        facts = app.chat._answer_due_for(report)
        app.chat._llm = _TalkLLM("后天上午十点截止。")
        voiced = app.chat._maybe_voice(facts, asked="什么时候截止")
        assert "后天" not in voiced.text

    def test_a_hedge_word_is_not_treated_as_a_day(self, seeded):
        """「稍等一下」「一会儿」不是日子 —— 别把好句子退回模板。"""
        app, report = seeded
        app.chat._llm = _TalkLLM("稍等一下，我马上说。今天就一件，销售周报。")
        out = app.chat.respond("今天该做什么").text
        assert "稍等一下" in out

    def test_the_record_table_says_there_is_no_reminder(self, seeded):
        """表里明写「提醒：没设」，它才没有空间补一句「到点提醒你」。"""
        app, report = seeded
        llm = _TalkLLM("明天见。")
        app.chat._llm = llm
        app.chat.respond("明天上午十点给张总回电话")
        assert "提醒：没设" in llm.seen[0] or "提醒：没" in llm.seen[0]

    def test_a_record_with_no_reminder_can_still_be_spoken(self, seeded):
        """表里写着「提醒：没设」，不代表这句不能说 —— V1.349 实测踩的坑。

        「提醒」二字只在标签里、不在值里，于是任何一句正常回执都被判成
        「承诺了不存在的提醒」，整句退回模板（用户看到的就是「已记下：…」
        那种模板腔）。判据只能是**有提醒的那一行**。
        """
        app, report = seeded
        app.chat._llm = _TalkLLM("记下了，周三前把这份周报发你。")
        out = app.chat.respond("周三前把销售周报发我").text
        assert "记下了" in out
        assert "已记下：" not in out

    def test_a_promised_reminder_still_needs_one_in_the_table(self, seeded):
        """反过来那一半：表里没有提醒，它就不许说「到点提醒你」。"""
        app, report = seeded
        app.chat._llm = _TalkLLM("记下了，明天上午十点到点提醒你。")
        out = app.chat.respond("周三前把销售周报发我").text
        assert "提醒你" not in out

    def test_saying_there_is_no_reminder_is_not_a_promise(self):
        """「提醒没设，要的话我再补上」是在如实说明，不是承诺（V1.350 实测）。

        第一版按「出现『提醒』就算承诺」判，把这句话也退了模板 —— 一句真话
        被判成编造，用户看到的就是那口模板腔。
        """
        from freeagent.services.chat import _promises_a_reminder

        assert not _promises_a_reminder("已经记下了，提醒没设，要的话我再补上。", "12 月 16 日")
        assert not _promises_a_reminder("记下了，没有提醒，要的话我给你加上。", "12 月 16 日")
        assert _promises_a_reminder("记下了，明天九点半提醒你。", "12 月 16 日")
        assert _promises_a_reminder("记下了，到点提醒你。", "12 月 16 日")


class TestTwoDaysInOneBreath:
    """两个日子说法拼在一起要说得通（V1.350 Web 实测）。

    实测原话：「另一件是 12 月 18 日**明天**上午十点跟张总对预算」。
    这两段各自都在事实里 —— 「在不在表里」那种查法一条也抓不到；错在把
    两个对的说法拼成了一个错的。
    """

    def test_a_date_and_a_relative_day_that_disagree(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        today = date(2026, 12, 14)  # 周一
        assert _contradicts_itself("另一件是 12 月 18 日明天上午十点跟张总对预算。", today)

    def test_the_same_day_said_twice_is_fine(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        today = date(2026, 12, 14)
        assert not _contradicts_itself("12 月 16 日，也就是周三，把复盘发给你。", today)
        assert not _contradicts_itself("明天，也就是 12 月 15 日，十点对预算。", today)

    def test_a_weekday_that_cannot_be_that_date(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        today = date(2026, 12, 14)
        assert _contradicts_itself("12 月 18 日周三跟张总对预算。", today)

    def test_no_date_at_all_is_not_a_contradiction(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        assert not _contradicts_itself("明天上午十点跟张总对预算。", date(2026, 12, 14))


class TestTheOldDayIsRecycled:
    """改期那句必须把「原来哪天」也说回来（V1.353 Web 实测）。

    实测原话：「给张总回电话那件，改到 12 月 18 日了，明天 15:00 到点
    提醒你。」—— 新日子对，旧日子也「出现了」，可它出现在后半句（说的是
    提醒没挪）。前半句只剩新日子，老板判断不了这一挪是不是他要的挪动。
    """

    def test_the_old_day_before_the_new_one_is_fine(self):
        from freeagent.services.chat import _drops_the_old_day

        assert not _drops_the_old_day(
            "原来是明天，改到 12 月 18 日了。", ("明天",), "12 月 18 日"
        )
        assert not _drops_the_old_day(
            "明天那件挪到 12 月 18 日。", ("明天",), "12 月 18 日"
        )

    def test_the_old_day_only_after_the_new_one_is_dropped(self):
        from freeagent.services.chat import _drops_the_old_day

        assert _drops_the_old_day(
            "改到 12 月 18 日了，明天 15:00 到点提醒你。",
            ("明天",),
            "12 月 18 日",
        )

    def test_a_marker_word_counts_as_recycling(self):
        from freeagent.services.chat import _drops_the_old_day

        assert not _drops_the_old_day(
            "这件本来排在周三，现在改到 12 月 18 日。", ("周三",), "12 月 18 日"
        )

    def test_not_a_reschedule_is_out_of_scope(self):
        from freeagent.services.chat import _drops_the_old_day

        assert not _drops_the_old_day("记下了，明天十点对预算。", (), "")


class TestTwoDaysInOneSentenceIsAllowed:
    """改期那句天然含两个日子 —— 不许被当成自相矛盾打回（V1.353）。"""

    def test_the_pair_is_let_through_when_declared(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        today = date(2026, 12, 14)  # 周一；明天 12/15，周五 12/18
        spoken = "原来是明天，改到 12 月 18 日了。"
        assert _contradicts_itself(spoken, today), "没说清时仍然算矛盾"
        assert not _contradicts_itself(
            spoken, today, (date(2026, 12, 15), date(2026, 12, 18))
        )

    def test_a_third_day_is_still_refused(self):
        from datetime import date

        from freeagent.services.chat import _contradicts_itself

        today = date(2026, 12, 14)
        assert _contradicts_itself(
            "后天，改到 12 月 18 日了。",
            today,
            (date(2026, 12, 15), date(2026, 12, 18)),
        )


class TestNoChangeIsNotAMove:
    """本来就那天，不许说成「从…改到…」（V1.353 Web 实测）。"""

    def test_claiming_a_move_is_caught(self):
        from freeagent.services.chat import _claims_a_move

        assert _claims_a_move("原来是明天下午三点，改到 12 月 18 日了。")
        assert not _claims_a_move("本来就排在 12 月 18 日，还是那天。")


class TestItSoundsLikeAMemoNotACatalog:
    """两件以上的答复不许写成目录（V1.350 Web 实测）。

    实测原话：「这周（从今天到 12 月 20 日）有 2 件：1. … 2. …」——
    条目本来就在气泡下面的卡片上，再说一遍就是两份清单。
    """

    def test_a_numbered_list_is_caught(self):
        from freeagent.services.chat import _is_a_list

        assert _is_a_list("这周有两件：\n1. 12 月 16 日 复盘\n2. 12 月 18 日 预算")
        assert _is_a_list("要盯三件：\n• 复盘\n• 预算")
        assert not _is_a_list("这周两件，先盯周三那份复盘，另一件是明天十点的预算。")

    def test_the_all_screen_does_not_print_the_table(self, app):
        """「全部未结束的事」不许念库里的形状（V1.351）。

        原先是 ``1. 标题（待办｜排 2026-12-18）``：序号、状态标签、ISO 日期
        三样都是打印出来的一张表。金标里那条「两件以上别写成目录」红了两轮
        才定位到这一屏 —— 今天屏改过，这一屏漏了。
        """
        role = app.roles.create("工作")
        for title, day in (("写销售周报", 14), ("给张总回电话", 18)):
            task = app.tasks.create(title, [role.id])
            app.tasks.schedule(task.id, date(2026, 12, day))

        reply = app.chat.respond("全部未结束的事")

        assert "2026-" not in reply.text, "库里格式漏出来了"
        assert "｜" not in reply.text and "待办" not in reply.text
        assert "1. " not in reply.text
        assert "写销售周报" in reply.text and "给张总回电话" in reply.text

    def test_a_long_list_is_not_reworded(self, app):
        """七八条时模型会把清单编成一段话，条目就漏了 —— 长清单不改说法。"""
        role = app.roles.create("工作")
        for i in range(5):
            app.tasks.create(f"第 {i} 件事", [role.id])

        reply = app.chat.respond("全部未结束的事")

        for i in range(5):
            assert f"第 {i} 件事" in reply.text, "一条都不许少"

    def test_a_missing_deadline_must_be_said_out_loud(self):
        """问「什么时候到期」，这一条没设截止，就必须说「没设」（V1.350）。"""
        from freeagent.services.chat import _dodges_the_question

        assert _dodges_the_question(
            "第一个什么时候到期", "明天上午十点跟张总对预算，到点我会提醒你。", True
        )
        assert not _dodges_the_question(
            "第一个什么时候到期", "这件没设截止，只排在明天十点。", True
        )
        assert not _dodges_the_question("第一个什么时候到期", "明天十点截止。", False)


class TestAQuestionIsNotAReceipt:
    """做过的事，回执必须是陈述句（V1.356）。

    实测（2026-12-14，Web）：模型对「改到昨天」给出 ``reschedule``，``reply``
    却写着「…确认吗？」—— 然后照做了。若模型把这句原样搬到回执上，用户看到
    的是「确认吗」，而库里已经改了 —— 他会以为没事发生。
    """

    def test_the_receipt_is_not_spoken_as_a_question(self, seeded):
        app, report = seeded
        app.chat._llm = _TalkLLM("写销售周报这件改到明天，确认吗？")
        out = _run(app, "把周报改到明天")
        assert "确认吗" not in out
        assert "改到" in out

    def test_a_real_clarify_may_still_ask(self, seeded):
        """守卫不许误伤澄清 —— 问句在澄清里本来就是要的。"""
        from freeagent.services.chat import ChatReply, ChatReplyKind

        app, _ = seeded
        app.chat._llm = _TalkLLM("你说的「那个」是指哪一条？")
        reply = app.chat._maybe_voice(
            ChatReply(ChatReplyKind.CLARIFY, "你说的是哪一条？"), asked="那个"
        )
        assert "哪一条" in reply.text

    def test_the_guard_looks_at_the_tail_not_the_whole_sentence(self):
        from freeagent.services.chat import _said_as_a_question

        assert _said_as_a_question("改到明天，确认吗？")
        assert _said_as_a_question("改到明天了，你看对吗")
        assert _said_as_a_question("要改到明天吗")
        assert not _said_as_a_question("改到明天了，明天 15:00 提醒你。")
        assert not _said_as_a_question("标完成了：「写销售周报」。")


class TestTheReceiptMustSayWhen:
    """回执把「哪天几点叫」说丢了（V1.390）。

    真机原话：「记下了，下周一上午九点过一遍明年预算，放到默认脉络那边，
    **到点提醒你**。」—— 事实表里写着「提醒 下周一 09:00」，说出来只剩
    「到点」。记一件事时老板最想确认的就是这一格。
    """

    def test_at_point_is_not_enough(self):
        from freeagent.services.chat import _drops_the_time

        facts = (("提醒", "下周一 09:00"),)
        assert _drops_the_time("记下了，过一遍明年预算，到点提醒你。", facts)
        assert not _drops_the_time(
            "记下了，下周一上午九点过一遍明年预算，到点提醒你。", facts
        )

    def test_no_reminder_means_nothing_to_say(self):
        from freeagent.services.chat import _drops_the_time

        facts = (("提醒", "没设"),)
        assert not _drops_the_time("记下了，把名单整理一版。", facts)
