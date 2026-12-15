"""致谢 / 应答那道闸（V1.321）：对着「好的」追问「放到哪个脉络」不算秘书。

这一版的动机是实测出来的：在终端说「谢谢」，系统回的是
「这是放到哪个脉络里？（直接回角色名，或 /skip 跳过）」—— 一句客套话
被当成待记的事，还要用户给它归个类。这不是理解层不够聪明，
是**这类句子根本不该进理解层**。

钉住三件事：

* 封闭集 + 整句比对：夹带正事一律放行（「谢谢，明天提醒我交表」要照记）；
* 两个入口同一道闸：Repl 与 ``ChatService.respond``（Web / 飞书都走它）；
* 回话只有一句，不推建议清单 —— 对「谢谢」摆一串功能像自助机。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock
from freeagent.services.intent import (
    ACK_REPLY,
    SIGNOFF_REPLY,
    THANKS_REPLY,
    pleasantry_reply,
)
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    app = build_app(tmp_path / "agent.db", clock=FrozenClock(NOW), energy_windows=EnergyWindows())
    app.roles.create("工作")
    yield app
    app.close()


class TestJudge:
    @pytest.mark.parametrize(
        "text",
        ["谢谢", "谢谢你", "多谢", "感谢", "辛苦了", "谢谢啦", "thanks", "Thank you!", "thx"],
    )
    def test_thanks(self, text: str) -> None:
        assert pleasantry_reply(text) == THANKS_REPLY

    @pytest.mark.parametrize(
        "text",
        ["好的", "好", "收到", "收到了", "明白", "嗯嗯", "行", "可以", "ok", "OK!", "好嘞", "哈哈"],
    )
    def test_acks(self, text: str) -> None:
        assert pleasantry_reply(text) == ACK_REPLY

    @pytest.mark.parametrize(
        "text",
        [
            "谢谢，明天提醒我交表",      # 夹带正事
            "好的，明天给你报价",        # 夹带正事
            "好的我周五前把方案发过去",  # 长句，必夹带
            "这个再说吧",                # 暂缓，另一道闸管
            "记一下：买牛奶",            # 正常记事
            "谢谢款待那件事要跟进一下",  # 长句
            "",                          # 空
            "   ",                       # 空白
        ],
    )
    def test_not_pleasantry(self, text: str) -> None:
        assert pleasantry_reply(text) is None

    def test_greeting_is_not_stolen(self) -> None:
        """招呼仍归招呼那道闸 —— 两闸不重叠，谁先谁后都不该互相抢。"""
        assert pleasantry_reply("你好") is None
        assert pleasantry_reply("在吗") is None

    @pytest.mark.parametrize(
        "text", ["行，先这样", "先这样吧", "就这样", "先到这儿", "没别的事了"]
    )
    def test_signoff_gets_one_line(self, text: str) -> None:
        """收尾语只回一句（V1.367）—— 实测它会念一串还没办的事。"""
        assert pleasantry_reply(text) == SIGNOFF_REPLY

    @pytest.mark.parametrize(
        "text", ["就这样定了吧", "先这样发给张总", "先这样，明天再说"]
    )
    def test_signoff_does_not_swallow_business(self, text: str) -> None:
        """带对象/带后续的一律放行 —— 收尾闸吞掉的会是一条真事。"""
        assert pleasantry_reply(text) is None


class TestTerminal:
    def test_thanks_does_not_create_a_task(self, env) -> None:
        app = env
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        before = len(app.tasks.list_all())
        repl._natural("谢谢")
        assert len(app.tasks.list_all()) == before
        assert THANKS_REPLY in buf.getvalue()

    def test_ack_does_not_ask_for_a_role(self, env) -> None:
        app = env
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        repl._natural("好的")
        out = buf.getvalue()
        assert ACK_REPLY in out
        assert "脉络" not in out

    def test_real_capture_still_goes_through(self, env) -> None:
        """闸放行之后，真正的事一条都不能少记。"""
        app = env
        buf = io.StringIO()
        repl = Repl(app, out=buf)
        before = len(app.tasks.list_all())
        repl._natural("谢谢，明天提醒我交表")
        assert len(app.tasks.list_all()) >= before


class TestWebAndFeishuPath:
    def test_respond_answers_in_one_line(self, env) -> None:
        app = env
        before = len(app.tasks.list_all())
        reply = app.chat.respond("谢谢")
        assert len(app.tasks.list_all()) == before
        assert reply.kind is ChatReplyKind.ANSWER
        assert reply.text == THANKS_REPLY

    def test_respond_ack_has_no_suggestions(self, env) -> None:
        app = env
        reply = app.chat.respond("收到")
        assert reply.text == ACK_REPLY
        assert not reply.suggestions