"""点过「记一件事」之后，那一句就该真的记下来（V1.333）。

## 真机是什么样

真模型跑一遍（``tools/rehearse_clarify_then_say.py``，模型返回 ``unknown``）：

1. 「嗯，那个报价的事儿」→ 澄清卡：「你是要记一件事，还是想看点什么？」
2. 点「记一件事」→ 「好。把这件事说一句就行 —— 给谁、做什么、什么时候」
3. 「周五前给张总报价」→ **又是同一张卡**

第 3 步是把同一句话问第二遍：他已经回答了「要记」，系统却当作没听见。
而且那句回话本身在**许诺**（「说一句就行」），许了不做比一开始不问更糟。

## 修法：一次性的「下一句就是那件事」

- 澄清发出去 / 点了「记一件事」→ 许一次；
- 下一句若不是提问、且够长（≥8 字），就按记事走，**不再过**
  ``is_confidently_recordable`` 那三个启发式信号 —— 他的明确回答比启发式
  更硬（真机里「周五前给张总报价」9 字，三条信号一条不中）；
- 许可**一次性**：读完即清，不管这句有没有落库；
- 短碎片（「那个东西」）仍然问 —— 4 个字落成任务就是脏数据；
- 问句（「那个报价到底多少钱」）仍然按问处理，不许被记成事务。

## 这里钉什么

- 点了「记一件事」→ 那句真的进库（两条真机句子各一条）；
- 短碎片 / 问句不因这条许可被记；
- 许可只用一次；
- 撤回 / 帮助 / 招呼这些精确规则不被这条许可影响。
"""

from __future__ import annotations

import pytest

from freeagent.services.chat import ChatReplyKind
from freeagent.services.intent import clarify_write_selected
from freeagent.services.llm import RuleBasedProvider
from freeagent.services.llm.provider import IntentGuess, IntentKind

SAY_IT = "周五前给张总报价"
LONG_ONE = "把上季度客户名单整理一版"


class _UnknownLLM(RuleBasedProvider):
    """意见恒为「拿不准」—— 与 V1.329 的替身同一个形状。"""

    name = "unknown-stub"
    can_classify_intent = True

    def __init__(self) -> None:
        self.calls: list[str] = []

    def classify_intent(self, text: str, context: str = "") -> IntentGuess:
        self.calls.append(text)
        return IntentGuess(kind=IntentKind.UNKNOWN, confidence=0.2, source="model")


@pytest.fixture()
def app(tmp_path):
    from freeagent.app import build_app

    a = build_app(tmp_path / "w.db", llm=_UnknownLLM())
    yield a
    a.close()


def _count(app) -> int:
    return len(app.tasks.list_all())


class TestClickWriteThenSayIt:
    def test_the_sentence_after_the_click_is_recorded(self, app):
        """真机第 1–3 步：问 → 点「记一件事」→ 说那件事 → 进库。"""
        assert app.chat.respond("嗯，那个报价的事儿", uncertain=True).kind is ChatReplyKind.CLARIFY
        assert app.chat.respond("记一件事").kind is ChatReplyKind.ANSWER
        before = _count(app)
        reply = app.chat.respond(SAY_IT, uncertain=True)
        assert reply.kind is ChatReplyKind.RECORDED, reply.text
        assert _count(app) == before + 1

    def test_a_task_verb_sentence_also_lands(self, app):
        """第二条真机句子：没有时间标记、只靠长度，也要落。"""
        app.chat.respond("嗯，那个报价的事儿", uncertain=True)
        app.chat.respond("记一件事")
        reply = app.chat.respond(LONG_ONE, uncertain=True)
        assert reply.kind is ChatReplyKind.RECORDED, reply.text

    def test_short_fragment_still_asks(self, app):
        """4 个字的「那个东西」不许落成任务：多问一句比脏数据便宜。"""
        app.chat.respond("嗯，那个报价的事儿", uncertain=True)
        app.chat.respond("记一件事")
        before = _count(app)
        reply = app.chat.respond("那个东西", uncertain=True)
        assert reply.kind is ChatReplyKind.CLARIFY, reply.text
        assert _count(app) == before

    def test_a_question_is_not_recorded(self, app):
        """问句仍按问处理 —— 许可是「下一句那件事」，不是「下一句随便什么」。"""
        app.chat.respond("嗯，那个报价的事儿", uncertain=True)
        app.chat.respond("记一件事")
        before = _count(app)
        reply = app.chat.respond("我在等什么", uncertain=True)
        assert reply.kind is not ChatReplyKind.RECORDED, reply.text
        assert _count(app) == before


class TestThePermissionIsOneShot:
    def test_second_sentence_goes_back_to_asking(self, app):
        app.chat.respond("嗯，那个报价的事儿", uncertain=True)
        app.chat.respond("记一件事")
        app.chat.respond(SAY_IT, uncertain=True)
        before = _count(app)
        reply = app.chat.respond("再想想那个方案是不是要重做一版", uncertain=True)
        assert reply.kind is ChatReplyKind.CLARIFY, reply.text
        assert _count(app) == before

    def test_exact_rules_are_untouched(self, app):
        app.chat.respond("嗯，那个报价的事儿", uncertain=True)
        before = _count(app)
        assert "在的" in app.chat.respond("你好", uncertain=True).text
        assert _count(app) == before
        assert app.chat.respond("谢谢", uncertain=True).kind is ChatReplyKind.ANSWER


class TestClarifyWriteSelected:
    def test_matches_the_button_and_its_full_stops(self):
        assert clarify_write_selected("记一件事")
        assert clarify_write_selected(" 记一件事。")
        assert clarify_write_selected("记一件事！")

    def test_does_not_match_carrying_content(self):
        """"记一件事：买牛奶" 是在说内容，不是点按钮 —— 它照旧进记事路。"""
        assert not clarify_write_selected("记一件事：买牛奶")
        assert not clarify_write_selected("都不是")
        assert not clarify_write_selected("")


class TestReplWiring:
    """Repl 自己回「说一句就行」，它也必须许那一次许可。

    `ChatService._clarify` 会自己许，但**点了按钮后的那句话是 Repl 说的**
    （它直接 `_say(option_reply)`，不经过 `respond`）—— 漏掉这行接线，
    Web 修好了、终端与飞书照旧问第二遍。
    """

    def test_repl_click_then_sentence_lands(self, tmp_path):
        import io

        from freeagent.app import build_app
        from freeagent.cli.app import Repl

        a = build_app(tmp_path / "repl.db", llm=_UnknownLLM())
        buf = io.StringIO()
        repl = Repl(a, out=buf)
        try:
            repl.handle("记一件事")
            before = len(a.tasks.list_all())
            repl.handle(SAY_IT)
            assert len(a.tasks.list_all()) == before + 1, buf.getvalue()
        finally:
            a.close()