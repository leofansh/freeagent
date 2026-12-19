"""综合参谋聚合（P2.1）：只读聚今日 / 等候承诺逾期 / 本周回顾。

断言按三条边界写（对齐分解文档 P2.1 验收）：

1. 每条结论可回指事务：``task_id`` 原样带出，``fact`` 只取库内字段；
2. 冲突项并列摆事实，不替人取舍：承诺逾期 / 等候超时 / 今天排期各归其位，
   聚合层不判「违约」、不评效率；
3. 信息不足不编造：空库返回 ``None``，不硬凑一段参谋。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.advisor import (
    SRC_PROMISE_OVERDUE,
    SRC_TODAY,
    SRC_UNSCHEDULED,
    SRC_WAIT_OVERDUE,
)
from freeagent.cli import render
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

#: 2026-10-21 是周三
WEDNESDAY = datetime(2026, 10, 21, 15, 0)


@pytest.fixture()
def env(tmp_path: Path):
    frozen = FrozenClock(WEDNESDAY)
    app = build_app(tmp_path / "agent.db", clock=frozen, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    try:
        yield app, frozen, role
    finally:
        app.close()


def _waiting(app, role, *, follow_up_at, who="张总回合同", title="等张总回合同"):
    return app.tasks.create(
        title, [role.id], kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            kind=WaitingKind.PERSON, who_or_what=who,
            since=datetime(2026, 10, 10, 9, 0), follow_up_at=follow_up_at,
        ),
    )


def _promised(app, role, *, promised_for, statement="周三前给张总报价单",
              contact="张总", title="给张总交付报价单"):
    task = app.tasks.create(title, [role.id])
    app.promise.promise(
        statement, contact_name=contact, promised_for=promised_for, task_id=task.id
    )
    return task


def _today(app, role, title="今天要交的方案"):
    return app.tasks.create(title, [role.id], scheduled_for=WEDNESDAY.date())


def test_empty_returns_none(env):
    """四面台账都空、本周回顾也空 → None，不硬凑。"""
    app, _clock, _role = env
    assert app.advisor.report() is None


def test_promise_overdue_is_top_first(env):
    """承诺逾期（我欠对方）排在最前，条目可回指、事实来自库内。"""
    app, _clock, role = env
    task = _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))

    report = app.advisor.report()
    assert report is not None
    first = report.top[0]
    assert first.source == SRC_PROMISE_OVERDUE
    assert first.task_id == task.id
    assert first.title == task.title
    assert "张总" in first.fact
    assert "报价单" in first.fact


def test_wait_overdue_enters_top(env):
    """等候超时（我在等对方）进 top，事实带出在等谁。"""
    app, _clock, role = env
    task = _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))

    report = app.advisor.report()
    assert report is not None
    waits = [i for i in report.top if i.source == SRC_WAIT_OVERDUE]
    assert [w.task_id for w in waits] == [task.id]
    assert "张总回合同" in waits[0].fact


def test_today_items_included(env):
    """今天排期进 top，顺序沿用 today 全局打分。"""
    app, _clock, role = env
    task = _today(app, role)

    report = app.advisor.report()
    assert report is not None
    today = [i for i in report.top if i.source == SRC_TODAY]
    assert [i.task_id for i in today] == [task.id]


def test_today_group_sorted_by_clock_when_all_have(env):
    """今天一组都有钟点时，时间早的排前（与 today 视图 V1.429 同口径）。"""
    app, _clock, role = env
    late = app.tasks.create(
        "下午三点的电话", [role.id], scheduled_for=WEDNESDAY.date(),
        reminder_time=datetime(2026, 10, 21, 15, 0),
    )
    early = app.tasks.create(
        "下午两点的报价单", [role.id], scheduled_for=WEDNESDAY.date(),
        reminder_time=datetime(2026, 10, 21, 14, 0),
    )

    report = app.advisor.report()
    assert report is not None
    today = [i for i in report.top if i.source == SRC_TODAY]
    assert [i.task_id for i in today] == [early.id, late.id]


def test_unscheduled_goes_to_watch_not_top(env):
    """悬空（记了没排期）进风险面 watch，不混进建议先看的 top。"""
    app, _clock, role = env
    task = app.tasks.create("记了但没排期的事", [role.id])

    report = app.advisor.report()
    assert report is not None
    watch = [i for i in report.watch if i.source == SRC_UNSCHEDULED]
    assert [i.task_id for i in watch] == [task.id]
    assert all(i.task_id != task.id for i in report.top)


def test_every_item_carries_task_id(env):
    """top / watch 每条都可回指事务 id，不留悬空条目。"""
    app, _clock, role = env
    _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))
    _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
    _today(app, role)
    app.tasks.create("悬空的一件", [role.id])

    report = app.advisor.report()
    assert report is not None
    for item in (*report.top, *report.watch):
        assert item.task_id
        assert item.title


def test_no_verdict_wording(env):
    """聚合层只摆事实，不替用户下「违约 / 效率」定性。"""
    app, _clock, role = env
    _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))
    _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))

    report = app.advisor.report()
    assert report is not None
    forbidden = ("违约", "效率高", "效率低", "你应该", "必须")
    for item in (*report.top, *report.watch):
        for word in forbidden:
            assert word not in item.fact, f"fact 混入定性词：{item.fact}"


def test_week_counts_match_view(env):
    """本周回顾计数与 week 视图一致，不另算一份口径。"""
    app, _clock, role = env
    done = _today(app, role, title="本周做完的")
    app.tasks.complete(done.id)
    _today(app, role, title="下周要做的")

    report = app.advisor.report()
    assert report is not None
    week = app.week.view()
    assert report.week_closed == len(week.closed)
    assert report.week_next == len(week.next_week)
    assert report.week_waiting == len(week.waiting)


# ------------------------------------------------------------------- 渲染层
def test_today_view_appends_advisor_section(env):
    """传顾问报告时，/today 末尾挂参谋段：先看 / 风险面 + 出处标签。"""
    app, _clock, role = env
    _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))
    _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
    app.tasks.create("记了但没排期的事", [role.id])

    report = app.advisor.report()
    names = {role.id: role.name}
    text = render.render_today(app.today.view(), names, advisor=report)

    assert "参谋 · 先看哪个" in text
    assert "建议先看" in text
    assert "承诺逾期" in text
    assert "等候超时" in text
    assert "风险面" in text
    assert "记了但没排期的事" in text
    # 风险面条目在建议先看之后，两组不混排。
    assert text.index("建议先看") < text.index("风险面")


def test_today_view_without_advisor_has_no_section(env):
    """不传 advisor（默认 None）：行为不变，不挂参谋段。"""
    app, _clock, role = env
    _today(app, role)
    names = {role.id: role.name}

    text = render.render_today(app.today.view(), names)
    assert "参谋 · 先看哪个" not in text


def test_empty_report_renders_no_section(env):
    """空库报告 None：与不传一致，不硬凑一段参谋。"""
    app, _clock, role = env
    names = {role.id: role.name}
    text = render.render_today(app.today.view(), names, advisor=app.advisor.report())
    assert "参谋 · 先看哪个" not in text
