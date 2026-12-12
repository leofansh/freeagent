"""``/ask`` 带上最近几句对话（V1.294）。

要有流水才谈得上「指代」：此前 ``/ask`` 只带记忆，执行器对「它」一无所知，
只能反问或猜。这里钉四件事：**只带流水**（焦点 / 待归属 / 事务不许过去）、
抬头写明「不是待办」、带了就说、读不到流水时问答照常。
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services import ask as ask_mod
from freeagent.services.clock import FrozenClock
from freeagent.services.context import ContextSnapshot, ContextTurn, turns_text
from freeagent.services.conversation_log import ROLE_BOT, ROLE_USER
from freeagent.services.sorting import EnergyWindows


@pytest.fixture()
def repl(tmp_path: Path, clock: FrozenClock, monkeypatch):
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    seen: dict = {}

    def _fake(question, *, context="", **kw):
        seen["question"] = question
        seen["context"] = context
        return ask_mod.AskOutcome(ok=True, text="答")

    monkeypatch.setattr(ask_mod, "ask_executor", _fake)
    r = Repl(app, out=buf)
    try:
        yield r, buf, seen
    finally:
        app.close()


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


def _exchange(app: App, said: str, answered: str) -> None:
    """在终端那条线上写一组问答（与 Repl 的定位口径一致）。"""
    conv = app.conversations.open("terminal", "terminal:local")
    app.conversations.append(conv.id, ROLE_USER, said)
    app.conversations.append(conv.id, ROLE_BOT, answered)


class TestAskCarriesTurns:
    def test_previous_sentence_reaches_the_executor(self, repl) -> None:
        r, buf, seen = repl
        _exchange(r.app, "登录服务在哪个目录？", "在 services/login")
        _run(r, buf, "/ask 它用的是哪个框架？")
        assert "登录服务在哪个目录？" in seen["context"], "上一句没带过去"

    def test_header_says_not_a_todo(self, repl) -> None:
        """抬头必须写明「只用来理解指代，不是待办」—— 不然执行器拿闲聊当任务。"""
        r, buf, seen = repl
        _exchange(r.app, "上一句", "答")
        _run(r, buf, "/ask 它呢？")
        assert "只用来理解指代" in seen["context"]
        assert "不是待办" in seen["context"]

    def test_flow_does_not_drop_read_only_discipline(self, repl) -> None:
        """只带流水：焦点、待归属、事务标题都不许跟过去。"""
        r, buf, seen = repl
        _exchange(r.app, "上一句", "答")
        role = r.app.roles.create("工作")
        t = r.app.tasks.create("改登录页", [role.id])
        r._last_items = [t.id]
        r._pending_delegate = ("OpenMOS", "把登录页改成账号密码")
        _run(r, buf, "/ask 它呢？")
        assert "改登录页" not in seen["context"], "事务跟过去了 —— /ask 只问一句"
        assert "OpenMOS" not in seen["context"], "焦点跟过去了"
        assert "待归属" not in seen["context"]

    def test_user_is_told_the_flow_was_carried(self, repl) -> None:
        r, buf, _seen = repl
        _exchange(r.app, "上一句", "答")
        out = _run(r, buf, "/ask 它呢？")
        assert "句对话" in out
        assert "不是待办" in out

    def test_no_flow_means_no_noise(self, repl) -> None:
        r, buf, seen = repl
        out = _run(r, buf, "/ask 这个项目是干什么的？")
        assert seen["context"] == ""
        assert "句对话" not in out


class TestTurnsText:
    def test_empty_snapshot_renders_empty(self) -> None:
        assert turns_text(ContextSnapshot()) == ""

    def test_labels_me_and_assistant(self) -> None:
        snap = ContextSnapshot(
            turns=(ContextTurn(role=ROLE_USER, text="问"), ContextTurn(role=ROLE_BOT, text="答"))
        )
        text = turns_text(snap)
        assert "我：问" in text and "助手：答" in text

    def test_memory_and_focus_are_not_included(self) -> None:
        """这个渲染器**只**认流水：别的东西由调用方决定带不带。"""
        snap = ContextSnapshot(
            turns=(ContextTurn(role=ROLE_USER, text="问"),),
            memory="偏好：先看现金流。",
            focus="等你补委派简报",
            pending="周报挂哪条线？",
        )
        text = turns_text(snap)
        assert "先看现金流" not in text
        assert "委派简报" not in text
        assert "周报" not in text