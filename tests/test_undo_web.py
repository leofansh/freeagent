"""Web 路的撤回（V1.317）：和终端同一句话、同一条闸。

V1.316 只在 Repl 里开了口子，于是「终端能撤、网页不能撤」—— 又一处通道分叉。
这一版把判定提到 `ChatService.respond`，代价是服务**不存状态**：所谓
「刚刚那一条」只能来自客户端回传的 `context_ids`。

所以真正要钉的不是「能撤」，而是**不猜**：

* 上一轮只有一条 → 撤那一条；
* 上一轮给了好几条 → 问是哪一条，一条都不动（删错不可撤销）；
* 上一轮什么都没给 → 说没有可撤的，不假装撤过。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.domain import FreeAgentError
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock
from freeagent.services.intent import UNDO_AMBIGUOUS_REPLY
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    app = build_app(tmp_path / "agent.db", clock=FrozenClock(NOW), energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    yield app, role
    app.close()


def _task(app, role, title="周五前给张总报价单"):
    return app.tasks.create(title, [role.id])


class TestUndoInChat:
    def test_one_id_is_deleted(self, env) -> None:
        app, role = env
        t = _task(app, role)
        reply = app.chat.respond("记错了", context_ids=(t.id,))
        assert app.tasks.list_all() == []
        assert reply.text.startswith("撤掉了")
        assert "报价单" in reply.text

    def test_no_ids_falls_back_to_the_recent_one(self, env) -> None:
        """没有 context_ids（刷新 / 换设备）不再直接说「没东西可撤」（V1.324）：
        回库找最近十分钟那条，恰好一条就撤。"""
        app, role = env
        _task(app, role)
        reply = app.chat.respond("记错了")
        assert reply.text.startswith("撤掉了")
        assert app.tasks.list_all() == []

    def test_several_ids_refuses_to_guess(self, env) -> None:
        """上一轮列了七条，说「记错了」—— 猜一条就等于删错一条。"""
        app, role = env
        a = _task(app, role, "给张总报价单")
        b = _task(app, role, "给李总合同")
        reply = app.chat.respond("记错了", context_ids=(a.id, b.id))
        assert reply.text == UNDO_AMBIGUOUS_REPLY
        assert reply.kind is ChatReplyKind.CLARIFY
        assert len(app.tasks.list_all()) == 2, "不该动任何一条"

    def test_gate_refusal_is_reported_not_swallowed(self, env, monkeypatch) -> None:
        app, role = env
        t = _task(app, role)

        def refuse(task_id):
            raise FreeAgentError("这条正在跑")

        monkeypatch.setattr(app.tasks, "delete_task", refuse)
        reply = app.chat.respond("记错了", context_ids=(t.id,))
        assert reply.kind is ChatReplyKind.CANNOT
        assert "正在跑" in reply.text
        assert "撤掉了" not in reply.text

    def test_still_records_a_correction_sentence(self, env) -> None:
        """「记错了，应该周五交」是改，不是撤 —— 不能被这道闸吃掉。"""
        app, role = env
        _task(app, role)
        before = len(app.tasks.list_all())
        app.chat.respond("记错了，应该是周五交")
        assert len(app.tasks.list_all()) >= before, "更正句被当撤回了"