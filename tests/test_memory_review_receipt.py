"""处理完一处之后报一句「还剩几处」（V1.301）。

``/memory review`` 是清单式的屏：摆出待整理的东西，人逐条 triage。它此前
没有收尾 —— 确认了几条、合并了一对，屏一关就不知道进度，只能再敲一遍
review 自己数。整理之所以能推下去，靠的正是「又少了一条」这个反馈。

边界：只用同一份统计（不许另算一份，否则数字与 review 屏对不上）、
零候选说「清了」而不是「剩 0 处」、算不出来不许拦动作。
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


@pytest.fixture()
def env(tmp_path: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf
    app.close()


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


def _age(app: App, entry_id: str, days: int = 200) -> None:
    app.conn.execute(
        "UPDATE memory SET created_at = ? WHERE id = ?",
        ((app.clock.now() - timedelta(days=days)).isoformat(sep=" "), entry_id),
    )
    app.conn.commit()


class TestConfirmReceipt:
    def test_counts_what_is_left(self, env) -> None:
        app, repl, buf = env
        ids = []
        for text in ("周三下午不看会", "周会改到周五早上", "报价单一律先给财务"):
            entry = app.memory.add(text, kind="偏好")
            _age(app, entry.id)
            ids.append(entry.id)
        text = _run(repl, buf, f"/memory review confirm {ids[0]}")
        assert "还剩 2 处" in text

    def test_last_one_says_cleared(self, env) -> None:
        """剩 0 处时说「清了」—— 说「剩 0 处」听起来像还有事没办。"""
        app, repl, buf = env
        entry = app.memory.add("周三下午不看会", kind="偏好")
        _age(app, entry.id)
        text = _run(repl, buf, f"/memory review confirm {entry.id}")
        assert "清单清了" in text
        assert "剩 0 处" not in text

    def test_receipt_is_read_only_on_top_of_the_action(self, env) -> None:
        """回执只是附言：确认本身已经生效，且不会被回执改动。"""
        app, repl, buf = env
        entry = app.memory.add("周三下午不看会", kind="偏好")
        _age(app, entry.id)
        _run(repl, buf, f"/memory review confirm {entry.id}")
        assert app.memory.get(entry.id) is not None

    def test_broken_stats_do_not_block_the_action(self, env, monkeypatch) -> None:
        app, repl, buf = env
        entry = app.memory.add("周三下午不看会", kind="偏好")
        _age(app, entry.id)

        def _boom(*a, **kw):
            raise RuntimeError("库坏了")

        monkeypatch.setattr(app.memory, "review_candidates", _boom)
        text = _run(repl, buf, f"/memory review confirm {entry.id}")
        assert "判不了" in text, "坏掉要说判不了，不许静默"
        assert app.memory.get(entry.id) is not None, "动作已经生效，不许回滚"


class TestMergeReceipt:
    def test_merge_then_receipt(self, env) -> None:
        app, repl, buf = env
        keep = app.memory.add("周三下午不看会", kind="偏好")
        dup = app.memory.add("周三下午不看会议", kind="偏好")
        _age(app, keep.id)
        _age(app, dup.id)
        text = _run(repl, buf, f"/memory merge {keep.id} {dup.id} confirm")
        assert "收拢好了" in text
        assert "还剩" in text or "清单清了" in text

    def test_dry_run_has_no_receipt(self, env) -> None:
        """干跑不删东西，也就不该有「还剩几处」—— 那会读成「已经办完了」。"""
        app, repl, buf = env
        keep = app.memory.add("周三下午不看会", kind="偏好")
        dup = app.memory.add("周三下午不看会议", kind="偏好")
        _age(app, keep.id)
        _age(app, dup.id)
        text = _run(repl, buf, f"/memory merge {keep.id} {dup.id}")
        assert "还剩" not in text
        assert "清单清了" not in text