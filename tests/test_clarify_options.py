"""澄清卡上的按钮，按下去要真的有用（V1.330）。

## 真机症状（两条，同一个盲点）

飞书那张澄清卡（「「那个」我没把握 —— 你是要记一件事，还是想看点什么？」）
上点按钮，走的是 ``view_choice_card`` + ``VIEW_CHOICE_ACTION``，点下来就是把
**按钮文案当一句话**送进 ``channel.handle``。于是：

- 点「都不是」→ 落进记事路径，建出一条**叫「都不是」的事务**，还挂上
  「这是放到哪个脉络里？」的追问（实测复现：``created=1``）；
- 点「记一件事」→ 得到**同一张澄清卡**（``CLARIFY`` 原样返回），死循环；
- 点「今天该做什么」/「全部未结束的事」→ 正常（视图层本就认这两句）。

盲点在于：按钮的文案是**给人看的**，系统把它当成了自由输入。点了没反应
（或更糟：点了记下一条垃圾）比没有按钮更让人不信任 —— 所以判据必须是
「这四个选项点了会发生什么」，而不是「分类器认不认得这四个词」。

## 这里钉什么

- 「记一件事」→ 让他**直接说事**，不再问第二遍；
- 「都不是」→ 明说「什么都没写」；
- 两条都**零新增事务**、不留下 pending 追问；
- 读类两个选项照旧走视图（不被这道闸吞掉）；
- 「记一件事：买牛奶」这种**夹带正事**的句子必须放行到记事（封闭集，不包含匹配）。
"""

from __future__ import annotations

import io

import pytest

from freeagent.app import App
from freeagent.cli.app import Repl
from freeagent.services.chat import ChatReplyKind
from freeagent.services.intent import (
    CLARIFY_NONE_REPLY,
    CLARIFY_OPTIONS,
    CLARIFY_WRITE_REPLY,
    clarify_option_reply,
)


@pytest.fixture()
def app(tmp_path):
    from freeagent.app import build_app

    a = build_app(tmp_path / "o.db")
    yield a
    a.close()


class TestChatService:
    def test_write_option_does_not_ask_again(self, app):
        before = len(app.tasks.list_all())
        reply = app.chat.respond("记一件事")
        assert reply.kind is ChatReplyKind.ANSWER, reply.kind
        assert reply.text == CLARIFY_WRITE_REPLY
        assert len(app.tasks.list_all()) == before

    def test_none_option_writes_nothing(self, app):
        before = len(app.tasks.list_all())
        reply = app.chat.respond("都不是")
        assert reply.kind is ChatReplyKind.ANSWER, reply.kind
        assert reply.text == CLARIFY_NONE_REPLY
        assert len(app.tasks.list_all()) == before

    @pytest.mark.parametrize("text", CLARIFY_OPTIONS[1:3])
    def test_read_options_still_reach_the_view(self, app, text):
        reply = app.chat.respond(text)
        assert reply.kind is ChatReplyKind.ANSWER, reply.kind
        assert reply.text not in (CLARIFY_WRITE_REPLY, CLARIFY_NONE_REPLY)

    def test_uncertain_does_not_swallow_the_option(self, app):
        """V1.329 的 `uncertain=True` 是「别再猜」，不是「别听按钮」。"""
        reply = app.chat.respond("都不是", uncertain=True)
        assert reply.kind is ChatReplyKind.ANSWER, reply.kind
        assert reply.text == CLARIFY_NONE_REPLY


class TestReplRoute:
    """Repl 自由文本只有「拿不准」才转 ChatService，其余直接记事 ——
    所以这道闸必须在 Repl 里也接一遍，否则「都不是」会变成一条事务。"""

    @pytest.fixture()
    def repl(self, app: App):
        app.roles.create("工作")
        buf = io.StringIO()
        return Repl(app, out=buf), buf

    def test_none_option_records_nothing(self, app, repl):
        r, buf = repl
        before = len(app.tasks.list_all())
        r.handle("都不是")
        assert len(app.tasks.list_all()) == before, (
            "「都不是」被记成事务 —— 这正是 V1.330 修的那条"
        )
        assert CLARIFY_NONE_REPLY in buf.getvalue()

    def test_write_option_asks_for_the_actual_thing(self, app, repl):
        r, buf = repl
        before = len(app.tasks.list_all())
        r.handle("记一件事")
        assert len(app.tasks.list_all()) == before
        out = buf.getvalue()
        assert CLARIFY_WRITE_REPLY in out
        assert "放到哪个脉络" not in out, "点了「记一件事」不该立刻问归属"


class TestClosedSetOnly:
    @pytest.mark.parametrize(
        "text",
        [
            "记一件事：买牛奶",
            "都不是问题，继续推进",
            "帮我记一件事",
        ],
    )
    def test_sentences_pass_through(self, text):
        """含这几个字的**真句子**必须放行去理解层。"""
        assert clarify_option_reply(text) is None

    @pytest.mark.parametrize("text", [" 都不是？", "记一件事。", "都不是 "])
    def test_trailing_punctuation_is_tolerated(self, text):
        assert clarify_option_reply(text) is not None