"""「不用等 X 了」—— 撤掉等候，那条事还留着（V1.443）。

闭环的最后一格。V1.441 让等候会自己回来问，V1.442 让它会顺延，于是只剩
「他不想等了」没接：此前说「这事不用等财务了」，回的是「我没把握 —— 你是
要记一件事，还是想看点什么？」，而那条等候继续挂着，跟进日照样来问，问的
还是他已经放弃的那件事。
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
    app.roles.create("工作", note="财务 报价单 张总 合同")
    return app


def _waiting(app: App, title: str, who: str) -> str:
    # 句子要够「像一件事」：光一个名词短语会被当澄清（V1.441 那条经验）。
    created = app.chat.respond(f"{title}，等{who}回话")
    assert created.task_id is not None, created.text
    with app.lock:
        app.tasks.set_kind(
            created.task_id,
            "wait",
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=who,
                since=WED,
                follow_up_at=WED,
            ),
        )
    return created.task_id


class TestLetGo:
    def test_不等了就撤等候那条还在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            task_id = _waiting(app, "把报价单发给财务", "财务")
            app.chat.respond("不等财务回了")
            assert len(app.tasks.list_all()) == 1
            task = app.tasks.get(task_id)
            assert task.kind is TaskKind.ACTION
            assert task.waiting_on is None
            assert task.state is TaskState.INBOX
        finally:
            app.close()

    def test_回执说留着并给下一步(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            _waiting(app, "把报价单发给财务", "财务")
            reply = app.chat.respond("这事不用等财务了")
            assert "不再等" in reply.text, reply.text
            assert "留着" in reply.text, reply.text
            assert any("不做了" in str(s) for s in reply.suggestions), reply.suggestions
            assert any("定个点" in reply.text or "提醒我做这个" in str(s) for s in reply.suggestions)
        finally:
            app.close()

    def test_只撤他点名的那一条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            cai = _waiting(app, "把报价单发给财务", "财务")
            zhang = _waiting(app, "把合同发给张总", "张总")
            app.chat.respond("不用等张总了")
            assert app.tasks.get(zhang).waiting_on is None
            assert app.tasks.get(cai).waiting_on is not None
        finally:
            app.close()

    def test_记事的句子不被吞(self, tmp_path: Path) -> None:
        # 包含匹配会把这句当「不等了」，然后悄悄撤掉一条等候。
        app = _build(tmp_path / "d.db")
        try:
            task_id = _waiting(app, "把报价单发给财务", "财务")
            reply = app.chat.respond("不等人齐了再开会")
            assert app.tasks.get(task_id).waiting_on is not None
            assert reply.kind.value != "answer" or "不再等" not in reply.text
        finally:
            app.close()

    def test_没有等候时不接管(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("不等了")
            assert "不再等" not in reply.text, reply.text
        finally:
            app.close()

    def test_问句不改等候(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            task_id = _waiting(app, "把报价单发给财务", "财务")
            app.chat.respond("还要继续等吗")
            assert app.tasks.get(task_id).waiting_on is not None
        finally:
            app.close()