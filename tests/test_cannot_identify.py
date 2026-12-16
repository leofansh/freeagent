"""认不出「哪一条」时不许说「什么都不存在」（V1.464）。

真机「这个项目到哪一步了」→「没找到你说的是哪一条。现在也没排进来的事务。」
库里明明有两条，只是今天的屏上是空的 —— 那句话在自己脑袋上打了一枪。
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目")
    return app


class TestCannotIdentify:
    def test_空库就说一件都没记(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("这个项目到哪一步了")
            assert "一件都没记" in reply.text, reply.text
        finally:
            app.close()

    def test_今天没排着就念手上的(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            reply = app.chat.respond("这个项目到哪一步了")
            assert "今天没排着" in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
            assert "也没排进来" not in reply.text, reply.text
        finally:
            app.close()

    def test_今天有排着照旧念今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("今天下午三点跟客户开会")
            reply = app.chat.respond("这个项目到哪一步了")
            assert "今天排着的是" in reply.text, reply.text
            assert "跟客户开会" in reply.text, reply.text
        finally:
            app.close()