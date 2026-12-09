"""文件 + 一句话：**读文件，按那句话回答**（V1.225）。

这是「对齐豆包 / WorkBuddy」那条要求落到代码上的样子：把文件拖进输入框、
打一句「这两张表差在哪」、一次发送 —— 而不是「先发文件、等回执、
再手打一遍要求」。

四条铁律（每条都有测试守着）：

1. **只用文件内容回答** —— 模型拿到的是抽出来的正文，不是文件名；
2. **答不了就说答不了** —— 没模型 / 读不出文字时不许编；
3. **不建事务** —— 这条路只回答，事务仍要用户显式发起（11.9.10）；
4. **不重复收** —— 飞书重投一次，待处理队列里不能多一条。
"""

from __future__ import annotations

import pytest

from _docsamples import docx_bytes, textless_pdf, xlsx_bytes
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
from freeagent.services.llm.rules import RuleBasedProvider

ALICE = "ou_alice"
CAROL = "ou_carol"
BOT = "ou_bot"

# --------------------------------------------------------------------------- #
# 替身
# --------------------------------------------------------------------------- #
class FakeSender:
    def __init__(self, payload=b"bytes", fail=False):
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


class ReadingLLM(RuleBasedProvider):
    """规则层 + **只有** ``read_document`` 是真会答的。

    继承 ``RuleBasedProvider`` 而不是从零写一个：消息路径上还有意图分类
    （``classify``）等别的调用，缺了它们会把「读文件」以外的代码路径打挂，
    那样测出来的红与本次改动无关。
    """

    def __init__(self, answer="收入比上月多 200，其他没变化。"):
        super().__init__()
        self.answer = answer
        self.calls: list[dict[str, str]] = []

    def read_document(self, *, name, text, instruction):
        self.calls.append(
            {"name": name, "text": text, "instruction": instruction}
        )
        return self.answer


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


def _bridge(env, tmp_path, *, payload=b"bytes", fail=False):
    app, cfg, channel = env
    sender = FakeSender(payload=payload, fail=fail)
    bridge = FeishuBridge(
        channel, sender, cfg, bot_open_id=BOT, home=tmp_path,
        pending=app.pending,
    )
    return bridge, sender


# --------------------------------------------------------------------------- #
# 主路径
# --------------------------------------------------------------------------- #
class TestReadAndAnswer:
    def test_instruction_plus_xlsx_is_answered_from_content(self, env, tmp_path):
        """核心场景：一张表 + 一句「差在哪」→ 模型拿到**表里的字**再回答。"""
        app, _cfg, _channel = env
        llm = ReadingLLM()
        app.llm = llm
        bridge, sender = _bridge(
            env, tmp_path,
            payload=xlsx_bytes([["月份", "收入"], ["一月", "100"], ["二月", "300"]],
                              title="台账"),
        )
        bridge._process(_message(
            text="这两个月差在哪",
            attachment=AttachmentRef("file", "file_1", "台账.xlsx", 900),
        ))

        assert len(llm.calls) == 1, llm.calls
        call = llm.calls[0]
        assert call["instruction"] == "这两个月差在哪"
        assert call["name"] == "台账.xlsx"
        assert "一月" in call["text"] and "300" in call["text"], (
            f"模型没拿到表格正文：{call['text']!r}"
        )
        assert sender.sent, "该回话"
        reply = sender.joined
        assert "已收下" in reply and "读出" in reply, reply
        assert llm.answer in reply, f"模型的说法要原样回给用户：{reply!r}"
        # 不建事务（11.9.10）：读文件只回答，事务要用户显式发起
        assert app.tasks.list_open() == [], app.tasks.list_open()

    def test_note_comes_before_the_answer(self, env, tmp_path):
        """先「文件收到了」再「读出来是什么」，与豆包的顺序一致。"""
        app, _cfg, _channel = env
        app.llm = ReadingLLM(answer="结论在这。")
        bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        bridge._process(_message(
            text="帮我看看",
            attachment=AttachmentRef("file", "file_2", "说明.docx", 10),
        ))
        reply = sender.sent[-1][1]
        assert reply.index("已收下") < reply.index("结论在这。"), reply

    def test_attachment_is_enqueued_once(self, env, tmp_path):
        """收下 → 入待处理队列仍照旧（澄清成事务的路没有断）。"""
        app, _cfg, _channel = env
        app.llm = ReadingLLM()
        bridge, _sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        bridge._process(_message(
            text="读一下",
            attachment=AttachmentRef("file", "file_3", "a.docx", 10),
        ))
        assert app.pending.count() == 1, app.pending.count()

    def test_truncation_is_declared_to_the_user(self, env, tmp_path):
        app, _cfg, _channel = env
        app.llm = ReadingLLM()
        bridge, sender = _bridge(
            env, tmp_path, payload=docx_bytes(["一" * 25_000]),
        )
        bridge._process(_message(
            text="总结",
            attachment=AttachmentRef("file", "file_4", "长文.docx", 10),
        ))
        assert "全文更长" in sender.joined, (
            f"截断了就必须说，静默截断等于骗人：{sender.joined!r}"
        )


# --------------------------------------------------------------------------- #
# 答不了的时候
# --------------------------------------------------------------------------- #
class TestWhenItCannotAnswer:
    def test_no_model_says_so_and_does_not_guess(self, env, tmp_path):
        """没配模型：如实说「读得出字、没法替你读」，**不编**。"""
        app, _cfg, _channel = env
        app.llm = RuleBasedProvider()          # 规则层没有读文件能力
        bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        bridge._process(_message(
            text="帮我总结",
            attachment=AttachmentRef("file", "file_5", "a.docx", 10),
        ))
        reply = sender.joined
        assert "没有可用的模型" in reply, reply
        assert "读出" in reply, "该说清字是读到了的"
        assert app.tasks.list_open() == []

    def test_unreadable_file_does_not_become_a_junk_task(self, env, tmp_path):
        """扫描件 PDF + 一句话：**不派发**。

        派发的后果是「帮我总结这份报告」被记成一条待办 —— 用户以为文件
        被读了，其实只多了条垃圾。那是最坏的失败形状：看着成功。
        """
        app, _cfg, _channel = env
        llm = ReadingLLM()
        app.llm = llm
        bridge, sender = _bridge(env, tmp_path, payload=textless_pdf())
        bridge._process(_message(
            text="帮我总结这份报告",
            attachment=AttachmentRef("file", "file_6", "报告.pdf", 10),
        ))
        assert not llm.calls, "读不出正文就不该去问模型"
        assert app.tasks.list_open() == [], app.tasks.list_open()
        assert "没读出文字" in sender.joined, sender.joined

    def test_legacy_doc_tells_the_user_how_to_fix_it(self, env, tmp_path):
        app, _cfg, _channel = env
        app.llm = ReadingLLM()
        bridge, sender = _bridge(env, tmp_path, payload=b"\xd0\xcf\x11\xe0old")
        bridge._process(_message(
            text="读一下合同",
            attachment=AttachmentRef("file", "file_7", "合同.doc", 10),
        ))
        assert ".docx" in sender.joined, sender.joined


# --------------------------------------------------------------------------- #
# 不该抢的活
# --------------------------------------------------------------------------- #
class TestBoundaries:
    def test_command_with_attachment_still_runs_the_command(self, env, tmp_path):
        """发文件时顺手敲命令 → 命令优先，模型不许被调用。"""
        app, _cfg, _channel = env
        llm = ReadingLLM()
        app.llm = llm
        bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        bridge._process(_message(
            text="/pending",
            attachment=AttachmentRef("file", "file_8", "a.docx", 10),
        ))
        assert not llm.calls, "命令优先于读文件"
        assert "已收下" in sender.joined, "文件仍要收下并说一句"

    def test_image_plus_text_keeps_old_behavior(self, env, tmp_path):
        """图片没有文字层：不进读取这条路，仍走「收下 + 派发」。"""
        app, _cfg, _channel = env
        llm = ReadingLLM()
        app.llm = llm
        bridge, sender = _bridge(env, tmp_path, payload=b"img-bytes")
        bridge._process(_message(
            text="看这张图",
            attachment=AttachmentRef("image", "img_1", "image", 0),
        ))
        assert not llm.calls, "图片不该拿去抽文本"
        assert "已收下这条图片" in sender.joined, sender.joined

    def test_stranger_file_is_never_downloaded(self, env, tmp_path):
        """白名单外：连下载都不该发生（否则等于让人消耗你的带宽与磁盘）。"""
        _app, _cfg, _channel = env
        bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        bridge._process(_message(
            text="读一下",
            attachment=AttachmentRef("file", "file_9", "a.docx", 10),
            sender=CAROL,
        ))
        attach_dir = tmp_path / "attachments"
        assert not attach_dir.exists() or not list(attach_dir.glob("*"))
        assert "没有权限" in sender.joined, sender.joined

    def test_redelivery_does_not_enqueue_twice(self, env, tmp_path):
        """去重先于收下：飞书重投不能长出第二条待处理。"""
        app, _cfg, _channel = env
        app.llm = ReadingLLM()
        bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["正文"]))
        msg = _message(
            text="读一下",
            attachment=AttachmentRef("file", "file_10", "a.docx", 10),
            event_id="ev-dup",
        )
        bridge._process(msg)
        first = len(sender.sent)
        bridge._process(msg)
        assert app.pending.count() == 1, "重投不该再收一次"
        assert len(sender.sent) == first, "重投该静默，不该再回一遍"


def test_pure_file_message_reports_how_much_was_read(env, tmp_path):
    """纯文件（没打字）：回执要说清「读到了多少字」，别只报字节数。"""
    app, _cfg, _channel = env
    app.llm = ReadingLLM()
    bridge, sender = _bridge(env, tmp_path, payload=docx_bytes(["第一行", "第二行"]))
    bridge._process(_message(
        attachment=AttachmentRef("file", "file_11", "记录.docx", 10),
        unsupported_type="file",
    ))
    reply = sender.joined
    assert "读出" in reply and "字" in reply, reply
    assert "字节" not in reply, f"回执不该报机器口径：{reply!r}"
    assert app.pending.count() == 1


def test_download_failure_still_keeps_a_reference(env, tmp_path):
    """下载不下来 → 记引用、入队，回执别甩 media_key 给用户。"""
    app, _cfg, _channel = env
    bridge, sender = _bridge(env, tmp_path, fail=True)
    bridge._process(_message(
        attachment=AttachmentRef("file", "file_12", "x.pdf", 10),
        unsupported_type="file",
    ))
    reply = sender.joined
    assert "下载不下来" in reply, reply
    assert "file_12" not in reply, f"media_key 是机器话，不该出现在回执里：{reply!r}"
    assert app.pending.count() == 1


def test_download_failure_is_not_blamed_on_the_format(env, tmp_path):
    """下载失败 + 一句话：只说下载失败，**不许**说「读不出文字」。

    两句话指向的下一步完全不同：查网络 vs 另存格式。混着说，用户会去
    另存一遍文件，然后发现还是不行。
    """
    app, _cfg, _channel = env
    llm = ReadingLLM()
    app.llm = llm
    bridge, sender = _bridge(env, tmp_path, fail=True)
    bridge._process(_message(
        text="帮我总结这份报告",
        attachment=AttachmentRef("file", "file_13", "报告.pdf", 10),
    ))
    reply = sender.joined
    assert "下载不下来" in reply, reply
    assert "没读出文字" not in reply, f"网络问题被说成了格式问题：{reply!r}"
    assert not llm.calls, "字节都没拿到，不该去问模型"
    assert app.tasks.list_open() == [], "也不该落成一条待办"
