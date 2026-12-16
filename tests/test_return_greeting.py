"""「我回来了」—— 秘书该报他不在的这段时间发生了什么（V1.417）。

此前这句话会被模型当成寒暄或一条查询：答「欢迎回来，您今天还有 3 件事」，
或者更糟，记成一条叫「我回来了」的事务。三句话才是交代：响过什么、成了
什么、下一件是什么。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = datetime(2026, 12, 16, 14, 30)


def _build(db: Path, now: datetime = TODAY) -> App:
    app = build_app(db, clock=FrozenClock(now), energy_windows=EnergyWindows())
    app.roles.create("工作项目", note="财务 材料 预算")
    return app


class TestReturningIsAnUpdate:
    def test_回来了_报响过什么成了什么下一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat._record("下午三点跟张总对预算", ["下午三点跟张总对预算"])
            reply = app.chat.returned("我回来了")
            assert reply is not None
            text = reply.text
            assert "回来了" in text
            # 下一件必须说出来（15:00 那件）
            assert "张总" in text, text
        finally:
            app.close()

    def test_回来了_不许把它记成一条事(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("我回来了")
            titles = [t.title for t in app.tasks.list_all()]
            assert titles == [], titles
            assert "回来" in reply.text
        finally:
            app.close()

    def test_空手也照实说(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.returned("刚回来")
            assert reply is not None
            assert "没什么事" in reply.text
            assert "空的" in reply.text
        finally:
            app.close()

    def test_逾期要说(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db", datetime(2026, 12, 18, 14, 0))
        try:
            role = app.roles.get_by_name("工作项目").id
            task = app.tasks.create("给财务的报价单", role_ids=(role,))
            app.tasks.set_state(task.id, TaskState.INBOX)
            app.conn.execute(
                "UPDATE tasks SET due_time = ? WHERE id = ?",
                ("2026-12-16T12:00:00", task.id),
            )
            app.conn.commit()
            reply = app.chat.returned("我回来了")
            assert reply is not None
            assert "逾期" in reply.text, reply.text
        finally:
            app.close()

    def test_明天的件要说清是明天(self, tmp_path: Path) -> None:
        # 真机：晚上八点说「我回来了」，下一件落在明天 10:00，却只印了
        # 「10:00」—— 读起来像十点还没到。
        app = _build(tmp_path / "e.db", datetime(2026, 12, 16, 20, 0))
        try:
            app.chat._record("明天上午十点跟张总对预算", ["明天上午十点跟张总对预算"])
            reply = app.chat.returned("我回来了")
            assert reply is not None
            assert "明天" in reply.text, reply.text
            assert "10:00" in reply.text, reply.text
        finally:
            app.close()

    def test_问句与带正事的不算回来语(self) -> None:
        from freeagent.services.chat import _looks_like_return

        assert _looks_like_return("我回来了")
        assert _looks_like_return("我回来了。")
        assert not _looks_like_return("我回来了吗")
        assert not _looks_like_return("我到了公司就把材料发给你")
        assert not _looks_like_return("开完会了，把纪要发我")