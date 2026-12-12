"""P0 理解层止血：纯招呼必须被接住，绝不落库成事务。

## 起因

真机截图里 Web 端输入「早上好」被记成一条等候事务（回执「形状 等候｜
状态 等候中｜在等：对方」），还挂了「拆步骤 / 出个骨架」按钮。根因是
主入口意图判定压在规则词表上：招呼封闭集缺时间型招呼（早上好/下午好/
晚上好/早安），且 `Repl._natural` 进分类前没过招呼闸；时间标记用裸子串
匹配，「早上/下午/晚上」误伤招呼本身。

## 这里钉住的边界

- 纯招呼（含时间型问候）走问候回话，不建事务、不建角色、不挂任务按钮；
- 夹带正事的句子（「你好，下周二交周报」）**必须放行**到记事 / 委派路径；
- 英文按词边界，`hi` 不许命中 `chip` / `this` / `while`；
- 三入口（Web `ChatService`、Repl 自然语言、`is_confidently_recordable`）
  共用同一道 `services.intent.is_greeting`，不许再各抄一份词表。
"""

from __future__ import annotations

import io
from datetime import datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.clock import FrozenClock
from freeagent.services.intent import GREETING_REPLY, is_greeting
from freeagent.services.llm.provider import is_confidently_recordable

#: 2026-09-26 是周六。
NOW = datetime(2026, 9, 26, 14, 0)


# --------------------------------------------------------------------------- #
# 纯函数：招呼封闭集
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", [
    "你好", "您好", "哈喽", "嗨", "在吗", "在不在", "你好吗",
    "早上好", "上午好", "下午好", "晚上好", "早安", "早", "晚安",
    "你好啊", "您好呀", "嗨喽", "哈喽！",
    "hi", "hello", "hey", "Hi", "Hello", "yo",
])
def test_pure_greetings_recognized(text):
    assert is_greeting(text) is True, f"纯招呼被漏掉：{text}"


@pytest.mark.parametrize("text", [
    "你好，下周二交周报",
    "你好，把 README 改一下",
    "在吗各位，周报的模板谁有",
    "你好好检查一下这段日志",
    "你好啊，今天有什么",
    "下周二要交的销售周报初稿",
    "把 chip 寄存器改一下",
    "this 那个字段呢",
    "while 循环里加个日志",
    "shipping 标签",
    "",
    "   ",
])
def test_non_greetings_pass_through(text):
    assert is_greeting(text) is False, f"夹带正事 / 非招呼被误判成招呼：{text}"


def test_greeting_reply_is_polite_and_non_markdown():
    assert GREETING_REPLY.strip()
    for marker in ("**", "##", "](", "`"):
        assert marker not in GREETING_REPLY


# --------------------------------------------------------------------------- #
# 记事置信闸：招呼不许被判成可记录
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", [
    "早上好", "下午好", "晚上好", "你好", "在吗", "hello", "早安",
])
def test_greeting_is_not_confidently_recordable(text):
    assert is_confidently_recordable(text) is False, f"招呼被当成可记事：{text}"


@pytest.mark.parametrize("text", [
    "下周二要交的销售周报初稿",
    "别忘了提醒我下午三点修窗户螺丝",
])
def test_real_task_still_recordable(text):
    assert is_confidently_recordable(text) is True


# --------------------------------------------------------------------------- #
# Web 链路：ChatService.respond
# --------------------------------------------------------------------------- #
@pytest.fixture()
def chat(tmp_path):
    app = build_app(tmp_path / "a.db", clock=FrozenClock(NOW))
    yield app
    app.close()


@pytest.mark.parametrize("text", [
    "早上好", "下午好", "晚上好", "你好", "在吗", "hello", "早安",
])
def test_web_greeting_answers_without_recording(chat, text):
    before_tasks = len(chat.tasks.list_all())
    before_roles = len(chat.roles.list_roles(include_inactive=True))

    reply = chat.chat.respond(text)

    assert reply.text.strip(), "招呼回话不能是空的"
    assert len(chat.tasks.list_all()) == before_tasks, "招呼建出了事务"
    assert len(chat.roles.list_roles(include_inactive=True)) == before_roles, (
        "招呼建出了角色"
    )
    assert reply.suggestions == () or any("今天" in s or "事" in s for s in reply.suggestions), (
        "回话给的是下一步能做的事，不是任务按钮"
    )


def test_web_real_task_still_records(chat):
    before = len(chat.tasks.list_all())
    reply = chat.chat.respond("下周二要交的材料清单")
    assert reply.kind.value in ("recorded", "clarify")
    if reply.kind.value == "recorded":
        assert len(chat.tasks.list_all()) == before + 1


# --------------------------------------------------------------------------- #
# Repl 链路：自然语言入口
# --------------------------------------------------------------------------- #
@pytest.fixture()
def repl(chat):
    buf = io.StringIO()
    return Repl(chat, out=buf), buf


@pytest.mark.parametrize("text", [
    "早上好", "下午好", "晚上好", "你好", "在吗", "hello", "早安",
])
def test_repl_greeting_answers_without_recording(repl, text):
    r, buf = repl
    before_tasks = len(r.app.task_repo.list_all())

    r.handle(text)

    out = buf.getvalue()
    assert GREETING_REPLY in out or "说一件事" in out, f"Repl 没回招呼：{out}"
    assert len(r.app.task_repo.list_all()) == before_tasks, "Repl 招呼建出了事务"


def test_repl_real_task_still_records(repl):
    r, buf = repl
    r.handle("下周二要交的销售周报初稿，先理一版")
    out = buf.getvalue()
    assert "已记下" in out
    assert len(r.app.task_repo.list_all()) == 1


# --------------------------------------------------------------------------- #
# 暂缓表态闸（V1.272）：「先放一放 / 还没想好」不是一件要办的事
# --------------------------------------------------------------------------- #
from freeagent.services.intent import DEFER_REPLY, is_deferred  # noqa: E402


@pytest.mark.parametrize("text", [
    "这个再说吧", "看情况", "看情况吧", "我先想想", "再想想", "先放放", "放一放",
    "先放着", "不急", "缓缓", "待定", "回头再说", "以后再说", "到时候再说",
    "先不弄了", "先不做了", "等等看",
])
def test_pure_deferred_recognized(text):
    assert is_deferred(text) is True, f"纯暂缓表态被漏掉：{text}"


@pytest.mark.parametrize("text", [
    "想想下周怎么交周报", "看情况再联系", "先把窗户螺丝修好",
    "我先想想晚上吃什么再说", "再想想还有没有别的办法",
    "下周二要交的销售周报初稿", "", "   ",
])
def test_non_deferred_pass_through(text):
    assert is_deferred(text) is False, f"夹带正事 / 非暂缓被误判成表态：{text}"


@pytest.mark.parametrize("text", ["这个再说吧", "看情况", "我先想想", "再想想"])
def test_deferred_is_not_confidently_recordable(text):
    assert is_confidently_recordable(text) is False, f"暂缓表态被当成可记事：{text}"


@pytest.mark.parametrize("text", ["这个再说吧", "看情况", "我先想想", "再想想"])
def test_web_deferred_answers_without_recording(chat, text):
    before_tasks = len(chat.tasks.list_all())
    before_roles = len(chat.roles.list_roles(include_inactive=True))

    reply = chat.chat.respond(text)

    assert DEFER_REPLY in reply.text, f"Web 没回暂缓承接：{reply.text}"
    assert len(chat.tasks.list_all()) == before_tasks, "暂缓表态建出了事务"
    assert len(chat.roles.list_roles(include_inactive=True)) == before_roles, (
        "暂缓表态建出了角色"
    )


@pytest.mark.parametrize("text", ["这个再说吧", "看情况", "我先想想", "再想想"])
def test_repl_deferred_answers_without_recording(repl, text):
    r, buf = repl
    before_tasks = len(r.app.task_repo.list_all())

    r.handle(text)

    out = buf.getvalue()
    assert DEFER_REPLY in out, f"Repl 没回暂缓承接：{out}"
    assert len(r.app.task_repo.list_all()) == before_tasks, "Repl 暂缓表态建出了事务"
    assert r._pending is None, "暂缓表态挂起了归属追问"
