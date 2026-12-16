"""回音到了，那条等候要收掉（V1.439）。

真机三段连续对话：交代「把报价单发给财务了，等他们回话」→ 落了一条等候 →
过一会儿说「财务回话了，说周五前给」—— 系统**又新建了一条**，上面那条等候
一直挂着「在等对方回话」，而对方早就回过了。秘书收到回音的第一件事是划掉
那条等着的，不是再记一条等着的。

等候由测试自己摆好（``set_kind("wait")``）：真机上它的来源是模型那条路，
这里要钉的是**收到回音之后**的那几步。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskKind, TaskState, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 报价单 张总 合同 材料 预算")
    return app


def _waiting_task(app: App, title: str = "把报价单发给财务了", who: str = "财务"):
    """先落一条普通待办，再把它摆成「在等谁」。"""
    created = app.chat.respond(f"明天把{title}")
    assert created.task_id is not None, created.text
    with app.lock:
        app.tasks.set_kind(
            created.task_id,
            "wait",
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=who,
                since=WED,
            ),
        )
    return app.tasks.get(created.task_id)


def _waits(app: App) -> list:
    return [t for t in app.tasks.list_open() if t.kind is TaskKind.WAIT]


class TestHearBack:
    def test_回音到了就收掉那条等候(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            task = _waiting_task(app)
            reply = app.chat.respond("财务回话了，说周五前给")
            assert "收掉" in reply.text, reply.text
            assert _waits(app) == []
            assert app.tasks.get(task.id).state is TaskState.DONE
        finally:
            app.close()

    def test_只有动词的承诺不另记一条(self, tmp_path: Path) -> None:
        # 「周五前给」只有日子加一个动词：那是复述回音，记下来会多一条
        # 永远不完成、标题就叫「周五前给」的待办
        app = _build(tmp_path / "c.db")
        try:
            _waiting_task(app)
            app.chat.respond("财务回话了，说周五前给")
            titles = [t.title for t in app.tasks.list_all()]
            assert not any(t == "周五前给" for t in titles), titles
        finally:
            app.close()

    def test_带一件新事的回音记那件事(self, tmp_path: Path) -> None:
        # 没有对应的等候，但回音里带了一件新的事：标题要那件事，
        # 不是「张总回话了，说…」这句转述
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("张总回话了，说周五前把合同寄过来")
            titles = [t.title for t in app.tasks.list_all()]
            assert len(titles) == 1, titles
            assert "回话了" not in titles[0], titles
            assert "合同" in titles[0], titles
        finally:
            app.close()

    def test_对不上哪条就不动(self, tmp_path: Path) -> None:
        # 「财务回话了」而清单里在等的是别人 —— 不许瞎收一条别人的等候
        app = _build(tmp_path / "e.db")
        try:
            _waiting_task(app, title="把材料发给李经理了", who="李经理")
            app.chat.respond("财务回话了")
            assert len(_waits(app)) == 1, [t.title for t in app.tasks.list_open()]
        finally:
            app.close()

    def test_问句不算回音(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            _waiting_task(app)
            reply = app.chat.respond("财务回话了吗")
            assert "收掉" not in reply.text, reply.text
            assert len(_waits(app)) == 1
        finally:
            app.close()


class TestAskForTheReply:
    def test_还没回音就说还没回音(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "g.db")
        try:
            _waiting_task(app)
            reply = app.chat.respond("财务那边有回音了吗")
            assert "还没回音" in reply.text, reply.text
            # 不能答成「那边还有 1 件」那种清单
            assert "还有 1 件" not in reply.text, reply.text
        finally:
            app.close()

    def test_收掉之后问也答得出(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "h.db")
        try:
            _waiting_task(app)
            app.chat.respond("财务回话了")
            reply = app.chat.respond("财务那边有回音了吗")
            assert "回音到了" in reply.text, reply.text
            assert "还没回音" not in reply.text, reply.text
        finally:
            app.close()