"""``/memory review`` 的「好久没动静」段落给一行确认命令（V1.298）。

V1.291 给相近对子配了合并命令，stale 段落却还停留在「最后一次动静是哪天」——
看得见问题、拿不到动作。这里补上对称的一半：一行 ``/memory review confirm <id>``。
**confirm 只打点、不删**（「这条还留着」），所以可以直接给完整命令；
删除仍要走 ``/memory del``，且本屏不给它 —— 3.7.5 不许替人建议删。
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _repl(db: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    return app, Repl(app, out=buf), buf


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


def _stale(app: App, content: str, *, days: int = 200) -> str:
    entry = app.memory.add(content, kind="偏好")
    app.conn.execute(
        "UPDATE memory SET created_at = ? WHERE id = ?",
        ((app.clock.now() - timedelta(days=days)).isoformat(sep=" "), entry.id),
    )
    app.conn.commit()
    return entry.id


class TestStaleConfirmLine:
    def test_stale_entry_shows_a_confirm_command(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            eid = _stale(app, "周三下午不看会")
            text = _run(repl, buf, "/memory review")
            assert f"/memory review confirm {eid}" in text
        finally:
            app.close()

    def test_shown_command_actually_works(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """摆出来就要能照着敲 —— 抄下来的那一行必须真的跑得通。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            eid = _stale(app, "周三下午不看会")
            text = _run(repl, buf, "/memory review")
            line = [ln for ln in text.splitlines() if "confirm" in ln][0]
            cmd = line.split("——", 1)[1].strip()
            out = _run(repl, buf, cmd)
            assert "还留着" in out
            assert app.memory.get(eid) is not None   # 确认不删
        finally:
            app.close()

    def test_del_is_not_suggested(self, tmp_path: Path, clock: FrozenClock) -> None:
        """3.7.5：不替人建议删 —— 不许出现「/memory del <这条的 id>」。

        收尾语里那句概括性的「删掉：/memory del <id>」是既有能力交代（V1.100
        就有），不是针对某条的推荐；这条守卫盯的是**逐条给动作**时只给哪一种。
        """
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            eid = _stale(app, "周三下午不看会")
            text = _run(repl, buf, "/memory review")
            assert f"/memory del {eid}" not in text
            assert f"confirm {eid}" in text
        finally:
            app.close()