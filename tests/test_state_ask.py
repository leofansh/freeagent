"""问句不许落库：「这个合同签了没有」「我今天做了几件事」（V1.451）。

真机上这两句都被**当成一件事记了下来**：库里多出一条叫「这个合同签了没有」
的待办。问句落库是最坏的一种错 —— 他没交代任何事，明天那一屏却多出一条
不知道是谁的活，而真那条（合同）一个字没动。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    app.chat.respond("明天上午十点跟张总过一下合同")
    return app


class TestStateAsk:
    def test_问完成没有答状态且不落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            before = len(app.task_repo.list_all())
            reply = app.chat.respond("这个合同签了没有")
            assert "跟张总过一下合同" in reply.text, reply.text
            assert len(app.task_repo.list_all()) == before, "问句落库了"
        finally:
            app.close()

    def test_问回音按等候答(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("周五前把报价单发给财务，等财务回话")
            reply = app.chat.respond("报价单财务回话了没有")
            assert "回音" in reply.text, reply.text
            assert len(app.task_repo.list_open()) == 2, "问句落库了"
        finally:
            app.close()

    def test_对不上说没有也不落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            before = len(app.task_repo.list_all())
            reply = app.chat.respond("张三那件事批了吗")
            assert "张三" in reply.text, reply.text
            assert "没有跟" in reply.text, reply.text
            assert len(app.task_repo.list_all()) == before
        finally:
            app.close()

    def test_已办完的说已办完(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            task = app.task_repo.list_open()[0]
            app.tasks.complete(task.id)
            reply = app.chat.respond("跟张总的合同签了没有")
            assert "已完成" in reply.text, reply.text
        finally:
            app.close()

    def test_我今天做了几件事数件数(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            task = app.task_repo.list_open()[0]
            app.tasks.complete(task.id)
            reply = app.chat.respond("我今天做了几件事")
            assert "标完了 1 件" in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
        finally:
            app.close()