"""聊天流水：说过的每一句话都在，重启也在（设计文档 §〇.9.4 / V1.238）。

守的是什么
----------
会话此前只是 `Repl` 里的一坨内存状态，`ChannelService._repls` 是容量 64 的
LRU —— **重启即丢**。于是「电脑上问一半、手机上接着看」在结构上不可能，
而三端像一个东西，靠的正是会话是一个对象。

这里钉四件事：

1. **同一个键永远同一个会话**（幂等）—— 否则每次重启都会长出新的空会话；
2. 一问一答都进流水，**正序读出来**；
3. 空话不记、超长截断**必须在文本里写出来**（不写，读的人以为当时只说了这些）；
4. 落库之后**换一个连接还读得到** —— 这一条才是这个模块存在的理由。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.services.channel import ChannelService
from freeagent.services.clock import FrozenClock
from freeagent.services.conversation_log import (
    MAX_CHARS,
    ROLE_BOT,
    ROLE_USER,
    ConversationLog,
)
from freeagent.services.sorting import EnergyWindows
from freeagent.storage.db import connect, migrate


def _build(db: Path, clock: FrozenClock) -> App:
    return build_app(db, clock=clock, energy_windows=EnergyWindows())


class TestConversations:
    def test_same_key_is_same_conversation(self, app: App) -> None:
        log = app.conversations
        first = log.open("feishu", "oc_1")
        again = log.open("feishu", "oc_1")
        assert first.id == again.id, "同一个键必须永远是同一条会话"
        assert first.created_at == again.created_at

    def test_different_channel_is_different_conversation(self, app: App) -> None:
        """键是 `channel + external_key` 两列，不是一列。

        同名的 chat_id 出现在两条通道上不算同一条会话 —— 少了 channel 这一列，
        终端那条 ``local`` 和某个群撞名就会把两摊话混成一摊。
        """
        log = app.conversations
        assert log.open("feishu", "x").id != log.open("terminal", "x").id

    def test_title_is_first_impression_only(self, app: App) -> None:
        log = app.conversations
        conv = log.open("feishu", "oc_1", title="修报价单")
        log.open("feishu", "oc_1", title="别的什么")
        assert log.list_recent()[0].title == "修报价单", (
            "后来的那句不该静默覆盖第一印象；要改走 rename"
        )
        log.rename(conv.id, "改成这个")
        assert log.list_recent()[0].title == "改成这个"


class TestTurns:
    def test_exchange_lands_in_order(self, app: App) -> None:
        log = app.conversations
        log.exchange("feishu", "oc_1", "明天交材料", "已记下")
        conv = log.open("feishu", "oc_1")
        turns = log.recent(conv.id)
        assert [t.role for t in turns] == [ROLE_USER, ROLE_BOT]
        assert [t.text for t in turns] == ["明天交材料", "已记下"]
        assert list(turns) == sorted(turns, key=lambda t: t.seq), "必须正序"

    def test_limit_keeps_the_newest(self, app: App) -> None:
        log = app.conversations
        for i in range(5):
            log.exchange("feishu", "oc_1", f"第{i}句", f"回{i}")
        conv = log.open("feishu", "oc_1")
        turns = log.recent(conv.id, limit=2)
        assert [t.text for t in turns] == ["第4句", "回4"]

    def test_empty_words_are_not_written(self, app: App) -> None:
        """空回执（被拒、重复投递）不进账本 —— 它只会制造噪音。"""
        log = app.conversations
        conv = log.open("feishu", "oc_1")
        log.append(conv.id, ROLE_BOT, "   ")
        assert log.recent(conv.id) == ()

    def test_long_text_is_clipped_and_it_says_so(self, app: App) -> None:
        log = app.conversations
        conv = log.open("feishu", "oc_1")
        log.append(conv.id, ROLE_USER, "长" * (MAX_CHARS + 10))
        body = log.recent(conv.id)[0].text
        assert body.startswith("长" * 10)
        assert "截断" in body, "截断必须写在文本里，否则读的人以为当时只说了这些"

    def test_newest_conversation_first(self, app: App) -> None:
        log = app.conversations
        log.exchange("feishu", "a", "一", "好")
        log.exchange("feishu", "b", "二", "好")
        assert [c.external_key for c in log.list_recent()][:2] == ["b", "a"]


class TestBindings:
    """会话不可变、绑定可变（V1.241 / 设计文档 §〇.10.2）。

    这一层守的是「一个位置现在指着哪条会话」：`/new` 改的是指向，不是会话。
    如果哪天有人把唯一索引加回来，`reopen` 会直接抛约束错误 —— 那正是
    这些用例存在的原因。
    """

    def test_open_is_idempotent_through_binding(self, app: App) -> None:
        log = app.conversations
        conv = log.open("feishu", "chat:oc_1")
        assert log.by_key("feishu", "chat:oc_1") is not None
        assert log.by_key("feishu", "chat:oc_1").id == conv.id
        assert log.by_key("feishu", "chat:oc_other") is None, (
            "没绑过的位置不该凭空有一条会话"
        )

    def test_reopen_moves_the_cursor_and_keeps_the_old_line(self, app: App) -> None:
        log = app.conversations
        old = log.open("feishu", "chat:oc_1")
        log.exchange("feishu", "chat:oc_1", "旧线第一句", "好")

        fresh = log.reopen("feishu", "chat:oc_1")
        assert fresh.id != old.id
        assert log.by_key("feishu", "chat:oc_1").id == fresh.id, "光标必须移到新线"
        assert [t.text for t in log.recent(old.id)] == ["旧线第一句", "好"], (
            "旧线不删不改 —— 它只是不再被绑定指向"
        )

    def test_one_key_can_hold_several_conversations(self, app: App) -> None:
        """这条钉的是「v40 那条唯一索引已经拿掉」：同一个键要能有多条历史。

        拿掉它的理由不是美观：`/new` 要在同一个位置上开新线，唯一索引会让
        它撞约束 —— 症状是「一说 /new 就报错」，而不是静默。
        """
        log = app.conversations
        log.open("feishu", "chat:oc_1")
        log.reopen("feishu", "chat:oc_1")
        same_key = [c for c in log.list_recent() if c.external_key == "chat:oc_1"]
        assert len(same_key) == 2

    def test_exchange_follows_the_binding(self, app: App) -> None:
        """切段之后说的话进**新**会话 —— 否则「/new」只是换了个名字。"""
        log = app.conversations
        log.reopen("feishu", "chat:oc_1")
        log.exchange("feishu", "chat:oc_1", "新线第一句", "好")
        current = log.by_key("feishu", "chat:oc_1")
        assert [t.text for t in log.recent(current.id)] == ["新线第一句", "好"]


class TestUpgradeFromV40:
    def test_old_conversations_get_a_binding_on_upgrade(self, tmp_path: Path) -> None:
        """v40 → v41 的回填：老会话必须自己认领一个绑定。

        不回填的症状很难查 —— 升级后第一次 `open()` 找不到绑定，于是给每条
        老会话**再造一条新的**，用户看到的是「流水全没了」，而库里数据好好的。
        """
        db = tmp_path / "agent.db"
        conn = connect(db)
        try:
            migrate(conn, target=40)   # 一个精确的 v40 库：有 conversations、没有绑定表
            now = "2026-01-01T00:00:00"
            conn.execute(
                "INSERT INTO conversations (id, channel, external_key, title,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("legacy", "feishu", "oc_old", "", now, now),
            )
            conn.commit()

            migrate(conn)              # 升到当前版本
            log = ConversationLog(conn, FrozenClock(datetime(2026, 1, 2, 9, 0)))
            assert log.by_key("feishu", "oc_old").id == "legacy"
        finally:
            conn.close()


class TestGuardAndKeys:
    """话题 → 会话的四条判据（V1.241 / 设计文档 §〇.10.4）。

    这一组守的是一个**不对称**：机器人自己开的话题必须归主线，用户自己
    新建的话题才算新会话。判错的两种方向代价不同 ——
    把我们的卡当用户话题，用户在卡下回一句就断线（最常见的动作）；
    把用户话题当主线，只是「新话题没有独立上下文」（少一个功能）。
    所以**不确定就归主线**，用例把这条也钉住了。
    """

    def _channel(self, app: App) -> ChannelService:
        return ChannelService(
            app, allowed_senders=frozenset({"ou_me"}), channel="feishu"
        )

    def test_remember_root_links_message_to_conversation(self, app: App) -> None:
        log = app.conversations
        conv = log.open("feishu", "oc_1")
        log.remember_root("om_card_1", conv.id, "oc_1")
        log.remember_root("om_card_1", conv.id, "oc_1")   # 幂等
        assert log.owner_of_root("om_card_1").id == conv.id
        assert log.owner_of_root("om_unknown") is None

    def test_flat_message_belongs_to_the_main_line(self, app: App) -> None:
        channel = self._channel(app)
        assert channel.conversation_key("oc_1") == "oc_1"

    def test_our_own_card_thread_belongs_to_main_line(self, app: App) -> None:
        """我们发的卡自己就是话题根 —— 在它下面说话**不能**算新会话。"""
        log = app.conversations
        conv = log.open("feishu", "oc_1")
        log.remember_root("om_card_1", conv.id, "oc_1")

        channel = self._channel(app)
        assert channel.conversation_key("oc_1", "om_card_1") == "oc_1"

    def test_user_created_topic_gets_its_own_key(self, app: App) -> None:
        """用户对**自己**的消息创建话题 → 新会话，键是那条消息的 id。"""
        channel = self._channel(app)
        key = channel.conversation_key(
            "oc_1", "om_user_msg", root_sender="ou_me", sender_open_id="ou_me"
        )
        assert key == "om_user_msg"

    def test_unknown_root_falls_back_to_main_line(self, app: App) -> None:
        """查不出发送者（接口失败 / 老卡）时归主线 —— 失败方向是保守的那个。"""
        channel = self._channel(app)
        assert channel.conversation_key("oc_1", "om_unknown") == "oc_1"
        assert channel.conversation_key(
            "oc_1", "om_unknown", root_sender="ou_someone_else",
            sender_open_id="ou_me",
        ) == "oc_1"

    def test_known_user_topic_keeps_its_key_afterwards(self, app: App) -> None:
        """认过一次之后就不再反查：第二条消息直接按已建的绑定走。"""
        channel = self._channel(app)
        app.conversations.open("feishu", "om_user_msg")
        assert channel.conversation_key("oc_1", "om_user_msg") == "om_user_msg"

    def test_topic_and_main_line_do_not_mix(self, app: App) -> None:
        """两条线的流水互不相干 —— 这才是「一个话题一个上下文」。"""
        channel = self._channel(app)
        channel.handle("oc_1", "ou_me", "主线第一句")
        channel.handle(
            "oc_1", "ou_me", "话题里第一句", conversation_key="om_user_msg"
        )

        main = app.conversations.by_key("feishu", "oc_1")
        topic = app.conversations.by_key("feishu", "om_user_msg")
        assert [t.text for t in app.conversations.recent(main.id)][0] == "主线第一句"
        assert [t.text for t in app.conversations.recent(topic.id)][0] == "话题里第一句"

    def test_each_conversation_has_its_own_repl(self, app: App) -> None:
        """指代不串台：两个话题各一个 `Repl`，不是共用一个。"""
        channel = self._channel(app)
        channel.handle("oc_1", "ou_me", "主线一句")
        channel.handle("oc_1", "ou_me", "话题一句", conversation_key="om_user_msg")
        assert set(channel._repls) == {"oc_1", "om_user_msg"}


class TestSentRootHook:
    """发卡即登记（V1.245）：登记不是每个发卡点自己写一行。

    漏一处的症状不是报错，而是「用户恰好在那张卡下面回了一句」时掉进一条
    新会话 —— 指代全断、没有任何提示。所以把钩子挂在发送器上，用一条
    用例钉住「发卡函数真的会调它」，再用一条钉住「调不通不许把消息带崩」。
    """

    def _sender(self, msg_id: str = "om_card_1", *, chat_id: str = ""):
        from freeagent.feishu.config import FeishuConfig, SecretStr
        from freeagent.feishu.sender import FeishuSender

        def transport(url, payload, headers, timeout):
            import json as _json

            if "tenant_access_token" in url:
                return _json.dumps(
                    {"code": 0, "msg": "ok", "tenant_access_token": "t", "expire": 7200}
                )
            data = {"message_id": msg_id}
            if chat_id:
                # 真实响应里的 message 资源本来就带 chat_id（V1.250）。
                data["chat_id"] = chat_id
            return _json.dumps({"code": 0, "msg": "ok", "data": data})

        return FeishuSender(
            FeishuConfig(
                app_id="cli_x",
                app_secret=SecretStr("s", label="FEISHU_APP_SECRET"),
                allowed_users=frozenset({"ou_me"}),
                domain="feishu",
                reminder_poll=60.0,
            ),
            transport=transport,
        )

    def test_menu_card_registers_itself(self) -> None:
        from freeagent.feishu.sender import send_menu_card

        seen: list[tuple[str, str]] = []
        sender = self._sender("om_card_9")
        sender.on_sent = lambda mid, chat: seen.append((mid, chat))

        send_menu_card(
            sender, open_id="ou_me", subject="随便说", items=[("今天", "/today")],
            chat_id="oc_1",
        )
        assert seen == [("om_card_9", "oc_1")], (
            "发出去就得登记 —— 用户在这张卡下面回一句是最常见的动作"
        )

    def test_hook_failure_does_not_break_sending(self) -> None:
        from freeagent.feishu.sender import send_menu_card

        sender = self._sender("om_card_2")

        def boom(mid, chat):
            raise RuntimeError("登记挂了")

        sender.on_sent = boom
        mid = send_menu_card(
            sender, open_id="ou_me", subject="随便说", items=[("今天", "/today")],
            chat_id="oc_1",
        )
        assert mid == "om_card_2", "登记是账，消息已经发出去了 —— 不能反过来报错"

    def test_unknown_chat_is_not_registered(self, app: App) -> None:
        """私聊发到 open_id 的那几条卡拿不到 chat —— 宁可不登记，也不能记到空键上。"""
        channel = ChannelService(
            app, allowed_senders=frozenset({"ou_me"}), channel="feishu"
        )
        channel.remember_card_root("om_card_x", "")
        assert app.conversations.owner_of_root("om_card_x") is None

    def test_open_id_card_registers_where_it_actually_landed(self) -> None:
        """V1.250：发到 open_id 的卡也能登记 —— chat_id 从**响应**里取。

        V1.245 当时写的是「拿不到 chat_id」，其实那是调用方视角：飞书的
        发送响应 ``data`` 就是一个 message 资源，私聊也带 ``chat_id``。
        不取它的代价是这类卡下面每次追问都要多打一次 ``message_sender``
        反查「这条根是谁发的」。
        """
        seen: list[tuple[str, str]] = []
        sender = self._sender("om_appr_1", chat_id="oc_dm_9")
        sender.on_sent = lambda mid, chat: seen.append((mid, chat))

        sender.send_approval_card(
            open_id="ou_me", subject="跑个命令", detail="rm -rf /tmp/x",
            credential="c1", ttl_seconds=60,
        )
        assert seen == [("om_appr_1", "oc_dm_9")], "私聊卡也得登记得上"

    def test_response_chat_id_beats_the_one_we_passed(self) -> None:
        """响应是「飞书说发到哪儿」，参数是「我们以为发到哪儿」—— 前者赢。

        两者不等时的形状：一次发到 ``open_id``、参数里塞的是群会话。
        按参数登记会把「在卡下回一句」接到别人的线上，且没有任何报错。
        """
        from freeagent.feishu.sender import send_menu_card

        seen: list[tuple[str, str]] = []
        sender = self._sender("om_card_7", chat_id="oc_real")
        sender.on_sent = lambda mid, chat: seen.append((mid, chat))

        send_menu_card(
            sender, open_id="ou_me", subject="随便说", items=[("今天", "/today")],
            chat_id="oc_guessed",
        )
        assert seen == [("om_card_7", "oc_real")]

    def test_progress_card_to_open_id_registers_too(self) -> None:
        """进度卡是整条委派最上面那张；发私聊那一路从前没登记。"""
        from freeagent.feishu.config import FeishuConfig, SecretStr
        from freeagent.feishu.sender import FeishuSender

        def transport(url, payload, headers, timeout):
            import json as _json

            if "tenant_access_token" in url:
                return _json.dumps(
                    {"code": 0, "msg": "ok", "tenant_access_token": "t", "expire": 7200}
                )
            if "/cardkit/v1/cards" in url:
                return _json.dumps({"code": 0, "msg": "ok", "data": {"card_id": "c_1"}})
            return _json.dumps({
                "code": 0, "msg": "ok",
                "data": {"message_id": "om_prog_1", "chat_id": "oc_dm_9"},
            })

        sender = FeishuSender(
            FeishuConfig(
                app_id="cli_x",
                app_secret=SecretStr("s", label="FEISHU_APP_SECRET"),
                allowed_users=frozenset({"ou_me"}),
                domain="feishu",
                reminder_poll=60.0,
            ),
            transport=transport,
        )
        seen: list[tuple[str, str]] = []
        sender.on_sent = lambda mid, chat: seen.append((mid, chat))

        card = sender.send_progress_card(
            open_id="ou_me", title="改一版", project="p", chat_id="",
        )
        assert card.message_id == "om_prog_1"
        assert seen == [("om_prog_1", "oc_dm_9")]

    def test_bridge_wires_the_hook(self, app: App) -> None:
        """钩子必须真的挂上：挂在 ChannelService 上而没接到发送器，等于没做。"""
        from freeagent.feishu.bridge import FeishuBridge

        sender = self._sender()
        assert sender.on_sent is None
        bridge = FeishuBridge(  # noqa: F841 - 只为构造期接线
            channel=ChannelService(
                app, allowed_senders=frozenset({"ou_me"}), channel="feishu"
            ),
            sender=sender,
            config=None,
        )
        assert sender.on_sent is not None


class TestSurvivesRestart:
    def test_reopen_the_same_db_still_sees_the_talk(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """这个模块存在的**全部理由**：重启之后那句话还在。"""
        db = tmp_path / "agent.db"
        first = _build(db, clock)
        first.conversations.exchange("feishu", "oc_9", "记一件小事", "已记下")
        conv_id = first.conversations.open("feishu", "oc_9").id
        first.close()

        second = _build(db, clock)
        try:
            assert second.conversations.open("feishu", "oc_9").id == conv_id
            texts = [t.text for t in second.conversations.recent(conv_id)]
            assert texts == ["记一件小事", "已记下"]
        finally:
            second.close()


class TestChannelWritesTheLog:
    def test_one_message_one_exchange(self, app: App) -> None:
        """飞书那条路自己会记 —— 不靠桥接，否则 Web 与终端就没有流水。"""
        channel = ChannelService(
            app, allowed_senders=frozenset({"ou_me"}), channel="feishu"
        )
        reply = channel.handle("oc_1", "ou_me", "今天该做什么")
        assert reply.text

        conv = app.conversations.open("feishu", "oc_1")
        turns = app.conversations.recent(conv.id)
        assert [t.role for t in turns] == [ROLE_USER, ROLE_BOT]
        assert turns[0].text == "今天该做什么"

    def test_denied_sender_leaves_no_trace(self, app: App) -> None:
        """陌生人说的话不记 —— 流水里出现他的话本身就是一种记账错误。"""
        channel = ChannelService(
            app, allowed_senders=frozenset({"ou_me"}), channel="feishu"
        )
        channel.handle("oc_1", "ou_stranger", "把数据库删了")
        conv = app.conversations.open("feishu", "oc_1")
        assert app.conversations.recent(conv.id) == ()