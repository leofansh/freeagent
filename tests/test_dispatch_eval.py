"""``/feedback eval`` —— 失败轮次 → 回归钉（V1.210）。

这里钉三件事：只收失败轮次、生成的模块**语法与运行都对**、没有失败时
**不写空文件**（空参数化在 pytest 里是直接报错）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from freeagent.services import dispatch_observation as D


def _row(
    turn_id: str = "turn0001",
    *,
    ok: bool = False,
    steps: list[dict[str, str]] | None = None,
    tool_calls: int = 3,
) -> dict[str, object]:
    return {
        "id": turn_id,
        "session_id": "sess-1",
        "brief": "把构建跑一遍",
        "directory": "D:/work",
        "model": "m",
        "agent": "a",
        "mode": "auto",
        "status": "ok" if ok else "failed",
        "ok": 1 if ok else 0,
        "reason": "" if ok else "撞到工具调用上限",
        "started_at": "2026-12-06T10:00:00",
        "finished_at": "2026-12-06T10:01:00",
        "elapsed": 60.0,
        "tool_calls": tool_calls,
        "steps_json": json.dumps(
            steps if steps is not None else [{"name": "shell", "target": ""}] * 6,
            ensure_ascii=False,
        ),
        "tools_json": json.dumps(["shell"], ensure_ascii=False),
        "text": "这一轮的正文 —— 不该进用例",
    }


class _Repo:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def recent(self, limit: int = 200) -> list[dict[str, object]]:
        return self.rows[:limit]


def _app(rows: list[dict[str, object]]) -> SimpleNamespace:
    return SimpleNamespace(turn_repo=_Repo(rows))


class TestEvalCase:
    def test_successful_turn_yields_nothing(self):
        assert D.eval_case(_row(ok=True)) is None

    def test_failed_turn_keeps_shape_not_prose(self):
        case = D.eval_case(_row())
        assert case is not None
        assert case["expect"]["command_calls"] == 6, "空 target 也算跑过一次"
        assert case["expect"]["unique_command_targets"] == 0
        assert "text" not in case["row"], "正文是模型说的话，不当验收"
        assert set(case["expect"]) == set(D.EVAL_EXPECT_KEYS)


class TestRenderModule:
    def test_generated_source_compiles(self):
        case = D.eval_case(_row())
        src = D.render_eval_module([case], source="测试")
        compile(src, "<generated>", "exec")

    def test_generated_fn_passes_on_its_own_cases(self):
        """生成的函数对每条用例都得通过 —— 否则导出即坏。"""
        cases = [D.eval_case(_row("t1")), D.eval_case(_row("t2", steps=[]))]
        src = D.render_eval_module(cases, source="测试")
        ns: dict[str, object] = {}
        exec(compile(src, "<generated>", "exec"), ns)  # noqa: S102 - 生成物自检
        fn = ns["test_trace_still_reads_the_same_way"]
        for case in ns["CASES"]:
            fn(case)

    def test_generated_fn_goes_red_when_reading_drifts(self):
        """读法一变（这里把期望改成错的），那条用例必须红 —— 否则钉了个假绿。"""
        case = D.eval_case(_row())
        case["expect"]["command_calls"] = 99
        src = D.render_eval_module([case], source="测试")
        ns: dict[str, object] = {}
        exec(compile(src, "<generated>", "exec"), ns)  # noqa: S102
        with pytest.raises(AssertionError, match="读法与当时不一致"):
            ns["test_trace_still_reads_the_same_way"](ns["CASES"][0])


class TestExportEval:
    def test_no_failure_writes_nothing(self, tmp_path):
        target = tmp_path / "out.py"
        receipt = D.export_eval(_app([_row(ok=True)]), target)
        assert receipt["ok"] is False
        assert not target.exists(), "没有失败就别写一个空模块出来"
        assert "没有失败记录" in receipt["reason"]

    def test_failures_become_a_runnable_module(self, tmp_path):
        target = tmp_path / "evals" / "dispatch.py"
        receipt = D.export_eval(
            _app([_row("t1"), _row("t2", ok=True), _row("t3", steps=[])]), target
        )
        assert receipt == {"ok": True, "path": str(target),
                           "count": 3, "kept": 2, "failed": 2}
        text = target.read_text(encoding="utf-8")
        assert "t1" in text and "t3" in text and "t2" not in text
        compile(text, str(target), "exec")

    def test_missing_repo_is_fail_closed(self, tmp_path):
        receipt = D.export_eval(SimpleNamespace(), tmp_path / "x.py")
        assert receipt["ok"] is False
        assert "轮次仓储" in receipt["reason"]


class TestIncludeOk:
    """``--all`` 换的是问题，不是「更严格」：从「出过的事」到「读法全覆盖」。"""

    def test_all_keeps_successful_turns_too(self, tmp_path):
        target = tmp_path / "all.py"
        receipt = D.export_eval(
            _app([_row("t1"), _row("t2", ok=True)]), target, include_ok=True
        )
        assert receipt["kept"] == 2 and receipt["failed"] == 1
        ns: dict[str, object] = {}
        exec(compile(target.read_text(encoding="utf-8"), str(target), "exec"), ns)  # noqa: S102
        mark = ns["test_trace_still_reads_the_same_way"].pytestmark[0]
        ids = (mark.kwargs if hasattr(mark, "kwargs") else mark.mark.kwargs)["ids"]
        assert ids == ["F-t1", "O-t2"], "前缀要能一眼分出失败 / 成功"

    def test_all_module_runs_green_today(self, tmp_path):
        """今天的读法读今天的数据，必然全绿 —— 红了只可能是读法变了。"""
        target = tmp_path / "all.py"
        D.export_eval(_app([_row("t1"), _row("t2", ok=True), _row("t3", steps=[])]),
                      target, include_ok=True)
        ns: dict[str, object] = {}
        exec(compile(target.read_text(encoding="utf-8"), str(target), "exec"), ns)  # noqa: S102
        for case in ns["CASES"]:
            ns["test_trace_still_reads_the_same_way"](case)

    def test_only_failures_still_skips_ok(self):
        assert D.eval_case(_row(ok=True), only_failures=False) is not None
        assert D.eval_case(_row(ok=True)) is None


class TestLimitsTravelWithTheCase:
    """阈值是**当时那个**，不是今天的默认值（V1.212）。

    反例很具体：把上限从 40 调到 60 是合法变更，但如果生成物运行时仍读今天的
    默认值，**所有历史用例会一起红** —— 红得不对的红，几次之后就没人数了。
    """

    def test_case_carries_the_limits_it_was_measured_with(self):
        case = D.eval_case(_row(tool_calls=60), max_tool_calls=60)
        assert case is not None
        assert case["limits"] == {"tool_calls": 60, "seconds": D.DEFAULT_MAX_SECONDS}
        assert case["expect"]["hit_tool_cap"] is True, "60 次调用在 60 上限下就是撞了"

    def test_changing_the_global_default_does_not_turn_it_red(self, tmp_path):
        # 用「当时 5 次就算撞上限」造一条：现在默认是 40，若生成物吃今天的
        # 默认值，hit_tool_cap 会从 True 变成 False → 红。
        case = D.eval_case(_row(tool_calls=6), max_tool_calls=5)
        assert case is not None and case["expect"]["hit_tool_cap"] is True
        src = D.render_eval_module([case], source="阈值快照")
        assert "max_tool_calls=case[\"limits\"][\"tool_calls\"]" in src
        ns: dict[str, object] = {}
        exec(compile(src, "<generated>", "exec"), ns)  # noqa: S102
        ns["test_trace_still_reads_the_same_way"](ns["CASES"][0])  # 不抛 = 绿
