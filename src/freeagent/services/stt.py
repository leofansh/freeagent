"""语音 → 文字（V1.511）：飞书里说一句，当成打了一行字。

## 为什么单独一家、不硬蹭主模型

主模型（DeepSeek）只有对话接口，没有 ``/audio/transcriptions``。把转写挂在
它下面的话，症状会是「配了 Key 却说没有转写能力」，而用户明明已经配好。
所以转写自带三格配置：

* ``llm.transcribe.model``  —— 模型名（如 ``whisper-1``）。**空 = 没配**；
* ``llm.transcribe.base_url`` —— 接口地址。空 = 借用主 provider 的地址；
* 凭据 —— 先找 ``FREEAGENT_TRANSCRIBE_KEY``（环境变量 / ``llm.env``），
  没有再退回主 provider 的 Key（同一家的模型往往共用一把钥匙）。

## 形状：OpenAI 兼容的 ``/v1/audio/transcriptions``

**不做多渠道适配**：这一版的判据是「有没有一个能收我这段字节的端点」，
协议就一条 multipart POST，回 ``{"text": "..."}``。多写几家的方言，
换来的是三份都没被真机验证过的代码。

## 三条不静默

1. 没配模型 —— 说「没配转写」，不说「听不出」（后者会让人反复重录）；
2. 端点不存在（404）—— 说「这家服务没有转写接口」，并点出该换什么；
3. 权限/额度（401/403/429）—— 带上**对方给的原因**，不猜。
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

from ..domain import FreeAgentError

log = logging.getLogger(__name__)

__all__ = [
    "MAX_AUDIO_BYTES",
    "SttConfig",
    "Transcriber",
    "Transcription",
    "sniff_audio_suffix",
    "TRANSCRIBE_KEY_ENV",
]

#: 飞书语音一般十几秒到一分钟；20 MB 是 OpenAI 的上限，对齐它。
MAX_AUDIO_BYTES = 20 * 1024 * 1024

TRANSCRIBE_KEY_ENV = "FREEAGENT_TRANSCRIBE_KEY"

#: 时长上限与字节上限是两道闸：只卡字节的话，一段 64kbps 的 3 小时录音
#: 也能塞进来（转写要钱、还卡住工作线程）。
MAX_SECONDS = 600

#: 魔数 → 后缀。**按内容判格式**，不信客户端给的名字：飞书的语音消息
#: 没有文件名，而一个叫 ``.mp3`` 的 ogg 会让端点直接 400。
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"OggS", ".ogg"),
    (b"ID3", ".mp3"),
    (b"RIFF", ".wav"),
    (b"\xff\xfb", ".mp3"),
    (b"\xff\xf3", ".mp3"),
    (b"#!AMR", ".amr"),
    (b"fLaC", ".flac"),
    (b"\x1aE\xdf\xa3", ".webm"),
)


def sniff_audio_suffix(data: bytes) -> str | None:
    """按魔数猜后缀；认不出返回 ``None``（调用方决定要不要硬着头皮送）。"""
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return ".m4a"
    for magic, suffix in _MAGIC:
        if data.startswith(magic):
            return suffix
    return None


@dataclass(frozen=True, slots=True)
class SttConfig:
    """转写的三个参数 + 超时。``api_key`` 只以明文交给 :mod:`urllib`。"""

    model: str
    base_url: str
    api_key: str = ""
    timeout: float = 60.0

    @property
    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/audio/transcriptions"


@dataclass(frozen=True, slots=True)
class Transcription:
    text: str
    seconds: float | None = None

    @property
    def ok(self) -> bool:
        return bool(self.text.strip())


class Transcriber:
    """把一段音频交给 OpenAI 兼容端点，拿回文字。

    ``transport`` 可注入（测试离线用）：签名 ``(url, body, headers) -> bytes``。
    """

    def __init__(self, config: SttConfig, *, transport=None):
        self.config = config
        self._transport = transport

    # -- 对外 ------------------------------------------------------------- #
    def transcribe(self, data: bytes, *, filename: str | None = None) -> Transcription:
        if not data:
            raise FreeAgentError("这段语音是空的")
        if len(data) > MAX_AUDIO_BYTES:
            mb = len(data) / (1024 * 1024)
            raise FreeAgentError(f"这段语音太大了（{mb:.1f} MB，上限 20 MB）")
        suffix = sniff_audio_suffix(data)
        name = (filename or ("voice" + (suffix or ".ogg")))
        body, ctype = _multipart(
            fields={"model": self.config.model, "response_format": "json"},
            filename=name,
            payload=data,
            mime="audio/" + (suffix or ".ogg").lstrip("."),
        )
        headers = {"Content-Type": ctype}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        raw = self._post(body, headers)
        return self._parse(raw)

    # -- 内部 ------------------------------------------------------------- #
    def _post(self, body: bytes, headers: dict[str, str]) -> bytes:
        url = self.config.endpoint
        if self._transport is not None:
            return self._transport(url, body, headers)
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise FreeAgentError(_http_reason(exc, url)) from exc
        except urllib.error.URLError as exc:
            raise FreeAgentError(
                f"连不上转写服务（{url}）：{exc.reason}。"
                "网络通了再发一次语音就行。"
            ) from exc
        except TimeoutError as exc:
            raise FreeAgentError(
                f"转写服务 {self.config.timeout:g} 秒没回话。"
                "语音还在，稍后再发一次。"
            ) from exc

    def _parse(self, raw: bytes) -> Transcription:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FreeAgentError("转写服务回的不是 JSON，这家可能不兼容。") from exc
        if not isinstance(payload, dict):
            raise FreeAgentError("转写服务回的形状不认识（不是对象）。")
        text = payload.get("text")
        if not isinstance(text, str):
            # 有的端点把结果藏在 segments 里；不猜，如实说没拿到。
            raise FreeAgentError("转写服务没给 text 字段，这段没转成文字。")
        return Transcription(text=text.strip())


def _http_reason(exc: urllib.error.HTTPError, url: str) -> str:
    """把 HTTP 错误翻成一句能指导下一步的话，并带上对方给的原因。"""
    detail = ""
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - 读不回错误体不是错误
        # 但要留痕：对方给了原因我读不出来，下一次排错得知道是这一步。
        log.debug("读转写服务的错误体失败，按无原因处理", exc_info=True)
        body = ""
    if body:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and isinstance(err.get("message"), str):
                    detail = err["message"]
                elif isinstance(err, str):
                    detail = err
                elif isinstance(parsed.get("message"), str):
                    detail = parsed["message"]
        except json.JSONDecodeError:
            # 不是 JSON 也照实说：有些网关直接回一段纯文本原因。
            log.debug("转写服务的错误体不是 JSON，按纯文本取", exc_info=True)
            detail = body.strip()[:120]
    tail = f"（对方说：{detail}）" if detail else ""
    if exc.code == 404:
        return (
            f"这个地址没有语音转写接口（{url} 回 404）{tail}。"
            "换一家支持 /v1/audio/transcriptions 的服务，把地址填进 "
            "llm.transcribe.base_url。"
        )
    if exc.code in (401, 403):
        return f"转写服务的 Key 被拒了（HTTP {exc.code}）{tail}。"
    if exc.code == 429:
        return f"转写服务限流或没额度了（HTTP 429）{tail}。"
    return f"转写服务回了 HTTP {exc.code}{tail}。"


def _multipart(
    *, fields: dict[str, str], filename: str, payload: bytes, mime: str
) -> tuple[bytes, str]:
    """手搓 multipart/form-data。**零依赖**，只用标准库。

    边界串用 :func:`uuid.uuid4`：随机到不可能与音频字节撞上，而写死一个
    固定串就有（极小的）概率把二进制切成两半。
    """
    boundary = "----freeagent" + uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'
        ).encode("utf-8")
        + payload
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"