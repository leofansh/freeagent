"""桥接掉线要看得见（V1.318）：每天 9:00 那条日志里说清楚。

事故原样：飞书里发「你好」没回，查下去发现桥接进程从 12/11 起就没在跑
—— 而**没有任何地方会说这件事**。代码没坏，是「坏了没人知道」。

这一版两个动作：把它做成登录自启（`tools/install_bridge_task.ps1`），
并在 `run_due` 每天那条日志里带一句「没在跑」。测试钉的是后者的探针：

* 端口绑得上 → 没在跑（`PortLock` 只 bind 不 listen，所以只能这么探）；
* 端口绑不上 → 在跑；
* 在跑时**一个字都不说**（静默原则，否则日志里天天有一行会被忽略的噪音）。
"""

from __future__ import annotations

import socket
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.cli import app as cli_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestProbe:
    def test_free_port_means_not_running(self) -> None:
        assert cli_app._feishu_bridge_running(_free_port()) is False

    def test_held_port_means_running(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        try:
            assert cli_app._feishu_bridge_running(port) is True
        finally:
            sock.close()


class TestRunDueSays:
    @pytest.fixture()
    def app(self, tmp_path: Path):
        clock = FrozenClock(datetime(2026, 12, 13, 9, 0))
        a = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
        yield a
        a.close()

    def test_bridge_down_is_reported(self, app, monkeypatch) -> None:
        monkeypatch.setattr(cli_app, "_feishu_bridge_running", lambda *a, **k: False)
        lines: list[str] = []
        cli_app.run_due(app, out=lines.append)
        text = "\n".join(lines)
        assert "飞书桥接：没在跑" in text

    def test_bridge_up_stays_silent(self, app, monkeypatch) -> None:
        monkeypatch.setattr(cli_app, "_feishu_bridge_running", lambda *a, **k: True)
        lines: list[str] = []
        cli_app.run_due(app, out=lines.append)
        assert "飞书桥接" not in "\n".join(lines)