"""待答状态跨进程活着：问过的话与指代的对象（设计文档 §〇.10.10 / V1.246）。

守的是什么
----------
`Repl` 是进程里的对象，桥接一重启就没了。丢掉的东西里有两样**不是快照**：

1. 「这句归哪条脉络？」已经问出去、还没答 —— 丢了之后用户那句「工作」
   会被当成一条新事务记下来。**不报错，只是记错了**；
2. 「第二个」指的是谁 —— 丢了之后指代掉回兜底，用户得重新问一遍。

其余（选项卡 / 动作卡 / 建议按钮）属于「那一条回复」，见过就该过期，
所以这里也钉住「它们不被存」。

v43 起键是**会话 id**（不是位置），于是还多守两条：换会话**不删**上一条线
的状态（切回来接得上），以及**同一个位置的两次进入读的是同一行**。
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


def _key(app, chat_id: str = "oc_1") -> str:
    """这个位置当前指着的**会话 id** —— v43 起落盘的键就是它。"""
    return app.conversations.open(CHANNEL_FEISHU, chat_id).id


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
        ReplStateStore(app.conn).save(_key(app), pending_text="盘上的旧问题")

        live = _make(app)
        live._pending = _pending("刚刚才问的那句")
        live.restore_state()
        assert live._pending.text == "刚刚才问的那句"


class TestTheSentenceOutlivesTheScreen:
    """V1.351：空屏**不清**「最近提到过的事」。

    真机复现的四轮（``tools/debug_one.py`` 跑的）：

        记一下：明天下午三点给张总回电话   → 记下了
        刚才说的那条是哪天               → 对（指代当时还能用）
        我今天该做什么                   → 今天没排事，**屏幕空了**
        刚才那个改到周五                 → 「对不上具体是哪一条」

    因为「第二个」与「刚才那个」共用一份 id，空屏把话的落点一起清掉了。
    """

    def test_named_survives_an_empty_screen(self, app) -> None:
        store = ReplStateStore(app.conn)
        store.touch_items(_key(app), ("t-1",))
        # 下一轮：一屏是空的（今天没排事），但**话还在**。
        store.touch_items(_key(app), ())
        saved = store.load(_key(app))
        assert saved is not None
        assert saved.last_items == (), "「第二个」确实没了 —— 屏幕是空的"
        assert saved.named_items == ("t-1",), "「刚才那个」还得指得到"

    def test_a_new_screen_replaces_the_old_reference(self, app) -> None:
        store = ReplStateStore(app.conn)
        store.touch_items(_key(app), ("t-1",))
        store.touch_items(_key(app), ("t-2", "t-3"))
        saved = store.load(_key(app))
        assert saved.last_items == ("t-2", "t-3")
        assert saved.named_items == ("t-2", "t-3"), "说了别的事，「刚才」就跟着换"

    def test_old_rows_with_a_bare_array_still_read(self, app) -> None:
        """V1.350 及以前的行是裸数组 —— 升级后照样读得出来。"""
        app.conn.execute(
            "INSERT OR REPLACE INTO repl_state (session_key, pending_text,"
            " pending_kind, last_items, updated_at) VALUES (?, '', '', ?, ?)",
            (_key(app), '["t-1"]', datetime.datetime.now().isoformat()),
        )
        app.conn.commit()
        saved = ReplStateStore(app.conn).load(_key(app))
        assert saved.last_items == ("t-1",)
        assert saved.named_items == ()

    def test_the_two_references_take_separate_arguments(self, app) -> None:
        store = ReplStateStore(app.conn)
        store.save(_key(app), last_items=("t-1",), named_items=("t-2",))
        saved = store.load(_key(app))
        assert (saved.last_items, saved.named_items) == (("t-1",), ("t-2",))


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
        """终端没有会话位置：进程活着就是会话活着，没有「重启接着答」。"""
        repl = Repl(app, out=io.StringIO())
        repl._pending = _pending("随便一句")
        repl._persist_state()
        rows = app.conn.execute("SELECT count(*) FROM repl_state").fetchone()[0]
        assert rows == 0


class TestSwitchingLines:
    def test_forget_references_keeps_the_line_state_on_disk(self, app) -> None:
        """清内存的指代，**不删**那条线上盘的状态（v43 改掉了旧行为）。

        旧口径（位置）删行是对的：位置换了，那行就该没了。会话口径下删行
        等于「切走就把这条线等你回答的那句话扔掉」—— 切回来接不上，跨端
        续聊也就无从谈起。
        """
        repl = _make(app)
        repl._pending = _pending("旧线的问题")
        repl._last_items = ["t-1"]
        repl._persist_state()

        repl.forget_references()
        rows = app.conn.execute("SELECT count(*) FROM repl_state").fetchone()[0]
        assert rows == 1, "线还在，它的状态就该还在"

        # 同一个位置再进来（= 切回来的那条线）：状态接得上。
        again = _make(app)
        assert again.restore_state() is True
        assert again._pending.text == "旧线的问题"

    def test_switching_away_and_back_restores_the_waiting_question(self, app) -> None:
        """`switch_conversation()` 先清后读：接回来的是**这条线**在等的。"""
        line_a = _make(app)
        line_a._pending = _pending("A 线在等回答")
        line_a._persist_state()

        # 开新线：位置换了，A 线的状态留在盘上。
        app.conversations.reopen(CHANNEL_FEISHU, "oc_1", title="B")
        line_b = _make(app)
        assert line_b.switch_conversation() == ""
        assert line_b._pending is None, "新线不该继承旧线的追问"

        # 切回 A：清掉刚才的，接上 A 自己的。
        a = app.conversations.list_recent(limit=10)
        back = [c for c in a if c.title != "B"][0]
        app.conversations.bind(CHANNEL_FEISHU, "oc_1", back.id)
        assert line_b.switch_conversation() == "A 线在等回答"


class TestExpiry:
    def test_stale_state_is_treated_as_absent(self, app) -> None:
        """半天前没答的追问，几乎肯定对应另一件事 —— 拿它接今天这句更糟。"""
        store = ReplStateStore(app.conn)
        old = datetime.datetime.now() - datetime.timedelta(hours=30)
        store.save(_key(app), pending_text="上周那句话", now=old)
        assert store.load(_key(app)) is None

        repl = _make(app)
        assert repl.restore_state() is False


class TestSchemaKeyIsTheSession:
    """v43：两张表的键叫 ``session_key``，而且这次改名**必须能重放**。"""

    def test_both_tables_name_the_key_after_the_line(self, app) -> None:
        for table in ("repl_state", "plan_sessions"):
            cols = {r[1] for r in app.conn.execute(f"PRAGMA table_info({table})")}
            assert "session_key" in cols, f"{table} 的键还叫「位置」"
            assert "chat_id" not in cols, f"{table} 里还留着 chat_id"

    def test_old_rows_survive_the_rename(self, tmp_path) -> None:
        """v42 的库升上来：行还在，只是键那一列换了名字（**不搬迁、不丢弃**）。"""
        from freeagent.storage.db import connect, migrate

        conn = connect(tmp_path / "v42.db")
        try:
            migrate(conn, 42)
            conn.execute(
                "INSERT INTO repl_state (chat_id, pending_text, pending_kind,"
                " last_items, updated_at) VALUES"
                " ('chat:oc_1', '老问题', 'action', '[]', '2026-12-01T00:00:00')")
            conn.commit()
            migrate(conn)
            row = conn.execute(
                "SELECT session_key, pending_text FROM repl_state").fetchone()
            assert (row[0], row[1]) == ("chat:oc_1", "老问题")
        finally:
            conn.close()

    def test_rewound_version_number_does_not_explode(self, tmp_path) -> None:
        """版本号被手工退回后重放 —— ``RENAME COLUMN`` 没有 ``IF NOT EXISTS``，

        靠 :data:`_PY_STEPS` 里那一步自己判。这条钉的是「改列名不是一次性动作」。
        """
        from freeagent.storage.db import SCHEMA_VERSION, connect, migrate

        conn = connect(tmp_path / "rewound.db")
        try:
            migrate(conn)
            conn.execute("PRAGMA user_version = 42")
            conn.commit()
            migrate(conn)  # 不得抛 no such column: chat_id
            assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        finally:
            conn.close()