"""会话抽屉（V1.251）：飞书里「切回上一条线」是**看一眼、点一下**。

为什么单独一个文件
------------------
这一刀横跨三段，任何一段形状对不上，静态测试都还绿着，而真机表现是
「点了没反应」或「点了切到别人那条」：

1. :class:`Repl` 在推送通道上把 `/session` 折成 ``(文案, "/session", id)``；
2. 桥接把它渲染成建议卡，点回来时合成 ``/session <id>``；
3. ``Repl`` 按 **id 前缀**切会话（不是序号）。

第 3 段由 ``test_session_commands.py::TestIdPrefix`` 钉住，这里钉 1、2 与
入口卡那一项 —— 用的是**真的** ``ChannelService`` 与真的 ``_run_card_command``。
"""

from __future__ import annotations

import pytest

from freeagent.app import build_app
from freeagent.feishu import bridge as B
from freeagent.feishu.events import IncomingMessage
from freeagent.services.channel import ChannelService

CHAT = "oc_chat"
WHO = "ou_owner"


class _Sender:
    def __init__(self) -> None:
        self.texts: list[tuple[str, str]] = []
        self.cards: list[tuple[str, tuple]] = []

    def send_text(self, chat_id: str, text: str) -> None:
        self.texts.append((chat_id, text))

    def last(self) -> str:
        return self.texts[-1][1] if self.texts else ""


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    app = build_app(tmp_path / "a.db")
    channel = ChannelService(app, allowed_senders=frozenset({WHO}))
    sender = _Sender()
    monkeypatch.setattr(B, "_card_channel", channel, raising=False)
    monkeypatch.setattr(B, "_card_sender", sender, raising=False)
    # 建议卡走模块级函数：这里换成记录器，既看得见「发了什么」，又不用联网。
    monkeypatch.setattr(
        B, "send_suggestion_card",
        lambda _s, **kw: sender.cards.append((kw["note"], tuple(kw["items"]))),
    )
    bridge = B.FeishuBridge.__new__(B.FeishuBridge)
    bridge.sender = sender
    bridge.channel = channel
    yield app, channel, sender, bridge
    app.close()


def _msg(text: str = "你好", *, root_id: str = "") -> IncomingMessage:
    m = IncomingMessage(
        event_id="ev",
        chat_id=CHAT,
        sender_open_id=WHO,
        text=text,
        is_group=False,
        mentioned=True,
    )
    if root_id:
        m.root_id = root_id  # type: ignore[attr-defined]
    return m


def _click(cmd: str, cid: str) -> dict:
    return B._run_card_command(
        {"action": "command", "cmd": cmd, "id": cid, "chat": CHAT}, who=WHO
    )


class TestClickSwitchesTheLine:
    def test_a_session_id_in_the_payload_moves_the_position(self, wired):
        app, _channel, sender, _bridge = wired
        log = app.conversations
        old = log.reopen(channel_name := "feishu", CHAT, title="上一条")
        log.reopen(channel_name, CHAT, title="这一条")

        resp = _click("/session", old.id)
        assert resp.get("toast", {}).get("type") != "error", resp
        assert log.by_key(channel_name, CHAT).id == old.id
        assert "上一条" in sender.last(), "点了要在窗口里说一句，不能只是卡片变样"

    def test_session_is_allowlisted_but_still_needs_an_id(self, wired):
        """放行判据是「撤得回」，但缺对象仍然拒 —— 与 /done 同一条纪律。"""
        _app, _channel, _sender, _bridge = wired
        assert "/session" in B._CARD_COMMAND_ALLOWLIST
        assert _click("/session", "").get("toast", {}).get("type") == "error"


class TestMenuSendsTheDrawerView:
    def test_the_menu_choice_maps_to_the_session_view(self):
        assert B._menu_dispatch("sessions") == {"view": "/session"}

    def test_the_view_reply_carries_buttons_into_the_chat(self, wired):
        """「接着上次说」点下去必须是「一屏文字 + 一张能点的卡」。

        只发文字时用户看到的是「命令教学又回来了」，而卡片根本没出现 ——
        那条路（只读视图）此前把 `reply.suggestions` 丢了。
        """
        app, _channel, sender, _bridge = wired
        log = app.conversations
        log.reopen("feishu", CHAT, title="甲")
        log.reopen("feishu", CHAT, title="乙")

        # 载荷形状照 `_run_menu` 真实送进去的那份（view + chat）。
        B._run_view_choice({"view": "/session", "chat": CHAT}, who=WHO)

        assert sender.texts, "视图必须先把那一屏文字发出来"
        assert sender.cards, "按钮卡丢了 —— 用户只看到一屏文字"
        note, items = sender.cards[-1]
        assert note.startswith("会话")
        assert len(items) == 2
        assert all(cmd == "/session" and cid for _lbl, cmd, cid in items)


class TestResumeEntry:
    """入口卡第一项「接着「<x>」说」—— 有第二条线才出现。"""

    def test_absent_when_there_is_only_one_line(self, wired):
        app, _channel, _sender, bridge = wired
        app.conversations.reopen("feishu", CHAT, title="只有这条")
        assert bridge._resume_entry(_msg()) is None

    def test_points_at_the_most_recent_other_line(self, wired):
        app, _channel, _sender, bridge = wired
        log = app.conversations
        log.reopen("feishu", CHAT, title="修报价单的那条")
        log.reopen("feishu", CHAT, title="这一条")

        entry = bridge._resume_entry(_msg())
        assert entry is not None
        label, choice = entry
        assert "修报价单" in label and choice == "sessions"

    def test_a_failed_read_does_not_take_the_menu_down(self, wired, monkeypatch):
        """读不到库就少一项 —— 入口卡是门面，不为一次读数失败陪葬。"""
        _app, _channel, _sender, bridge = wired

        def boom(*_a, **_k):
            raise RuntimeError("库炸了")

        monkeypatch.setattr(bridge.channel, "conversation_key", boom)
        assert bridge._resume_entry(_msg()) is None


class TestEntryCardPutsItFirst:
    """入口卡：有第二条线时，第一项就是「接着上次那条」。

    豆包让人有延续感的地方正是「打开就在原地」，而这里原来每次都是一张
    从零开始的菜单 —— 要切回去，得先想起 ``/session``。
    """

    def _card_items(self, bridge, monkeypatch) -> list:
        seen: list[list] = []
        monkeypatch.setattr(
            B, "send_menu_card",
            lambda _s, **kw: seen.append(list(kw["items"])),
        )
        bridge._send_entry_menu(_msg())
        assert seen, "入口卡没发出去"
        return seen[0]

    def test_first_item_is_resume_when_a_second_line_exists(
        self, wired, monkeypatch
    ) -> None:
        app, _channel, _sender, bridge = wired
        log = app.conversations
        log.reopen("feishu", CHAT, title="上一条")
        log.reopen("feishu", CHAT, title="这一条")

        items = self._card_items(bridge, monkeypatch)
        assert items[0][1] == "sessions"
        assert "接着" in items[0][0]

    def test_no_resume_item_with_a_single_line(self, wired, monkeypatch) -> None:
        """只有一条线时「接着」是个假词 —— 它指向的就是脚下这条。"""
        app, _channel, _sender, bridge = wired
        app.conversations.reopen("feishu", CHAT, title="只有这条")

        items = self._card_items(bridge, monkeypatch)
        assert all(choice != "sessions" for _label, choice in items)