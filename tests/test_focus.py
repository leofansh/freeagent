"""跨通道焦点枚举收口：中性判定 + Repl 映射（P1.1）。

守两件事：

1. :mod:`freeagent.services.focus` 是三态唯一真源，优先级 BRIEF > ANSWER > IDLE；
2. :class:`Repl` 把内部半截状态（``_pending_delegate`` / ``_pending`` / ``_mode``）
   映射到同一套枚举，Plan 模式不算待答。

飞书专属的身份空键规则（拿不到 open_id 不许猜焦点）由
``feishu.conversation`` 包装层守，见 :mod:`test_conversation`。
"""

from __future__ import annotations

import io

import pytest

from freeagent.app import App
from freeagent.cli.app import (
    CHANNEL_WEB,
    MODE_PLAN,
    Repl,
    _ChannelCtx,
    _Pending,
)
from freeagent.services.focus import Focus, focus_of


def _repl(app: App) -> Repl:
    return Repl(
        app,
        out=io.StringIO(),
        channel_ctx=_ChannelCtx(
            chat_id="web", sender_open_id="", channel=CHANNEL_WEB,
        ),
    )


class TestNeutralFocus:
    def test_idle_when_nothing_pending(self):
        state = focus_of(has_brief=False, has_question=False)
        assert state.focus is Focus.IDLE
        assert state.reason  # 日志要能自证，不能只给枚举

    def test_brief_when_delegate_pending(self):
        state = focus_of(has_brief=True, has_question=False)
        assert state.focus is Focus.BRIEF

    def test_answer_when_question_pending(self):
        state = focus_of(has_brief=False, has_question=True)
        assert state.focus is Focus.ANSWER

    def test_brief_wins_over_answer(self):
        """同时等委派简报和追问答案时，简报优先 —— 更早的提问不能吞掉当前简报。"""
        state = focus_of(has_brief=True, has_question=True)
        assert state.focus is Focus.BRIEF


class TestReplFocus:
    def test_idle_by_default(self, app: App) -> None:
        assert _repl(app).focus().focus is Focus.IDLE

    def test_delegate_pending_is_brief(self, app: App) -> None:
        repl = _repl(app)
        repl._pending_delegate = (None, "")
        assert repl.focus().focus is Focus.BRIEF

    def test_role_pending_is_answer(self, app: App) -> None:
        repl = _repl(app)
        repl._pending = _Pending("把报价单发出去", "record", ())
        assert repl.focus().focus is Focus.ANSWER

    def test_brief_wins_over_answer(self, app: App) -> None:
        repl = _repl(app)
        repl._pending_delegate = ("P", "")
        repl._pending = _Pending("把报价单发出去", "record", ())
        assert repl.focus().focus is Focus.BRIEF

    def test_plan_mode_is_idle_not_answer(self, app: App) -> None:
        """规划模式是工作模式，不是在等一道回答 —— 不得误判成 ANSWER。"""
        repl = _repl(app)
        repl._mode = MODE_PLAN
        state = repl.focus()
        assert state.focus is Focus.IDLE
        assert "Plan" in state.reason
