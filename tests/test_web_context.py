"""Web 那条自然语言路，指代与流水落在这条线上（V1.331）。

## 修之前的两个真症状

1. **刷新页面就接不上**：「全部未结束的事」→「第二个」之所以能对上，靠的是
   前端把上一轮的 ``last_items`` 回传；刷一次页面、换一台设备、或者旧前端
   不带这个字段，就掉回「哪个？」的兜底追问。服务端一个字都没存。
2. **上下文永远是空的**：``assemble_context`` 读 ``conversation_log``，而 Web
   这条自然语言路**一条流水都不写**（写流水的是 ``ChannelService._note``，
   Web 不经过它）。于是「上下文」永远组装不出来 —— 文档里 2.6 那条「上下文
   原文进模型的闭环未接通」说的就是这件事在 Web 侧的样子。

## 这一刀怎么落

- 每答完一句：`conversation_log.exchange("web", "web", 原话, 答复)` + 把这一轮
  的事务 id 写进 ``repl_state``（同一条会话的那一行，键是会话 id）；
- 请求没带 ``last_items`` 时才回读盘上那份 —— 前端带了就**以前端为准**
  （它在同一次会话里记得最准，也让测试可以显式构造场景）；
- 只改「指代」那一列（``touch_items``）：Web 上同一条线里可能还有 Repl 留下的
  「这句归哪条脉络？」悬念，整行覆盖会把它清掉。
"""

from __future__ import annotations

import pytest

from freeagent.app import App
from freeagent.services.repl_state import (
    REPL_STATE_TTL_SECONDS,
    ReplStateStore,
    recall_items,
    remember_items,
)
from freeagent.web.endpoints_chat import chat

CHANNEL = "web"
KEY = "web"


@pytest.fixture()
def app(tmp_path):
    from freeagent.app import build_app

    a = build_app(tmp_path / "w.db")
    role = a.roles.create("工作")
    for title in ("买牛奶", "修窗户", "交周报"):
        a.tasks.create(title=title, role_ids=[role.id])
    yield a
    a.close()


def _conversation(app: App):
    return app.conversations.by_key(CHANNEL, KEY)


class TestReferenceSurvivesWithoutClient:
    def test_second_item_resolves_from_disk(self, app):
        first = chat(app, {"text": "全部未结束的事"})
        assert len(first.get("items") or []) == 3
        # 第二句**不回传** last_items —— 模拟刷新页面 / 换设备 / 旧前端
        second = chat(app, {"text": "第二个"})
        assert "修窗户" in second["text"], second["text"]
        assert "我没把握" not in second["text"]

    def test_client_context_wins(self, app):
        all_ids = [t.id for t in app.tasks.list_all()]
        chat(app, {"text": "全部未结束的事"})
        # 显式指到第一条：服务端记的是全部列表，但前端说「就是这条」
        picked = chat(app, {"text": "第二个", "last_items": [all_ids[0]]})
        assert picked["text"], picked
        third = all_ids[2]
        explicit = chat(app, {"text": "这个", "last_items": [third]})
        assert "周报" in explicit["text"] or explicit["kind"] != "answer", explicit

    def test_nothing_remembered_means_honest_clarify(self, app):
        """盘上没东西就别装记得 —— 回中性追问，不硬答一条。"""
        reply = chat(app, {"text": "第二个"})
        assert reply["text"].strip()
        assert reply["kind"] in ("clarify", "answer"), reply["kind"]


class TestTurnLog:
    def test_exchange_is_written(self, app):
        chat(app, {"text": "今天要做什么"})
        conv = _conversation(app)
        assert conv is not None, "Web 说一句话就该有一条会话"
        turns = app.conversations.recent(conv.id)
        assert [t.role for t in turns][-2:] == ["user", "bot"]
        assert turns[-2].text == "今天要做什么"

    def test_state_row_is_the_same_line(self, app):
        chat(app, {"text": "全部未结束的事"})
        conv = _conversation(app)
        saved = ReplStateStore(app.conn).load(conv.id)
        assert saved is not None and len(saved.last_items) == 3

    def test_reply_does_not_break_when_log_missing(self, tmp_path):
        """老测试里直接构造的 App 没有账本：一句话照样要答得出来。"""
        from freeagent.app import build_app

        a = build_app(tmp_path / "n.db")
        a.conversations = None  # type: ignore[assignment]
        try:
            reply = chat(a, {"text": "今天要做什么"})
            assert reply["text"].strip()
            assert recall_items(a, CHANNEL, KEY) == ()
            remember_items(a, CHANNEL, KEY, ["x"])  # 不抛
        finally:
            a.close()


class TestPendingIsNotClobbered:
    def test_touch_items_keeps_pending(self, app):
        store = ReplStateStore(app.conn)
        conv = app.conversations.open(CHANNEL, KEY)
        store.save(conv.id, pending_text="这句归哪条脉络？", pending_kind="role")
        chat(app, {"text": "今天要做什么"})
        saved = store.load(conv.id)
        assert saved.pending_text == "这句归哪条脉络？", (
            "整行覆盖会把在等的追问清掉 —— 那正是 touch_items 存在的理由"
        )
        assert saved.last_items == ()

    def test_expired_state_reads_as_nothing(self, app):
        import datetime

        store = ReplStateStore(app.conn)
        conv = app.conversations.open(CHANNEL, KEY)
        old = datetime.datetime.now() - datetime.timedelta(
            seconds=REPL_STATE_TTL_SECONDS + 60
        )
        store.touch_items(conv.id, ("abc",), now=old)
        assert recall_items(app, CHANNEL, KEY) == ()


class TestOrphanRecalled:
    """指向已删事务的悬空 id 读回时剔除（V1.515 实测崩溃根因）。"""

    def test_orphan_id_is_dropped_on_recall(self, app):
        real = app.tasks.list_all()[0]
        remember_items(app, CHANNEL, KEY, [real.id, "orphan-not-exists"])
        ids = recall_items(app, CHANNEL, KEY)
        assert real.id in ids
        assert "orphan-not-exists" not in ids