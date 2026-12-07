# -*- coding: utf-8 -*-
"""装配层：``build_app`` 里那个 OpenMOS 客户端（架构文档 §5.1 / §8 / §10 Step 3）。

## 这个文件守什么

- **不配不是错误。** 两个环境变量都没设时 ``app.openmos is None``，
  ``build_app`` 照常返回 —— 大部分部署根本没有业务系统，让启动失败是错的。
- **配一半必须炸。** 只给 URL 不给 token，``build_app`` 要抛。这里刻意
  **不写 try/except**：吞掉它等于把「没配好」静默降级成「没接」，
  而那正是「发出无鉴权请求、对面默认放行、两边都没有症状」的起点。
- **装配出来的客户端真能读目录。** 起一个真 HTTP 服务当假 OpenMOS，
  从 ``build_app`` 出来的 client 走 ``CatalogTools`` 拿条目 ——
  装配、拼头、解析三处任何一处错，这条都会红。
  mock 掉 HTTP 就正好 mock 掉了「拼头」，而那一步是这层的主要价值。

## 为什么复用 ``CatalogTools`` 而不是直接 ``client.get``

``/openmos`` 命令与 MCP 工具读的是同一份目录逻辑。测试也走同一个入口，
这样「命令能读、工具读不到」这种分叉会在测试里直接暴露。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from freeagent.app import build_app
from freeagent.domain import ValidationError
from freeagent.services import openmos as openmos_mod
from freeagent.services.openmos import OpenMosClient
from freeagent.services.openmos_mcp import CatalogTools

_CATALOG_PAYLOAD = {
    "data": [
        {
            "code": "wo.progress",
            "title": "工单进度",
            "url": "/api/work-orders/statistics/progress",
            "params": [],
            "caliber": "按 planned_end 落在本期",
        }
    ]
}


class _FakeOpenMos(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []

    def do_GET(self) -> None:  # noqa: N802 - http.server 的约定
        type(self).seen.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
            }
        )
        raw = json.dumps(_CATALOG_PAYLOAD, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture()
def fake_openmos():
    _FakeOpenMos.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenMos)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}", _FakeOpenMos
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _clear_openmos_env(monkeypatch):
    """先把两个变量清掉：机器上真配着 OpenMOS 时，用例不该被环境带跑。"""
    monkeypatch.delenv(openmos_mod.BASE_URL_ENV, raising=False)
    monkeypatch.delenv(openmos_mod.TOKEN_ENV, raising=False)


def _make_app(tmp_path, **kwargs):
    app = build_app(tmp_path / "agent.db", **kwargs)
    return app


class TestAssembly:
    def test_no_env_means_none(self, tmp_path) -> None:
        """两个都没设 = 这个部署没接业务系统，正常，不抛。"""
        app = _make_app(tmp_path)
        try:
            assert app.openmos is None
        finally:
            app.close()

    def test_half_config_raises(self, tmp_path, monkeypatch) -> None:
        """只给 URL 不给 token —— 配置错了，必须抛，不许静默变成 None。"""
        monkeypatch.setenv(openmos_mod.BASE_URL_ENV, "http://127.0.0.1:5000")
        with pytest.raises(ValidationError) as exc:
            _make_app(tmp_path)
        assert openmos_mod.TOKEN_ENV in str(exc.value)

    def test_half_config_raises_the_other_way(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv(openmos_mod.TOKEN_ENV, "abc")
        with pytest.raises(ValidationError) as exc:
            _make_app(tmp_path)
        assert openmos_mod.BASE_URL_ENV in str(exc.value)

    def test_full_config_builds_client(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv(openmos_mod.BASE_URL_ENV, "http://127.0.0.1:5000")
        monkeypatch.setenv(openmos_mod.TOKEN_ENV, "s3cret")
        app = _make_app(tmp_path)
        try:
            assert isinstance(app.openmos, OpenMosClient)
        finally:
            app.close()


class TestWiredClientReallyReads:
    def test_catalog_is_readable_through_assembly(
        self, tmp_path, monkeypatch, fake_openmos
    ) -> None:
        """装配 → 拼头 → 解析，一条链走通；目录条目能拿到。"""
        base, recorder = fake_openmos
        monkeypatch.setenv(openmos_mod.BASE_URL_ENV, base)
        monkeypatch.setenv(openmos_mod.TOKEN_ENV, "s3cret")

        app = _make_app(tmp_path)
        try:
            client = app.openmos
            assert client is not None
            entries = CatalogTools(client, "mos:1").entries()
        finally:
            app.close()

        assert [e["code"] for e in entries] == ["wo.progress"]
        assert len(recorder.seen) == 1
        sent = recorder.seen[0]
        assert sent["path"] == "/api/reports/catalog"
        # 头是这一层的全部价值：少一个，对面要么拒、要么少过滤。
        assert sent["headers"]["x-internal-token"] == "s3cret"
        assert sent["headers"]["x-principal-id"] == "mos:1"
