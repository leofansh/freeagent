"""``/subject``（V1.289）：对象可见、切换给出真实路径。

这一刀不加能力，只把 V1.288 的分库说出来。要守的三件事：
当前对象报的是**真在用的那个库**、已有对象清单来自磁盘而不是猜、
以及**不许假装能切**（切换要换库 + 重启，界面里说切过去了是最坏的假象）。
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from freeagent import subject
from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _repl(db: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    return app, Repl(app, out=buf), buf


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    """跑一条命令并返回这次新产生的输出。"""
    start = buf.tell() if hasattr(buf, "tell") else 0
    assert repl._command(line) is True
    return buf.getvalue()[start:]


class TestSubjectCommand:
    def test_reports_current_subject_and_db(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            text = _run(repl, buf, "/subject")
            assert "当前对象：default" in text
            # 报的是**真在用的库**（这里显式指到 tmp），不是重新解析出来的默认路径
            assert "agent.db" in text
            assert str(tmp_path) in text
        finally:
            app.close()

    def test_lists_other_subjects_on_disk(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """已有对象来自磁盘：有库才算，空目录不算。"""
        home = tmp_path / "home"
        (home / "subjects" / "boss-b").mkdir(parents=True)
        sqlite3.connect(home / "subjects" / "boss-b" / "agent.db").close()
        (home / "subjects" / "ghost").mkdir(parents=True)

        app, repl, buf = _repl(home / "agent.db", clock)
        try:
            text = _run(repl, buf, "/subject")
            assert "boss-b" in text
            assert "ghost" not in text
        finally:
            app.close()

    def test_never_claims_to_switch(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """不许假装能切：给的是「设环境变量 + 重启」，不是「已切换」。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            text = _run(repl, buf, "/subject")
            assert "STEWARD_SUBJECT" in text
            assert "已切换" not in text
            assert "已切到" not in text
            # 旧账没被删这件事要说清楚，否则用户会以为切换 = 抹掉
            assert "旧账仍在原库" in text
        finally:
            app.close()

    def test_registered_in_usage_and_help(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        from freeagent.cli.app import _USAGE

        assert "/subject" in _USAGE
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            assert "/subject" in _run(repl, buf, "/help")
        finally:
            app.close()

    def test_switch_hint_matches_resolution(self, tmp_path: Path) -> None:
        """命令里说的切换方式，必须和真正解析路径的那套是同一份规则。"""
        assert subject.normalize("Boss-B") == "boss-b"
        assert subject.db_path(tmp_path, "boss-b") == (
            tmp_path / "subjects" / "boss-b" / "agent.db"
        )