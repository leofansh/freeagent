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
        assert reply.text.index("明天") < reply.text.index("12 月 18 日")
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
    """9 个动词 + 范围参数，而不是十几格视图名（V1.348）。

    每来一种说法就加一格的走法，格数会朝 30 走，而格数越多模型选越错。
    **闭集该闭在动词上。**
    """

    def test_there_are_nine_verbs_and_no_view_names_among_them(self):
        from freeagent.services.dialogue import MOVES

        assert MOVES == (
            "show", "record", "complete", "drop", "reschedule", "delete",
            "clarify", "reply", "capability",
        )
        assert "today" not in MOVES and "week" not in MOVES

    def test_a_scope_and_an_aspect_make_the_old_name(self):
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan(
            {"move": "show", "scope": "task", "aspect": "due", "confidence": 0.8},
            open_tasks=[],
        )
        assert plan is not None and plan.move == "due" and plan.needs_target

    def test_an_unknown_scope_falls_back_to_today_not_to_a_crash(self):
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "show", "scope": "下周的", "confidence": 0.8}, open_tasks=[])
        assert plan is not None and plan.scope == "today"

    def test_a_bare_show_without_scope_is_today(self):
        from freeagent.services.dialogue import parse_plan

        plan = parse_plan({"move": "show", "confidence": 0.8}, open_tasks=[])
        assert plan is not None and plan.move == "today"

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
