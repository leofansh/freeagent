"""``/context``（V1.293）：这一轮到底送了什么进模型。

要守的核心只有一条：**看到的就是真送进去的**。V1.282 把裁剪记进日志，
但用户看不到日志，于是「它没接住上一句」只能靠猜。这里钉住三件事：
同一次组装（不另拼一份）、先说裁了什么再说全文、空流水时明说「不送」。
"""

from __future__ import annotations

import io
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.services import context as ctx
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _repl(db: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    return app, Repl(app, out=buf), buf


def _with_focus(repl: Repl) -> None:
    """造一个有内容的状态：待填简报态会进上下文，正文不再为空。"""
    repl._pending_delegate = ("OpenMOS", "把登录页改成账号密码")


def _run(repl: Repl, buf: io.StringIO, line: str) -> str:
    start = buf.tell()
    assert repl._command(line) is True
    return buf.getvalue()[start:]


class TestContextCommand:
    def test_says_nothing_is_sent_when_empty(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            text = _run(repl, buf, "/context")
            assert "不送上下文" in text
        finally:
            app.close()

    def test_shows_same_assembly_as_reply_path(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """看到的是**同一份组装**：渲染结果必须与 `_build_context` 逐字相同。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            _with_focus(repl)
            expected = repl._build_context("再补一句")
            assert expected, "状态注解放进上下文后不该是空串"
            assert expected in _run(repl, buf, "/context")
        finally:
            app.close()

    def test_digest_comes_before_body(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        """先说裁了什么，再说全文 —— 裁剪才是解释「没接住」的那条线索。"""
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            _with_focus(repl)
            body = repl._build_context("再补一句")
            text = _run(repl, buf, "/context")
            assert "上下文：" in text
            assert text.index("上下文：") < text.index(body)
        finally:
            app.close()

    def test_rejects_extra_args(self, tmp_path: Path, clock: FrozenClock) -> None:
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            text = _run(repl, buf, "/context 30")
            assert "用法" in text
        finally:
            app.close()

    def test_registered_in_usage_and_help(
        self, tmp_path: Path, clock: FrozenClock
    ) -> None:
        from freeagent.cli.app import _HELP, _USAGE

        assert "/context" in _USAGE
        assert "/context" in _HELP
        app, repl, buf = _repl(tmp_path / "agent.db", clock)
        try:
            assert "/context" in _run(repl, buf, "/help")
        finally:
            app.close()


class TestDigestSpeaksOfCuts:
    def test_trim_is_reported_not_hidden(self) -> None:
        """裁掉了就要说：超预算快照的 digest 必须写出裁了什么。"""
        turns = tuple(
            ctx.ContextTurn(role="user", text="很长的旧句子" * 20) for _ in range(12)
        )
        snap = ctx.ContextSnapshot(turns=turns, memory="记忆" * 200)
        fitted = ctx.fit_budget(snap, limit=300)
        digest = ctx.context_digest(fitted)
        assert "裁掉" in digest or "截断" in digest

    def test_uncut_says_so(self) -> None:
        snap = ctx.ContextSnapshot(memory="偏好：先看现金流。")
        assert "未裁剪" in ctx.context_digest(snap)