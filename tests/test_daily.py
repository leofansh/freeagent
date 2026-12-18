"""每日「该看总览」主动推送（设计文档 11.21 / V1.60 / V1.233）。

服务层 :meth:`ChannelService.due_daily` / ``release_daily`` 的契约：
**只在有事时推、每天一次（坑先占）、quiet_hours 压后不占坑、只摆事实**。

最该被锁住的四条反直觉行为（与 V1.58 角标同口径，不自算判定）：

1. 空的一天**不推**「今天没事」的噪音 —— 全空返回空串。
2. **占坑式去重（V1.233）**：``due_daily`` 返回正文时今天的令牌**已经落库**；
   再调一次就是空 —— 两个进程同时轮询也只推一份（「先检查、送达后再确认」
   的两步写在跨进程下会双双过检查，真机实测同一天推四条）。
3. quiet_hours 窗口内返回压后说明、**不占坑**，窗口一过自然再推。
4. 只报数 + 关键标题，不替用户决定先做哪个；今天标题最多列前 3 条。
"""

from __future__ import annotations

from datetime import datetime, timedelta, time
from types import SimpleNamespace as NS

import pytest

from freeagent.app import build_app
from freeagent.services.channel import ChannelService
from freeagent.services.clock import FrozenClock
from freeagent.services.reminders import QuietHours
from freeagent.services.sorting import EnergyWindows
from freeagent.storage.db import SCHEMA_VERSION

NOW = datetime(2026, 10, 23, 9, 0)  # 周五上午


@pytest.fixture()
def env(tmp_path):
    frozen = FrozenClock(NOW)
    application = build_app(
        tmp_path / "agent.db", clock=frozen, energy_windows=EnergyWindows()
    )
    channel = ChannelService(application, allowed_senders=frozenset())
    role = application.roles.create("工作")
    return application, channel, frozen, role


def _today(app, role, *, title="跟张总对合同"):
    return app.tasks.create(
        title, [role.id], scheduled_for=app.clock.now().date()
    )


# ------------------------------------------------------------------ 服务层
class TestDailyDigestService:
    def test_empty_day_does_not_push(self, env):
        app, channel, _, _ = env
        batch = channel.due_daily()
        assert batch.text == "" and batch.day is None, (
            "没事的一天不该推「今天没事」的噪音"
        )

    def test_today_schedule_triggers(self, env):
        app, channel, _, role = env
        _today(app, role)
        batch = channel.due_daily()
        assert "该看" in batch.text
        assert "跟张总对合同" in batch.text
        assert batch.day == "2026-10-23"

    def test_pending_triggers(self, env):
        app, channel, _, _ = env
        app.pending.add(
            source="feishu", kind="file", media_key="k1",
            name="报表.pdf", size=1, path="/x",
        )
        batch = channel.due_daily()
        assert "待处理" in batch.text

    def test_overdue_promise_triggers(self, env):
        app, channel, _, role = env
        task = _today(app, role)
        app.promise.promise(
            "周三前交报价单", task_id=task.id,
            promised_for=NOW - timedelta(days=1),
        )
        batch = channel.due_daily()
        assert "承诺逾期" in batch.text

    def test_claim_dedups_same_day(self, env):
        """**占坑式（V1.233）**：第一次取正文时令牌已落，第二次就是空。

        旧契约「取而不确认、送达后再确认」是两步：两个桥接进程同时轮询时
        都会过了检查、都没落令牌 —— 真机 2026-12-09 09:03 同一天推了四条
        同文总览。现在 ``INSERT OR IGNORE`` 一条语句查 + 落，跨进程原子。
        """
        app, channel, _, role = env
        _today(app, role)
        first = channel.due_daily()
        assert first.text, "第一次该推出去"
        assert app.daily_digests.already_sent("2026-10-23"), "取正文即占坑"
        # 不需要任何确认动作：第二个进程 / 下一轮再来取，就是空。
        assert channel.due_daily().text == "", "占坑后当天不再推"

    def test_release_returns_the_claim(self, env):
        """推送没送达退坑：退了之后下一轮还能再占再推。"""
        app, channel, _, role = env
        _today(app, role)
        first = channel.due_daily()
        assert first.text
        channel.release_daily(first)
        assert not app.daily_digests.already_sent("2026-10-23")
        again = channel.due_daily()
        assert again.text, "退坑后下一轮该能再推"

    def test_claim_blocked_by_another_process(self, env):
        """别的进程已占坑（令牌已在表里）→ 本进程空手而回。"""
        app, channel, _, role = env
        _today(app, role)
        assert app.daily_digests.claim("2026-10-23", NOW)
        assert channel.due_daily().text == "", "坑被占时不再出正文"

    def test_quiet_hours_postpones_without_token(self, env):
        app, channel, _, role = env
        _today(app, role)
        app.quiet_hours = QuietHours(time(8, 0), time(10, 0))
        batch = channel.due_daily()
        assert "安静窗口内" in batch.text
        assert batch.day is None, "窗口内不占坑，窗口过自然再推"
        assert not app.daily_digests.already_sent("2026-10-23")


# ------------------------------------------------------------------- 渲染
class TestRenderDailyDigest:
    def test_caps_three_titles(self):
        from freeagent.cli.render import render_daily_digest

        items = [NS(task=NS(title=f"事{i}")) for i in range(4)]
        text = render_daily_digest(
            "2026-10-23", today_items=items, today_count=4,
            pending_count=0, nudge_count=0, overdue_count=0,
        )
        assert "事0、事1、事2" in text
        assert "…共 4 件" in text, "超过 3 条用计数兜住，不列全"

    def test_only_facts_no_decision(self):
        from freeagent.cli.render import render_daily_digest

        text = render_daily_digest(
            "2026-10-23", today_items=[], today_count=0,
            pending_count=2, nudge_count=0, overdue_count=0,
        )
        assert "待处理 2 条" in text
        assert "先做哪个" in text, "只摆事实，不替用户决定"

    def test_hints_off_drops_command_spelling(self):
        """**V1.511**：推送侧不写命令（V1.231 主体是语言、选择是辅助）。

        那句「（未澄清的收件，/pending 或 Web 待处理看）」以前同时供给终端与
        飞书推送 —— 推送上教人打命令正是「把能力入口写成拼写课」。终端只能
        敲，保留；推送改挂按钮，正文一个字都不提命令。
        """
        from freeagent.cli.render import render_daily_digest

        kw = dict(
            today_items=[], today_count=0,
            pending_count=2, nudge_count=1, overdue_count=3,
        )
        hinted = render_daily_digest("2026-10-23", **kw)
        assert "/pending" in hinted, "终端那一路照旧给命令"

        quiet = render_daily_digest("2026-10-23", hints=False, **kw)
        for cmd in ("/pending", "/nudge", "/promise", "Web 待处理看"):
            assert cmd not in quiet, f"推送正文不该出现 {cmd!r}"
        assert "待处理 2 条" in quiet and "该催 1 件" in quiet
        assert "先做哪个" in quiet, "只摆事实这条不能因为去掉提示一起丢"


# ----------------------------------------------------------------- 迁移
class TestMigration:
    def test_daily_digests_table_and_version(self, env):
        app, *_ = env
        row = app.conn.execute(
            "SELECT name FROM sqlite_master"
            " WHERE type='table' AND name='daily_digests'"
        ).fetchone()
        assert row is not None, "daily_digests 表应已建出"
        # 这条断言跟着 SCHEMA_VERSION 走（v27/v28 = artifacts 加 model 与
        # tool_calls，一列一版，V1.95；v29 = task_records.error_kind，V1.96；
        # v30 = retrieval_log + retrieval_hits，V1.98）—— 它守的是「表建得
        # 出来且版本号对得上」，不是具体哪个数。
        # v32（decision_log，V1.112）：拍板当时那板的冻结快照。
        # v33（workbench_turns，V1.115）：工作台每一轮的落库，让「最近那件事」
        # 在重启之后还能点回去看（单语句 CREATE TABLE）。
        # v34（workbench_turns.context_note，V1.115）：这一轮带了什么上下文
        # （单语句 ADD COLUMN）。
        # v35（workbench_projects，V1.124）：工作台项目档案（命名目录 + 备注），
        # 单语句 CREATE TABLE，目录唯一约束。
        # v36（chat_sessions + workbench_turns.session_id，V1.176）：多会话
        # （项目→会话两级）；建表走 _DOMAIN_STEPS、加列走 _MIGRATIONS。
        # v37（learning_items，V1.203）：学习单元与到期抽测（单语句 CREATE TABLE）。
        # v38（users + user_links，V1.217）：canonical principal，一版两张表
        # （走 _DOMAIN_STEPS，同 v36 的先例）。
        # v39（reminder_sends，V1.234）：到点提醒的去重令牌（单语句 CREATE TABLE）。
        # v40（conversations + conversation_turns，V1.238）：聊天流水
        # （一版两张表 + 两个索引，走 _DOMAIN_STEPS）。
        # v41（conversation_bindings + sent_roots，V1.241）：会话绑定可变、
        # 守卫「我们发过的根消息」；**去掉** v40 的唯一索引（一个键要能有多条
        # 历史会话，只有一条被绑定），并回填老会话的绑定（走 _DOMAIN_STEPS）。
        # v42（repl_state，V1.246）：一「句」的待答状态落盘（走 _DOMAIN_STEPS）。
        # v43（V1.247）：repl_state / plan_sessions 的键从位置（chat_id）换成
        # 会话 id（session_key）—— 状态属于「线」而不是「位置」；改列名**写不出
        # 幂等 SQL**（SQLite 没有条件 DDL），故走新开的 _PY_STEPS 通道。
        # v44（V1.248）：conversations.archived_at —— 归档（收起来，一句不删）。
        # v45（V1.278）：user_name_events 显示名变更留痕。
        # v46（V1.303）：scorecard_days 秘书自评日快照（一天一行）。
        # v47-v49（V1.304）：scorecard_days 加 closed_7d / late_closed_7d /
        # dropped_7d 三列，一版一列（ADD COLUMN 没有 IF NOT EXISTS）。
        # v55（V1.314）：scorecard_days 加 corrections_7d。
        # v54（V1.312）：standing_orders 加 last_fingerprint / same_streak。
        # v53（V1.310）：standing_orders 加 last_report（交出去的账要能回看）。
        # v56（V1.365）：reminder_snoozes（这一次延后到什么时候）。
        # v57（V1.421）：away_days（哪天不在 —— 出差请假是日子的属性）。
        assert SCHEMA_VERSION == 57


