"""「哪些事已经过期了」（V1.473）。

真机落到澄清卡。与「漏了什么」（只看今天那屏）不同：这句问的是**全库**
过了截止还没结束的那几条，跨天也要念出来。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import _OVERDUE_LIST_RE
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 预算")
    app.chat.respond("今天上午八点跟客户开会")
    app.chat.respond("明天下午三点跟财务对报价单")
    return app


class TestOverdueList:
    def test_念出过期的那几条并说过了多久(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("哪些事已经过期了")
            assert reply.kind.value == "answer", reply.text
            assert "已经过了截止时间的有 1 件" in reply.text, reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "过了 1 小时" in reply.text, reply.text
            assert "跟财务对报价单" not in reply.text, reply.text
        finally:
            app.close()

    def test_全库看不是只看今天(self, tmp_path: Path) -> None:
        app = build_app(
            tmp_path / "b.db",
            clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
            energy_windows=EnergyWindows(),
        )
        try:
            app.roles.create("工作", note="财务 预算")
            app.chat.respond("下周一交项目预算")
            reply = app.chat.respond("有哪些逾期的")
            assert reply.kind.value == "answer", reply.text
            assert "没有过期的" in reply.text, reply.text
            assert "1 件都没过截止" in reply.text, reply.text
        finally:
            app.close()

    def test_空库说手上还没事(self, tmp_path: Path) -> None:
        app = build_app(
            tmp_path / "c.db",
            clock=FrozenClock(WED),
            energy_windows=EnergyWindows(),
        )
        try:
            reply = app.chat.respond("哪些事已经过期了")
            assert "没有过期的" in reply.text, reply.text
            assert "手上还没事" in reply.text, reply.text
        finally:
            app.close()

    def test_夹带别的不归这条路(self) -> None:
        assert _OVERDUE_LIST_RE.search("哪些事已经过期了") is not None
        assert _OVERDUE_LIST_RE.search("过期的有哪些") is not None
        assert _OVERDUE_LIST_RE.search("把过期的那个标完成") is None