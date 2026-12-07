"""V1.133 四功能的静态接线守卫。

为什么静态：这些模块都是拼进单页 HTML 的 JS 字符串，没有可单测的 Python
逻辑；行为靠浏览器走查。守卫钉的是**接线** —— 路由在不在、按钮接的是不是
它、动态内容有没有先转义，这类错最不容易被发现。
"""

from __future__ import annotations

from datetime import date, datetime

from freeagent.services.week import WeekView
from freeagent.web import routes, serialize_week
from freeagent.web.js_artifact import JS_ARTIFACT
from freeagent.web.js_boot import JS_BOOT
from freeagent.web.js_chat import JS_CHAT
from freeagent.web.js_chat_empty import JS_CHAT_EMPTY
from freeagent.web.js_nav import JS_NAV
from freeagent.web.js_nav_groups import JS_NAV_GROUPS
from freeagent.web.js_onboard import JS_ONBOARD
from freeagent.web.js_week import JS_WEEK
from freeagent.web.markup import PAGE_MARKUP
from freeagent.web.page import INDEX_HTML


def _body(source: str, fn_name: str) -> str:
    """按大括号配平取函数源码，避免整文件子串误判。"""
    start = source.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(source):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号不配平")


class TestWeekWeb:
    """周回顾 Web 化：路由 / 载荷 / 导航入口 / 启动分发。"""

    def test_route_and_payload(self):
        assert "/api/week" in routes.READ_ROUTES
        view = WeekView(date(2026, 1, 5), date(2026, 1, 11), (), (), (), (), (), ())
        p = serialize_week.week_payload(view, {})
        assert p["kind"] == "week" and p["start"] == "2026-01-05"
        assert p["turn_count"] == 0 and p["decisions"] == []

    def test_payload_carries_traces(self):
        from freeagent.domain import DecisionLog, Promise

        d = DecisionLog(id="d1", chosen_index=0, options_json="[]",
                        reason_text="因为便宜", conflict_text="A 还是 B",
                        decided_at=datetime.fromisoformat("2026-01-06T09:00:00+08:00"),
                        confront_on="2026-01-13")
        p = Promise(id="p1", task_id="", contact_id="", statement="下周三交",
                    promised_for=datetime.fromisoformat("2026-01-14T00:00:00+08:00"),
                    status="open",
                    created_at="2026-01-07T09:00:00+08:00", updated_at="",
                    resolved_at="", note="")
        view = WeekView(date(2026, 1, 5), date(2026, 1, 11), (), (), (), (), (), (),
                        decisions=(d,), promises=(p,), turn_count=3)
        payload = serialize_week.week_payload(view, {})
        assert payload["decisions"][0]["conflict"] == "A 还是 B"
        assert payload["promises"][0]["statement"] == "下周三交"
        assert payload["turn_count"] == 3

    def test_nav_entry_and_module_in_page(self):
        # V1.193 起入口是「回顾」组页的第一段（视图名与 load 分支不变）。
        assert '"week"' in JS_NAV_GROUPS
        assert 'data-view="review"' in PAGE_MARKUP
        assert '"week"' in JS_NAV
        assert JS_WEEK in INDEX_HTML

    def test_boot_dispatches_week(self):
        assert 'view === "week"' in JS_BOOT
        assert "renderWeek(root)" in JS_BOOT


class TestArtifactPortable:
    """产物直接可交：复制 / 导出 .md，对任何有正文的稿都给。"""

    def test_copy_bar_is_unconditionally_called(self):
        body = _body(JS_ARTIFACT, "artifactBar")
        assert "artifactCopyBar(data, card)" in body
        # 必须在草稿判定**之前**——否则已采纳版拿不到复制/导出。
        assert body.index("artifactCopyBar(data, card)") < body.index('a.status !== "draft"')

    def test_clipboard_and_blob_download(self):
        body = _body(JS_ARTIFACT, "artifactCopyBar")
        assert "navigator.clipboard.writeText(a.content)" in body
        assert "new Blob([a.content]" in body
        assert ".md" in body

    def test_dynamic_filename_is_sanitized(self):
        body = _body(JS_ARTIFACT, "artifactCopyBar")
        # 反斜杠/引号走 char code（V1.114 的坑），其余逐字符白名单过滤。
        assert 'title.split("")' in body
        assert "String.fromCharCode(92)" in body  # 反斜杠
        assert "String.fromCharCode(34)" in body  # 双引号
        for ch in ('"/"', '":"', '"*"', '"?"', '"<"', '">"', '"|"'):
            assert ch in body

    def test_chat_side_copy_export(self):
        # V1.185：工作台整页删除，答复的复制 / 导出搬到对话右栏。
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        body = _body(JS_CHAT_SIDE, "chatSidePaint")
        assert "复制答复" in body and "导出 .md" in body
        assert "chatCopyAnswer(turn.text)" in body and "chatExportAnswer(turn.text)" in body
        # 答复原文走 textContent，不进 innerHTML。
        assert "pre.textContent = turn.text" in body


class TestChatWelcome:
    """对话首屏欢迎区（V1.145）：居中一句介绍 + 可点例子，只填框不发送。

    它取代 V1.133 的可关闭引导卡 —— 空对话本来就该友好，永久关闭是反模式
    （关掉之后首屏只剩一个空框）。例子来自服务端能力清单，不硬编码。
    """

    def test_hero_and_examples_come_from_menu(self):
        body = _body(JS_ONBOARD, "renderChatWelcome")
        assert "你好，我是值守" in body
        # V1.194 起一组变两组：问句那组的标题从「试试这样问」改成
        # 「想先知道点什么」，下面多一组任务稿（menu.drafts → cw-list）。
        assert "想先知道点什么" in body and "cw-list" in body
        assert "menu.can_do" in body, "例子要来自服务端能力清单，别硬编码"
        assert "cw-hero" in body and "cw-grid" in body

    def test_click_fills_input_without_sending(self):
        # V1.194 把「设值 + 派发 input」收进共用的 cwFill()（在
        # renderChatWelcome 之外），所以设值那两句要在整份脚本里查，
        # 而「首屏只调 cwFill、不调 sendChat」仍在函数体内查。
        js = JS_ONBOARD  # 导入进来就是脚本本体
        assert "ta.value = text" in js
        assert 'new Event("input")' in js
        body = _body(JS_ONBOARD, "renderChatWelcome")
        assert "cwFill(" in body
        assert "sendChat" not in body

    def test_notice_is_escaped(self):
        body = _body(JS_ONBOARD, "renderChatWelcome")
        assert "esc(menu.notice" in body, "服务端文案也要先转义"

    def test_hooked_into_chat_shell_and_page(self):
        shell = _body(JS_CHAT, "renderChatShell")
        # V1.192 起空态分两支（欢迎区 / 首屏占位），那一小段搬到了
        # js_chat_empty 的 renderChatEmpty，所以这里钉的是「壳里调了它」。
        assert "renderChatEmpty(log, menu)" in shell
        assert "renderChatWelcome(menu)" in _body(JS_CHAT_EMPTY, "renderChatEmpty")
        assert 'log.classList.add("is-empty")' in _body(JS_CHAT_EMPTY, "renderChatEmpty")
        assert JS_ONBOARD in INDEX_HTML
        assert JS_CHAT_EMPTY in INDEX_HTML

    def test_first_message_removes_welcome(self):
        """真机点过才发现的坑：只摘 is-empty 的话，欢迎区仍堆在对话上面。"""
        body = _body(JS_CHAT, "addMsg")
        assert 'log.querySelector(".chat-welcome")' in body
        assert "w.remove()" in body


class TestUsageDisplay:
    """用量可见：读不到就说读不到，绝不显示 0。"""

    def test_chat_side_shows_readable_and_unreadable(self):
        # V1.185：用的仍是同一份 state.usage，只是画的地方换成对话右栏。
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        body = _body(JS_CHAT_SIDE, "chatSideEngine")
        assert "u.state === \"ok\"" in body and "Token 输入 " in body
        assert "Token 读不到：" in body

    def test_agent_state_exposes_usage(self):
        from freeagent.web.endpoints_agent import agent_state
        from freeagent.app import build_app

        app = build_app()
        payload = agent_state(app)
        assert "usage" in payload
        assert payload["usage"]["state"] in ("ok", "unreadable")
