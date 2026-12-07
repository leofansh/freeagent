"""与 OpenMOS 的边界：**唯一一条 REST 调用口**（三层架构 §5.1 / §8）。

## 它为什么不叫「工具层」

工具层（§6 的 1+N）是给引擎看的声明；这一层是**传输**：拼头、发请求、把
`403` 变成一个说得清原因的异常。把两者分开，是因为「权限被拒」与「工具不存在」
是两种完全不同的失败，混在一个函数里迟早互相冒充。

## 三条硬约束（每条都对应文档里的一句话）

1. **带 `X-Principal-Id`，且没有它就不发。** 权限过滤在 OpenMOS 里（§5.1
   「同机不等于可以绕接口」）。不带 principal 的请求等于让对面猜「你是谁」，
   而猜错的方向永远是**少过滤**。
2. **`fail-closed` 且说清原因。** 连不上、超时、返回不是 JSON、4xx/5xx，
   一律抛 :class:`OpenMosError`。**绝不返回空 dict 或 0** —— §5.1 的代价那段
   写得很直白：「不许编一个数字出来」。
3. **不重试。** §5.1 明确不做断线重连。重试会把「对面挂了」变成「这边卡住三分钟」，
   而人只会看到一个转圈。

## 为什么默认只允许回环

§5.1 的部署决定是「先同机、以后跨机」。默认放行任意 host 的话，
这条安全前提会在某次复制粘贴里悄悄失效 —— 而失效之后**外观完全正常**
（请求成功、数据正确，只是数据出了本机）。所以非回环地址要显式
``allow_remote=True`` 才走，并且在跨机之前必须先把签名做完（§13.2 未决：
`X-Principal-Id` 可伪造）。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

from ..domain import ValidationError

__all__ = ["OpenMosClient", "OpenMosConfig", "OpenMosError", "BASE_URL_ENV", "TOKEN_ENV"]

#: 环境变量名。**提成常量是因为手册要求用户设它们**：`test_manual_contract`
#: 逐字对账「代码里读的名字」与「手册里写的名字」，抄字面量就会漂 ——
#: 改了这一处而那一处没跟着改，用户照着旧名字设了就毫无效果。
BASE_URL_ENV = "OPENMOS_BASE_URL"
TOKEN_ENV = "OPENMOS_TOKEN"

#: 允许的「同机」主机名。``localhost`` 也算 —— 它解析到回环，
#: 而用户凭直觉写的就是它；拒绝它只会逼人去改一个没错的配置。
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

#: 请求超时（秒）。比「高频报表 3 秒出数」宽得多：那是对面的性能指标，
#: 这里是「对面挂了之后，人多久看到错误」。10 秒已经足够长。
_DEFAULT_TIMEOUT_S = 10.0

#: 错误消息里最多带多少字符的响应体 —— 够看出是哪个字段错，又不至于
#: 把整页 HTML 错误页糊进日志。
_BODY_PREVIEW = 300


class OpenMosError(RuntimeError):
    """与 OpenMOS 的一次交互失败。

    ``status`` 是 HTTP 状态码（连不上时为 ``None``）。分开存是因为调用方
    要按「是不是权限问题」分诊：401/403 要提示去查 token 与授权，
    连不上要提示去看 OpenMOS 起没起 —— 两种下一步完全不同。
    """

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass(frozen=True, slots=True)
class OpenMosConfig:
    """连 OpenMOS 的三个数。"""

    base_url: str
    token: str
    timeout_s: float = _DEFAULT_TIMEOUT_S

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OpenMosConfig":
        """从环境变量读。缺项**直接抛**，不返回半个配置。

        为什么缺项要抛而不是「先跑起来再说」：没有 token 的客户端会发出
        无鉴权请求，而对面的默认行为可能是放行 —— 那就等于把「没配好」
        变成了「没防护」，而两边都看不出来。
        """

        source = os.environ if env is None else env
        base = (source.get(BASE_URL_ENV) or "").strip()
        token = (source.get(TOKEN_ENV) or "").strip()
        missing = [
            name
            for name, value in ((BASE_URL_ENV, base), (TOKEN_ENV, token))
            if not value
        ]
        if missing:
            raise ValidationError(
                "连不上业务系统：缺 "
                + "、".join(missing)
                + "。环境变量里设 OPENMOS_BASE_URL（形如 http://127.0.0.1:5000）"
                "与 OPENMOS_TOKEN（与 OpenMOS 的 X-Internal-Token 同一个值）"
            )
        return cls(base_url=base, token=token)


class OpenMosClient:
    """发请求、拼头、把失败变成异常。**不做业务判断、不做重试。**"""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        allow_remote: bool = False,
    ) -> None:
        base = (base_url or "").strip().rstrip("/")
        parsed = urllib.parse.urlparse(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValidationError(
                f"OPENMOS_BASE_URL 必须是带 http(s):// 与主机的完整地址，收到 {base_url!r}"
            )
        if not (token or "").strip():
            raise ValidationError(
                "OPENMOS_TOKEN 不能为空：没有它就不该发请求（否则等于无鉴权访问业务系统）"
            )
        if not allow_remote and parsed.hostname not in _LOOPBACK_HOSTS:
            raise ValidationError(
                f"{parsed.hostname} 不是回环地址。按 §5.1 现在只允许同机调用；"
                "跨机之前必须先做完 X-Principal-Id 的签名（架构文档 §13.2 未决），"
                "确认之后才能传 allow_remote=True"
            )
        self._base = base
        self._token = token.strip()
        self._timeout = timeout_s

    # -- 便捷入口 ----------------------------------------------------------- #

    def get(
        self,
        path: str,
        *,
        principal_id: str,
        turn_id: str | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """读。报表、目录、单条详情都走这里。"""

        return self.request(
            "GET", path, principal_id=principal_id, turn_id=turn_id, params=params
        )

    def post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        principal_id: str,
        turn_id: str | None = None,
    ) -> dict[str, Any]:
        """写。

        **本客户端不判写操作三档**（§6.4）：改金额要人确认、写不改金额要事后告知，
        那是工具层的责任。这里只保证「带 principal 发出去」——
        谁该被允许写，由 OpenMOS 按 principal 判。
        """

        return self.request(
            "POST", path, principal_id=principal_id, turn_id=turn_id, body=payload
        )

    # -- 唯一实现 ----------------------------------------------------------- #

    def request(
        self,
        method: str,
        path: str,
        *,
        principal_id: str,
        turn_id: str | None = None,
        params: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """发一次请求并返回解析后的 JSON 对象。

        所有失败路径都抛 :class:`OpenMosError`，消息里带**下一步**：
        连不上说去查进程与端口，401/403 说去查 token 与授权。
        """

        if not (principal_id or "").strip():
            raise ValidationError(
                "调 OpenMOS 必须带 X-Principal-Id：没有它就等于让对面猜『你是谁』，"
                "而猜错的方向永远是不做权限过滤"
            )
        url = self._url(path, params)
        data = None
        if body is not None:
            data = json.dumps(dict(body), ensure_ascii=False).encode("utf-8")

        request = urllib.request.Request(url, data=data, method=method.upper())
        request.add_header("X-Internal-Token", self._token)
        request.add_header("X-Principal-Id", principal_id.strip())
        request.add_header("Accept", "application/json")
        if turn_id:
            request.add_header("X-Turn-Id", turn_id)
        if data is not None:
            request.add_header("Content-Type", "application/json; charset=utf-8")

        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # HTTPError 是 URLError 的子类，必须**先**抓它，否则 4xx/5xx
            # 会被当成网络故障，而「权限被拒」与「连不上」的下一步完全不同。
            detail = self._preview(exc.read())
            hint = (
                "检查 OPENMOS_TOKEN 是否与 OpenMOS 的 X-Internal-Token 一致，"
                "以及这个 principal 有没有该权限"
                if exc.code in (401, 403)
                else "看 OpenMOS 的日志里这条请求对应的异常"
            )
            raise OpenMosError(
                f"OpenMOS 拒绝 {method.upper()} {path}（HTTP {exc.code}）："
                f"{detail or '无响应体'}。{hint}",
                status=exc.code,
                body=detail,
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", None) or exc
            raise OpenMosError(
                f"业务系统不可达（{self._base}）：{reason}。"
                "确认 OpenMOS 已启动、端口与 OPENMOS_BASE_URL 一致 —— "
                "报表取不到时如实说取不到，不要编一个数字",
            ) from exc

        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OpenMosError(
                f"OpenMOS 对 {method.upper()} {path} 的返回不是 JSON"
                f"（{len(raw)} 字节）：{self._preview(raw)}",
            ) from exc
        if not isinstance(payload, dict):
            raise OpenMosError(
                f"OpenMOS 返回的顶层是 {type(payload).__name__} 而不是对象："
                "接口约定是对象（§8），这里不替它猜结构"
            )
        return payload

    # -- 内部 --------------------------------------------------------------- #

    def _url(self, path: str, params: Mapping[str, Any] | None) -> str:
        clean = "/" + (path or "").lstrip("/")
        url = f"{self._base}{clean}"
        if params:
            pairs = {
                key: str(value)
                for key, value in params.items()
                if value is not None and value != ""
            }
            if pairs:
                url = f"{url}?{urllib.parse.urlencode(pairs)}"
        return url

    @staticmethod
    def _preview(raw: bytes) -> str:
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 预览不能成为新的失败点
            return ""
        text = " ".join(text.split())
        return text[: _BODY_PREVIEW]
