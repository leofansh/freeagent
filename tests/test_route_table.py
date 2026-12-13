"""分流路由表（V1.315，P1.1 收尾）：一句话该交给谁，只在一处说。

这一版**不改行为**，改的是「判断散在哪」。所以测试分两层：

* 第一层钉 :meth:`Repl._route` 本身 —— 五条出口各归哪，尤其是两个角落：
  追问挂着时 ``/skip`` 仍算回答、``/help`` 算放弃追问；委派挂起**不**归追问
  （那时还要能敲斜杠命令）。
* 第二层钉「表与执行一致」—— 路由说 ASK，走一趟就必须真去回答；说 PLAN，
  就必须一条都不落库。否则以后有人只改表不改分派，单测全绿、线上串味。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import MODE_PLAN, Repl, Route, _Pending
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    app.roles.create("工作")
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf
    app.close()


def _ask_pending() -> _Pending:
    return _Pending("周五前给张总报价单", "task", ("张总",))


class TestRoute:
    def test_plain_slash_is_slash(self, env) -> None:
        _, r, _ = env
        assert r._route("/help") is Route.SLASH

    def test_plain_text_is_natural(self, env) -> None:
        _, r, _ = env
        assert r._route("周五前给张总报价单") is Route.NATURAL

    def test_delete_sentence_goes_nowhere(self, env) -> None:
        _, r, _ = env
        assert r._route("删掉这条会话") is Route.SESSION_DELETE

    def test_plan_mode_text_is_plan(self, env) -> None:
        _, r, _ = env
        r._mode = MODE_PLAN
        assert r._route("我们先把这件事想清楚") is Route.PLAN

    def test_plan_mode_does_not_swallow_slash(self, env) -> None:
        """Plan 里敲命令仍是命令 —— 不然在里面就退不出来了。"""
        _, r, _ = env
        r._mode = MODE_PLAN
        assert r._route("/plan off") is Route.SLASH


class TestPendingCorner:
    def test_answer_without_slash_is_ask(self, env) -> None:
        _, r, _ = env
        r._pending = _ask_pending()
        assert r._route("张总") is Route.ASK

    def test_skip_stays_an_answer(self, env) -> None:
        """``/skip`` 是这次追问自己的选项，不能当成「放弃追问再执行命令」。"""
        _, r, _ = env
        r._pending = _ask_pending()
        assert r._route("/skip") is Route.ASK

    def test_other_slash_abandons_first(self, env) -> None:
        """``/help`` 绝不能被当成角色名 —— 否则库里会多一个叫 /help 的角色。"""
        _, r, _ = env
        r._pending = _ask_pending()
        assert r._route("/help") is Route.ABANDON

    def test_delegate_pending_is_not_ask(self, env) -> None:
        """委派挂起要能敲斜杠命令，所以它不进第一步。"""
        _, r, _ = env
        r._pending_delegate = ("OpenMOS", "把登录页改成账号密码")
        assert r._route("/cancel") is Route.SLASH
        assert r._route("把登录页改成账号密码") is Route.NATURAL


class TestTableMatchesDispatch:
    """表与执行一致：说了去哪，就真去。"""

    def test_abandon_really_runs_the_command(self, env) -> None:
        _, r, buf = env
        r._pending = _ask_pending()
        r._dispatch("/help")
        out = buf.getvalue()
        assert "已取消这次追问" in out
        assert r._pending is None
        assert "用法" in out or "/help" in out, "放弃追问后没执行命令"

    def test_plan_route_writes_nothing(self, env) -> None:
        app, r, buf = env
        r._mode = MODE_PLAN
        before = len(app.tasks.list_all())
        r._dispatch("周五前给张总报价单")
        after = len(app.tasks.list_all())
        assert after == before, "Plan 模式漏判：规划阶段落了库"
        assert buf.getvalue(), "Plan 模式下至少该回一句"

    def test_natural_route_reaches_the_natural_path(self, env) -> None:
        """自然语言仍走 ``_natural`` 那条正路 —— 路由表没把它接到别处。"""
        _, r, _ = env
        seen: list[str] = []
        r._natural = lambda line: seen.append(line) or True  # type: ignore[method-assign]
        assert r._dispatch("周五前给张总报价单") is True
        assert seen == ["周五前给张总报价单"]

    def test_session_delete_still_builds_nothing(self, env) -> None:
        app, r, _ = env
        before = len(app.tasks.list_all())
        r._dispatch("删掉这条会话")
        assert len(app.tasks.list_all()) == before, "「删掉这条会话」不该被当成一件正事记下来"