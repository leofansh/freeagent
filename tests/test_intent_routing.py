"""P0.3 模型意图路由的接缝测试。**全程离线**，transport 打桩，一次网络都不发。

测的是边界，不是模型质量：

- 规则实现没有意图路由意见（``can_classify_intent=False``），离线零调用；
- 真模型只挑闭集格子，自创格子 / 坏结构一律丢弃成 ``unknown``；
- 异常 / 超时回落规则基线，行为与规则一致；
- 开关默认关，且能写回 config.json 再读回来。

模型分类的**质量**（委婉说法准不准）不在这套测试里测 —— 那需要真凭据、
结果不确定，混进 CI 只会变随机红灯；质量用 ``tools/probe_intent_routing.py``
单独量，数字贴回设计方案。
"""

from __future__ import annotations

import json

import pytest

from freeagent.config import Config
from freeagent.domain import LLMError
from freeagent.services.llm import RuleBasedProvider
from freeagent.services.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from freeagent.services.llm.provider import (
    is_confidently_recordable,
    InputIntent,
    IntentGuess,
    IntentKind,
    guess_to_input,
    read_intent,
    reconcile_intent,
    resolve_intent,
    rule_intent_guess,
)
from freeagent.services.intent import is_greeting

# 黄金语料与探针同源（不复制第二份）
from intent_golden import GOLDEN  # noqa: E402

SECRET = "sk-test-THIS-MUST-NEVER-APPEAR"


def _reply(content: str) -> str:
    return json.dumps({"choices": [{"message": {"content": content}}]})


class StubTransport:
    """按脚本返回响应，并记录调用。"""

    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, url, payload, headers, timeout) -> str:
        self.calls.append({"payload": dict(payload)})
        if not self.responses:
            raise AssertionError("StubTransport 被调用次数超出预期")
        return self.responses.pop(0)


def _p(*responses: str, fallback=None) -> tuple[DeepSeekProvider, StubTransport]:
    t = StubTransport(*responses)
    return DeepSeekProvider(
        DeepSeekConfig(), SECRET, transport=t, fallback=fallback
    ), t


# --------------------------------------------------------------------------- #
# 规则实现：没有意见，也不该被问到
# --------------------------------------------------------------------------- #
class TestRulesBaseline:
    def test_rules_has_no_intent_opinion(self):
        rules = RuleBasedProvider()
        assert rules.can_classify_intent is False
        guess = rules.classify_intent("随便一句")
        assert guess.kind is IntentKind.UNKNOWN
        assert guess.source == "none"
        assert guess.confidence == 0.0

    def test_rules_never_touches_network(self):
        """规则层零 I/O：离线可用，不读环境变量。"""
        rules = RuleBasedProvider()
        for _ in range(3):
            rules.classify_intent("下周二交周报")


# --------------------------------------------------------------------------- #
# 真模型：闭集是边界，坏结构与幻觉都被拦住
# --------------------------------------------------------------------------- #
class TestDeepSeekClosedSet:
    @pytest.mark.parametrize("kind,expect", [
        ("greeting", IntentKind.GREETING),
        ("question", IntentKind.QUESTION),
        ("record", IntentKind.RECORD),
        ("update", IntentKind.UPDATE),
        ("delegation", IntentKind.DELEGATION),
        ("unknown", IntentKind.UNKNOWN),
    ])
    def test_allowed_kind_passes_through(self, kind, expect):
        p, _ = _p(_reply(json.dumps({"kind": kind, "confidence": 0.8})))
        guess = p.classify_intent("用户说：" + kind)
        assert guess.kind is expect
        assert guess.source == "model"
        assert 0.0 <= guess.confidence <= 1.0

    def test_hallucinated_kind_is_dropped(self):
        """模型编一个闭集外的格子，必须丢弃成 unknown。"""
        p, _ = _p(_reply(json.dumps({"kind": "summarize", "confidence": 0.9})))
        guess = p.classify_intent("随便一句")
        assert guess.kind is IntentKind.UNKNOWN
        assert guess.source == "model"

    def test_non_mapping_is_no_opinion(self):
        p, _ = _p(_reply(json.dumps(["record", "question"])))
        guess = p.classify_intent("随便一句")
        assert guess.kind is IntentKind.UNKNOWN
        assert guess.source == "none"

    def test_missing_kind_is_unknown(self):
        p, _ = _p(_reply(json.dumps({"confidence": 0.5})))
        guess = p.classify_intent("随便一句")
        assert guess.kind is IntentKind.UNKNOWN

    def test_confidence_is_clamped(self):
        p, _ = _p(_reply(json.dumps({"kind": "record", "confidence": 12.5})))
        assert p.classify_intent("x").confidence == 1.0
        p2, _ = _p(_reply(json.dumps({"kind": "record", "confidence": -3})))
        assert p2.classify_intent("x").confidence == 0.0

    def test_non_numeric_confidence_falls_back(self):
        p, _ = _p(_reply(json.dumps({"kind": "record", "confidence": "高"})))
        guess = p.classify_intent("x")
        assert guess.kind is IntentKind.RECORD
        assert guess.confidence == 0.6


# --------------------------------------------------------------------------- #
# 降级：挂了不能掀翻，回落规则基线
# --------------------------------------------------------------------------- #
class TestDegradation:
    def test_exception_falls_back_to_rules(self):
        rules = RuleBasedProvider()
        p, _ = _p("garbage", fallback=rules)
        guess = p.classify_intent("下周二交周报")
        assert guess.kind is IntentKind.UNKNOWN
        assert p.degraded_reason is not None

    def test_without_fallback_raises(self):
        p, _ = _p("garbage")
        with pytest.raises(LLMError):
            p.classify_intent("x")

    def test_degraded_guess_matches_rules_shape(self):
        rules = RuleBasedProvider()
        p, _ = _p("garbage", fallback=rules)
        guess = p.classify_intent("x")
        baseline = rules.classify_intent("x")
        assert guess.kind == baseline.kind
        assert guess.source == baseline.source


# --------------------------------------------------------------------------- #
# 开关：V1.332 起默认开（数字依据见 config 字段注释），刻意不进设置页
# --------------------------------------------------------------------------- #
class TestSwitch:
    def test_config_default_is_on(self):
        """V1.332 翻默认：99 条复测规则 79% / 模型原始 95% / 对账后 85%、
        主线口径 94%，两套误记 0 —— 量出模型赢了，就该按纪律翻。"""
        assert Config().llm_intent_routing is True

    def test_missing_key_in_config_file_means_on(self, tmp_path):
        """老配置里没有这个键 = 没表过态 → 跟着新默认走。"""
        home = tmp_path / "old"
        home.mkdir()
        (home / "config.json").write_text(
            '{"llm": {"provider": "deepseek"}}', encoding="utf-8"
        )
        from freeagent.config import load_config

        assert load_config(home).llm_intent_routing is True

    def test_explicit_off_is_respected(self, tmp_path):
        """显式写 false 是用户自己的选择，升级不许替他扳回来。"""
        home = tmp_path / "off"
        home.mkdir()
        (home / "config.json").write_text(
            '{"llm": {"provider": "deepseek", "intent_routing": false}}',
            encoding="utf-8",
        )
        from freeagent.config import load_config

        assert load_config(home).llm_intent_routing is False

    def test_flag_round_trips_through_config_file(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        from freeagent.config import load_config, save_config

        save_config(Config(home=str(home), llm_intent_routing=True), home)
        assert load_config(home).llm_intent_routing is True
        save_config(Config(home=str(home), llm_intent_routing=False), home)
        assert load_config(home).llm_intent_routing is False

# --------------------------------------------------------------------------- #
# 规则基线：招呼 / 提问绝不落到会动数据的格子（误记率恒 0）
# --------------------------------------------------------------------------- #
class TestRulesBaselineMisrecord:
    WRITING = {IntentKind.RECORD, IntentKind.UPDATE, IntentKind.DELEGATION}
    NON_WRITING = {IntentKind.GREETING, IntentKind.QUESTION}

    @staticmethod
    def _rules_intent(text: str) -> IntentKind:
        if is_greeting(text):
            return IntentKind.GREETING
        intent = read_intent(text)
        if intent is InputIntent.QUESTION:
            return IntentKind.QUESTION
        if intent is InputIntent.MUTATE:
            return IntentKind.UPDATE
        return IntentKind.RECORD

    def test_greeting_and_question_are_never_recorded(self):
        for case in GOLDEN:
            if case.expect in self.NON_WRITING:
                got = self._rules_intent(case.text)
                assert got not in self.WRITING, (
                    f"招呼/提问被规则基线记成事务：{case.text!r} → {got.value}"
                )

    def test_golden_labels_are_known_kinds(self):
        for case in GOLDEN:
            assert isinstance(case.expect, IntentKind)

    def test_llm_protocol_is_satisfied_by_both(self):
        """两种实现都满足协议接缝（duck typing）。"""
        rules = RuleBasedProvider()
        p, _ = _p(_reply(json.dumps({"kind": "record", "confidence": 0.7})))
        for provider in (rules, p):
            assert isinstance(provider.can_classify_intent, bool)
            guess = provider.classify_intent("x")
            assert isinstance(guess, IntentGuess)
            assert isinstance(guess.kind, IntentKind)


# --------------------------------------------------------------------------- #
# 规则后置对账：模型意见与规则闸门冲突时，保守回落规则基线
# --------------------------------------------------------------------------- #
def _model(kind: IntentKind, confidence: float = 0.8) -> IntentGuess:
    return IntentGuess(kind=kind, confidence=confidence, source="model")


class TestReconcile:
    GREETING = "早上好"
    QUESTION = "周报进展怎么样"
    MUTATE = "把周报改到下周三"
    RECORD = "下周二要交的销售周报初稿"

    def test_greeting_model_record_is_pushed_back(self):
        out = reconcile_intent(_model(IntentKind.RECORD), self.GREETING)
        assert out.kind is IntentKind.GREETING
        assert out.source == "rule"
        assert out.confidence == 0.0
        assert out.note

    def test_question_model_delegation_is_pushed_back(self):
        out = reconcile_intent(_model(IntentKind.DELEGATION), self.QUESTION)
        assert out.kind is IntentKind.QUESTION
        assert out.source == "rule"

    def test_question_model_record_is_pushed_back(self):
        out = reconcile_intent(_model(IntentKind.RECORD), self.QUESTION)
        assert out.kind is IntentKind.QUESTION

    def test_mutate_model_record_pushed_to_update(self):
        out = reconcile_intent(_model(IntentKind.RECORD), self.MUTATE)
        assert out.kind is IntentKind.UPDATE
        assert out.source == "rule"

    def test_mutate_model_delegation_pushed_to_update(self):
        out = reconcile_intent(_model(IntentKind.DELEGATION), self.MUTATE)
        assert out.kind is IntentKind.UPDATE

    def test_record_model_delegation_pushed_back(self):
        # 探针误分方向：记事被当成委派，保守压回记事，不走委派追问。
        out = reconcile_intent(_model(IntentKind.DELEGATION), self.RECORD)
        assert out.kind is IntentKind.RECORD
        assert out.source == "rule"

    def test_record_model_update_pushed_back(self):
        # 对称口径：规则已排除明确改已有动词，记事句上的模型 UPDATE 证据弱，压回记事。
        out = reconcile_intent(_model(IntentKind.UPDATE), self.RECORD)
        assert out.kind is IntentKind.RECORD
        assert out.source == "rule"

    def test_unknown_is_kept_not_overridden(self):
        # 拿不准不是冲突：原样保留，交给上层澄清 / 回落基线。
        guess = _model(IntentKind.UNKNOWN, 0.2)
        out = reconcile_intent(guess, self.QUESTION)
        assert out.kind is IntentKind.UNKNOWN
        assert out.source == "model"

    def test_agreeing_model_record_is_kept(self):
        out = reconcile_intent(_model(IntentKind.RECORD), self.RECORD)
        assert out.kind is IntentKind.RECORD
        assert out.source == "model"

    def test_agreeing_model_greeting_is_kept(self):
        out = reconcile_intent(_model(IntentKind.GREETING, 0.9), self.GREETING)
        assert out.kind is IntentKind.GREETING
        assert out.source == "model"

    def test_golden_nothing_writing_leaks(self):
        # 招呼 / 提问语料，对账后绝不可能落进写格（误记率恒 0 的闸）。
        writing = {IntentKind.RECORD, IntentKind.UPDATE, IntentKind.DELEGATION}
        for case in GOLDEN:
            if case.expect in (IntentKind.GREETING, IntentKind.QUESTION):
                out = reconcile_intent(_model(case.expect), case.text)
                assert out.kind not in writing, f"{case.text!r} 对账后落进写格"


def test_existential_question_not_swallowed_by_verb_prefix():
    # 单字「还」曾作任务动词前缀，``startswith`` 命中「还有…」存在问句，
    # 把「还有什么没做完的」吞成记事。这类是提问，不落写格；真记事（还债 /
    # 还书）仍由兜底落 RECORD，行为退化但不毁数据。
    assert read_intent("还有什么没做完的") is InputIntent.QUESTION


# --------------------------------------------------------------------------- #
# 主线解析接缝：开关门控，默认回落规则基线；模型意见过规则对账
# --------------------------------------------------------------------------- #
class _StubIntentLLM:
    """只实现意图分类协议的桩，记录被问了几次。"""

    def __init__(self, guess: IntentGuess) -> None:
        self._guess = guess
        self.calls = 0
        self.can_classify_intent = True

    def classify_intent(self, text: str, context: str = "") -> IntentGuess:
        self.calls += 1
        self.last_context = context
        return self._guess


RECORD_SENTENCE = "下周二要交的销售周报初稿"
QUESTION_SENTENCE = "周报进展怎么样"


class TestResolveIntent:
    def test_off_never_consults_model(self):
        llm = _StubIntentLLM(IntentGuess(kind=IntentKind.RECORD, source="model"))
        got = resolve_intent(RECORD_SENTENCE, llm, enabled=False)
        assert llm.calls == 0
        assert got == rule_intent_guess(RECORD_SENTENCE)

    def test_on_keeps_agreeing_model_record(self):
        llm = _StubIntentLLM(
            IntentGuess(kind=IntentKind.RECORD, confidence=0.8, source="model")
        )
        got = resolve_intent(RECORD_SENTENCE, llm, enabled=True)
        assert got.kind is IntentKind.RECORD
        assert got.source == "model"

    def test_on_delegation_on_record_is_pushed_back(self):
        # 规则记事句上模型误判委派，对账必须压回记事，不走委派追问。
        llm = _StubIntentLLM(
            IntentGuess(kind=IntentKind.DELEGATION, source="model")
        )
        got = resolve_intent(RECORD_SENTENCE, llm, enabled=True)
        assert got.kind is IntentKind.RECORD
        assert got.source == "rule"

    def test_context_is_passed_to_model(self):
        # 组装好的近期上下文必须透传给模型；规则基线回落不带上下文。
        ctx = "近期对话：\n我：下周五前交方案"
        llm = _StubIntentLLM(
            IntentGuess(kind=IntentKind.RECORD, source="model")
        )
        resolve_intent(RECORD_SENTENCE, llm, enabled=True, context=ctx)
        assert llm.last_context == ctx

    def test_on_model_unknown_is_preserved_for_clarify(self):
        llm = _StubIntentLLM(
            IntentGuess(kind=IntentKind.UNKNOWN, source="model")
        )
        got = resolve_intent(QUESTION_SENTENCE, llm, enabled=True)
        # 拿不准原样交回上层转澄清，不压回规则记事（失败方向是「问」）。
        assert got.kind is IntentKind.UNKNOWN
        assert got.source == "model"

    def test_on_model_no_opinion_falls_back_to_baseline(self):
        llm = _StubIntentLLM(
            IntentGuess(kind=IntentKind.UNKNOWN, source="none")
        )
        got = resolve_intent(QUESTION_SENTENCE, llm, enabled=True)
        assert got == rule_intent_guess(QUESTION_SENTENCE)

    def test_on_model_error_falls_back_to_baseline(self):
        class BadLLM:
            can_classify_intent = True

            def classify_intent(self, text: str, context: str = ""):
                raise RuntimeError("boom")

        got = resolve_intent(QUESTION_SENTENCE, BadLLM(), enabled=True)
        assert got == rule_intent_guess(QUESTION_SENTENCE)

    def test_rules_provider_is_never_consulted_even_when_on(self):
        rules = RuleBasedProvider()
        got = resolve_intent(RECORD_SENTENCE, rules, enabled=True)
        assert got == rule_intent_guess(RECORD_SENTENCE)

    def test_guess_to_input_mapping(self):
        assert guess_to_input(IntentGuess(kind=IntentKind.QUESTION)) is InputIntent.QUESTION
        assert guess_to_input(IntentGuess(kind=IntentKind.UPDATE)) is InputIntent.MUTATE
        assert guess_to_input(IntentGuess(kind=IntentKind.RECORD)) is InputIntent.RECORD
        # 委派落到既有三分支按记事保守处理（委派走既有 parse_delegation 流）。
        assert guess_to_input(IntentGuess(kind=IntentKind.DELEGATION)) is InputIntent.RECORD



class TestQuestionShapeIsNotATask:
    """问句的形状能否掉「像一件事」（V1.340）。

    真机：「这周的周报呢」被记成了一条**就叫这个名字**的事务 —— 它命中的是
    时间标记「这周」。三个正向信号天生分不清「这周要交的周报」和
    「这周的周报呢？」：差别只在句尾那一个字。
    """

    def test_ending_in_ne_ma_or_mark_is_not_recordable(self):
        for text in ("这周的周报呢", "合同发给张总了吗", "周报弄好了？"):
            assert not is_confidently_recordable(text), text

    def test_question_words_are_not_recordable(self):
        for text in ("销售周报什么时候交", "这事几天能做完，多久"):
            assert not is_confidently_recordable(text), text

    def test_a_task_starting_with_a_verb_still_records(self):
        """以任务动词开头的是**要办的事**：句子里带「什么时候」也不否掉。"""
        assert is_confidently_recordable("问客户什么时候能签")

    def test_a_plain_task_is_untouched(self):
        assert is_confidently_recordable("明天下午三点给张总回电话")
        assert is_confidently_recordable("周五前把合同发给张总")
