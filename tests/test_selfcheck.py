# -*- coding: utf-8 -*-
"""说完再核一遍：一回合内的有限步（V1.396）。

用户问过「我们是 Agent Loop 还是主从多 Agent」，答案是：本仓是**一问一答的
服务**，要补的是「一个回合内的有限步」——算事实 → 自查 → 说出去 → 说完再核。
最后那一步此前是一条 13 个谓词的 ``or`` 链，一处分歧整句退回模板，而且只
``log.debug``。

这一版把它拆成具名判据 + 「不过就带着问题重说一次（上限一次）」+ 还不过才
退回模板。这组测试钉四件事：

1. 判据**不短路**（一次收齐所有问题，否则第二遍只能改第一个）；
2. 上限是 2（想加第三遍先撞到 ``MAX_SPEAKINGS``）；
3. 第一遍就过 → 只调一次模型（不许平白多烧一次）；
4. 两遍都不过 → 退回模板且**留痕**（不许静默，九之一）。
"""

from __future__ import annotations

import io
import logging
from datetime import datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services import selfcheck
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import build_speak_messages


class _ShotLLM:
    """按次序说话：第一次、第二次……用完了就一直是最后那句。"""

    def __init__(self, saids):
        self.saids = list(saids)
        self.seen: list[str] = []

    def classify(self, text, role_hints):
        from freeagent.services.llm.provider import ClassificationResult, RoleGuess

        name = role_hints[0].name if role_hints else "工作"
        return ClassificationResult(
            kind="action",
            role_guesses=(RoleGuess(name, 1.0),),
            need_clarification=False,
            clarifying_question=None,
        )

    def can_speak(self) -> bool:
        return True

    def refine_title(self, text: str) -> str:
        return text

    def speak(self, system: str, user: str) -> str:
        self.seen.append(user)
        return self.saids[min(len(self.seen) - 1, len(self.saids) - 1)]


@pytest.fixture
def seeded(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 14, 9, 0))
    app = build_app(tmp_path / "d.db", clock=clock)
    role = app.roles.create("工作", note="")
    report = app.tasks.create("写销售周报", [role.id])
    app.tasks.schedule(report.id, clock.today())
    return app


def _run(app, text) -> str:
    buf = io.StringIO()
    Repl(app, out=buf).handle(text)
    return buf.getvalue()


class TestTheChecksItself:
    def test_all_problems_are_collected_not_just_the_first(self) -> None:
        """短路是这里最容易犯的错：第二遍只能看见第一个问题，白烧一次调用。"""
        verdict = selfcheck.run_checks(
            (
                selfcheck.Check("编了数字", False),
                selfcheck.Check("吞了日子", False),
                selfcheck.Check("这条没事", True),
            )
        )
        assert verdict.failed == ("编了数字", "吞了日子")
        assert not verdict.passed

    def test_nothing_failed_means_passed(self) -> None:
        verdict = selfcheck.run_checks((selfcheck.Check("没事", True),))
        assert verdict.passed
        assert verdict.retry_note() == ""

    def test_the_cap_is_two_speakings(self) -> None:
        """第三遍的意义只能是「把判据也绕过去」，那不是改对，是刷分。"""
        assert selfcheck.MAX_SPEAKINGS == 2

    def test_an_hour_word_is_not_a_day(self) -> None:
        """真机误杀（V1.396）：问「明天上午有什么」，答「明天上午空着」被退回模板。

        「上午」修饰的是哪一段，不是哪一天；换日子的错由「明天/后天」抓。
        """
        from freeagent.services.chat import _invents_a_day

        assert not _invents_a_day(
            "明天上午没有排进来的事务。", "明天没有排进来的事务。", "明天上午有什么"
        )
        assert not _invents_a_day("明天上午两件，先开项目评审会。", "明天 两件", "明天上午有什么")

    def test_a_day_from_the_question_is_allowed(self) -> None:
        """他问的那天也在允许集合里 —— 答「明天」不是编的，是他问的。"""
        from freeagent.services.chat import _invents_a_day

        assert not _invents_a_day("明天没有安排。", "空着", "明天有什么")
        assert _invents_a_day("后天没有安排。", "明天 空着", "明天有什么"), (
            "换成「后天」仍然算编造 —— 这条判据本来要抓的就是换日子"
        )


class TestTheSecondSpeaking:
    def test_a_retry_note_is_only_in_the_second_prompt(self) -> None:
        _, first = build_speak_messages((("状态", "进行中"),))
        _, second = build_speak_messages((("状态", "进行中"),), again="编了数字")
        assert "上一遍" not in first
        assert "上一遍" in second and "编了数字" in second

    def test_bad_then_good_uses_the_second_one(self, seeded) -> None:
        llm = _ShotLLM(["今天就 3 件：把销售周报写完。", "今天就一件：把销售周报写完。"])
        seeded.chat._llm = llm
        out = _run(seeded, "今天该做什么")
        assert len(llm.seen) == 2, "第一次没过就要说第二次，且只多这一次"
        assert "上一遍" in llm.seen[1], "第二遍必须把没过的地方点出来"
        assert "3 件" not in out and "一件" in out

    def test_good_on_the_first_try_costs_one_call(self, seeded) -> None:
        llm = _ShotLLM(["今天就一件：把销售周报写完。"])
        seeded.chat._llm = llm
        _run(seeded, "今天该做什么")
        assert len(llm.seen) == 1, "过了就不再问第二遍（每一次都是钱和延迟）"

    def test_still_bad_after_the_retry_falls_back_to_template_loudly(
        self, seeded, caplog
    ) -> None:
        llm = _ShotLLM(["今天就 3 件：把销售周报写完。"])   # 两遍都是这句
        seeded.chat._llm = llm
        with caplog.at_level(logging.WARNING, logger="freeagent.services.chat"):
            out = _run(seeded, "今天该做什么")
        assert len(llm.seen) == 2, "上限就是两次，不许一直重说"
        assert "3 件" not in out, "两遍都不过就用模板（模板是真话）"
        assert any("仍没过" in r.getMessage() for r in caplog.records), (
            "退回模板必须留痕 —— 静默退回的症状是「模型挂了三天，用户只看到模板」"
        )
