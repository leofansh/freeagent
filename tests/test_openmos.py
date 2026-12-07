"""与 OpenMOS 的边界客户端（三层架构 §5.1 / §8）。

## 这个文件守什么

- **头必须真的发出去了**：`X-Internal-Token` 与 `X-Principal-Id` 少一个，
  对面要么拒（看不出原因），要么放行（等于没有鉴权）。用真 HTTP 服务验，
  不 mock —— mock 掉的正是「拼头」这一步。
- **每种失败都要变成一个说得清原因的异常**：连不上 / 4xx / 返回不是 JSON。
  静默返回空 dict 的话，上层会把「取不到」当成「是 0」。
- **默认只许回环**：宽松默认会让「同机」这条安全前提在某次复制粘贴里失效，
  而失效之后请求照样成功。
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from freeagent.domain import ValidationError
from freeagent.services.openmos import OpenMosClient, OpenMosConfig, OpenMosError


class _Recorder(BaseHTTPRequestHandler):
    """一个假 OpenMOS：记下收到的头，按 ``status`` 回话。"""

    status = 200
    payload: Any = {"ok": True}
    #: 非 None 时直接发这段字节 —— 用来演 502 的 HTML 错误页，那种响应
    #: 在真实网关后面很常见，而它恰恰是 ``json.loads`` 会炸的那一类。
    raw: bytes | None = None
    seen: list[dict[str, Any]] = []

    def do_GET(self) -> None:  # noqa: N802 - http.server 的约定
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8") if length else ""
        type(self).seen.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
        )
        if type(self).raw is not None:
            raw = type(self).raw or b""
        elif type(self).payload is None:
            raw = b""
        else:
            raw = json.dumps(self.payload, ensure_ascii=False).encode("utf-8")
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: Any) -> None:  # 别把测试输出糊满
        return


@pytest.fixture()
def fakes():
    """起一个假 OpenMOS，交出 (client, recorder)。"""

    _Recorder.seen = []
    _Recorder.status = 200
    _Recorder.payload = {"ok": True}
    _Recorder.raw = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    client = OpenMosClient(f"http://{host}:{port}", "s3cret", timeout_s=5)
    try:
        yield client, _Recorder
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _dead_port() -> int:
    """拿一个确定没人监听的端口。"""

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestHeaders:
    def test_sends_token_and_principal(self, fakes) -> None:
        client, recorder = fakes
        client.get("/api/reports/cost", principal_id="feishu:ou_zhang")

        assert len(recorder.seen) == 1
        headers = recorder.seen[0]["headers"]
        assert headers["x-internal-token"] == "s3cret"
        assert headers["x-principal-id"] == "feishu:ou_zhang"

    def test_turn_id_only_when_given(self, fakes) -> None:
        client, recorder = fakes
        client.get("/a", principal_id="feishu:ou_zhang")
        client.get("/b", principal_id="feishu:ou_zhang", turn_id="t-1")

        assert "x-turn-id" not in recorder.seen[0]["headers"]
        assert recorder.seen[1]["headers"]["x-turn-id"] == "t-1"

    def test_post_sends_json_body(self, fakes) -> None:
        client, recorder = fakes
        client.post("/api/x", {"q": "成本"}, principal_id="mos:1001")

        assert json.loads(recorder.seen[0]["body"]) == {"q": "成本"}
        assert recorder.seen[0]["headers"]["content-type"].startswith("application/json")


class TestTransport:
    def test_params_are_url_encoded(self, fakes) -> None:
        client, recorder = fakes
        client.get("/api/x", principal_id="mos:1", params={"a": "值 一", "b": "", "c": None})

        assert recorder.seen[0]["path"].startswith("/api/x?a=")
        assert "b=" not in recorder.seen[0]["path"]  # 空值不发，别让对面当过滤条件
        assert "c=" not in recorder.seen[0]["path"]

    def test_returns_parsed_object(self, fakes) -> None:
        client, recorder = fakes
        recorder.payload = {"rows": [{"amount": 12}]}

        assert client.get("/api/x", principal_id="mos:1") == {"rows": [{"amount": 12}]}

    def test_empty_body_returns_empty_dict(self, fakes) -> None:
        client, recorder = fakes
        recorder.payload = None

        # 空响应体是 204 一类，返回 {} 而不是报错；但上层不该把它当成「有数据」
        assert client.get("/api/x", principal_id="mos:1") == {}


class TestFailures:
    def test_403_carries_status_and_body(self, fakes) -> None:
        client, recorder = fakes
        recorder.status = 403
        recorder.payload = {"error": {"code": "NO_PERMISSION"}}

        with pytest.raises(OpenMosError) as caught:
            client.get("/api/reports/cost", principal_id="feishu:ou_x")

        assert caught.value.status == 403
        assert "NO_PERMISSION" in str(caught.value)
        assert "OPENMOS_TOKEN" in str(caught.value)  # 下一步要说出来

    def test_unreachable_says_so_instead_of_guessing(self) -> None:
        client = OpenMosClient(f"http://127.0.0.1:{_dead_port()}", "s3cret", timeout_s=2)

        with pytest.raises(OpenMosError) as caught:
            client.get("/api/reports/cost", principal_id="mos:1")

        assert caught.value.status is None
        assert "不可达" in str(caught.value)
        # 这条消息是给人看的下一步，不是给机器猜的
        assert "OpenMOS" in str(caught.value)

    def test_non_json_body_is_an_error(self, fakes) -> None:
        client, recorder = fakes
        # 200 却回 HTML（代理/反代拦下来改写很常见）：这是 json.loads 会炸的那一类，
        # 必须报错而不是当成「没有数据」
        recorder.raw = b"<html>Bad Gateway</html>"

        with pytest.raises(OpenMosError) as caught:
            client.get("/api/x", principal_id="mos:1")

        assert caught.value.status is None
        assert "不是 JSON" in str(caught.value)

    def test_gateway_html_is_reported_with_status(self, fakes) -> None:
        client, recorder = fakes
        recorder.status = 502
        recorder.raw = b"<html>Bad Gateway</html>"

        with pytest.raises(OpenMosError) as caught:
            client.get("/api/x", principal_id="mos:1")

        assert caught.value.status == 502
        assert "Bad Gateway" in str(caught.value)


class TestConstruction:
    def test_empty_token_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            OpenMosClient("http://127.0.0.1:5000", "  ")

    def test_remote_host_needs_explicit_flag(self) -> None:
        with pytest.raises(ValidationError) as caught:
            OpenMosClient("http://10.0.0.8:5000", "s3cret")
        assert "签名" in str(caught.value)

        # 显式开才走；这条开关是「以后跨机」的入口，不是默认
        OpenMosClient("http://10.0.0.8:5000", "s3cret", allow_remote=True)

    def test_bare_host_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            OpenMosClient("127.0.0.1:5000", "s3cret")

    def test_localhost_is_loopback(self) -> None:
        OpenMosClient("http://localhost:5000", "s3cret")  # 构造不抛即通过

    def test_missing_principal_is_refused(self, fakes) -> None:
        client, recorder = fakes

        with pytest.raises(ValidationError):
            client.get("/api/x", principal_id="  ")

        assert recorder.seen == []  # 一个请求都不该发出去


class TestFromEnv:
    def test_reads_both(self) -> None:
        config = OpenMosConfig.from_env(
            {"OPENMOS_BASE_URL": "http://127.0.0.1:5000", "OPENMOS_TOKEN": "k"}
        )

        assert config.base_url == "http://127.0.0.1:5000"
        assert config.token == "k"

    def test_names_what_is_missing(self) -> None:
        with pytest.raises(ValidationError) as caught:
            OpenMosConfig.from_env({"OPENMOS_BASE_URL": "http://127.0.0.1:5000"})

        assert "缺 OPENMOS_TOKEN" in str(caught.value)
        # 提示段里会同时出现两个变量名（告诉人怎么写），缺的只有 TOKEN
        assert "OPENMOS_BASE_URL（形如" in str(caught.value)
