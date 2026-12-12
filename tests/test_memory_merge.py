"""记忆收拢 merge（V1.290）：把近义条目合成一条，但**人先看后果**。

设计文档 3.7.5 原本写「不自动 consolidation」。这条不是推翻它，是把它读准：
「不自动」指的是**不替用户判断两条近义记忆该不该并**，而不是「永远只能
一条条删」——近义重复恰恰是 review 一直在报、却没有出口的那类脏数据。
所以出口做成：命令在手、一次事务、没有 confirm 就只摆后果。
"""

from __future__ import annotations

import dataclasses
import io
from datetime import timedelta
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import FreeAgentError
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

ONE_HOUR = timedelta(hours=1)


@pytest.fixture()
def env(tmp_path: Path, clock: FrozenClock) -> tuple[App, Repl, io.StringIO]:
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf
    app.close()


class TestServiceMerge:
    def test_merges_into_keep_and_drops_rest(self, env) -> None:
        app, _repl, _buf = env
        keep = app.memory.add("周三下午不看会", kind="偏好")
        dup = app.memory.add("周三下午别排会", kind="偏好")
        merged = app.memory.merge(keep.id, [dup.id])
        assert merged is not None
        assert merged.id == keep.id, "保留项必须还是原来那条（id 不变，引用不断）"
        assert app.memory.get(dup.id) is None
        assert len(app.memory.list_all()) == 1

    def test_explicit_content_wins(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午别排会", kind="偏好")
        merged = app.memory.merge(a.id, [b.id], content="周三下午一律不排会")
        assert merged is not None and merged.content == "周三下午一律不排会"

    def test_refuses_cross_kind(self, env) -> None:
        """跨类别合并等于偷偷改身份 —— edit 不许改 kind，这里也不许。"""
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("六月前把周报自动化", kind="目标")
        with pytest.raises(ValueError):
            app.memory.merge(a.id, [b.id])
        assert app.memory.get(b.id) is not None, "拒了就不许动数据"

    def test_refuses_cross_scope(self, env) -> None:
        # 刻意不用 ``roles`` 夹具：它会另建一个 App 打开同一份库，两条连接
        # 抢写锁，报出来的错是「database is locked」，与这条要验的事无关。
        app, _repl, _buf = env
        role = app.roles.create("工作项目A")
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会", kind="偏好", scope=f"role:{role.id}")
        with pytest.raises(ValueError):
            app.memory.merge(a.id, [b.id])

    def test_refuses_keep_inside_drops(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        with pytest.raises(ValueError):
            app.memory.merge(a.id, [a.id])

    def test_missing_ids_are_refused_before_touching_data(self, env) -> None:
        app, _repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午别排会", kind="偏好")
        with pytest.raises(ValueError):
            app.memory.merge(a.id, ["nope"])
        assert app.memory.get(a.id) is not None and app.memory.get(b.id) is not None


class TestCliMerge:
    def test_dry_run_lists_consequence_only(self, env) -> None:
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午别排会", kind="偏好")
        repl._command(f"/memory merge {a.id} {b.id}")
        text = buf.getvalue()
        assert "要收拢成一条" in text
        assert "confirm" in text
        # 没 confirm：一条都不许删
        assert app.memory.get(a.id) is not None
        assert app.memory.get(b.id) is not None

    def test_confirm_executes(self, env) -> None:
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午别排会", kind="偏好")
        repl._command(f"/memory merge {a.id} {b.id} confirm")
        assert "收拢好了" in buf.getvalue()
        assert app.memory.get(b.id) is None
        assert len(app.memory.list_all()) == 1

    def test_unknown_id_raises_before_confirm(self, env) -> None:
        app, repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        with pytest.raises(FreeAgentError):
            repl._command(f"/memory merge {a.id} deadbeef")


class TestReviewHints:
    """review 屏要给「照着敲」的合并命令（V1.291）。

    要守两条：摆出来的是**干跑**版本（敲下去不删东西），以及不同类别 /
    不同归属的对子**不给命令**——摆一条必然报错的命令比不摆更糟。
    """

    def test_hint_is_dry_run_only(self, env) -> None:
        app, repl, buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("周三下午不看会议", kind="偏好")
        repl._command("/memory review")
        text = buf.getvalue()
        assert "/memory merge" in text, text
        # 摆出来的那行**不能已经带 confirm**，否则复制粘贴就删了东西
        for line in text.splitlines():
            if "/memory merge" in line:
                assert "confirm" not in line.split("/memory merge", 1)[1]
        assert app.memory.get(a.id) is not None and app.memory.get(b.id) is not None

    def test_keeps_the_newer_one(self, env) -> None:
        app, repl, _buf = env
        older = app.memory.add("周三下午不看会", kind="偏好")
        later = app.memory.add("周三下午不看会议", kind="偏好")
        # 冻结时钟让两条时间戳相同，这里直接换掉 updated_at 再比。
        older = dataclasses.replace(older, updated_at=older.updated_at - ONE_HOUR)
        hint = repl._merge_hint(older, later)
        tail = hint.split("/memory merge", 1)[1].split()
        assert tail[0] == later.id
        assert tail[1] == older.id

    def test_no_hint_across_kinds(self, env) -> None:
        """不同类别不给命令 —— merge 会拒，摆一条必然报错的命令是负价值。"""
        app, repl, _buf = env
        a = app.memory.add("周三下午不看会", kind="偏好")
        b = app.memory.add("六月前把周报自动化", kind="目标")
        hint = repl._merge_hint(a, b)
        assert "/memory merge" not in hint
        assert "不能合并" in hint