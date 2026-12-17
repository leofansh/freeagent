"""「最近有什么要跟进的」（V1.467）。

真机：「最近有什么要跟进的」→ 澄清卡（「我没把握 —— 你是要记一件事，还是
想看点什么？」）。它与 V1.452 的「有没有该催的人」是**同一份账** —— 挂在
别人手上那几件 —— 只是换了说法。一句问账的话被答成「你想记什么」，等于
承认自己不看账。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain.models import WaitingKind, WaitingOn
from freeagent.services.chat import _CHASE_LIST_RE
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 供应商")
    return app


def _waiting(app: App, said: str, who: str, *, since: datetime, follow: datetime) -> str:
    created = app.chat.respond(said)
    assert created.task_id is not None, created.text
    with app.lock:
        app.tasks.set_kind(
            created.task_id,
            "wait",
            waiting_on=WaitingOn(
                kind=WaitingKind.PERSON,
                who_or_what=who,
                since=since,
                follow_up_at=follow,
            ),
        )
    return created.task_id


class TestFollowupAsk:
    def test_要跟进的走等候那本账(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            _waiting(
                app,
                "明天把报价单发给财务",
                "财务",
                since=WED,
                follow=WED + timedelta(days=2),
            )
            reply = app.chat.respond("最近有什么要跟进的")
            assert "还没到该催的时候" in reply.text, reply.text
            assert "财务" in reply.text, reply.text
        finally:
            app.close()

    def test_一件都没挂就直说没有(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("最近有什么要跟进的")
            assert "没有在等谁回话" in reply.text, reply.text
        finally:
            app.close()

    def test_跟进一下是让我去做不是问句(self) -> None:
        # 反面：这是差事，不是问账。被这道闸抢走就等于没记、也没做。
        assert _CHASE_LIST_RE.search("跟进一下张总那边的事") is None
        assert _CHASE_LIST_RE.search("下周一要跟进供应商的报价") is None