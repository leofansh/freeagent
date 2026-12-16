"""只说了钟点的今天事，就要进今天那一屏（V1.446）。

真机：「下午三点见客户」落成 `scheduled_for=None` + `due_time=今天 15:00`，
回执写着「还没排日子，今天不用惦记它，15:00 前截止」—— 前半句和后半句
自相矛盾。更糟的是它**不进今天这一屏**，于是「我接下来该干什么」答
「今天没有排进来的事务」，紧接着又补一句「还有「下午三点见客户」今天就
要交，它没排在清单里」：同一屏自己打自己的脸。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 报价单 张总 合同 客户 年报 董事会")
    return app


class TestTodaysClock:
    def test_只说钟点也排到今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            created = app.chat.respond("下午三点见客户")
            task = app.tasks.get(created.task_id)
            assert task.scheduled_for == date(2026, 12, 16), task.scheduled_for
            assert task.due_time == datetime(2026, 12, 16, 15, 0)
        finally:
            app.close()

    def test_回执不再说还没排日子(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("下午三点见客户")
            assert "还没排日子" not in reply.text, reply.text
            assert "排到今天" in reply.text, reply.text
        finally:
            app.close()

    def test_今天这一屏不再自相矛盾(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("下午三点见客户")
            reply = app.chat.respond("我接下来该干什么")
            assert "下午三点见客户" in reply.text, reply.text
            assert "没排在清单里" not in reply.text, reply.text
        finally:
            app.close()

    def test_交期在将来仍算没排日子(self, tmp_path: Path) -> None:
        # 反面：「周五前给他」是**交期**，不是排期 —— 不能因为有个 due 就把
        # 它塞进今天。
        app = _build(tmp_path / "d.db")
        try:
            created = app.chat.respond("把报价单发给财务，周五前必须给到")
            assert created.task_id is not None, created.text
            task = app.tasks.get(created.task_id)
            assert task.scheduled_for is None or task.scheduled_for >= date(2026, 12, 18), (
                task.scheduled_for
            )
        finally:
            app.close()

    def test_只排明天的不进今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("今天有什么安排")
            assert "跟张总过一下合同" not in reply.text.split("另外")[0], reply.text
        finally:
            app.close()