"""「帮我催一下财务」催的是那条正在等的事（V1.440）。

真机：清单里已经有「报价单已发财务，等回话」（等候），说一句「帮我催一下
财务」，库里于是多了一条叫「催财务」的待办 —— 没日子、没提醒，明天也不会
响；而真正在等的那条还静静挂着。「催」这个动作落在谁身上，库里本来就有答案。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 报价单 张总 合同")
    return app


def _waiting_task(app: App, who: str = "财务", title: str = "把报价单发给财务") -> str:
    created = app.chat.respond(f"明天{title}")
    assert created.task_id is not None, created.text
    with app.lock:
        app.tasks.set_kind(
            created.task_id,
            "wait",
            waiting_on=WaitingOn(kind=WaitingKind.PERSON, who_or_what=who, since=WED),
        )
    return created.task_id


class TestNudge:
    def test_催的是那条在等的(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            _waiting_task(app)
            reply = app.chat.respond("帮我催一下财务")
            assert "在等的那条是" in reply.text, reply.text
            assert "提醒你催财务" in reply.text, reply.text
            # 没有多出一条叫「催财务」的待办
            titles = [t.title for t in app.tasks.list_all()]
            assert not any("催" in t for t in titles), titles
        finally:
            app.close()

    def test_给两个按得下去的点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            _waiting_task(app)
            reply = app.chat.respond("催一下财务")
            assert any("半小时" in s for s in reply.suggestions), reply.suggestions
            assert all("财务" in s for s in reply.suggestions), reply.suggestions
        finally:
            app.close()

    def test_没有那条等候就照旧记事(self, tmp_path: Path) -> None:
        # 「明天记得催财务签合同」是**另一件事**，不该被这条规则接走
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("明天记得催财务签合同")
            assert reply.kind.value == "recorded", reply.text
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_催的是别人就不动(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            _waiting_task(app, who="财务")
            reply = app.chat.respond("催一下张总")
            assert "在等的那条是" not in reply.text, reply.text
            assert reply.kind.value == "recorded", reply.text
        finally:
            app.close()