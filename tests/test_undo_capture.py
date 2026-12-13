"""误记自纠（V1.316）：一句「记错了」就能撤，不用记 id。

产品定义 2.2 的缺口写得很直白：**误记之后没有低代价的自纠回路**。
此前唯一的路是敲 ``/task del <长 id>`` —— 把成本又推回给用户，
而秘书记错一次的成本，本来就该由秘书自己抹平。

这一版钉四条边界：

* 只撤**刚刚那一条**（留一列就变成「撤销历史」，比不撤更重）；
* 「记错了，应该周五交」是**改**，不是撤 —— 当撤会把用户刚说的更正一起丢掉；
* 撤不到就说「没有可撤的」，绝不假装删过；
* 服务层闸门（正在跑 / 有待批项）照旧生效，客户端不绕。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli.app import MODE_PLAN, Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.intent import UNDO_EMPTY_REPLY, is_undo
from freeagent.services.sorting import EnergyWindows

NOW = datetime(2026, 12, 9, 9, 0)
RECORD = "工作 周五前给张总报价单"


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(NOW)
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    app.roles.create("工作")
    buf = io.StringIO()
    yield app, Repl(app, out=buf), buf
    app.close()


class TestIsUndo:
    @pytest.mark.parametrize(
        "text",
        ["记错了", "我记错了", "刚才那条别记", "撤回上一条", "上一条撤掉", "这条作废", "白记了"],
    )
    def test_plain_undo_sentences(self, text: str) -> None:
        assert is_undo(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "记错了，应该周五交",           # 是在改，不是撤
            "改成周五吧",                  # 只有更正动作
            "周五前给张总报价单",           # 正常记事
            "把刚才那条的截止改到周五",       # 改字段
            "这个先放着",                  # 暂缓表态（另一道闸管）
        ],
    )
    def test_not_undo(self, text: str) -> None:
        assert is_undo(text) is False

    def test_blank_is_not_undo(self) -> None:
        assert is_undo("   ") is False


class TestUndoCapture:
    def test_say_it_mistakenly_deletes_the_last_one(self, env) -> None:
        app, r, buf = env
        r._natural(RECORD)
        assert len(app.tasks.list_all()) == 1
        buf.seek(0)
        buf.truncate()

        r._natural("记错了")

        assert app.tasks.list_all() == [], "说「记错了」之后那条还留着"
        assert "撤掉了" in buf.getvalue()
        assert r._last_capture is None

    def test_nothing_captured_says_so(self, env) -> None:
        _, r, buf = env
        r._natural("记错了")
        assert UNDO_EMPTY_REPLY in buf.getvalue()

    def test_only_one_shot(self, env) -> None:
        """撤过一次就没了 —— 第二次必须说「没有可撤的」，不能顺手再删一条。"""
        app, r, buf = env
        r._natural(RECORD)
        r._natural("记错了")
        buf.seek(0)
        buf.truncate()
        r._natural("记错了")
        assert UNDO_EMPTY_REPLY in buf.getvalue()

    def test_new_capture_moves_the_pointer(self, env) -> None:
        """撤的是「刚刚」那一条：先说一句新的，再撤就得撤新的。"""
        app, r, _ = env
        r._natural(RECORD)
        r._natural("工作 周五前把合同寄给李总")
        assert len(app.tasks.list_all()) == 2
        r._natural("记错了")
        left = app.tasks.list_all()
        assert len(left) == 1, "撤完后应该只剩一条"
        assert "报价单" in left[0].title, "撤掉的应是新的那条（合同），更早的留着"

    def test_correction_is_not_undo(self, env) -> None:
        """「记错了，应该周五交」放行到记事，不是把上一条删掉。"""
        app, r, buf = env
        r._natural(RECORD)
        assert len(app.tasks.list_all()) == 1
        r._natural("记错了，应该是周五交")
        assert len(app.tasks.list_all()) >= 1, "更正句把上一条删了"
        assert "撤掉了" not in buf.getvalue()

    def test_plan_mode_does_not_undo(self, env) -> None:
        """Plan 模式零副作用：里面说「记错了」不该动库。"""
        app, r, _ = env
        r._natural(RECORD)
        r._mode = MODE_PLAN
        r._dispatch("记错了")
        assert len(app.tasks.list_all()) == 1

    def test_last_items_drops_the_deleted_id(self, env) -> None:
        """撤掉的那条不该还挂在指代列表里，否则「第二个」会指到已删除的。"""
        app, r, _ = env
        r._natural(RECORD)
        r._last_items = [t.id for t in app.tasks.list_all()]
        r._natural("记错了")
        assert r._last_items == []