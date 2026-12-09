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
from freeagent.services.capture import capture_task, guess_intent, guess_wait_target
from freeagent.services.clock import FrozenClock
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

