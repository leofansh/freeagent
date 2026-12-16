# -*- coding: utf-8 -*-
"""「昨天我们说到哪儿了」（V1.406）。

隔一晚回来，人接的是**昨天最后那一句**，不是昨天那几件的状态。数据本来
就在（``conversation_turns``），缺的是按天回读那一层。四条克制钉在这里：

* 缺流水（``turns=None``）与「昨天没说话」是**两个结论**，不许混成一个；
* 只念开头和结尾（一天二十轮全念一遍不是复盘）；
* 中间那轮只在三轮以上时带一句（复述两遍不算信息）；
* 引用超长要截断，并**说出截断了**（不许让人以为那就是原话）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.conversation_log import ROLE_BOT, ROLE_USER, ConversationLog


def _build(db: Path, when: datetime) -> App:
    return build_app(db, clock=FrozenClock(when))


def _say(app: App, when: datetime, said: str, reply: str) -> None:
    """在**指定的那一秒**往流水里写一轮（时钟拨回去写，再拨回来）。"""
    clock = app.clock
    keep = clock.now()
    clock.set(when)
    app.conversations.exchange("web", "web:main", said, reply)
    clock.set(keep)


def _ask(app: App, text: str):
    return app.chat.respond(text, turns=app.conversations.recent(
        app.conversations.by_key("web", "web:main").id, limit=400
    ))


class TestYesterday:
    def test_says_the_last_thing_we_said(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            _say(app, datetime(2026, 12, 15, 9, 30), "报价单发给财务了吗", "还没，它排在后天。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert reply.route == "retro"
            assert "昨天只说了一轮" in reply.text
            assert "报价单发给财务了吗" in reply.text
            assert "还没，它排在后天" in reply.text
        finally:
            app.close()

    def test_three_rounds_give_head_middle_tail(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            for hour, (said, answer) in enumerate(
                (("早上有什么", "两件。"), ("把评审改到周四", "改好了。"), ("报价单呢", "还在等财务。")),
                start=9,
            ):
                _say(app, datetime(2026, 12, 15, hour, 0), said, answer)
            reply = _ask(app, "昨天我们聊到哪儿了")
            assert "昨天说了 3 轮" in reply.text
            assert "开头你说「早上有什么」" in reply.text
            assert "之前还说到「把评审改到周四」" in reply.text
            assert "最后你说「报价单呢」" in reply.text
            assert "还在等财务」" in reply.text
        finally:
            app.close()

    def test_today_does_not_count_as_yesterday(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            _say(app, datetime(2026, 12, 16, 8, 0), "今天干什么", "三件。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert "昨天这条线上没说过话" in reply.text
        finally:
            app.close()

    def test_long_quote_says_it_was_cut(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            long_said = "把报价单发给财务并且一直跟到财务签收为止另外还要抄送采购部和法务部"
            _say(app, datetime(2026, 12, 15, 10, 0), long_said, "记下了。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert "…" in reply.text
            assert long_said not in reply.text
        finally:
            app.close()


class TestMissingIsNotEmpty:
    def test_no_wiring_is_said_out_loud(self, tmp_path: Path) -> None:
        """没接上流水时**不许**答「昨天没说过话」—— 那是用假话盖住接线失误。"""
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            reply = app.chat.respond("昨天我们说到哪儿了")
            assert reply.route == "retro"
            assert "没接上会话流水" in reply.text
            assert "没说过话" not in reply.text
        finally:
            app.close()


class TestItDoesNotEatOtherQuestions:
    def test_yesterday_todo_is_still_a_list(self, tmp_path: Path) -> None:
        """「昨天该做什么」是查清单，不是复盘对话 —— 交给下游。"""
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            reply = app.chat.respond("昨天该做什么")
            assert reply.route != "retro"
        finally:
            app.close()

    def test_yesterday_without_a_verb_is_not_retro(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            reply = app.chat.respond("昨天那个报价单")
            assert reply.route != "retro"
        finally:
            app.close()


class TestTheNameIsCarriedForward:
    """复盘点到的事要带上 id（V1.407）—— 否则下一句「那件」还得重问一遍。"""

    def test_the_task_in_the_quote_comes_back_as_an_item(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            roles = app.roles.list_roles()
            role_id = roles[0].id if roles else app.roles.create("工作", note="").id
            task = app.tasks.create("把报价单发给财务", [role_id])
            _say(app, datetime(2026, 12, 15, 9, 0), "把报价单发给财务呢", "还在等财务。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert [i.task_id for i in reply.items] == [task.id]
        finally:
            app.close()

    def test_the_last_one_mentioned_comes_first(self, tmp_path: Path) -> None:
        """两件都在引文里时，**最后提到的那件**在 items 首位 —— 「那件」指它。"""
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            roles = app.roles.list_roles()
            role_id = roles[0].id if roles else app.roles.create("工作", note="").id
            first = app.tasks.create("把报价单发给财务", [role_id])
            second = app.tasks.create("跟张总对预算", [role_id])
            _say(app, datetime(2026, 12, 15, 9, 0), "把报价单发给财务呢", "还在等财务。")
            _say(app, datetime(2026, 12, 15, 10, 0), "跟张总对预算", "定了。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert [i.task_id for i in reply.items] == [second.id, first.id]
        finally:
            app.close()

    def test_a_quote_without_a_task_carries_nothing(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            _say(app, datetime(2026, 12, 15, 9, 0), "今天好累", "那就早点收。")
            reply = _ask(app, "昨天我们说到哪儿了")
            assert reply.items == ()
        finally:
            app.close()


class TestTheOtherEntrances:
    """飞书 / 终端那条路也要认得出 —— 只修 Web，换个入口就没了。

    真机把这句话在三个入口问一遍，Web 答复盘、飞书答「最近的有 3 件」，
    用户看到的是「同一个秘书在两台机器上不一样」。所以这道闸在 Repl 里
    也排在 ``plan_reply`` **之前**（模型会把它判成 show 或 record）。
    """

    def test_feishu_answers_retro_not_a_task_list(self, tmp_path: Path) -> None:
        from freeagent.services.channel import ChannelService

        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            svc = ChannelService(app, allowed_senders=frozenset({"ou_alice"}))
            app.conversations.exchange("feishu", "c1", "早上好", "在的。")
            app.conn.execute(
                "UPDATE conversation_turns SET created_at = '2026-12-15T09:00:00'"
            )
            app.conn.commit()
            reply = svc.handle("c1", "ou_alice", "昨天我们说到哪儿了")
            assert "昨天只说了一轮" in reply.text
            assert "早上好" in reply.text
        finally:
            app.close()


class TestLogLayer:
    def test_turns_on_cuts_by_local_day(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db", datetime(2026, 12, 16, 9, 0))
        try:
            _say(app, datetime(2026, 12, 14, 23, 0), "前天最后一句", "嗯。")
            _say(app, datetime(2026, 12, 15, 0, 5), "跨过零点", "收到。")
            log = app.conversations
            conv = log.by_key("web", "web:main")
            turns = log.turns_on(conv.id, __import__("datetime").date(2026, 12, 15))
            assert [t.text for t in turns] == ["跨过零点", "收到。"]
            assert [t.role for t in turns] == [ROLE_USER, ROLE_BOT]
        finally:
            app.close()