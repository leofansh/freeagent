"""开机第一屏主动报一句「有东西在拖」（V1.300）。

《秘书级演进任务分解》P1.2 的留项是「主动上门汇报」——等候超时、承诺逾期
不该等人去问。但后台常驻推送在本仓明确不做（9.2：系统不运行时没有通知，
也不假装有），所以这一版只做**看得见的那一半**：每次开工先说一句。

边界比功能重要：只报逾期类、只说最久那一件、零候选不说话、
统计坏了要说明白。V1.334 起又加两条：**一天只说一次**（``daily_digests``
里按用途占坑，与 ``run-due`` 共用）与**跟上次比**（``scorecard_days`` 里
已记的逾期件数当基准）。这两条的细节在 ``tests/test_upfront.py``；这个文件
只钉终端这一侧的口径没有走样。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

#: 2026-10-21 是周三
NOW = datetime(2026, 10, 21, 9, 0)


@pytest.fixture()
def env(tmp_path: Path) -> tuple[App, Repl, io.StringIO, FrozenClock, object]:
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf, clock, role
    app.close()


def _waiting(app: App, role, *, follow_up_at: datetime, title="等张总回合同"):
    return app.tasks.create(
        title,
        [role.id],
        kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            kind=WaitingKind.PERSON,
            who_or_what="张总回合同",
            since=datetime(2026, 10, 10, 9, 0),
            follow_up_at=follow_up_at,
        ),
    )


def _promised(app: App, role, *, promised_for: datetime, title="给张总交付报价单"):
    task = app.tasks.create(title, [role.id])
    app.promise.promise(
        "周三前给张总报价单",
        contact_name="张总",
        promised_for=promised_for,
        task_id=task.id,
    )
    return task


class TestStartupReport:
    def test_nothing_overdue_says_nothing(self, env) -> None:
        """没有在拖的事就只留「值守」一行 —— 每天一句「0 件」就是噪音。"""
        _app, repl, _buf, _clock, _role = env
        assert repl._startup_report() == ""

    def test_future_follow_up_is_not_reported(self, env) -> None:
        app, repl, _buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 25, 9, 0))
        assert repl._startup_report() == ""

    def test_overdue_wait_is_reported_with_place(self, env) -> None:
        app, repl, _buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        text = repl._startup_report()
        assert "1 件在拖" in text
        assert "等张总回合同" in text, "要说清是哪件事，不能只说件数"
        assert "我在等对方" in text
        assert "/today" in text or "另有的看" in text

    def test_overdue_promise_says_the_other_direction(self, env) -> None:
        """我欠对方 vs 我在等对方 —— 两个方向的话不能混。"""
        app, repl, _buf, _clock, role = env
        _promised(app, role, promised_for=datetime(2026, 10, 16, 18, 0))
        text = repl._startup_report()
        assert "我答应对方的还欠着" in text
        assert "我在等对方" not in text

    def test_only_the_oldest_is_named(self, env) -> None:
        """件数报全、细节报一件 —— 开机屏不是报表。"""
        app, repl, _buf, _clock, role = env
        _waiting(
            app, role, follow_up_at=datetime(2026, 10, 20, 9, 0), title="新近那件"
        )
        _waiting(
            app, role, follow_up_at=datetime(2026, 9, 1, 9, 0), title="最久那件"
        )
        text = repl._startup_report()
        assert "2 件在拖" in text
        assert "最久那件" in text
        assert "新近那件" not in text

    def test_broken_stats_say_so(self, env, monkeypatch) -> None:
        app, repl, _buf, _clock, _role = env

        def _boom(*a, **kw):
            raise RuntimeError("库坏了")

        monkeypatch.setattr(app.nudge, "targets", _boom)
        text = repl._startup_report()
        assert "读不出来" in text, "坏掉时说判不了，而不是安静地当成没事"

    def test_report_only_leaves_the_day_token(self, env) -> None:
        """开机简报不改台账：只落一枚「今天说过了」的坑位（V1.334 起的契约）。

        这条断言在 V1.334 被**有意改写**：原来钉的是「一个字都不写」，
        因为那时每次开工都要重说一遍；现在一天只说一次，就必须落一枚
        当天的坑位，否则第二个出口（``run-due`` / 再开一次终端）无从知道
        自己该不该安静。除这一行外仍然不碰任何状态，且再说一次不会再写。
        """
        app, repl, _buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))
        before = app.conn.total_changes
        repl._startup_report()
        after = app.conn.total_changes
        assert after == before + 1, "只该落一枚当天坑位"
        assert repl._startup_report() == ""
        assert app.conn.total_changes == after, "第二次连坑位都不该再写"

    def test_run_prints_it_before_the_prompt(self, env, monkeypatch) -> None:
        """真跑一次主循环：先看一眼就该看到这句，而不是敲了命令才有。"""
        app, repl, buf, _clock, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 10, 18, 9, 0))

        def _eof(_prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", _eof)
        repl.run()
        text = buf.getvalue()
        assert "值守" in text and "件在拖" in text
        assert text.index("值守") < text.index("件在拖")