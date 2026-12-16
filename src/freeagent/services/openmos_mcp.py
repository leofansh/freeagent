"""把 OpenMOS 的报表目录暴露成一个 MCP 工具（架构 §6「1+N」）。

## 为什么是**一个**工具，不是六十个

§6 定的是 `query_report(report_code, params)`。报表会长到几十条，一条一个工具
就会让模型在几十个名字里挑，挑错率随数量上升；而「挑哪个报表」本来就该由
**目录**回答（`title` / `answers` / `caliber` 都在里面），不该由工具名回答。

## 声明从哪来

**从 OpenMOS 的 `GET /api/reports/catalog` 现拉，本文件不写死任何报表。**
写死一份就等于有第二个真源，而漂移的表现是「工具在、调用却 404」——
那种错不会报错，只会让模型以为自己查到了。

参数名也来自目录（`params`），所以「声明」与「可调用集合」天然一致：
两边是同一份数据的两个投影。这正是 §10 Step 1 的验收口径。

## 三条拒绝（都抛 :class:`ToolRejected`，让模型看见并自己改）

1. `report_code` 不在目录里 —— 报错并列出**可见**的 code，不猜近似名。
2. `params` 里有目录没声明的键 —— 报错。**这条最要紧**：对面多半会静默忽略
   未知参数，于是症状是「参数写错了，却拿到一份看起来正常的全量数据」。
3. `params` 不是对象 / 值是嵌套结构 —— 报错（查询参数只能是标量）。

## 不做的两件事

- **不判必填。** 目录里的 `params` 只有名字，没有「必填」这个信息 ——
  而「漏传日期会返回全量还是默认当月」取决于每个 Resource 的默认行为，
  没有逐条核实就不该在 schema 里写 `required`。替代做法是**回显**：
  结果里带 `url`、`params_sent` 与 `params_declared`，漏了哪些一眼看得见。
- **不改写业务数字。** 原样把 OpenMOS 的 JSON 交回去（§5.1「不许编一个数字」）。

## stdout 是协议通道

MCP 的 stdio 传输要求 stdout **只有**换行分隔的 JSON-RPC 消息。所以诊断信息
一律走 stderr：一行遗漏的 `print` 会让客户端把整个会话判成协议错误，
而错误看起来像「服务端崩了」，排查方向完全反了。
"""

from __future__ import annotations

import json
import os
import sys
from typing import IO, Any, Mapping, Sequence

from ..domain import ValidationError
from .openmos import OpenMosClient, OpenMosConfig, OpenMosError
import logging

log = logging.getLogger(__name__)

__all__ = [
    "CatalogTools",
    "ToolRejected",
    "tool_definition",
    "serve",
    "main",
    "PRINCIPAL_ENV",
]

#: 身份。MCP 是 opencode 起的**独立子进程** —— 没有 App、没有 sqlite 连接，
#: 所以 principal 只能从环境变量拿（不为一次查询去开库、也不该把锁带进来）。
#: 提成常量同 `openmos.BASE_URL_ENV`：手册要求用户设它，测试要逐字对账。
PRINCIPAL_ENV = "OPENMOS_PRINCIPAL"

#: MCP 协议版本。挑 2024-11-05 是因为它的 `tools` 形状最简、各家客户端都认；
#: 更新版本加了 `outputSchema` 等，这里用不上，用新版本只会多一处要跟的兼容点。
_PROTOCOL_VERSION = "2024-11-05"

_SERVER_NAME = "steward-openmos"

#: 目录接口。与 OpenMOS 侧 `routes/report_catalog.py` 的挂载点一致。
_CATALOG_PATH = "/api/reports/catalog"

#: 唯一暴露给引擎的工具名。
_TOOL_NAME = "query_report"


class ToolRejected(Exception):
    """工具级拒绝。

    为什么不用 JSON-RPC 的 ``error``：那是「协议层出错」（方法不存在、参数
    解析失败），客户端会当成 bug 记日志，模型看不到。而「这个报表不存在」
    是**模型可以自己纠正**的错 —— 它必须以 ``isError: true`` 的结果回去，
    让模型读到「可用的是这些」，然后重发。
    """


def tool_definition(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """由目录条目生成 MCP 工具声明。**没有条目就没有工具。**

    空目录时返回的工具 `enum` 是空的 —— 那不是「随便查」，是「一条都查不了」。
    所以 :meth:`CatalogTools.tools` 在空目录时**不返回工具**，见那里的注释。
    """

    codes: list[str] = []
    lines: list[str] = []
    for entry in entries:
        code = str(entry.get("code") or "").strip()
        if not code:
            continue
        codes.append(code)
        title = str(entry.get("title") or "").strip() or code
        params = [str(p) for p in (entry.get("params") or ())]
        param_note = "、".join(params) if params else "无参数"
        caliber = str(entry.get("caliber") or "").strip()
        answers = str(entry.get("answers") or "").strip()
        line = f"- {code}：{title}；参数：{param_note}"
        if answers:
            line += f"；能答：{answers}"
        if caliber:
            line += f"；口径：{caliber}"
        else:
            # 口径没登记要**明说**：模型据此决定「敢不敢拿这个数字下结论」。
            line += "；口径：未登记（结论要保守）"
        lines.append(line)

    description = (
        "查一条业务报表。`report_code` 必须是下面这些之一，"
        "`params` 只能传该报表声明过的参数名（多传会被拒绝，不会被静默忽略）。"
        "返回值是业务系统的原样 JSON，不做加工。\n\n" + "\n".join(lines)
    ) if lines else (
        "当前没有任何已登记的报表：目录为空。不要猜 report_code —— "
        "先让管理员在 OpenMOS 侧补齐目录。"
    )

    return {
        "name": _TOOL_NAME,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {
                "report_code": {
                    "type": "string",
                    # enum 与目录逐字一致：模型只能在这里面挑，挑不到就是目录没登记。
                    "enum": codes,
                    "description": "报表编码，取自目录（如 cost.work_order）。",
                },
                "params": {
                    "type": "object",
                    # 每个报表的参数集不同，schema 表达不了；具体校验在 call() 里做，
                    # 值只能是标量（查询串）。
                    "additionalProperties": {"type": "string"},
                    "description": "查询参数，键必须在所选报表的 params 里。",
                },
            },
            "required": ["report_code"],
        },
    }


class CatalogTools:
    """工具实现的全部逻辑：拉目录、校验、转发、回显。

    目录**只在第一次用到时拉一次**并缓存。理由：一个 MCP 会话的生命周期很短
    （一次 OpenCode 会话），而每次调用都拉目录会让「查一条报表」变成两次往返。
    代价照实说：**会话期间目录里的新增条目看不见** —— 那是下一次会话的事。
    """

    def __init__(
        self,
        client: OpenMosClient,
        principal_id: str,
        *,
        turn_id: str | None = None,
    ) -> None:
        if not (principal_id or "").strip():
            # 与客户端同一条理由：不带 principal 的查询等于让对面猜「你是谁」，
            # 而猜错的方向永远是少过滤。这里提前拒，省掉一次注定失败的往返。
            raise ValidationError(
                f"MCP 服务没有 principal：设 {PRINCIPAL_ENV}（如 mos:1001）。"
                "不带身份的查询会拿到别人的可见范围"
            )
        self._client = client
        self._principal = principal_id.strip()
        self._turn = turn_id
        self._catalog: dict[str, Any] | None = None

    # -- 目录 ------------------------------------------------------------- #

    def catalog(self) -> dict[str, Any]:
        """拉（并缓存）目录。失败照原样抛 :class:`OpenMosError`。"""

        if self._catalog is None:
            payload = self._client.get(
                _CATALOG_PATH, principal_id=self._principal, turn_id=self._turn
            )
            entries = payload.get("data")
            if not isinstance(entries, list):
                # 结构不符就不猜：拿不到 data 列表时，任何「大概是这些」的推测
                # 都会变成工具声明里的假条目。
                raise OpenMosError(
                    f"目录返回里没有 data 列表（键是 {sorted(payload)}）—— "
                    "接口约定见 OpenMOS 的 report_catalog.py"
                )
            self._catalog = payload
        return self._catalog

    def entries(self) -> list[dict[str, Any]]:
        return [e for e in self.catalog().get("data") or [] if isinstance(e, dict)]

    def tools(self) -> list[dict[str, Any]]:
        """MCP `tools/list` 的结果。

        **空目录时不返回工具**，不返回一个 enum 为空的 `query_report`：
        后者会让模型以为工具在、拼命试各种 code，而真实原因是「目录还没登记」。
        工具列表为空 + 服务端 stderr 一行说明，是唯一说得清的形态。
        """

        entries = self.entries()
        if not entries:
            return []
        return [tool_definition(entries)]

    # -- 调用 ------------------------------------------------------------- #

    def call(self, name: str, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
        """执行一次 `tools/call`，返回 MCP 的 result（含 `isError`）。"""

        if name != _TOOL_NAME:
            raise ToolRejected(
                f"没有工具 {name!r}，这里只有 {_TOOL_NAME}（{len(self.entries())} 条报表在里面）"
            )
        args = dict(arguments or {})
        code = str(args.get("report_code") or "").strip()
        raw_params = args.get("params")

        by_code = {
            str(e.get("code") or "").strip(): e
            for e in self.entries()
            if str(e.get("code") or "").strip()
        }
        if code not in by_code:
            available = "、".join(sorted(by_code)) or "（目录为空）"
            raise ToolRejected(
                f"report_code={code!r} 不在目录里。当前可见的是：{available}。"
                "不在列表里就是没登记 —— 不要拿一个相近的名字去试"
            )
        entry = by_code[code]

        params = self._checked_params(entry, raw_params)
        url = str(entry.get("url") or "").strip()
        if not url:
            raise ToolRejected(f"目录条目 {code} 没有 url —— 这条声明是坏的，去补 OpenMOS 目录")

        payload = self._client.get(
            url,
            principal_id=self._principal,
            turn_id=self._turn,
            params=params,
        )
        return {
            # 回显不是为了好看：漏传参数时「对面返回了全量」和「本来就该是全量」
            # 在数据上看不出区别，只有把发出去的参数摊开才能发现。
            "url": url,
            "report_code": code,
            "params_sent": dict(params),
            "params_declared": list(entry.get("params") or ()),
            "caliber": entry.get("caliber") or "",
            "caliber_registered": bool(entry.get("caliber")),
            "gaps": list(entry.get("gaps") or ()),
            "data": payload,
        }

    def _checked_params(
        self, entry: Mapping[str, Any], raw: Any
    ) -> dict[str, str]:
        """把调用方给的 params 校验成「只含声明过的键」的字符串字典。"""

        declared = [str(p) for p in (entry.get("params") or ())]
        if raw is None:
            return {}
        if not isinstance(raw, Mapping):
            raise ToolRejected(
                f"params 必须是对象，收到 {type(raw).__name__}。"
                "写成 {{\"start_date\": \"2026-11-01\"}} 这种形态"
            )
        clean: dict[str, str] = {}
        unknown: list[str] = []
        for key, value in raw.items():
            name = str(key)
            if name not in declared:
                unknown.append(name)
                continue
            if isinstance(value, (dict, list, tuple)):
                raise ToolRejected(
                    f"参数 {name} 的值是 {type(value).__name__}：查询参数只能是标量"
                )
            if value is None:
                continue
            clean[name] = str(value)
        if unknown:
            hint = "、".join(declared) if declared else "（这条报表不接受任何参数）"
            raise ToolRejected(
                f"{entry.get('code')} 不接受参数 {'、'.join(unknown)}。"
                f"它声明的是：{hint}。"
                "多传的键不会报错也不会生效 —— 所以这里直接拒，免得你以为筛过了"
            )
        return clean


# -- 协议层 --------------------------------------------------------------- #


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def handle(tools: CatalogTools, message: Mapping[str, Any]) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 消息。返回 ``None`` 表示这是通知，不必回应。"""

    method = message.get("method")
    msg_id = message.get("id")

    if method is None:
        return _error(msg_id, -32600, "缺 method")
    if msg_id is None:
        # 通知（notifications/initialized 等）没有 id，规范要求不回。
        # 回了会让客户端把它当成一条多余响应，进而协议错乱。
        return None

    if method == "initialize":
        return _result(
            msg_id,
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": _SERVER_NAME, "version": "1"},
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        try:
            return _result(msg_id, {"tools": tools.tools()})
        except (OpenMosError, ValidationError) as exc:
            # 目录拉不到**不能把进程弄死**：进程一死，客户端只会看到「连接断开」
            # 然后一直等，而真实原因是「OpenMOS 没起」。回一条 -32603，
            # 原因原样带回去 —— 服务端内部错误只有这样才查得动。
            return _error(msg_id, -32603, f"目录拉不到：{exc}")
    if method == "tools/call":
        params = message.get("params") or {}
        if not isinstance(params, Mapping):
            return _error(msg_id, -32602, "params 必须是对象")
        name = str(params.get("name") or "")
        arguments = params.get("arguments")
        try:
            out = tools.call(name, arguments if isinstance(arguments, Mapping) else None)
        except ToolRejected as exc:
            # 工具级失败 → 结果里带 isError，让模型读到原因并自己改。
            return _result(
                msg_id,
                {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            )
        except (OpenMosError, ValidationError) as exc:
            # 边界失败（对面挂了 / 配置坏了）同样回 isError：这是「取不到」，
            # 不是「服务端 bug」，模型要能如实说「取不到」而不是编数字。
            return _result(
                msg_id,
                {"content": [{"type": "text", "text": f"取数失败：{exc}"}], "isError": True},
            )
        return _result(
            msg_id,
            {
                "content": [
                    {"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}
                ],
                "isError": False,
            },
        )
    return _error(msg_id, -32601, f"不认识的方法 {method}")


def serve(tools: CatalogTools, stdin: IO[str], stdout: IO[str]) -> None:
    """换行分隔 JSON-RPC 主循环。**stdout 只写协议消息，诊断走 stderr。**"""

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            log.warning("【serve】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            response: dict[str, Any] | None = _error(None, -32700, f"不是 JSON：{exc}")
        else:
            if not isinstance(message, Mapping):
                response = _error(None, -32600, "顶层必须是对象")
            else:
                response = handle(tools, message)
        if response is None:
            continue
        stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        stdout.flush()


def main(argv: Sequence[str] | None = None) -> int:
    """入口。``--check`` 打印工具声明（人验用），否则起 stdio 服务。

    配置从环境变量读而不是走 ``config.json``：这个进程是 OpenCode 起的子进程，
    没有 App、没有 sqlite —— 为一次查询去开库既慢又要把锁带进来。
    """

    args = list(sys.argv[1:] if argv is None else argv)
    try:
        config = OpenMosConfig.from_env()
        principal = (os.environ.get(PRINCIPAL_ENV) or "").strip()
        client = OpenMosClient(config.base_url, config.token, timeout_s=config.timeout_s)
        tools = CatalogTools(client, principal)
    except (ValidationError, OpenMosError) as exc:
        # 起不来就明说，并且**退出码非 0**：静默起一个查不了数的服务，
        # 会让「没配好」表现成「工具一个都没有」。
        sys.stderr.write(f"[steward-openmos] 启动失败：{exc}\n")
        return 2

    if "--check" in args:
        # 人验入口：不需要 MCP 客户端就能看见工具长什么样。
        # 拉目录放在 try 里：对面没起时人要看到一句「不可达」，不是一段 traceback。
        try:
            spec = tools.tools()
        except (OpenMosError, ValidationError) as exc:
            sys.stderr.write(f"[steward-openmos] 取不到目录：{exc}\n")
            return 2
        print(json.dumps({"tools": spec}, ensure_ascii=False, indent=2))
        return 0

    serve(tools, sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover - 手工起服务时用
    raise SystemExit(main())
