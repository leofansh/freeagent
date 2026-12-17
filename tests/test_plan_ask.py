"""「帮我排一下明天」（V1.471）。

真机落到「放到哪条脉络？」—— 用户若答「工作」，库里就多一条叫「帮我排
一下明天」的事务，而他一件事都没被排过。让我替他排日子这件事做不了，
该说的是出路：能念明天排着什么，也能把某件事挪到某天。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import _PLAN_ASK_RE
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 合同")
    app.chat.respond("明天下午三点跟张总对合同")
    return app


class TestPlanAsk:
    def test_排一下明天不记成待办(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            before = len(app.tasks.list_all())
            reply = app.chat.respond("帮我排一下明天")
            assert reply.kind.value == "cannot", reply.text
            assert "排好" in reply.text, reply.text
            assert len(app.tasks.list_all()) == before, reply.text
        finally:
            app.close()

    def test_规划这周日程也答做不了(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("帮我规划一下这周的日程")
            assert reply.kind.value == "cannot", reply.text
            assert "明天有什么安排" in reply.text, reply.text
        finally:
            app.close()

    def test_带具体事由的安排仍是记事(self) -> None:
        assert _PLAN_ASK_RE.match("帮我排一下明天") is not None
        assert _PLAN_ASK_RE.match("帮我规划一下这周的日程") is not None
        assert _PLAN_ASK_RE.match("帮我安排明天九点跟张总开会") is None
        assert _PLAN_ASK_RE.match("明天有什么安排") is None