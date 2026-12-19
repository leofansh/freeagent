# -*- coding: utf-8 -*-
"""模型主导的一轮：裁决怎么收、怎么落地（V1.341）。

这些测试**不调用真模型** —— 用一只替身 provider 直接给出 JSON，
量的是「拿到一个裁决之后，服务端做得对不对」：

* 不合规的裁决一律退回规则链，不许拿它去动库；
* 指不清是哪一条就问，不许猜；
* 删除无论模型怎么说都不执行。

真模型的表现靠 ``tools/probe_dialogue.py -p`` 人工看（口径与话术不是测试能钉的）。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.domain import TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import MOVES, build_messages, parse_plan
from freeagent.services.receipt import speak_day


class _PlanLLM:
    """替身：``plan_turn`` 原样回一份 JSON；其余能力都没有。"""

    def __init__(self, payload):
        self.payload = payload
        self.seen: list[tuple[str, str]] = []

    def can_plan_turn(self) -> bool:
        return True

    def plan_turn(self, system: str, user: str):
        self.seen.append((system, user))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

    #: 记事那条路要先把这句话归到一条脉络，还要把标题改写一遍（网络往返）。
    #: 替身一律「不用追问，归第一条，标题原样」—— 这两件事是真实模型的活，
    #: 但不是本文件要量的东西。
    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess

        name = role_hints[0].name if role_hints else "默认脉络"
        return ClassificationResult(
            kind="action",
            role_guesses=(RoleGuess(name, 0.9),),
            need_clarification=False,
        )

    def refine_title(self, text: str) -> str:
        return text


@pytest.fixture
def app(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 14, 9, 0))
    return build_app(tmp_path / "d.db", clock=clock)


@pytest.fixture
def two(app):
    role = app.roles.create("工作", note="")
    report = app.tasks.create("写销售周报", [role.id])
    call = app.tasks.create("给张总回电话", [role.id])
    return app, report, call


def _wire(app, payload) -> _PlanLLM:
    llm = _PlanLLM(payload)
    app.chat._llm = llm
    app.chat.plan_mode = True
    return llm


class TestParsePlan:
    def test_a_well_formed_plan_is_taken(self, two):
        _, report, _ = two
        plan = parse_plan(
            {"move": "complete", "target": report.id[:8], "confidence": 0.9},
            open_tasks=[report],
        )
        assert plan is not None and plan.move == "complete"
        assert plan.target == report.id[:8]

    def test_a_move_outside_the_closed_set_is_refused(self, two):
        _, report, _ = two
        assert parse_plan({"move": "打电话", "confidence": 0.9}, open_tasks=[report]) is None

    def test_a_target_that_is_not_an_open_task_is_dropped(self, two):
        _, report, _ = two
        plan = parse_plan(
            {"move": "complete", "target": "deadbeef", "confidence": 0.9},
            open_tasks=[report],
        )
        assert plan is not None and plan.target == "", "对不上的 id 不许原样留用"

    def test_aliases_are_accepted(self, two):
        _, report, _ = two
        assert parse_plan({"move": "greet", "confidence": 1}, open_tasks=[]).move == "reply"
        assert parse_plan({"move": "remove", "confidence": 1}, open_tasks=[]).move == "delete"

    def test_confidence_is_clamped(self, two):
        plan = parse_plan({"move": "reply", "confidence": 7}, open_tasks=[])
        assert plan.confidence == 1.0

    def test_garbage_is_refused(self, two):
        assert parse_plan("不是 JSON", open_tasks=[]) is None
        assert parse_plan({"move": None}, open_tasks=[]) is None

    def test_secretary_action_moves_parse_without_scope(self, two):
        """V1.525：规矩 / 等待 / 标准 / 报进展 / 已结束件动作格能被接住。

        这些动作不挑「看哪一段」，解析后 scope/aspect 留空；也不收 also
        （只有 record 才有第二件）。
        """
        for verb in ("rule", "nudge", "hear", "letgo", "standard", "report", "finished"):
            plan = parse_plan({"move": verb, "confidence": 0.9}, open_tasks=[])
            assert plan is not None, verb
            assert plan.verb == verb
            assert plan.scope == "" and plan.aspect == ""
            assert plan.also == ()


class TestPrompt:
    def test_the_open_tasks_are_in_the_prompt(self, two):
        _, report, call = two
        system, _ = build_messages(
            "把它标完成", today=date(2026, 12, 14),
            open_tasks=[report, call], roles=["工作"],
        )
        assert report.id[:8] in system and call.id[:8] in system

    def test_the_screen_order_is_told_separately(self, two):
        """「第二个」指**用户刚看到的那一屏**，不是未结束清单的顺序。"""
        _, report, call = two
        system, _ = build_messages(
            "第二个什么时候到期", today=date(2026, 12, 14),
            open_tasks=[report, call], roles=[], on_screen=[call],
        )
        assert "用户刚看到的那一屏" in system

    def test_no_command_spelling_is_taught(self, two):
        system, _ = build_messages(
            "今天有什么安排", today=date(2026, 12, 14),
            open_tasks=[], roles=[],
        )
        assert "/today-pin" not in system
        assert "不许出现命令" in system


class TestTheSentenceOutlivesTheScreen:
    """V1.351：两份指代分开喂给模型。

    实测抓到的是「去重」这个念头本身有害：如果按「已经在屏上就剔掉」处理，
    「刚才说的那条是哪天」这一句里两块都指向同一条，于是「最近提到过的事」
    整块消失 —— 模型读到的是「最近没提到过别的事」，反而反问起来。
    """

    def test_the_named_block_is_there_even_when_it_is_also_on_screen(self, two):
        _, report, call = two
        system, _ = build_messages(
            "刚才说的那条是哪天", today=date(2026, 12, 14),
            open_tasks=[report, call], roles=[],
            on_screen=[call], named=[call],
        )
        assert "用户刚看到的那一屏" in system
        assert "最近提到过的事" in system, "同一条也不能把这一块抹掉"

    def test_the_named_block_survives_an_empty_screen(self, two):
        _, report, call = two
        system, _ = build_messages(
            "刚才那个改到周五", today=date(2026, 12, 14),
            open_tasks=[report, call], roles=[], on_screen=[], named=[call],
        )
        assert "最近提到过的事" in system and call.id[:8] in system

    def test_the_prompt_says_where_those_words_point(self, two):
        system, _ = build_messages(
            "刚才那个", today=date(2026, 12, 14),
            open_tasks=[], roles=[], named=[],
        )
        assert "最近提到过的事" in system, "规则 5 得说清「刚才那个」指哪一块"


class TestTwoThingsInOneBreath:
    """一句话交代两件事，要记成两条（V1.352）。

    实测原话：「明天上午十点跟张总对预算，下午三点把材料发给财务」
    → 记成**一条**长标题，而且提醒只按十点设 —— 三点那半句永远不响，
    用户也不会发现，直到那个下午过去。
    """

    def test_the_second_thing_is_collected(self, two):
        plan = parse_plan(
            {"move": "record", "also": ["下午三点把材料发给财务"], "confidence": 0.9},
            open_tasks=[],
        )
        assert plan is not None and plan.also == ("下午三点把材料发给财务",)

    def test_also_is_dropped_when_it_is_not_a_record(self, two):
        _, report, _ = two
        plan = parse_plan(
            {"move": "complete", "target": report.id[:8], "also": ["顺带买杯咖啡"],
             "confidence": 0.9},
            open_tasks=[report],
        )
        assert plan is not None and plan.also == (), "别的动作收到 also = 串行，丢掉"

    def test_also_is_capped_and_deduped(self, two):
        plan = parse_plan(
            {"move": "record", "confidence": 0.9,
             "also": ["甲", "甲", "乙", "丙", "丁"]},
            open_tasks=[],
        )
        assert plan is not None and plan.also == ("甲", "乙", "丙")

    def test_two_tasks_are_recorded_separately(self, two):
        app, _, _ = two
        _wire(app, {
            "move": "record",
            "also": ["下午三点把材料发给财务"],
            "confidence": 0.95,
        })
        reply = app.chat.respond("明天上午十点跟张总对预算，下午三点把材料发给财务")

        titles = [t.title for t in app.tasks.list_all()]
        assert any("预算" in t for t in titles) and any("财务" in t for t in titles)
        assert not any("财务" in t and "预算" in t for t in titles), "还是被记成一条长标题"
        assert len(reply.items) == 2

    def test_the_second_thing_inherits_the_day(self, two):
        """第二段里没有「明天」—— 不继承就会落成**今天**下午三点。"""
        app, _, _ = two
        _wire(app, {
            "move": "record",
            "also": ["下午三点把材料发给财务"],
            "confidence": 0.95,
        })
        app.chat.respond("明天上午十点跟张总对预算，下午三点把材料发给财务")

        second = [t for t in app.tasks.list_all() if "财务" in t.title][0]
        assert second.scheduled_for.isoformat() == "2026-12-15"

    def test_each_thing_keeps_its_own_reminder(self, two):
        app, _, _ = two
        _wire(app, {
            "move": "record",
            "also": ["下午三点把材料发给财务"],
            "confidence": 0.95,
        })
        app.chat.respond("明天上午十点跟张总对预算，下午三点把材料发给财务")

        times = sorted(
            (t.reminder_time or t.due_time).strftime("%H:%M")
            for t in app.tasks.list_all()
            if (t.reminder_time or t.due_time) is not None
            and ("预算" in t.title or "财务" in t.title)
        )
        assert times == ["10:00", "15:00"], "两条各自的时刻都要在"

    def test_an_empty_screen_falls_back_to_what_was_just_said(self, two):
        """刚记完两件，问「第二个」—— 屏幕空了，话还在（V1.352）。"""
        app, _, _ = two
        _wire(app, {"move": "record", "also": ["下午三点把材料发给财务"],
                    "confidence": 0.95})
        first = app.chat.respond("明天上午十点跟张总对预算，下午三点把材料发给财务")
        ids = [item.task_id for item in first.items]

        llm = _wire(app, {"move": "show", "scope": "task", "aspect": "due",
                          "target": ids[1][:8], "confidence": 0.9})
        reply = app.chat.respond("第二个什么时候到期", context_ids=[], named_ids=ids)
        assert reply.kind is not None
        assert "财务" in reply.text, "空屏时「第二个」该指到刚才说的第二件"
        assert "用户刚看到的那一屏" in llm.seen[-1][0]


class TestThroughTheService:
    def test_a_view_move_renders_from_the_database(self, two):
        app, report, call = two
        app.tasks.schedule(report.id, date(2026, 12, 14))
        _wire(app, {"move": "today", "confidence": 0.95})
        reply = app.chat.respond("今天都有啥")
        assert reply.route == "today" and report.title in reply.text

    def test_complete_actually_completes(self, two):
        app, report, call = two
        _wire(app, {"move": "complete", "target": call.id[:8], "confidence": 0.9})
        reply = app.chat.respond("把它标完成")
        assert "标完成了" in reply.text
        assert app.tasks.get(call.id).state is TaskState.DONE
        assert app.tasks.get(report.id).state is not TaskState.DONE

    def test_reschedule_without_a_day_asks(self, two):
        app, report, _ = two
        _wire(app, {"move": "reschedule", "target": report.id[:8], "confidence": 0.9})
        reply = app.chat.respond("把周报往后挪")
        assert reply.kind.value == "clarify"
        assert "哪天" in reply.text

    def test_the_receipt_names_the_day_it_came_from(self, two):
        """改期回执要同时给「原来哪天」和「改到哪天」（V1.353）。"""
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-18", "confidence": 0.9,
        })
        reply = app.chat.respond("改到周五")
        new_words = speak_day(date(2026, 12, 18), app.clock.today())
        assert reply.text.index("明天") < reply.text.index(new_words)
        assert dict(reply.facts)["原来"] == "明天"

    def test_it_moves_the_reminder_with_the_day(self, two):
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        app.tasks.set_reminder_time(report.id, datetime(2026, 12, 15, 15, 0))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-18", "confidence": 0.9,
        })
        app.chat.respond("改到周五")
        saved = app.tasks.get(report.id)
        assert saved.reminder_time == datetime(2026, 12, 18, 15, 0)

    def test_a_settled_plan_without_confidence_is_not_a_clarify(self, two):
        """模型省掉 confidence 一格 ≠ 它拿不准（V1.353 Web 实测）。"""
        app, report, _ = two
        _wire(app, {
            "move": "reschedule", "target": report.id[:8], "when": "2026-12-18",
        })
        reply = app.chat.respond("改到周五那天")
        assert reply.kind.value != "clarify", reply.text
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 18)

    def test_a_plan_that_names_nothing_still_asks(self, two):
        app, _, _ = two
        _wire(app, {"move": "complete"})
        assert app.chat.respond("把它标完成").kind.value == "clarify"

    def test_reschedule_with_a_day_writes_it(self, two):
        app, report, _ = two
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-17", "confidence": 0.9,
        })
        app.chat.respond("把周报改到周四")
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 17)

    def test_a_targetless_mutation_asks_and_changes_nothing(self, two):
        app, report, call = two
        _wire(app, {"move": "complete", "confidence": 0.9})
        before = {t.id: t.state for t in app.tasks.list_all()}
        reply = app.chat.respond("那条弄完了")
        assert reply.kind.value == "clarify"
        assert {t.id: t.state for t in app.tasks.list_all()} == before

    def test_low_confidence_does_not_write(self, two):
        app, report, _ = two
        _wire(app, {"move": "complete", "target": report.id[:8], "confidence": 0.1})
        app.chat.respond("把它标完成")
        assert app.tasks.get(report.id).state is not TaskState.DONE

    def test_delete_is_refused_even_if_the_model_says_ok(self, two):
        """安全不变式：模型**没有**删东西的权限，它选 delete 也只是被拒。"""
        app, report, _ = two
        _wire(app, {"move": "delete", "target": report.id[:8], "confidence": 0.99})
        reply = app.chat.respond("删掉这条事务")
        assert reply.kind.value == "cannot"
        assert "删" in reply.text and "Web" in reply.text
        assert any(t.id == report.id for t in app.tasks.list_all())

    def test_model_failure_falls_back_to_rules(self, two):
        app, report, _ = two
        _wire(app, RuntimeError("超时"))
        reply = app.chat.respond("今天有什么安排")
        assert reply.route == "today", "模型挂了要照旧答得出来"

    def test_a_rule_provider_is_not_consulted(self, two):
        """没有 ``can_plan_turn`` 的 provider（规则 provider / 老替身）照旧走规则链。"""
        app, report, _ = two

        class _NoPlan:
            pass

        app.chat._llm = _NoPlan()
        assert app.chat.respond("今天有什么安排").route == "today"

    def test_capability_move_leaves_it_to_the_capability_channel(self, two):
        app, report, _ = two
        _wire(app, {"move": "capability", "confidence": 0.9})
        reply = app.chat.respond("你能做什么")
        assert reply.kind.value in ("help", "answer"), reply
        assert reply.route != "today"

    def test_rule_move_is_stored_as_memory_not_a_task(self, two):
        """V1.525：模型认出「定规矩」时，进记忆约定，不落成一条待办。"""
        app, _, _ = two
        _wire(app, {"move": "rule", "confidence": 0.9})
        before = len(app.tasks.list_open())
        app.chat.respond("以后报价单一律发给财务复核")
        assert len(app.tasks.list_open()) == before, "规矩不是待办，不许新建事务"
        stored = [e.content for e in app.memory.list_all()]
        assert any("报价单" in s for s in stored)

    def test_standard_move_writes_done_standard_on_model_target(self, two):
        """模型锁到那条后，完成标准落进该件，不落成一条新待办（V1.525 解耦）。"""
        app, report, _ = two
        _wire(app, {"move": "standard", "target": report.id[:8], "confidence": 0.9})
        open_before = len(app.tasks.list_open())
        reply = app.chat.respond("这件事做完的标准是周报里写清本月成交明细")
        assert "算完的标准" in reply.text, reply.text
        saved = app.tasks.get(report.id)
        assert "成交明细" in saved.definition_of_done
        assert len(app.tasks.list_open()) == open_before, "标准不是新待办"

    def test_report_move_writes_progress_on_model_target(self, two):
        """模型锁到那条后，进展备注记到该件上，不另起一条（V1.525 解耦）。"""
        app, report, _ = two
        _wire(app, {"move": "report", "target": report.id[:8], "confidence": 0.9})
        reply = app.chat.respond("我刚把周报初稿发出去了")
        assert "记下了" in reply.text, reply.text
        saved = app.tasks.get(report.id)
        assert "周报初稿" in saved.progress_note

    def test_standard_without_grounded_target_writes_nothing(self, two):
        """指不到哪条就不猜：完成标准不许落到任意一条上。"""
        app, report, _ = two
        _wire(app, {"move": "standard", "confidence": 0.9})
        before = app.tasks.get(report.id).definition_of_done
        app.chat.respond("这件事做完的标准是双方签字确认")
        assert app.tasks.get(report.id).definition_of_done == before

    def test_standard_question_is_not_written_even_on_model_path(self, two):
        """问句闸独立于词表闸：模型认成 standard，问法也不落完成标准。"""
        app, report, _ = two
        _wire(app, {"move": "standard", "target": report.id[:8], "confidence": 0.9})
        before = app.tasks.get(report.id).definition_of_done
        reply = app.chat.respond("这件事做完的标准是什么？")
        assert app.tasks.get(report.id).definition_of_done == before
        assert reply.kind.value != "recorded", reply.text

    def test_report_question_is_not_written_even_on_model_path(self, two):
        """模型认成 report，但问句是在查进展，不记一条进度备注。"""
        app, report, _ = two
        _wire(app, {"move": "report", "target": report.id[:8], "confidence": 0.9})
        before = app.tasks.get(report.id).progress_note
        reply = app.chat.respond("周报进展到哪一步了？")
        assert app.tasks.get(report.id).progress_note == before
        assert reply.kind.value != "recorded", reply.text


def test_moves_are_a_closed_set():
    assert "delete" in MOVES and "reply" in MOVES
    assert len(set(MOVES)) == len(MOVES)
class TestTheWeekIsAMove:
    """「这周」在模型那一层也说得出口（V1.346 / V1.348）。

    V1.346 给它加了一格 ``week``；V1.348 把它收成 ``show`` 的**范围**。
    形态变了，但「问七天不许答成一天」那条不变 —— 所以这里改的是断言，
    不是结论：``scope == "week"`` 且旧名字仍反推得回来。
    """

    def test_week_is_a_scope_and_has_a_standard_question(self):
        from freeagent.services.dialogue import SCOPES, VIEW_PHRASE

        assert "week" in SCOPES
        assert VIEW_PHRASE["week"]

    def test_an_english_alias_lands_on_week(self):
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "this_week", "confidence": 0.9}, open_tasks=[])
        assert plan is not None
        assert plan.scope == "week" and plan.move == "week"

class TestModelWrittenDatesGetHumanized:
    """模型自己写的那句话也要过日期这道闸（V1.349）。

    ``TurnPlan.reply`` 不进 ``_maybe_voice`` 那五道闸 —— 实测漏出一句
    「另外周五是 12-18，确认改到这天吗？」，那是库里 ``%m-%d`` 的写法。
    """

    def test_a_short_db_date_becomes_chinese(self):
        from freeagent.services.dialogue import _humanize_dates

        assert _humanize_dates("周五是 12-18，确认吗") == "周五是 12 月 18 日，确认吗"

    def test_an_iso_date_becomes_chinese(self):
        from freeagent.services.dialogue import _humanize_dates

        assert _humanize_dates("2026-12-18 之前") == "12 月 18 日 之前"

    def test_a_duration_is_not_turned_into_a_date(self):
        from freeagent.services.dialogue import _humanize_dates

        assert _humanize_dates("再过 3-5 天") == "再过 3-5 天"

class TestTheClosedSetIsVerbsNotNouns:
    """动词 + 范围参数，而不是十几格视图名（V1.348）。

    每来一种说法就加一格的走法，格数会朝 30 走，而格数越多模型选越错。
    **闭集该闭在动词上。**
    """

    def test_there_are_nine_verbs_and_no_view_names_among_them(self):
        from freeagent.services.dialogue import MOVES

        assert MOVES == (
            "show", "record", "complete", "drop", "reschedule", "delete",
            "rule", "nudge", "hear", "letgo", "standard", "report",
            "finished", "clarify", "reply", "capability",
        )
        assert "today" not in MOVES and "week" not in MOVES

    def test_a_scope_and_an_aspect_make_the_old_name(self):
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan(
            {"move": "show", "scope": "task", "aspect": "due", "confidence": 0.8},
            open_tasks=[],
        )
        assert plan is not None and plan.move == "due" and plan.needs_target

    def test_an_unknown_scope_is_handed_back_not_patched_to_today(self):
        """**契约在 V1.394 被有意改写**：不认识的 scope 不再静默当今天。

        原先这里断言 ``plan.scope == "today"``。那条兜底正是真机「问明天
        答今天」的根 —— 模型想说的那一格不在闭集里，它就落到最接近的
        今天，**回执读起来完全正常**。现在交回上层（``None``），让它走
        规则链、再不行问一句人话。
        """
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "show", "scope": "下周的", "confidence": 0.8}, open_tasks=[])
        assert plan is None

    def test_a_bare_show_without_scope_is_handed_back_too(self):
        """只说了「看点什么」、没说是哪一段 —— 同样不替它挑一格（V1.394）。"""
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "show", "confidence": 0.8}, open_tasks=[])
        assert plan is None

    def test_the_old_view_names_still_parse(self):
        """提示词换了，模型的旧习惯与老调用方不会一夜消失。"""
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "waiting", "confidence": 0.9}, open_tasks=[])
        assert plan is not None and plan.verb == "show" and plan.scope == "waiting"
        assert plan.move == "waiting"

    def test_the_prompt_teaches_scope_not_twelve_squares(self):
        from datetime import date

        from freeagent.services.dialogue import build_messages

        system, _ = build_messages(
            "这周有什么", today=date(2026, 12, 14), open_tasks=[], roles=[]
        )
        assert "scope" in system and "aspect" in system
        assert "today" not in system.split("scope")[0]


class TestTheDayHasAlreadyPassed:
    """改到**已经过去**的日子：不落库，把原因和出口说清楚（V1.355）。

    Web 实测（2026-12-14）同一句「改到昨天」跑了两次，模型一次反问、一次
    **直接落库**，回执还写着「改到昨天了，提醒设在昨天 15:00」—— 提醒设在
    过去就永远不响，而回执读起来像办妥了。
    """

    def test_it_does_not_write_a_day_in_the_past(self, two):
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-13", "confidence": 0.95,
        })
        reply = app.chat.respond("改到昨天")
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 15)
        assert reply.kind.value == "clarify"

    def test_it_says_the_reminder_would_never_fire(self, two):
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-13", "confidence": 0.95,
        })
        reply = app.chat.respond("改到昨天")
        assert "昨天" in reply.text and "提醒" in reply.text
        assert dict(reply.facts)["你说的那天"].startswith("昨天")

    def test_the_three_ways_out_are_offered(self, two):
        app, report, _ = two
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-13", "confidence": 0.95,
        })
        reply = app.chat.respond("改到昨天")
        assert "把它标完成" in reply.suggestions
        assert "改到今天" in reply.suggestions

    def test_a_clarify_that_only_mentions_the_day_in_words_is_still_caught(self, two):
        """模型把日子写在 reply 里、``when`` 空着 —— 实测就是这样跑掉的。"""
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "clarify", "target": report.id[:8],
            "reply": "您是想改到昨天（12 月 13 日）吗？确认一下我再处理。",
            "confidence": 0.55,
        })
        reply = app.chat.respond("改到昨天")
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 15)
        assert "提醒" in reply.text, "不该只反问一句，得说清为什么不能改"

    def test_low_confidence_does_not_excuse_a_written_day(self, two):
        """日子过没过是确定性事实，不归置信度管。"""
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-12", "confidence": 0.2,
        })
        reply = app.chat.respond("改到前天")
        assert "提醒" in reply.text
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 15)

    def test_today_still_works(self, two):
        """今天不算过去 —— 改到今天要照旧做成。"""
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-14", "confidence": 0.95,
        })
        app.chat.respond("改到今天")
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 14)

    def test_a_question_about_last_week_is_not_a_reschedule(self, two):
        """「上周那件事怎么样了」不是改期 —— 不许被过去日闸拦成「那天已经过了」。"""
        app, report, _ = two
        _wire(app, {"move": "clarify", "confidence": 0.4})
        reply = app.chat.respond("上周那件事怎么样了")
        assert "已经过去" not in reply.text


class TestNobodySaysItWasRecordedWhenNothingWas:
    """``reply`` 那一格**什么都没写**，就不许说「记下了」（V1.358）。

    Web 实测「我每天都在写周报」得到：「收到，这条我记下了。要不要我把它
    记成一条事务？」—— 前半句是假的，后半句它自己也知道没记。用户不会
    回头核，第二天会以为有一条，其实没有。

    补一句（V1.361）：那个句子现在**更早**就被 ``is_habit_statement()``
    拦下了（它是在说情况，不该进记事），所以这两条改用一句普通的交代，
    量的仍是「模型说记下了、而实际没写」这一格。
    """

    def test_it_turns_into_a_clarify(self, two):
        app, report, _ = two
        _wire(app, {
            "move": "reply",
            "reply": "收到，这条我记下了。要不要我把它记成一条事务？",
            "confidence": 0.8,
        })
        before = len(app.tasks.list_all())
        reply = app.chat.respond("帮我把那份材料过一遍")
        assert len(app.tasks.list_all()) == before, "本来就什么都没写"
        assert "记下了" not in reply.text, reply.text
        assert reply.kind.value == "clarify"

    def test_an_honest_reply_still_goes_through(self, two):
        app, report, _ = two
        _wire(app, {
            "move": "reply",
            "reply": "这条听着像日常陈述，不像一件要办的事。要记的话给我个时间。",
            "confidence": 0.8,
        })
        reply = app.chat.respond("帮我把那份材料过一遍")
        assert "日常陈述" in reply.text, reply.text


class TestTargetMustBeGrounded:
    """V1.494：模型挑的那条，句子里得有点名的依据，否则不猜着改库。"""

    def test_说会_库里只有回电话_不认这个目标(self, two) -> None:
        app, report, call = two
        app.tasks.schedule(call.id, date(2026, 12, 15))
        _wire(app, {
            "move": "reschedule", "target": call.id[:8],
            "when": "2026-12-15", "confidence": 0.9,
        })
        reply = app.chat.respond("把明天的会改到上午十一点")
        assert reply.kind.value == "clarify", reply.text
        assert "给张总回电话" in reply.text
        assert app.tasks.get(call.id).scheduled_for == date(2026, 12, 15)
        assert app.tasks.get(call.id).reminder_time is None

    def test_点了名照改(self, two) -> None:
        app, report, _ = two
        _wire(app, {
            "move": "reschedule", "target": report.id[:8],
            "when": "2026-12-18", "confidence": 0.9,
        })
        reply = app.chat.respond("把周报改到周五")
        assert reply.kind.value != "clarify", reply.text
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 18)


class TestIncidentToldToCeo:
    """V1.495：模型出了意外（超时 / 不合规），如实告诉 CEO，不静默退回。"""

    def test_模型超时_回执里说清退回了规则(self, two) -> None:
        app, _, _ = two
        _wire(app, RuntimeError("超时"))
        reply = app.chat.respond("今天有什么安排")
        assert reply.route == "today"
        assert "按规则答的" in reply.text, reply.text
        assert "没答上来" in reply.text, reply.text

    def test_模型回的不合规_回执里也说(self, two) -> None:
        app, _, _ = two
        _wire(app, {"move": "这不是一个格子", "confidence": 0.9})
        reply = app.chat.respond("今天有什么安排")
        assert "不合规" in reply.text, reply.text

    def test_没有模型配置不算意外_不附带说明(self, two) -> None:
        app, _, _ = two

        class _NoPlan:
            pass

        app.chat._llm = _NoPlan()
        reply = app.chat.respond("今天有什么安排")
        assert "按规则答的" not in reply.text, reply.text

    def test_说明只说一次(self, two) -> None:
        app, _, _ = two
        _wire(app, RuntimeError("超时"))
        app.chat.respond("今天有什么安排")
        _wire(app, {"move": "today", "confidence": 0.95})
        reply = app.chat.respond("今天有什么安排")
        assert "按规则答的" not in reply.text, reply.text
