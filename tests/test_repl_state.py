"""待答状态跨进程活着：问过的话与指代的对象（设计文档 §〇.10.10 / V1.246）。

守的是什么
----------
`Repl` 是进程里的对象，桥接一重启就没了。丢掉的东西里有两样**不是快照**：

1. 「这句归哪条脉络？」已经问出去、还没答 —— 丢了之后用户那句「工作」
   会被当成一条新事务记下来。**不报错，只是记错了**；
2. 「第二个」指的是谁 —— 丢了之后指代掉回兜底，用户得重新问一遍。

其余（选项卡 / 动作卡 / 建议按钮）属于「那一条回复」，见过就该过期，
所以这里也钉住「它们不被存」。
"""

from __future__ import annotations

import datetime
import io

from freeagent.cli.app import CHANNEL_FEISHU, Repl, _ChannelCtx, _Pending
from freeagent.services.repl_state import ReplStateStore


def _ctx(chat_id: str = "oc_1") -> _ChannelCtx:
    return _ChannelCtx(
        chat_id=chat_id, sender_open_id="ou_alice", channel=CHANNEL_FEISHU
    )


def _make(app, chat_id: str = "oc_1") -> Repl:
    return Repl(app, out=io.StringIO(), channel_ctx=_ctx(chat_id))


def _pending(text: str = "把季度报表发给张总") -> _Pending:
    return _Pending(text, "action", ())


class TestPendingSurvivesRestart:
    def test_question_asked_before_the_restart_is_still_waiting(self, app) -> None:
        """重启后那句「工作」必须仍被当成**回答**，不是一条新事务。"""
        first = _make(app)
        first._pending = _pending()
        first._persist_state()

        second = _make(app)  # 新实例 = 重启后的那个
        assert second.restore_state() is True
        assert second._pending is not None
        assert second._pending.text == "把季度报表发给张总"

    def test_answer_after_restart_lands_on_the_original_sentence(self, app) -> None:
        first = _make(app)
        first._pending = _pending()
        first._persist_state()

        role = app.roles.list_roles()[0] if app.roles.list_roles() else None
        if role is None:
            role = app.roles.create("工作")

        second = _make(app)
        second.restore_state()
        second.handle(role.name, check_reminders=False)

        titles = [t.title for t in app.tasks.list_all()]
        assert any("季度报表" in t for t in titles), (
            "回答该落到**原来那句话**上，而不是被丢掉"
        )
        assert role.name not in titles, "角色名被当成一条事务 = 追问白问了"

    def test_last_items_survive(self, app) -> None:
        first = _make(app)
        first._last_items = ["t-1", "t-2"]
        first._persist_state()

        second = _make(app)
        assert second.restore_state() is True
        assert second._last_items == ["t-1", "t-2"], "「第二个」还要能接回去"

    def test_restore_does_not_clobber_live_state(self, app) -> None:
        """常驻 Repl 手里是更新的事实 —— 回读不许把它冲掉。"""
        ReplStateStore(app.conn).save("oc_1", pending_text="盘上的旧问题")

        live = _make(app)
        live._pending = _pending("刚刚才问的那句")
        live.restore_state()
        assert live._pending.text == "刚刚才问的那句"


class TestWhatIsNotStored:
    def test_per_reply_cards_are_not_persisted(self, app) -> None:
        repl = _make(app)
        repl._last_choices = ("/today",)
        repl._last_task_action = ("t-1", "报价单")
        repl._last_suggestions = (("看细节", "/task t-1", "t-1"),)
        repl._persist_state()

        fresh = _make(app)
        fresh.restore_state()
        assert fresh._last_choices == ()
        assert fresh._last_task_action is None
        assert fresh._last_suggestions == (), (
            "卡片属于「那一条回复」，存下来会让下一句无关的话长出上一句的按钮"
        )

    def test_terminal_keeps_nothing_on_disk(self, app) -> None:
        """终端没有 chat_id：进程活着就是会话活着，没有「重启接着答」。"""
        repl = Repl(app, out=io.StringIO())
        repl._pending = _pending("随便一句")
        repl._persist_state()
        rows = app.conn.execute("SELECT count(*) FROM repl_state").fetchone()[0]
        assert rows == 0


class TestSwitchingLinesClearsIt:
    def test_forget_references_drops_the_row(self, app) -> None:
        """换会话之后，盘上不许还留着旧线「在等谁回答」。"""
        repl = _make(app)
        repl._pending = _pending("旧线的问题")
        repl._last_items = ["t-1"]
        repl._persist_state()

        repl.forget_references()
        rows = app.conn.execute("SELECT count(*) FROM repl_state").fetchone()[0]
        assert rows == 0

        fresh = _make(app)
        assert fresh.restore_state() is False


class TestExpiry:
    def test_stale_state_is_treated_as_absent(self, app) -> None:
        """半天前没答的追问，几乎肯定对应另一件事 —— 拿它接今天这句更糟。"""
        store = ReplStateStore(app.conn)
        old = datetime.datetime.now() - datetime.timedelta(hours=30)
        store.save("oc_1", pending_text="上周那句话", now=old)
        assert store.load("oc_1") is None

        repl = _make(app)
        assert repl.restore_state() is False