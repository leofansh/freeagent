"""MCP 层：把目录变成工具（架构 §6「1+N」/ §10 Step 1）。

## 这个文件守什么

- **声明与可调用集合是同一份数据。** `tools/list` 里 `report_code` 的 enum
  必须逐字等于目录里的 code。写成两份（一份 schema、一份 if/elif）就会漂移，
  而漂移的表现是「工具在、调用报不认识」—— 那种错不报故障，只浪费一轮。
- **多传的参数必须被拒。** 对面多半静默忽略未知键，于是症状是「参数写错了，
  却拿到一份看起来正常的全量数据」。这是最坏的静默错误，必须在这里挡住。
- **失败要回到模型眼前。** 工具级失败用 `isError: true` 的结果，不用
  JSON-RPC error —— 后者会被客户端当 bug 记日志，模型看不到「可用的是哪些」。
- **stdout 只有协议消息。** 一行多余的 print 会让整个会话判成协议错误。
"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from freeagent.domain import ValidationError
from freeagent.services.openmos import OpenMosClient, OpenMosError
from freeagent.services.openmos_mcp import (
    CatalogTools,
    ToolRejected,
    handle,
    serve,
    tool_definition,
)

#: 一份**形状对得上 OpenMOS** 的目录：两个条目，一个口径已登记、一个未登记。
CATALOG: dict[str, Any] = {
    "data": [
        {
            "code": "cost.work_order",
            "title": "工单实际成本",
            "url": "/api/cost/work-order",
            "params": ["start_date", "end_date"],
            "caliber": "发料量×采购均价 + 工序加工费。",
            "caliber_registered": True,
            "permission": "finance:cost:read",
            "answers": "这个月成本比上月高在哪",
            "gaps": [],
        },
        {
            "code": "inv.report",
            "title": "库存报表",
            "url": "/api/storage/inventories/reports",
            "params": ["report_type"],
            "caliber": "",
            "caliber_registered": False,
            "permission": "warehouse:inventory:read",
            "answers": "哪部分呆滞",
            "gaps": ["库位范围按当前用户收窄，跨库位问题会被截断"],
        },
    ],
    "visible": 2,
    "total": 7,
}


class _FakeOpenMos(BaseHTTPRequestHandler):
    """按路径分流的假 OpenMOS：目录走一份、其余当报表数据。"""

    seen: list[dict[str, Any]] = []
    catalog: Any = CATALOG
    #: 非 None 时让目录请求回这个状态码 —— 用来演「没权限」。
    catalog_status: int = 200

    def do_GET(self) -> None:  # noqa: N802 - http.server 约定
        type(self).seen.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
            }
        )
        if self.path.startswith("/api/reports/catalog"):
            body = type(self).catalog
            status = type(self).catalog_status
        else:
            body = {"rows": [{"value": 42}], "echo_path": self.path.split("?")[0]}
            status = 200
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture()
def fakes():
    _FakeOpenMos.seen = []
    _FakeOpenMos.catalog = CATALOG
    _FakeOpenMos.catalog_status = 200
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenMos)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    client = OpenMosClient(f"http://{host}:{port}", "s3cret", timeout_s=5)
    try:
        yield client, _FakeOpenMos
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# -- 声明 ------------------------------------------------------------------ #


class TestToolDefinition:
    def test_enum_equals_catalog_codes_exactly(self) -> None:
        """Step 1 的验收钉子：enum 逐字等于目录 code，不多不少。"""

        spec = tool_definition(CATALOG["data"])
        codes = [e["code"] for e in CATALOG["data"]]
        assert spec["name"] == "query_report"
        assert spec["inputSchema"]["properties"]["report_code"]["enum"] == codes

    def test_description_carries_every_code_and_its_params(self) -> None:
        spec = tool_definition(CATALOG["data"])
        text = spec["description"]
        for entry in CATALOG["data"]:
            assert entry["code"] in text
            assert entry["title"] in text
        assert "start_date、end_date" in text
        assert "report_type" in text

    def test_unregistered_caliber_is_said_out_loud(self) -> None:
        """口径空着不是「没有口径」，是「没登记」—— 模型据此决定多保守。"""

        spec = tool_definition(CATALOG["data"])
        assert "未登记" in spec["description"]

    def test_empty_catalog_yields_no_empty_enum_tool(self, fakes) -> None:
        """空目录不返回工具：返回一个 enum 空的工具会让模型拼命试 code。"""

        client, fake = fakes
        fake.catalog = {"data": [], "visible": 0, "total": 7}
        assert CatalogTools(client, "mos:1001").tools() == []

    def test_missing_data_list_is_an_error_not_a_guess(self, fakes) -> None:
        client, fake = fakes
        fake.catalog = {"visible": 0, "total": 7}
        with pytest.raises(OpenMosError, match="data"):
            CatalogTools(client, "mos:1001").entries()


# -- 调用 ------------------------------------------------------------------ #


class TestCall:
    def test_forwards_to_the_declared_url_with_principal(self, fakes) -> None:
        client, fake = fakes
        out = CatalogTools(client, "mos:1001").call(
            "query_report", {"report_code": "cost.work_order",
                             "params": {"start_date": "2026-11-01"}}
        )
        last = fake.seen[-1]
        assert last["path"].startswith("/api/cost/work-order")
        assert "start_date=2026-11-01" in last["path"]
        assert last["headers"]["x-principal-id"] == "mos:1001"
        assert last["headers"]["x-internal-token"] == "s3cret"
        assert out["url"] == "/api/cost/work-order"
        assert out["params_sent"] == {"start_date": "2026-11-01"}

    def test_echoes_declared_params_so_a_miss_is_visible(self, fakes) -> None:
        """漏传参数的唯一症状是「数据看着正常」—— 所以要把声明过的摊开。"""

        client, _ = fakes
        out = CatalogTools(client, "mos:1001").call(
            "query_report", {"report_code": "cost.work_order"}
        )
        assert out["params_sent"] == {}
        assert out["params_declared"] == ["start_date", "end_date"]

    def test_unknown_code_lists_what_is_available(self, fakes) -> None:
        client, _ = fakes
        with pytest.raises(ToolRejected) as info:
            CatalogTools(client, "mos:1001").call(
                "query_report", {"report_code": "cost.standard"}
            )
        message = str(info.value)
        assert "cost.standard" in message
        assert "cost.work_order" in message and "inv.report" in message

    def test_undeclared_param_is_rejected_not_ignored(self, fakes) -> None:
        """对面会静默忽略未知键 → 必须在这里拒，否则「筛过了」是假的。"""

        client, fake = fakes
        with pytest.raises(ToolRejected) as info:
            CatalogTools(client, "mos:1001").call(
                "query_report",
                {"report_code": "cost.work_order", "params": {"month": "2026-11"}},
            )
        assert "month" in str(info.value)
        assert "start_date" in str(info.value)
        # 关键：一条**报表**请求都不该发出去（拉目录那一次不算）
        report_calls = [
            s for s in fake.seen if not s["path"].startswith("/api/reports/catalog")
        ]
        assert report_calls == []

    def test_nested_value_is_rejected(self, fakes) -> None:
        client, _ = fakes
        with pytest.raises(ToolRejected, match="标量"):
            CatalogTools(client, "mos:1001").call(
                "query_report",
                {"report_code": "inv.report", "params": {"report_type": ["a", "b"]}},
            )

    def test_params_must_be_object(self, fakes) -> None:
        client, _ = fakes
        with pytest.raises(ToolRejected, match="对象"):
            CatalogTools(client, "mos:1001").call(
                "query_report", {"report_code": "inv.report", "params": "report_type=low_stock"}
            )

    def test_unknown_tool_name_is_rejected(self, fakes) -> None:
        client, _ = fakes
        with pytest.raises(ToolRejected, match="没有工具"):
            CatalogTools(client, "mos:1001").call("query_anything", {})

    def test_catalog_fetched_once_per_session(self, fakes) -> None:
        """缓存是为了少一次往返；代价（会话内看不见新条目）写在模块 docstring。"""

        client, fake = fakes
        tools = CatalogTools(client, "mos:1001")
        tools.call("query_report", {"report_code": "cost.work_order"})
        tools.call("query_report", {"report_code": "inv.report"})
        catalog_hits = [s for s in fake.seen if s["path"].startswith("/api/reports/catalog")]
        assert len(catalog_hits) == 1


class TestPrincipal:
    def test_blank_principal_refuses_to_start(self, fakes) -> None:
        client, _ = fakes
        with pytest.raises(ValidationError, match="OPENMOS_PRINCIPAL"):
            CatalogTools(client, "   ")


# -- 协议 ------------------------------------------------------------------ #


def _run(messages: list[dict[str, Any]], tools: CatalogTools) -> list[dict[str, Any]]:
    """把消息喂给 serve，收集 stdout 上的响应。"""

    stdin = io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n")
    stdout = io.StringIO()
    serve(tools, stdin, stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]


class TestProtocol:
    def test_initialize_reports_tools_capability(self, fakes) -> None:
        client, _ = fakes
        out = _run([{"jsonrpc": "2.0", "id": 1, "method": "initialize"}],
                   CatalogTools(client, "mos:1001"))
        assert out[0]["result"]["protocolVersion"]
        assert "tools" in out[0]["result"]["capabilities"]

    def test_notification_gets_no_response(self, fakes) -> None:
        client, _ = fakes
        out = _run([{"jsonrpc": "2.0", "method": "notifications/initialized"}],
                   CatalogTools(client, "mos:1001"))
        assert out == []

    def test_tools_list_returns_the_single_tool(self, fakes) -> None:
        client, _ = fakes
        out = _run([{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}],
                   CatalogTools(client, "mos:1001"))
        tools = out[0]["result"]["tools"]
        assert len(tools) == 1
        assert tools[0]["name"] == "query_report"

    def test_call_success_is_error_false_with_json_text(self, fakes) -> None:
        client, _ = fakes
        out = _run(
            [{"jsonrpc": "2.0", "id": 3, "method": "tools/call",
              "params": {"name": "query_report",
                         "arguments": {"report_code": "inv.report",
                                       "params": {"report_type": "low_stock"}}}}],
            CatalogTools(client, "mos:1001"),
        )
        result = out[0]["result"]
        assert result["isError"] is False
        payload = json.loads(result["content"][0]["text"])
        assert payload["data"]["rows"][0]["value"] == 42

    def test_call_failure_is_error_true_not_jsonrpc_error(self, fakes) -> None:
        """工具级失败必须回到模型眼前，不能被当成协议 bug。"""

        client, _ = fakes
        out = _run(
            [{"jsonrpc": "2.0", "id": 4, "method": "tools/call",
              "params": {"name": "query_report",
                         "arguments": {"report_code": "nope"}}}],
            CatalogTools(client, "mos:1001"),
        )
        assert "error" not in out[0]
        assert out[0]["result"]["isError"] is True
        assert "cost.work_order" in out[0]["result"]["content"][0]["text"]

    def test_boundary_failure_also_reaches_the_model(self, fakes) -> None:
        client, fake = fakes
        fake.catalog_status = 403
        out = _run(
            [{"jsonrpc": "2.0", "id": 5, "method": "tools/call",
              "params": {"name": "query_report", "arguments": {"report_code": "inv.report"}}}],
            CatalogTools(client, "mos:1001"),
        )
        assert out[0]["result"]["isError"] is True
        assert "取数失败" in out[0]["result"]["content"][0]["text"]

    def test_catalog_failure_does_not_kill_the_loop(self, fakes) -> None:
        """目录拉不到要回 -32603 并继续服务。

        进程一死，客户端只看到「连接断开」然后一直等 —— 真实原因（OpenMOS
        没起）一个字都传不出去。这是最难查的一类症状。
        """

        client, fake = fakes
        fake.catalog_status = 403
        out = _run(
            [
                {"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 11, "method": "ping"},
            ],
            CatalogTools(client, "mos:1001"),
        )
        assert out[0]["error"]["code"] == -32603
        assert "目录拉不到" in out[0]["error"]["message"]
        # 第二条还在 —— 循环活着
        assert out[1]["id"] == 11

    def test_unknown_method_is_protocol_error(self, fakes) -> None:
        client, _ = fakes
        out = _run([{"jsonrpc": "2.0", "id": 6, "method": "resources/list"}],
                   CatalogTools(client, "mos:1001"))
        assert out[0]["error"]["code"] == -32601

    def test_bad_json_does_not_kill_the_loop(self, fakes) -> None:
        client, _ = fakes
        stdin = io.StringIO('{"broken\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n')
        stdout = io.StringIO()
        serve(CatalogTools(client, "mos:1001"), stdin, stdout)
        lines = [json.loads(x) for x in stdout.getvalue().splitlines() if x.strip()]
        assert lines[0]["error"]["code"] == -32700
        assert lines[1]["id"] == 7

    def test_blank_lines_are_skipped(self, fakes) -> None:
        client, _ = fakes
        stdin = io.StringIO('\n\n{"jsonrpc":"2.0","id":8,"method":"ping"}\n\n')
        stdout = io.StringIO()
        serve(CatalogTools(client, "mos:1001"), stdin, stdout)
        assert len(stdout.getvalue().splitlines()) == 1


class TestHandleDirect:
    """不经 stdio，直接调 handle —— 协议分派这一层本身值得单测。"""

    def test_tools_call_with_non_object_params(self, fakes) -> None:
        client, _ = fakes
        out = handle(
            CatalogTools(client, "mos:1001"),
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": "oops"},
        )
        assert out is not None and out["error"]["code"] == -32602
