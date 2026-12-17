# -*- coding: utf-8 -*-
"""提交前门禁与失败语料回流的回归测试（V1.501）。

钉住的是「门禁本身没坏」：
* 静态底线 / 脱敏 / 提示词 / 注入口径四组在当前代码上确实全过；
* 门禁扫全仓时不会把自己文件里的正则骨架当成硬编码 key；
* 失败语料回流：只记失败、按（来源+用例名+原话）去重、账本坏了要报错；
* 兜底路径口语评测跑出 FAIL 时会进场记一笔，且不往固定语料里塞东西。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, _TOOLS / filename)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load("precommit_gate_under_test", "precommit_gate.py")
import failure_corpus as corpus  # noqa: E402 - 与门禁共用同一个模块对象，patch 才生效


class TestStaticAndGuard:
    def test_no_hardcoded_keys_anywhere(self):
        assert gate.check_hardcoded_keys() == []

    def test_audits_are_clean(self):
        assert gate.check_audits() == []

    def test_guard_and_prompt_cases_pass(self):
        assert gate.check_guard_cases() == []

    def test_injection_stick_passes(self):
        assert gate.check_injection_stick() == []

    def test_fast_gate_exits_zero(self):
        assert gate.main(["--fast"]) == 0


class TestFailureCorpus:
    def test_record_appends_and_dedups(self, tmp_path):
        path = tmp_path / "f.jsonl"
        row = {"kind": "replay", "path": "rules", "name": "甲", "say": "一句话",
               "verdict": "FAIL"}
        assert corpus.record([row], path) == 1
        assert corpus.record([row], path) == 0
        assert corpus.record([{**row, "say": "另一句"}], path) == 1
        assert len(path.read_text(encoding="utf-8").splitlines()) == 2
        assert len(corpus.load(path)) == 2

    def test_corrupt_ledger_raises(self, tmp_path):
        path = tmp_path / "f.jsonl"
        path.write_text("{not json}\n", encoding="utf-8")
        with pytest.raises(ValueError):
            corpus.load(path)

    def test_replay_fail_flows_into_ledger_and_keeps_fixed_cases(self, tmp_path, monkeypatch):
        import eval_secretary_replay as ev

        monkeypatch.setattr(corpus, "FAILURES_PATH", tmp_path / "f.jsonl")
        bad_row = {"name": ev.CASES[0]["name"], "say": ev.CASES[0]["say"], "verdict": "FAIL",
                   "kind": "cannot", "route": "", "text": "没听懂"}
        monkeypatch.setattr(ev, "run_path", lambda kind: {"path": kind, "rows": [bad_row]})
        tally, failed = gate.run_rules_replay()
        assert tally["FAIL"] == 1 and len(failed) == 1
        saved = corpus.load(tmp_path / "f.jsonl")
        assert len(saved) == 1 and saved[0]["kind"] == "replay"
        assert saved[0]["forbid"] == ev.CASES[0].get("forbid", [])
        # 固定语料条数不变：回流的是账，不是尺子
        assert len(ev.CASES) == 34