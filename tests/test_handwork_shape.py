"""「这周五前把合同条款过完」不许被「这周」视图吞掉（V1.475）。

动词表里没有「过」，12 字以内又带「这周」—— 他交代的事被答成一句
「这周没有排进来的事」，无声无息地没记上。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.llm.provider import query_shaped
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 周报")
    return app


class TestHandworkShape:
    def test_把字补语句不是查询形状(self) -> None:
        assert query_shaped("这周五前把合同条款过完") is False
        assert query_shaped("明天把报价单整理掉") is False
        assert query_shaped("这周把周报写一下") is False

    def test_这周仍然是要视图(self) -> None:
        assert query_shaped("这周我得盯哪几件") is True
        assert query_shaped("这个星期有什么") is True

    def test_把字句真的落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("这周五前把合同条款过完")
            assert reply.kind.value == "recorded", reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert any("合同条款" in t for t in titles), titles
        finally:
            app.close()