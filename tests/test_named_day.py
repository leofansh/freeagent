# -*- coding: utf-8 -*-
"""点了哪一天就答哪一天，点了哪一段就只答那一段（V1.398 真机）。

实测三句都错，且都**不抛异常**：

- 「那下午呢」→「明天下午三件，先开项目评审会」：三件其实全在上午，
  下午只有一件。每个词都对，合起来是假的。
- 「后天呢」→ 落到 all 视图，把另外五件一起念了 —— 问一天答一库。
- 「换成周四呢」→「周四这边我手上没有排定的事」：周四压着两件。它含
  「周四」又含「呢」，于是被当成查询日期；改期是**动手**，不是问。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 16, 30)   # 周二；明天 = 12-16，后天 = 12-17


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date, at: datetime | None = None) -> str:
    task = app.tasks.create(title, [_role(app)])
    app.tasks.schedule(task.id, day)
    if at is not None:
        app.tasks.set_due_time(task.id, at)
    return task.id


class TestTheDayYouAskedFor:

    def test_day_after_tomorrow_is_not_the_whole_database(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        _task(app, "跟张总对预算", date(2026, 12, 16), datetime(2026, 12, 16, 10, 0))
        _task(app, "把材料发给财务", date(2026, 12, 17))
        _task(app, "看合同", date(2026, 12, 20))

        reply = app.chat.respond("后天呢")

        assert "把材料发给财务" in reply.text
        assert "跟张总对预算" not in reply.text, "问一天不能把别的日子一起念"
        assert "看合同" not in reply.text
        assert reply.route == "day"

    def test_a_weekday_is_a_day(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        _task(app, "审报价单", date(2026, 12, 17), datetime(2026, 12, 17, 14, 0))
        _task(app, "看合同", date(2026, 12, 20))

        reply = app.chat.respond("周四有什么")

        assert "审报价单" in reply.text
        assert "看合同" not in reply.text

    def test_rescheduling_is_not_a_question(self, tmp_path: Path) -> None:
        """「换成周四呢」是动手 —— 它不该被当成查询那一天。"""
        app = _build(tmp_path / "c.db")
        _task(app, "审报价单", date(2026, 12, 17), datetime(2026, 12, 17, 14, 0))

        reply = app.chat.respond("换成周四呢")

        assert reply.route != "day", "改期不能走「问某一天」那条路"


class TestTheHalfOfTheDay:

    def test_the_planned_path_keeps_the_qualifier(self, tmp_path: Path) -> None:
        """模型选了 tomorrow 之后，渲染不能把「下午」丢掉（V1.398 真根因）。

        真机问「明天下午有什么」→「明天下午三件，先开项目评审会」：三件全
        在上午。`_run_plan` 当时用 ``_answer(VIEW_PHRASE["tomorrow"])`` 渲染
        —— 模板句「明天有什么安排」把限定词吃掉了。这一条钉住 dispatch 那条
        路（模型能说清是哪张表，限定词还在原话里）。
        """
        app = _build(tmp_path / "g.db")
        day = date(2026, 12, 16)
        _task(app, "项目评审会", day, datetime(2026, 12, 16, 9, 0))
        _task(app, "审报价单", day, datetime(2026, 12, 16, 15, 0))

        reply = app.chat._dispatch_route("tomorrow", "明天下午有什么")

        assert reply is not None
        assert "审报价单" in reply.text
        assert "项目评审会" not in reply.text, "限定词不能在渲染这一步丢掉"

    def test_afternoon_only_lists_the_afternoon(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        day = date(2026, 12, 16)
        _task(app, "项目评审会", day, datetime(2026, 12, 16, 9, 0))
        _task(app, "跟张总对预算", day, datetime(2026, 12, 16, 10, 0))
        _task(app, "跟张总碰头聊合同和报价", day, datetime(2026, 12, 16, 10, 0))
        _task(app, "审报价单", day, datetime(2026, 12, 16, 15, 0))

        reply = app.chat.respond("明天下午有什么")

        assert "审报价单" in reply.text
        assert "项目评审会" not in reply.text, "上午的事不能算进下午"
        assert "同刻" not in reply.text, "上午那一格的撞车句不该跟着下午出现"

    def test_a_free_afternoon_says_so(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        day = date(2026, 12, 16)
        _task(app, "项目评审会", day, datetime(2026, 12, 16, 9, 0))

        reply = app.chat.respond("明天下午有空吗")

        assert "明天下午空着" in reply.text

    def test_a_day_without_clock_is_not_pretended_into_a_half(self, tmp_path: Path) -> None:
        """只排了日子的那件，不许硬塞进上午或下午。"""
        app = _build(tmp_path / "f.db")
        _task(app, "把材料发给财务", date(2026, 12, 16))

        reply = app.chat.respond("明天上午有什么")

        assert "明天上午没有排进来的事" in reply.text
        assert "把材料发给财务" in reply.text
        assert "只排了日子" in reply.text


class TestSameSlotHasNoOrder:

    def test_everything_at_one_time_says_so_once(self, tmp_path: Path) -> None:
        """全部压在同一刻：说一次「都在 15:00」，不排先后、不重复撞车句。"""
        app = _build(tmp_path / "h.db")
        day = date(2026, 12, 17)
        _task(app, "把报价单发给财务", day, datetime(2026, 12, 17, 15, 0))
        _task(app, "把材料发给财务", day, datetime(2026, 12, 17, 15, 0))

        reply = app.chat.respond("后天呢")

        assert "都在 15:00" in reply.text
        assert "先" not in reply.text, "同刻没有先后"
        assert "头一件" not in reply.text
        assert reply.text.count("把报价单发给财务") == 1, "同一件事不念两遍"


class TestReschedulingIsAskedBack:

    def test_which_one_is_asked(self, tmp_path: Path) -> None:
        """「换成周四呢」既没说哪一条，就不猜 —— 问清，并给可点的候选。

        真机这条路是模型把它判成了「看清单」，所以由 ``_reschedule_ask``
        接住；离线时 ``plan_mutation`` 先接住并问「拿不准要改哪一件」。
        两条路都必须是「问」，不是「答成某一天的清单」。
        """
        app = _build(tmp_path / "i.db")
        _task(app, "审报价单", date(2026, 12, 16), datetime(2026, 12, 16, 9, 0))

        asked = app.chat._reschedule_ask("换成周四呢")
        # 日子用「后天」说也成（同一天、更口语），但必须点出那个日子。
        assert "周四" in asked.text or "后天" in asked.text
        assert any("审报价单" in s for s in asked.suggestions), "候选要能点"

        reply = app.chat.respond("换成周四呢")
        assert "三件" not in reply.text, "不能答成某一天的清单"
        assert "改" in reply.text or "哪一条" in reply.text