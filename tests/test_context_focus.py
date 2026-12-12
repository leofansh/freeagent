"""焦点与待填态回喂上下文（Memory / State 回喂，V1.283）。

守的是什么
----------
状态落盘了不等于模型知道。同一句「工作」，在等归属答复时是一个**答案**，
空闲时是一条**新事务** —— 这个区别不写进上下文，只能靠模型从流水里倒推，
而倒推错了的代价是记错一条。所以：

1. 焦点作为**状态**先于内容渲染：身份 → 焦点 → 记忆 → 待归属 → 事务 → 流水；
2. 焦点与身份同属**不可裁**：预算再紧也不裁状态（裁掉它比丢一句旧话后果大）；
3. 待填简报态带上项目名与已说的那半句（裁剪到 ``FOCUS_BRIEF_CHARS``），
   让模型接着往下问，而不是把用户刚说的话当成另一件事；
4. 空闲态不带这一行 —— 不要每轮都塞一句噪音；
5. 焦点只复述**已有状态**，不新判语义（判定仍只有 :meth:`Repl.focus` 一处）。
"""

from __future__ import annotations

import io

from freeagent.cli.app import FOCUS_BRIEF_CHARS, Repl, _Pending
from freeagent.services.context import (
    ContextSnapshot,
    ContextTurn,
    assemble_context,
    fit_budget,
    render_context,
    snapshot_weight,
)


def _snap(**kw) -> ContextSnapshot:
    return ContextSnapshot(**{**{"turns": (ContextTurn("user", "给张总打电话"),)}, **kw})


class TestRenderOrder:
    def test_focus_comes_after_speaker_before_memory(self) -> None:
        snap = _snap(
            speaker="范总",
            focus="等你补委派简报；项目「OpenMOS」",
            memory="偏好：先看现金流。",
            pending="周报那条挂哪个脉络？",
        )
        text = render_context(snap)
        lines = text.splitlines()
        assert lines[0] == "近期对话："
        assert lines[1] == "（对方：范总）"
        assert lines[2] == "（现在在：等你补委派简报；项目「OpenMOS」）"
        assert lines[3] == "偏好：先看现金流。"
        assert "周报那条挂哪个脉络？" in text

    def test_focus_alone_still_renders(self) -> None:
        snap = ContextSnapshot(focus="等你回答上面那条待归属的事")
        assert not snap.empty
        assert "（现在在：等你回答上面那条待归属的事）" in render_context(snap)

    def test_no_focus_no_line(self) -> None:
        assert "现在在" not in render_context(_snap())


class TestBudget:
    def test_focus_counts_in_weight(self) -> None:
        plain = _snap()
        with_focus = _snap(focus="等你补委派简报")
        assert snapshot_weight(with_focus) > snapshot_weight(plain)

    def test_focus_is_never_cut(self) -> None:
        snap = _snap(
            turns=tuple(ContextTurn("user", "旧句" * 60) for _ in range(3)),
            memory="记忆" * 200,
            focus="等你补委派简报；项目「OpenMOS」",
        )
        fitted = fit_budget(snap, limit=200)
        assert fitted.focus == "等你补委派简报；项目「OpenMOS」"
        assert fitted.trim is not None and fitted.trim.dropped_turns > 0


class TestReplFocusNote:
    def _repl(self, app) -> Repl:
        return Repl(app, out=io.StringIO())

    def test_brief_state_names_project_and_what_was_said(self, app) -> None:
        repl = self._repl(app)
        repl._pending_delegate = ("OpenMOS", "把登录页改成账号密码")
        ctx = repl._build_context("再补一句")
        assert "现在在：" in ctx
        assert "等你补委派简报" in ctx
        assert "OpenMOS" in ctx
        assert "账号密码" in ctx

    def test_long_brief_is_clipped(self, app) -> None:
        repl = self._repl(app)
        repl._pending_delegate = ("OpenMOS", "甲" * 200)
        ctx = repl._build_context("继续")
        assert "甲" * FOCUS_BRIEF_CHARS in ctx
        assert "甲" * (FOCUS_BRIEF_CHARS + 1) not in ctx

    def test_answer_state_points_at_the_pending_item(self, app) -> None:
        repl = self._repl(app)
        repl._pending = _Pending("把季度报表发给张总", "action", ())
        ctx = repl._build_context("工作")
        assert "等你回答上面那条待归属的事" in ctx
        # 待归属原句本身仍由 pending 那行给出，不重复第二遍
        assert ctx.count("把季度报表发给张总") == 1

    def test_idle_state_has_no_focus_line(self, app) -> None:
        repl = self._repl(app)
        ctx = repl._build_context("随便说一句")
        assert "现在在" not in ctx

    def test_assemble_context_carries_focus(self, app) -> None:
        text = assemble_context(
            app,
            channel="terminal",
            external_key="terminal:local",
            query="x",
            focus="等你补委派简报",
        )
        assert "（现在在：等你补委派简报）" in text