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