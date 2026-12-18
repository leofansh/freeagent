"""语音 → 文字（V1.511）：说一句，等于打一行。

## 这条路的判据

图片和文件是**要带进来处理**的东西（进待处理队列），而一句语音就是**一句话**。
所以转写成功后它**重入文字那条路**，而不是被收进队列 —— 队列里躺着一条听不出
内容的语音，对用户毫无用处。

## 六条铁律

1. **转成了就走文字那条路**（菜单 / 派发 / 去重一项都不另写）；
2. **没配转写就说没配**，语音照旧收下 —— 「收下」与「听懂」是两件事；
3. **下载失败说原因**，不说「转写失败」（后者会把人引去查 Key）；
4. **转写报错原样转述** —— 服务商那句「没有这个接口」比「失败了」有用得多；
5. **白名单先于花钱** —— 转写按量计费，不能替陌生人付费；
6. **空转写不派发** —— 猜一个意思去建事务，比什么都不做糟得多。
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from freeagent.app import build_app, build_transcriber
from freeagent.config import Config, config_from_settings
from freeagent.domain import FreeAgentError
from freeagent.feishu.bridge import FeishuBridge
from freeagent.feishu.config import (
    ENV_ALLOWED,
    ENV_APP_ID,
    ENV_APP_SECRET,
    load_config,
)
from freeagent.feishu.events import AttachmentRef, IncomingMessage, _extract_attachment
from freeagent.services.channel import ChannelService
from freeagent.services.stt import (
    SttConfig,
    Transcriber,
    Transcription,
    _http_reason,
    sniff_audio_suffix,
)

ALICE = "ou_alice"
BOT = "ou_bot"

#: 飞书语音就是 Ogg/Opus。魔数够了 —— 这一层不解码音频。
OGG = b"OggS" + b"\x00" * 64


class FakeSender:
    def __init__(self, payload=OGG, fail=False):
        self.sent: list[tuple[str, str]] = []
        self.payload = payload
        self.fail = fail
        self.media_types: list[str] = []

    def send_text(self, chat_id, text):
        self.sent.append((chat_id, text))

    def download_media(self, key, *, media_type, message_id=None, downloader=None):
        self.media_types.append(media_type)
        if self.fail:
            raise RuntimeError("no network")
        return self.payload

    @property
    def joined(self) -> str:
        return "\n".join(t for _, t in self.sent)


class FakeStt:
    """只实现 ``transcribe`` 的替身 —— 断言重点是**它收到了什么**。"""

    def __init__(self, text="明天下午三点提醒我交周报", *, boom=None):
        self.text = text
        self.boom = boom
        self.calls: list[bytes] = []

    def transcribe(self, data, **kwargs):
        self.calls.append(data)
        if self.boom is not None:
            raise self.boom
        return Transcription(text=self.text)


def _message(*, text="", attachment=None, event_id="ev-1", sender=ALICE,
             unsupported_type="audio", message_id="om_1") -> IncomingMessage:
    return IncomingMessage(
        event_id=event_id,
        chat_id="oc_x",
        sender_open_id=sender,
        text=text,
        is_group=False,
        mentioned=True,
        unsupported_type=unsupported_type,
        message_id=message_id,
        attachment=attachment,
    )


def _voice(seconds=3.0, key="file_v1") -> AttachmentRef:
    return AttachmentRef("audio", key, "语音", 0, seconds)


@pytest.fixture()
def env(tmp_path, clock):
    app = build_app(tmp_path / "a.db", clock=clock)
    cfg = load_config({
        ENV_APP_ID: "cli_x", ENV_APP_SECRET: "secret",
        ENV_ALLOWED: ALICE,
    })
    channel = ChannelService(app, allowed_senders=cfg.allowed_users)
    yield app, cfg, channel
    app.close()


def _bridge(env, tmp_path, *, payload=OGG, fail=False):
    app, cfg, channel = env
    sender = FakeSender(payload=payload, fail=fail)
    bridge = FeishuBridge(
        channel, sender, cfg, bot_open_id=BOT, home=tmp_path,
        pending=app.pending,
    )
    return bridge, sender


def _spy_handle(channel):
    """盯住派发入口：**语音转出来的那句话，必须原样走到这里**。"""
    real = channel.handle
    seen: list[dict] = []

    def spy(*args, **kwargs):
        seen.append({"args": args, "kwargs": kwargs})
        return real(*args, **kwargs)

    channel.handle = spy
    return seen


# --------------------------------------------------------------------------- #
# 解析：语音消息认得出来
# --------------------------------------------------------------------------- #
class TestParsing:
    def test_audio_becomes_its_own_type(self):
        att = _extract_attachment("audio", json.dumps({"file_key": "f_1", "duration": 3000}))
        assert att is not None
        assert att.type == "audio", (
            "必须有独立的 type：变成 file 会被当成文档抽正文，"
            "而一个 .ogg 抽不出字 —— 那句「读不出文字」是误导"
        )
        assert att.seconds == 3.0

    def test_plain_file_is_still_a_file(self):
        att = _extract_attachment(
            "file", json.dumps({"file_key": "f_2", "file_name": "报表.xlsx"})
        )
        assert att is not None and att.type == "file"

    def test_image_is_still_an_image(self):
        att = _extract_attachment("image", json.dumps({"image_key": "i_1"}))
        assert att is not None and att.type == "image"


# --------------------------------------------------------------------------- #
# 主路径：转成文字后当成一句话派发
# --------------------------------------------------------------------------- #
class TestDispatchAsText:
    def test_transcript_is_dispatched_through_the_text_path(self, env, tmp_path):
        app, _cfg, channel = env
        stt = FakeStt("今天下午三点提醒我交周报")
        app.stt = stt
        seen = _spy_handle(channel)
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_voice()))

        assert stt.calls == [OGG], "传下去该是下载到的原始字节"
        assert seen, "转写成功后必须走文字那条路"
        assert seen[0]["args"][2] == "今天下午三点提醒我交周报"
        assert "只处理文字" not in sender.joined, sender.joined

    def test_voice_is_not_queued_as_an_attachment(self, env, tmp_path):
        """一句话就是一句话：不进待处理清单（那是给「东西」的）。"""
        app, _cfg, _channel = env
        app.stt = FakeStt("记一条：买螺丝")
        bridge, _sender = _bridge(env, tmp_path)
        before = app.pending.count()

        bridge._process(_message(attachment=_voice()))

        assert app.pending.count() == before

    def test_download_uses_the_file_resource_type(self, env, tmp_path):
        """飞书资源端点只认 image / file 两种 type，语音走 file。"""
        app, _cfg, _channel = env
        app.stt = FakeStt("在")
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_voice()))

        assert sender.media_types == ["file"]


# --------------------------------------------------------------------------- #
# 没成的时候：每一条都说得出下一步
# --------------------------------------------------------------------------- #
class TestFailures:
    def test_no_transcriber_is_captured_and_says_so(self, env, tmp_path):
        app, _cfg, _channel = env
        app.stt = None
        bridge, sender = _bridge(env, tmp_path)
        before = app.pending.count()

        bridge._process(_message(attachment=_voice()))

        assert app.pending.count() == before + 1, "语音照旧收下 —— 收下契约不变"
        assert "没配语音转写" in sender.joined, sender.joined
        assert "已收下" in sender.joined, sender.joined

    def test_download_failure_is_not_blamed_on_transcription(self, env, tmp_path):
        app, _cfg, _channel = env
        app.stt = FakeStt("不该被调到")
        bridge, sender = _bridge(env, tmp_path, fail=True)

        bridge._process(_message(attachment=_voice()))

        assert "没能下载下来" in sender.joined, sender.joined
        assert "转写" not in sender.joined, "下载失败别把人引去查转写配置"

    def test_transcriber_error_is_passed_through(self, env, tmp_path):
        app, _cfg, _channel = env
        app.stt = FakeStt(boom=FreeAgentError("这个地址没有语音转写接口（404）"))
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_voice()))

        assert "没转成文字" in sender.joined
        assert "404" in sender.joined, f"服务商那句原因要转述：{sender.joined!r}"

    def test_empty_transcript_does_not_dispatch(self, env, tmp_path):
        """空转写去猜一个意思建事务，比什么都不做糟得多。"""
        app, _cfg, channel = env
        app.stt = FakeStt("   ")
        seen = _spy_handle(channel)
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_voice()))

        assert seen == []
        assert "没听出字" in sender.joined

    def test_stranger_is_not_transcribed(self, env, tmp_path):
        """白名单先于花钱：转写按量计费，不能替陌生人付。"""
        app, _cfg, _channel = env
        stt = FakeStt("不该被调到")
        app.stt = stt
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_voice(), sender="ou_stranger"))

        assert stt.calls == []
        assert sender.sent == [], "对陌生人一句都不回（与附件那条路同一把尺）"


# --------------------------------------------------------------------------- #
# 转写器本身
# --------------------------------------------------------------------------- #
class TestTranscriber:
    def test_posts_multipart_with_model_and_file(self):
        captured = {}

        def transport(url, body, headers):
            captured.update(url=url, body=body, headers=headers)
            return '{"text": " 明天三点交周报 "}'.encode("utf-8")

        stt = Transcriber(
            SttConfig(model="whisper-1", base_url="https://x.example/v1", api_key="k"),
            transport=transport,
        )
        heard = stt.transcribe(OGG)

        assert heard.text == "明天三点交周报"
        assert captured["url"] == "https://x.example/v1/audio/transcriptions"
        assert captured["headers"]["Authorization"] == "Bearer k"
        assert captured["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
        assert b'name="model"' in captured["body"]
        assert b"whisper-1" in captured["body"]
        assert b'filename="voice.ogg"' in captured["body"], "文件名按魔数给，不信扩展名"

    def test_no_key_means_no_authorization_header(self):
        captured = {}

        def transport(url, body, headers):
            captured.update(headers=headers)
            return b'{"text": "ok"}'

        Transcriber(SttConfig(model="m", base_url="http://127.0.0.1:11434/v1"),
                    transport=transport).transcribe(OGG)
        assert "Authorization" not in captured["headers"]

    def test_empty_audio_is_refused_before_the_network(self):
        def transport(url, body, headers):  # pragma: no cover - 不该被调到
            raise AssertionError("空音频不该发出请求")

        with pytest.raises(FreeAgentError):
            Transcriber(SttConfig(model="m", base_url="https://x/v1"),
                        transport=transport).transcribe(b"")

    def test_non_json_reply_is_reported_as_such(self):
        with pytest.raises(FreeAgentError) as exc:
            Transcriber(SttConfig(model="m", base_url="https://x/v1"),
                        transport=lambda u, b, h: b"<html>502</html>").transcribe(OGG)
        assert "不是 JSON" in str(exc.value)

    def test_missing_text_field_is_not_guessed(self):
        with pytest.raises(FreeAgentError):
            Transcriber(SttConfig(model="m", base_url="https://x/v1"),
                        transport=lambda u, b, h: b'{"segments": []}').transcribe(OGG)

    @pytest.mark.parametrize("magic,expected", [
        (b"OggS" + b"\x00" * 8, ".ogg"),
        (b"ID3" + b"\x00" * 8, ".mp3"),
        (b"RIFF" + b"\x00" * 4 + b"WAVE", ".wav"),
        (b"\x00\x00\x00\x20ftypM4A ", ".m4a"),
    ])
    def test_suffix_comes_from_magic_bytes(self, magic, expected):
        assert sniff_audio_suffix(magic) == expected

    def test_unknown_magic_is_none(self):
        assert sniff_audio_suffix(b"not audio at all") is None

    def test_404_advice_points_at_the_right_config(self):
        exc = urllib.error.HTTPError(
            "https://x/v1/audio/transcriptions", 404, "Not Found", {},
            io.BytesIO(b'{"error": {"message": "no such endpoint"}}'),
        )
        reason = _http_reason(exc, "https://x/v1/audio/transcriptions")
        assert "没有语音转写接口" in reason
        assert "no such endpoint" in reason, "对方给的原因不能丢"
        assert "llm.transcribe.base_url" in reason, "要说清改哪儿"


# --------------------------------------------------------------------------- #
# 装配：没配就是 None，配了就是真的能用
# --------------------------------------------------------------------------- #
class TestWiring:
    def test_no_model_means_no_transcriber(self):
        assert build_transcriber(Config(model="deepseek-chat")) is None

    def test_model_means_a_transcriber(self):
        got = build_transcriber(
            Config(model="deepseek-chat", transcribe_model="whisper-1",
                   transcribe_base_url="https://x.example/v1")
        )
        assert isinstance(got, Transcriber)
        assert got.config.endpoint == "https://x.example/v1/audio/transcriptions"

    def test_blank_base_url_borrows_the_main_one(self):
        got = build_transcriber(
            Config(model="deepseek-chat", transcribe_model="whisper-1",
                   base_url="https://api.deepseek.com/v1")
        )
        assert got is not None and "deepseek" in got.config.endpoint

    def test_settings_save_does_not_wipe_the_transcribe_fields(self):
        base = Config(model="m", transcribe_model="whisper-1",
                      transcribe_base_url="https://x.example/v1")
        got = config_from_settings({"model": "m"}, base=base)
        assert got.transcribe_model == "whisper-1"
        assert got.transcribe_base_url == "https://x.example/v1"