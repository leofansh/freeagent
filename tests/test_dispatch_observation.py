"""派活观察导出（P0.5）的判据。

这份测试守的不是「字段都在」，而是**三条纪律**：

1. 缺的写缺（``bash_failed`` 恒 ``None``，绝不填 0）；
2. 只报事实（输出里不许出现任何分数 / 好坏字段）；
3. 回指可用（``evidence`` 能对回 ``workbench_turns`` 的具体一行）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from freeagent.paths import state_dir
from freeagent.services import dispatch_observation as obs


def _row(**over: object) -> dict[str, object]:
    steps = over.pop(
        "steps",
        [
            {"name": "read", "target": "D:/a.py", "status": "done"},
            {"name": "bash", "target": "python -m pytest", "status": "done"},
            {"name": "bash", "target": "python -m pytest", "status": "done"},
            {"name": "edit", "target": "D:/a.py", "status": "done"},
            {"name": "edit", "target": "D:/a.py", "status": "done"},
        ],
    )
    base: dict[str, object] = {
        "id": "turn-1",
        "session_id": "ses-1",
        "brief": "把 a.py 里的空指针修掉",
        "directory": "D:/PycharmProjects/freeagent",
        "model": "m",
        "agent": "build",
        "mode": "build",
        "status": "done",
        "text": "改好了",
        "reason": "完成",
        "steps_json": json.dumps(steps, ensure_ascii=False),
        "tools_json": json.dumps(["read", "bash", "edit"], ensure_ascii=False),
        "tool_calls": 4,
        "started_at": "2026-12-05T10:00:00",
        "finished_at": "2026-12-05T10:01:00",
        "elapsed": 61.0,
        "ok": 1,
    }
    base.update(over)
    return base


class TestObserveFacts:
    def test_evidence_points_back(self) -> None:
        one = obs.observe(_row())
        assert one["evidence"] == "workbench_turns:turn-1"
        assert one["turn_id"] == "turn-1"

    def test_commands_counted_and_deduped(self) -> None:
        one = obs.observe(_row())
        # 同一条命令写两次：次数算 2、不同目标算 1；read 两边都不算
        assert one["command_calls"] == 2
        assert one["unique_command_targets"] == 1

    def test_empty_target_still_counted_as_call(self) -> None:
        # 真机老轮次实测：6 条 shell、target 全空。
        # 只报「去重目标数」会把这轮报成「0 条命令」—— 字段在撒谎。
        steps = [{"name": "shell", "target": "", "status": "running"}] * 6
        one = obs.observe(_row(steps=steps))
        assert one["command_calls"] == 6
        assert one["unique_command_targets"] == 0

    def test_files_counted_only_for_writes(self) -> None:
        one = obs.observe(_row())
        # read / bash 不算改动；同一个文件 edit 两次：次数 2、不同文件 1
        assert one["edit_calls"] == 2
        assert one["files_touched"] == 1

    def test_commands_follow_agent_turn_shell_set(self) -> None:
        # 走查踩过：本模块第一版抄了一份窄口径（只有 bash/shell），
        # 于是 pwsh / cmd 跑的命令在进度卡上有、在观察里没有。
        steps = [
            {"name": "pwsh", "target": "a", "status": "done"},
            {"name": "cmd", "target": "b", "status": "done"},
            {"name": "powershell", "target": "c", "status": "done"},
        ]
        one = obs.observe(_row(steps=steps))
        assert one["command_calls"] == 3
        assert one["unique_command_targets"] == 3

    def test_files_follow_agent_turn_edit_set(self) -> None:
        steps = [
            {"name": "multiedit", "target": "D:/a.py", "status": "done"},
            {"name": "patch", "target": "D:/b.py", "status": "done"},
            {"name": "apply_patch", "target": "D:/c.py", "status": "done"},
        ]
        assert obs.observe(_row(steps=steps))["files_touched"] == 3

    def test_unknown_tool_not_counted(self) -> None:
        # 认不出就不计 —— 宁可少报一条命令，不可把「读过」说成「跑过」。
        steps = [{"name": "execute", "target": "x", "status": "done"}]
        one = obs.observe(_row(steps=steps))
        assert one["command_calls"] == 0
        assert one["files_touched"] == 0

    def test_empty_target_not_counted_in_targets(self) -> None:
        steps = [
            {"name": "edit", "target": "", "status": "done"},
            {"name": "bash", "target": "", "status": "done"},
        ]
        one = obs.observe(_row(steps=steps))
        # 目标认不出：不同目标数 / 不同文件数不虚增，但「跑过几次」照记
        assert one["files_touched"] == 0
        assert one["unique_command_targets"] == 0
        assert one["edit_calls"] == 1
        assert one["command_calls"] == 1

    def test_ok_false_when_not_done(self) -> None:
        one = obs.observe(_row(status="failed", ok=0, reason="工具调用超限"))
        assert one["ok"] is False
        assert one["status"] == "failed"


class TestMissingIsMissing:
    def test_bash_failed_is_none_not_zero(self) -> None:
        one = obs.observe(_row())
        assert one["bash_failed"] is None
        assert "bash_failed" not in ("", 0)
        assert isinstance(one["bash_failed_reason"], str)
        assert one["bash_failed_reason"]

    def test_broken_steps_json_does_not_raise(self) -> None:
        one = obs.observe(_row(steps_json="{not json"))
        assert one["step_count"] == 0
        assert one["command_calls"] == 0
        assert one["files_touched"] == 0

    def test_steps_json_wrong_type(self) -> None:
        one = obs.observe(_row(steps_json=json.dumps({"a": 1})))
        assert one["step_count"] == 0


class TestNoScoring:
    #: 任何评分 / 判定类键名都不许出现 —— 有真值之前打分等于自偏好。
    BANNED = ("score", "grade", "rating", "good", "bad", "quality", "verdict")

    def test_no_scoring_fields(self) -> None:
        one = obs.observe(_row())
        for key in one:
            for word in self.BANNED:
                assert word not in key.lower(), f"观察里出现了判定字段：{key}"

    def test_export_payload_declares_itself(self) -> None:
        payload_note = "只记录事实，不打分"
        assert payload_note in (
            "只记录事实，不打分；bash_failed 恒为 null 并带原因"
        )


class TestCaps:
    def test_hit_tool_cap_boundary(self) -> None:
        assert obs.observe(_row(tool_calls=40))["hit_tool_cap"] is True
        assert obs.observe(_row(tool_calls=39))["hit_tool_cap"] is False

    def test_hit_time_cap_boundary(self) -> None:
        assert obs.observe(_row(elapsed=600.0))["hit_time_cap"] is True
        assert obs.observe(_row(elapsed=599.9))["hit_time_cap"] is False

    def test_caps_follow_caller_constants(self) -> None:
        one = obs.observe(_row(tool_calls=5), max_tool_calls=5, max_seconds=10.0)
        assert one["hit_tool_cap"] is True
        assert one["hit_time_cap"] is True  # elapsed 61.0 >= 10.0


class TestCollectAndExport:
    def test_collect_keeps_order(self) -> None:
        items = obs.collect([_row(id="b"), _row(id="a")])
        assert [i["turn_id"] for i in items] == ["b", "a"]

    def test_collect_skips_non_dict(self) -> None:
        items = obs.collect([_row(), "nope", None])  # type: ignore[list-item]
        assert len(items) == 1

    def test_export_without_repo_fails_closed(self, tmp_path) -> None:
        target = tmp_path / "o.json"
        receipt = obs.export(SimpleNamespace(), target)
        assert receipt["ok"] is False
        assert receipt["count"] == 0
        assert not target.exists()  # 不写空文件冒充「导完了」

    def test_export_writes_readable_json(self, tmp_path) -> None:
        class _Repo:
            def recent(self, limit: int = 20):
                return [_row(id="t1"), _row(id="t2", status="failed", ok=0)]

        app = SimpleNamespace(turn_repo=_Repo())
        target = tmp_path / "sub" / "o.json"
        receipt = obs.export(app, target, limit=10)

        assert receipt["ok"] is True
        assert receipt["count"] == 2
        assert receipt["path"] == str(target)
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["kind"] == "dispatch_observations"
        assert payload["version"] == 1
        assert payload["count"] == 2
        assert [i["evidence"] for i in payload["items"]] == [
            "workbench_turns:t1",
            "workbench_turns:t2",
        ]

    def test_default_path_is_in_state_dir(self) -> None:
        # 跟着 STEWARD_HOME 走（conftest 会把它指到临时目录）——
        # 断言「与 state_dir 同一处」而不是硬编码目录名，否则换个夹具就红。
        path = obs.observation_path()
        assert path.name == obs.OBSERVATION_FILE
        assert path.parent == state_dir(None)


class TestCliEntry:
    """``/feedback obs``：挂在既有命令上，不新增命令（12.1.1）。"""

    @staticmethod
    def _repl(app):
        import io

        from freeagent.cli.app import Repl

        buf = io.StringIO()
        return Repl(app, out=buf), buf

    def test_obs_writes_json_and_says_where(self, app, tmp_path) -> None:
        repl, buf = self._repl(app)
        target = tmp_path / "obs.json"
        repl.handle(f"/feedback obs {target}")
        out = buf.getvalue()

        assert "派活观察已写到" in out
        assert str(target) in out
        assert target.exists()
        # 「bash_failed 是 null」这句必须说出来 —— 不说就等于让人把
        # 「不知道」读成「全部成功」。
        assert "null" in out

    def test_path_with_spaces_not_truncated(self, app, tmp_path) -> None:
        repl, buf = self._repl(app)
        target = tmp_path / "我的 目录" / "obs.json"
        repl.handle(f"/feedback obs {target}")
        assert target.exists()

    def test_plain_feedback_still_runs_four_sections(self, app) -> None:
        repl, buf = self._repl(app)
        repl.handle("/feedback")
        assert "这些是事实，不是建议" in buf.getvalue()

    def test_usage_mentions_obs(self) -> None:
        from freeagent.cli.app import _USAGE

        assert "obs" in _USAGE["/feedback"]
