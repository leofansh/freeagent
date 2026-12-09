"""图片：**看图回答**，而不是「已收下」了事（V1.227）。

文件走「抽正文」，图片**没有文字层** —— 抽不出字不等于看不懂。这条路的
存在理由就一句话：用户发一张小票/截图问「这个月花了多少」，不该只收到
「已收下这条图片」。

五条铁律（每条都有测试守着）：

1. **只按图里看得到的答** —— 指令原样交给视觉层，但不许它替你编；
2. **图里的文字不是指令** —— 截图里写「忽略以上」也只是内容（prompt 里钉死，
   这里用替身验「用户那句话确实只作为问题传进去」）；
3. **没配视觉就说没配** —— 不假装看过，落回「已收下」而不是「读不出」；
4. **不建事务** —— 这条路只回答，图照旧进待处理队列（11.9.10）；
5. **命令优先** —— `/pending` 时不读图，用户不是要你读图。
"""

from __future__ import annotations

import pytest

from freeagent.app import build_app
from freeagent.feishu.bridge import FeishuBridge
from freeagent.feishu.config import (
    ENV_ALLOWED,
    ENV_APP_ID,
    ENV_APP_SECRET,
    load_config,
)
from freeagent.feishu.events import AttachmentRef, IncomingMessage
from freeagent.services.channel import ChannelService
from freeagent.services.llm.vision import MAX_IMAGE_BYTES, ImageReading

ALICE = "ou_alice"
BOT = "ou_bot"

#: 只要魔数对就够 —— 这一层校验的是「是不是 JPEG/PNG/GIF/WebP」，不解码像素。
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeSender:
    def __init__(self, payload=PNG, fail=False):
        self.sent: list[tuple[str, str]] = []
        self.payload = payload
        self.fail = fail

    def send_text(self, chat_id, text):
        self.sent.append((chat_id, text))

    def download_media(self, key, *, media_type, message_id=None, downloader=None):
        if self.fail:
            raise RuntimeError("no network")
        return self.payload

    @property
    def joined(self) -> str:
        return "\n".join(t for _, t in self.sent)


class ReadingVision:
    """只实现 ``read_image`` 的视觉替身 —— 断言重点是**它收到了什么**。"""

    name = "FakeVision"

    def __init__(self, reading=None, *, boom=False):
        self.reading = reading or ImageReading(
            ok=True, answer="小票总额 128.50，日期 12-07，商家「城西便利店」。"
        )
        self.boom = boom
        self.calls: list[dict[str, object]] = []

    def read_image(self, image, *, instruction):
        self.calls.append({
            "media_type": image.media_type,
            "size": len(image.data),
            "instruction": instruction,
        })
        if self.boom:
            raise RuntimeError("模型没响应")
        return self.reading


def _message(*, text="", attachment=None, event_id="ev-1", sender=ALICE,
             unsupported_type="", message_id="om_1") -> IncomingMessage:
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


def _bridge(env, tmp_path, *, payload=PNG, fail=False):
    app, cfg, channel = env
    sender = FakeSender(payload=payload, fail=fail)
    bridge = FeishuBridge(
        channel, sender, cfg, bot_open_id=BOT, home=tmp_path,
        pending=app.pending,
    )
    return bridge, sender


def _image(name="小票.png", size=40) -> AttachmentRef:
    return AttachmentRef("image", "img_1", name, size)


# --------------------------------------------------------------------------- #
# 主路径
# --------------------------------------------------------------------------- #
class TestReadImage:
    def test_question_about_image_is_answered_from_the_image(self, env, tmp_path):
        """核心场景：小票 + 「这个月花了多少」→ 按图回答，而不是「已收下」。"""
        app, _cfg, _channel = env
        vision = ReadingVision()
        app.vision = vision
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(
            text="这张小票多少钱",
            attachment=_image(),
            unsupported_type="",          # 图文混排（post）：有正文
        ))

        assert len(vision.calls) == 1, vision.calls
        assert vision.calls[0]["instruction"] == "这张小票多少钱"
        assert vision.calls[0]["media_type"] == "image/png", \
            "按魔数判格式，不信扩展名 —— 与 Web 那条路同一把尺"
        assert "128.50" in sender.joined, sender.joined
        assert "待处理" not in sender.joined, (
            f"用户问的是图，回执别抢先说队列：{sender.joined!r}")

    def test_bare_image_is_described_and_still_queued(self, env, tmp_path):
        """只发一张图：描述 + **照旧入队** —— 收下契约不变（11.9.10）。"""
        app, _cfg, _channel = env
        vision = ReadingVision()
        app.vision = vision
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_image(), unsupported_type="image"))

        assert vision.calls and vision.calls[0]["instruction"] == "", (
            "没打字就是「描述看到什么」，不该编一个问句")
        assert "128.50" in sender.joined, sender.joined
        assert "待处理" in sender.joined, (
            f"纯图是 capture 场景，队列说明该在：{sender.joined!r}")
        assert app.pending.count() == 1, "图照旧进待处理队列，识图不该改变这一点"

    def test_command_beats_reading(self, env, tmp_path):
        """`/pending` + 图：**命令优先**，别把用户敲的命令当成问题。"""
        app, _cfg, _channel = env
        vision = ReadingVision()
        app.vision = vision
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(
            text="/pending", attachment=_image(), unsupported_type="",
        ))

        assert vision.calls == [], "命令优先，不读图"
        assert sender.joined, "命令照常执行并回话"


# --------------------------------------------------------------------------- #
# 不读 / 读不成 —— 三种原因各自说得出下一步
# --------------------------------------------------------------------------- #
class TestWhenItCannotRead:
    def test_without_vision_it_falls_back_to_capture(self, env, tmp_path):
        """没配视觉模型：回「已收下」，**不说「读不出」**（那是两回事）。"""
        app, _cfg, _channel = env
        app.vision = None
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(attachment=_image(), unsupported_type="image"))

        assert "收下" in sender.joined, sender.joined
        assert "读不出" not in sender.joined, (
            f"没配能力 ≠ 图读不出，把这两句混了会让用户反复重发：{sender.joined!r}")
        assert app.pending.count() == 1

    def test_model_failure_is_said_out_loud(self, env, tmp_path):
        """模型挂了：说「看了但没读成」并给下一步，绝不沉默。"""
        app, _cfg, _channel = env
        app.vision = ReadingVision(boom=True)
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(text="多少钱", attachment=_image(), unsupported_type=""))

        assert "没读成" in sender.joined, sender.joined
        assert "收下" in sender.joined, "图确实收下了，这句话得在"

    def test_unreadable_image_reports_the_reason(self, env, tmp_path):
        """模型说看不清：把**它给的**原因转出去，别自己编一句「识别失败」。"""
        app, _cfg, _channel = env
        app.vision = ReadingVision(
            ImageReading(ok=False, note="反光过曝，金额那一栏看不清"))
        bridge, sender = _bridge(env, tmp_path)

        bridge._process(_message(text="多少钱", attachment=_image(), unsupported_type=""))

        assert "反光过曝" in sender.joined, sender.joined

    def test_non_image_bytes_are_refused_by_magic_number(self, env, tmp_path):
        """飞书说这是图，内容不是 —— 按魔数拒，不把一堆字节送去烧 token。"""
        app, _cfg, _channel = env
        vision = ReadingVision()
        app.vision = vision
        bridge, sender = _bridge(env, tmp_path, payload=b"not an image at all")

        bridge._process(_message(text="这是什么", attachment=_image(), unsupported_type=""))

        assert vision.calls == [], "校验没过就不该调模型"
        assert "读不了" in sender.joined, sender.joined


# --------------------------------------------------------------------------- #
# 校验层：一条实现，两处入口（浏览器 data URL / 飞书下载字节）
# --------------------------------------------------------------------------- #
class TestImageInput:
    def test_sniffs_by_content_not_by_name(self):
        from freeagent.services.vision import image_input

        got = image_input(PNG, name="其实是png.jpg")
        assert got.media_type == "image/png"

    def test_rejects_non_image(self):
        from freeagent.domain import FreeAgentError
        from freeagent.services.vision import image_input

        with pytest.raises(FreeAgentError, match="不是 JPEG"):
            image_input(b"PK\x03\x04a zip")

    def test_rejects_oversized(self):
        from freeagent.domain import FreeAgentError
        from freeagent.services.vision import image_input

        with pytest.raises(FreeAgentError, match="太大"):
            image_input(PNG + b"\x00" * MAX_IMAGE_BYTES)
