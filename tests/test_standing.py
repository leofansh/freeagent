"""常设指令（V1.307）：定期交什么 —— 周期、幂等、口径、静默、撤销。

这一版要钉住的其实是**边界**，不是排版：

* 周期写错要当场报错，不能存进库再说「跑不起来」（存进去的错误周期
  在日志里看起来和「这个月还没到」一模一样）。
* 同一周期只交一次：宿主一天检查十遍也只交一遍；要重交必须显式 --force。
* 三处都是 0 时说「查过」，不是沉默 —— 「没跑」与「跑了没变化」不能同屏。
* 撤销只停往后，不删历史；撤销过的还能在列表里看见（否则「我明明撤了」
  与「我撤了没撤对」分不出来）。
* 产出里不出现建议行 —— 这一版只报事实。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl, run_due
from freeagent.domain import TaskKind, ValidationError, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.services.standing import (
    CADENCE_HELP,
    cadence_label,
    parse_cadence,
    period_key,
)

NOW = datetime(2026, 12, 9, 9, 0)  # 周三，2026-W50


@pytest.fixture()
def env(tmp_path: Path):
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
            since=datetime(2026, 12, 1, 9, 0),
            follow_up_at=follow_up_at,
        ),
    )


def _promised(app: App, role, *, promised_for: datetime | None, statement="周三前给张总报价单"):
    task = app.tasks.create("给张总交付报价单", [role.id])
    app.promise.promise(
        statement,
        contact_name="张总",
        promised_for=promised_for,
        task_id=task.id,
    )
    return task


def _add(app: App, **kw):
    return app.standing.add(
        kw.pop("title", "客户承诺周报"),
        kw.pop("question", "我欠谁、谁欠我、承诺到期没有"),
        kw.pop("cadence", "weekly:mon"),
        **kw,
    )


class TestParseCadence:
    def test_daily(self) -> None:
        assert parse_cadence("daily") == "daily"

    def test_weekly_is_case_and_space_insensitive(self) -> None:
        assert parse_cadence(" Weekly:MON ") == "weekly:mon"

    def test_monthly_keeps_the_number(self) -> None:
        assert parse_cadence("monthly:15") == "monthly:15"

    def test_full_width_colon(self) -> None:
        assert parse_cadence("weekly：fri") == "weekly:fri"

    def test_chinese_weekday_is_refused_with_help(self) -> None:
        with pytest.raises(ValidationError) as exc:
            parse_cadence("weekly:周一")
        assert "mon" in str(exc.value)

    @pytest.mark.parametrize("bad", ["monthly:0", "monthly:29", "monthly:31"])
    def test_month_day_out_of_range(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            parse_cadence(bad)

    @pytest.mark.parametrize("bad", ["", "cron", "every 5 minutes", "weekly:", "monthly:x"])
    def test_garbage_is_refused(self, bad: str) -> None:
        with pytest.raises(ValidationError) as exc:
            parse_cadence(bad)
        # 报错必须带可用写法，否则用户只能猜。
        assert CADENCE_HELP in str(exc.value)

    def test_labels(self) -> None:
        assert cadence_label("daily") == "每天"
        assert cadence_label("weekly:mon") == "每周一"
        assert cadence_label("monthly:15") == "每月 15 号"


class TestPeriodKey:
    def test_daily_is_the_date(self) -> None:
        assert period_key("daily", NOW) == "2026-12-09"

    def test_weekly_is_the_iso_week(self) -> None:
        assert period_key("weekly:mon", NOW) == "2026-W50"

    def test_monthly_is_the_month(self) -> None:
        assert period_key("monthly:1", NOW) == "2026-12"

    def test_the_same_week_shares_a_key(self) -> None:
        assert period_key("weekly:mon", NOW) == period_key(
            "weekly:mon", datetime(2026, 12, 13, 23, 0)
        )


class TestAdd:
    def test_stores_what_was_said(self, env) -> None:
        app, *_ = env
        order = _add(app, quiet_when="没有逾期件")
        assert order.title == "客户承诺周报"
        assert order.cadence == "weekly:mon"
        assert order.quiet_when == "没有逾期件"
        assert order.last_period == ""

    def test_cadence_is_canonicalised(self, env) -> None:
        app, *_ = env
        assert _add(app, cadence="WEEKLY:Mon").cadence == "weekly:mon"

    def test_missing_title(self, env) -> None:
        app, *_ = env
        with pytest.raises(ValidationError):
            app.standing.add("  ", "报什么", "daily")

    def test_missing_question(self, env) -> None:
        app, *_ = env
        with pytest.raises(ValidationError):
            app.standing.add("周报", " ", "daily")

    def test_bad_cadence_is_refused_before_it_is_stored(self, env) -> None:
        app, *_ = env
        with pytest.raises(ValidationError):
            app.standing.add("周报", "报什么", "every minute")
        assert app.standing.all() == []


class TestDue:
    def test_new_order_is_due(self, env) -> None:
        app, *_ = env
        order = _add(app)
        assert app.standing.is_due(order) is True

    def test_after_a_run_it_is_not_due(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.run(order.id)
        fresh = app.standing.get(order.id)
        assert app.standing.is_due(fresh) is False

    def test_next_week_it_is_due_again(self, env) -> None:
        app, _, _, clock, _ = env
        order = _add(app)
        app.standing.run(order.id)
        clock.advance(days=7)
        assert app.standing.is_due(app.standing.get(order.id)) is True

    def test_revoked_is_never_due(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.revoke(order.id)
        assert app.standing.is_due(app.standing.get(order.id)) is False


class TestRun:
    def test_second_run_in_the_same_period_is_skipped(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.run(order.id)
        again = app.standing.run(order.id)
        assert again.skipped
        assert "已经交过" in again.lines[0]

    def test_force_reruns(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.run(order.id)
        forced = app.standing.run(order.id, force=True)
        assert forced.skipped == ""
        assert forced.period == "2026-W50"

    def test_counts_three_sources(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        _promised(app, role, promised_for=datetime(2026, 12, 6, 9, 0))
        order = _add(app)
        report = app.standing.run(order.id)
        # 逾期承诺既算「你逾期没兑现」，也算「未兑现承诺」一条。
        assert report.counts == (1, 1, 1)

    def test_undated_promise_is_called_out(self, env) -> None:
        app, _, _, _, role = env
        _promised(app, role, promised_for=None, statement="尽快给张总报价")
        report = app.standing.run(_add(app).id)
        joined = "\n".join(report.lines)
        assert "没给日期 1 条" in joined
        assert "未给日期" in joined

    def test_nothing_found_says_it_checked(self, env) -> None:
        app, *_ = env
        report = app.standing.run(_add(app).id)
        joined = "\n".join(report.lines)
        assert "是查过了，不是没跑" in joined
        assert report.quiet is False  # 没设 quiet_when，就不静默

    def test_quiet_when_marks_the_run_quiet(self, env) -> None:
        app, *_ = env
        order = _add(app, quiet_when="没有逾期件")
        report = app.standing.run(order.id)
        assert report.quiet is True
        assert "静默（查过）" in report.headline()

    def test_quiet_does_not_hide_real_items(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        order = _add(app, quiet_when="没有逾期件")
        report = app.standing.run(order.id)
        assert report.quiet is False
        assert report.counts[0] == 1

    def test_at_most_three_items_per_section(self, env) -> None:
        app, _, _, _, role = env
        for i in range(5):
            _waiting(
                app,
                role,
                follow_up_at=datetime(2026, 12, 5, 9, 0),
                title=f"等对方第 {i} 件",
            )
        report = app.standing.run(_add(app).id)
        items = [line for line in report.lines if line.startswith("    - ")]
        assert len(items) == 3
        assert "5 件" in "\n".join(report.lines)

    def test_no_advice_lines(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        joined = "\n".join(app.standing.run(_add(app).id).lines)
        for word in ("建议", "应该", "最好"):
            assert word not in joined

    def test_each_line_names_its_source(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        report = app.standing.run(_add(app).id)
        assert "截至 2026-12-09 09:00" in report.lines[0]
        assert "等张总回合同" in "\n".join(report.lines)

    def test_revoked_order_does_not_run(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.revoke(order.id)
        report = app.standing.run(order.id)
        assert report.skipped == "已撤销"

    def test_run_records_the_period(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.run(order.id)
        fresh = app.standing.get(order.id)
        assert fresh.last_period == "2026-W50"
        assert fresh.last_run_at is not None

    def test_unknown_id(self, env) -> None:
        app, *_ = env
        from freeagent.domain import NotFoundError

        with pytest.raises(NotFoundError):
            app.standing.run("nope")


class TestRevoke:
    def test_leaves_the_active_list(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.revoke(order.id)
        assert app.standing.active() == []

    def test_but_stays_visible_in_all(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.revoke(order.id)
        kept = app.standing.all()
        assert len(kept) == 1
        assert kept[0].is_active is False
        assert kept[0].revoked_at is not None

    def test_is_idempotent(self, env) -> None:
        app, _, _, clock, _ = env
        order = _add(app)
        first = app.standing.revoke(order.id)
        clock.advance(hours=1)
        second = app.standing.revoke(order.id)
        assert first.revoked_at == second.revoked_at

    def test_unknown_id(self, env) -> None:
        app, *_ = env
        from freeagent.domain import NotFoundError

        with pytest.raises(NotFoundError):
            app.standing.revoke("nope")


class TestCli:
    def test_add_then_list(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 客户承诺周报 ; 我欠谁、谁欠我 ; weekly:mon")
        repl.handle("/standing list")
        out = buf.getvalue()
        assert "已记下「客户承诺周报」" in out
        assert "每周一" in out
        assert "还没交过" in out

    def test_add_needs_three_parts(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 只有名字")
        assert "三样都得给" in buf.getvalue()

    def test_add_refuses_bad_cadence(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 周报 ; 报什么 ; 每小时")
        assert "没记上" in buf.getvalue()

    def test_run_by_index(self, env) -> None:
        app, repl, buf, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        repl.handle("/standing add 客户承诺周报 ; 我欠谁 ; daily")
        repl.handle("/standing run 1")
        out = buf.getvalue()
        assert "本期 2026-12-09" in out
        assert "逾期等对方回：1 件" in out

    def test_index_matches_the_list(self, env) -> None:
        app, repl, buf, _, _role = env
        repl.handle("/standing add 甲 ; 报什么 ; daily")
        repl.handle("/standing add 乙 ; 报什么 ; daily")
        repl.handle("/standing run 2")
        assert "乙（每天，本期 2026-12-09）" in buf.getvalue()

    def test_run_by_title_prefix(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 客户承诺周报 ; 报什么 ; daily")
        repl.handle("/standing run 客户")
        assert "客户承诺周报（每天" in buf.getvalue()

    def test_unknown_index_is_explained(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 甲 ; 报什么 ; daily")
        repl.handle("/standing run 9")
        assert "没找到这条" in buf.getvalue()

    def test_revoke_then_list_says_so(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 甲 ; 报什么 ; daily")
        repl.handle("/standing revoke 1")
        repl.handle("/standing list")
        out = buf.getvalue()
        assert "已撤销「甲」" in out
        assert "已撤销：甲" in out

    def test_empty_list_teaches_the_syntax(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing")
        assert "/standing add" in buf.getvalue()


class TestRunDue:
    """宿主一次性检查：跑完就退，摘要行必出，静默的只记账不出声。"""

    @pytest.fixture(autouse=True)
    def _bridge_running(self, monkeypatch) -> None:
        # run-due 会探一次飞书桥接（V1.318），探不到就多说一行。那是**这台
        # 机器此刻的状态**，不该拿来决定「静默」这条契约 —— 否则同一份代码
        # 在桥接开着的机器上绿、关着的机器上红。这里固定成「在跑」。
        monkeypatch.setattr(
            "freeagent.cli.app._feishu_bridge_running", lambda *a, **k: True
        )

    def test_nothing_due_is_silent(self, env) -> None:
        app, *_ = env
        _add(app)
        run_due(app, out=lambda _line: None)  # 新交代的会在下一次检查时先交一次
        buf: list[str] = []
        assert run_due(app, out=buf.append) == 0
        assert buf == []

    def test_verbose_says_why_it_was_silent(self, env) -> None:
        app, *_ = env
        _add(app)
        run_due(app, out=lambda _line: None)
        buf: list[str] = []
        run_due(app, out=buf.append, verbose=True)
        assert "没有到期的常设指令" in "\n".join(buf)

    def test_due_order_is_handed_and_summarised(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        _add(app)
        buf: list[str] = []
        assert run_due(app, out=buf.append) == 0
        out = "\n".join(buf)
        assert "客户承诺周报（每周一" in out
        assert "逾期等对方回：1 件" in out
        assert "到期 1 条，交账 1 条" in out

    def test_second_call_in_the_same_period_does_nothing(self, env) -> None:
        app, *_ = env
        _add(app)
        run_due(app, out=lambda _line: None)
        buf: list[str] = []
        run_due(app, out=buf.append, verbose=True)
        assert "没有到期的常设指令" in "\n".join(buf)

    def test_quiet_order_still_records_the_period(self, env) -> None:
        app, *_ = env
        order = _add(app, quiet_when="没有逾期件")
        buf: list[str] = []
        run_due(app, out=buf.append)
        assert app.standing.get(order.id).last_period == "2026-W50"
        assert "静默 1 条" in "\n".join(buf)
        assert "客户承诺周报" not in "\n".join(buf)  # 静默就不出声

    def test_missing_service_is_not_silent_success(self, env) -> None:
        from types import SimpleNamespace

        buf: list[str] = []
        assert run_due(SimpleNamespace(standing=None), out=buf.append) == 2
        assert "没有接常设指令" in "\n".join(buf)

    def test_main_dispatches_run_due(self, tmp_path: Path) -> None:
        from freeagent.cli.app import main

        assert main(["run-due", "--db", str(tmp_path / "agent.db")]) == 0


class TestViewed:
    """读信号（V1.309）：只问「交出去有没有人看」，不假装知道看了哪一条。"""

    def test_never_viewed_after_a_handout_counts_as_unread(self, env) -> None:
        app, *_ = env
        order = _add(app)
        run_due(app, out=lambda _line: None)  # 宿主交账，机器不算「人看过」
        assert [o.id for o in app.standing.unread()] == [order.id]
        assert app.standing.get(order.id).last_viewed_at is None

    def test_listing_counts_as_viewed(self, env) -> None:
        app, repl, _, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        repl.handle("/standing list")
        assert app.standing.unread() == []

    def test_viewing_then_a_new_handout_is_unread_again(self, env) -> None:
        app, _, _, clock, _ = env
        _add(app)
        run_due(app, out=lambda _line: None)
        app.standing.mark_viewed()
        clock.advance(days=7)
        run_due(app, out=lambda _line: None)
        assert len(app.standing.unread()) == 1

    def test_not_yet_handed_out_is_not_unread(self, env) -> None:
        app, *_ = env
        _add(app)  # 还没交过账，谈不上「没人看」
        assert app.standing.unread() == []

    def test_revoked_is_not_counted(self, env) -> None:
        app, *_ = env
        order = _add(app)
        run_due(app, out=lambda _line: None)
        app.standing.revoke(order.id)
        assert app.standing.unread() == []

    def test_scorecard_line_when_unread(self, env) -> None:
        app, repl, buf, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        repl.handle("/scorecard")
        assert "交过账后再没人打开" in buf.getvalue()

    def test_scorecard_says_clean_when_all_viewed(self, env) -> None:
        app, repl, buf, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        app.standing.mark_viewed()
        repl.handle("/scorecard")
        assert "交过的都打开看过" in buf.getvalue()


class TestReportKept:
    """交出去的账要能回看（V1.310）：只写宿主日志等于没交到人眼前。"""

    def test_run_keeps_the_text(self, env) -> None:
        app, _, _, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        order = _add(app)
        app.standing.run(order.id)
        fresh = app.standing.get(order.id)
        assert "逾期等对方回：1 件" in fresh.last_report
        assert "截至 2026-12-09 09:00" in fresh.last_report

    def test_run_due_keeps_it_too(self, env) -> None:
        app, *_ = env
        order = _add(app)
        run_due(app, out=lambda _line: None)
        assert app.standing.get(order.id).last_report

    def test_quiet_run_keeps_the_text_as_well(self, env) -> None:
        app, *_ = env
        order = _add(app, quiet_when="没有逾期件")
        app.standing.run(order.id)
        assert "查过了，不是没跑" in app.standing.get(order.id).last_report

    def test_skipped_run_does_not_overwrite(self, env) -> None:
        app, *_ = env
        order = _add(app)
        app.standing.run(order.id)
        first = app.standing.get(order.id).last_report
        app.standing.run(order.id)  # 本期已交，跳过
        assert app.standing.get(order.id).last_report == first

    def test_show_prints_the_last_report(self, env) -> None:
        app, repl, buf, _, role = env
        _waiting(app, role, follow_up_at=datetime(2026, 12, 5, 9, 0))
        repl.handle("/standing add 客户承诺周报 ; 我欠谁 ; daily")
        repl.handle("/standing run 1")
        buf.truncate(0), buf.seek(0)
        repl.handle("/standing show 1")
        out = buf.getvalue()
        assert "上次交账" in out
        assert "逾期等对方回：1 件" in out

    def test_show_before_any_run_explains(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 甲 ; 报什么 ; daily")
        repl.handle("/standing show 1")
        assert "还没交过账" in buf.getvalue()

    def test_list_points_at_show(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 甲 ; 报什么 ; daily")
        repl.handle("/standing list")
        assert "/standing show" in buf.getvalue()

    def test_show_counts_as_viewed(self, env) -> None:
        app, repl, _, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        repl.handle("/standing show 1")
        assert app.standing.unread() == []


class TestTodayHint:
    """今天视图那一行（V1.311）：该交账的、没人看的，都得在每天看的屏上露面。"""

    def test_no_orders_no_line(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/today")
        assert "常设指令" not in buf.getvalue()

    def test_due_order_is_announced(self, env) -> None:
        _app, repl, buf, _, _role = env
        repl.handle("/standing add 客户承诺周报 ; 我欠谁 ; weekly:mon")
        buf.truncate(0), buf.seek(0)
        repl.handle("/today")
        out = buf.getvalue()
        assert "这一期该交账的有 1 条（客户承诺周报）" in out

    def test_after_a_handout_it_goes_quiet(self, env) -> None:
        app, repl, buf, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        app.standing.mark_viewed()
        buf.truncate(0), buf.seek(0)
        repl.handle("/today")
        assert "常设指令" not in buf.getvalue()

    def test_unread_order_is_announced(self, env) -> None:
        app, repl, buf, _, _role = env
        _add(app)
        run_due(app, out=lambda _line: None)
        buf.truncate(0), buf.seek(0)
        repl.handle("/today")
        out = buf.getvalue()
        assert "交过账后没人打开" in out
        assert "/standing show" in out

    def test_today_does_not_run_anything(self, env) -> None:
        app, repl, _, _, _role = env
        order = _add(app)
        repl.handle("/today")
        fresh = app.standing.get(order.id)
        assert fresh.last_period == ""  # 只看不跑：交账是 run / run-due 的事


class TestTooFrequent:
    """连着几期一个样（V1.312）：只**数**、只说，不替人改周期。"""

    def test_first_run_says_nothing(self, env) -> None:
        app, _repl, _buf, _clock, _role = env
        order = _add(app)
        report = app.standing.run(order.id)
        assert not any("同一批事" in line for line in report.lines)
        assert app.standing.get(order.id).same_streak == 0

    def test_two_identical_periods_are_not_yet_enough(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        order = _add(app)
        app.standing.run(order.id)
        clock.advance(days=7)
        report = app.standing.run(order.id)
        assert not any("同一批事" in line for line in report.lines)
        assert app.standing.get(order.id).same_streak == 1

    def test_third_identical_period_says_it(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        order = _add(app)
        for _ in range(2):
            app.standing.run(order.id)
            clock.advance(days=7)
        report = app.standing.run(order.id)
        text = "\n".join(report.lines)
        assert "连着 3 期报的是同一批事" in text
        assert "不自动改" in text

    def test_content_change_resets_the_streak(self, env) -> None:
        app, _repl, _buf, clock, role = env
        order = _add(app)
        for _ in range(2):
            app.standing.run(order.id)
            clock.advance(days=7)
        _waiting(app, role, follow_up_at=datetime(2026, 12, 1, 9, 0))
        report = app.standing.run(order.id)
        assert not any("同一批事" in line for line in report.lines)
        assert app.standing.get(order.id).same_streak == 0

    def test_the_line_is_kept_for_looking_back(self, env) -> None:
        app, repl, buf, clock, _role = env
        order = _add(app)
        for _ in range(2):
            app.standing.run(order.id)
            clock.advance(days=7)
        app.standing.run(order.id)
        buf.truncate(0), buf.seek(0)
        repl.handle("/standing show 1")
        assert "连着 3 期" in buf.getvalue()

    def test_nothing_is_auto_changed(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        order = _add(app)
        for _ in range(2):
            app.standing.run(order.id)
            clock.advance(days=7)
        app.standing.run(order.id)
        fresh = app.standing.get(order.id)
        assert fresh.is_active                              # 没被自动撤
        assert fresh.cadence == "weekly:mon"                 # 周期没被自动改宽
        assert fresh.same_streak == 2

    def test_run_due_counts_the_same_streak(self, env) -> None:
        app, _repl, _buf, clock, _role = env
        order = _add(app)
        for _ in range(2):
            run_due(app, out=lambda _line: None)
            clock.advance(days=7)
        buf = []
        run_due(app, out=buf.append)
        assert app.standing.get(order.id).same_streak == 2
        assert any("同一批事" in line for line in buf)
