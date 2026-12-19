"""多会话前端接线（V1.176）的静态守卫。

浏览器长相不由这里守 —— 这里守的是「状态一处真源」的接线形状：
- 聊天历史按会话分 key（切会话只换 id，不搬消息）；
- 会话栏是两级（项目 → 会话），只调既有端点，不复制写入逻辑；
- boot 必须在 loadChat 画历史之前跑，否则 chatLoad 读错 key；
- 切会话要清右栏轮询（幽灵轮询会把新会话画成旧会话）。
JS 语法另有 ``test_web_js_syntax`` 的 node --check 守着，这里不重复。
"""

from __future__ import annotations

from pathlib import Path

from freeagent.web import (
    js_chat,
    js_chat_sessions,
    js_chat_shell,
    js_chat_store,
    page,
)

_SRC = Path(__file__).resolve().parents[1] / "src" / "freeagent" / "web"


def _read(name: str) -> str:
    return (_SRC / name).read_text(encoding="utf-8")


class TestChatStore:
    def test_chat_history_keyed_by_session(self):
        js = js_chat_store.JS_CHAT_STORE
        assert 'const CHAT_KEY = "freeagent.chat.v1"' in js
        assert "let chatSessionId" in js
        assert "function chatKey()" in js
        assert "chatKey()" in js
        # 三个存取口都走分 key；老 key 只是迁移源，不再直接读写历史。
        assert "localStorage.getItem(chatKey())" in js
        assert "localStorage.setItem(chatKey()" in js
        assert "localStorage.removeItem(chatKey())" in js
        assert "function chatUseSession(sid)" in js
        assert 'CHAT_KEY + ".current"' in js

    def test_old_key_is_not_a_live_store(self):
        js = js_chat_store.JS_CHAT_STORE
        assert "localStorage.getItem(CHAT_KEY)" not in js
        assert "localStorage.setItem(CHAT_KEY," not in js


class TestSessionsModule:
    def test_boot_restores_and_migrates(self):
        js = js_chat_sessions.JS_CHAT_SESSIONS
        assert "async function chatSessionsBoot()" in js
        assert 'CHAT_KEY + ".current"' in js           # 同步恢复（赶在 render 前）
        assert 'api("/api/agent/state")' in js         # 对账服务端 prefs
        assert 'post("/api/agent/session_import"' in js  # 历史迁移建 hist: 会话
        assert "localStorage.removeItem(CHAT_KEY)" in js  # 只搬一次

    def test_paint_is_two_levels_and_reuses_endpoints(self):
        js = js_chat_sessions.JS_CHAT_SESSIONS
        assert "async function chatSessionsPaint()" in js
        assert 'api("/api/agent/projects")' in js
        assert 'api("/api/agent/sessions?directory=" + encodeURIComponent' in js
        for action in ("session_new", "session_switch", "session_rename",
                       "session_delete", "session_import"):
            assert f'"/api/agent/{action}"' in js
        # 动态文本不进 innerHTML（el 第三参是 innerHTML）。
        assert "label.textContent =" in js
        assert "date.textContent =" in js

    def test_switch_clears_stale_poll_and_reloads(self):
        js = js_chat_sessions.JS_CHAT_SESSIONS
        assert "async function chatSessionSwitch(sid)" in js
        assert "chatUseSession(sid)" in js
        assert "history_ = []" in js
        assert "clearInterval(chatSideTimer)" in js
        assert 'load("chat")' in js

    def test_new_session_swaps_key_and_clears_history(self):
        """V1.521：新开一条线后前端必须跟着换会话 key、清内存消息。

        只调后端 session_new、不换 key，``load("chat")`` 仍读旧会话的
        localStorage，旧流水残留看着像没切过去。对话工具与「我们聊过什么」
        两处入口都守这道形状。
        """
        search = _read("js_chat_search.py")
        rail = _read("js_sessions.py")
        for js in (search, rail):
            assert "chatUseSession(sid)" in js
            assert "history_ = []" in js
        assert "res.conversation.id" in search
        assert "res.conversation.id" in rail

    def test_session_row_actions_are_hidden_until_hover(self):
        """V1.181：改 / 删收进行尾小块，平时隐去；项目是分组头、会话缩进。"""
        js = js_chat_sessions.JS_CHAT_SESSIONS
        # 会话行拆成主体（标题 + 日期）与操作块；不再用内联 borderLeft 写选中态。
        assert "chat-rail-sess-main" in js
        assert "chat-rail-sess-acts" in js
        assert "chat-rail-group" in js
        assert 'row.style.paddingLeft' not in js
        assert 'row.style.borderLeft' not in js
        # 端点与确认语义未动。
        assert 'post("/api/agent/session_rename"' in js
        assert 'post("/api/agent/session_delete"' in js


class TestWiring:
    def test_page_assembles_sessions_module(self):
        assert "from .js_chat_sessions import JS_CHAT_SESSIONS" in _read("page.py")
        html = page.INDEX_HTML
        assert "async function chatSessionsBoot()" in html
        assert "async function chatSessionsPaint()" in html

    def test_rail_style_module_is_assembled(self):
        # 两级会话栏样式拆到独立模块（style_chat.py 撞 250 行上限），须拼进页面。
        assert "from .style_chat_rail import STYLE_CHAT_RAIL_CSS" in _read("page.py")
        html = page.INDEX_HTML
        assert ".chat-rail-sess-acts" in html
        assert ".chat-rail-item.is-session:hover" in html

    def test_chat_rail_delegates_with_fallback(self):
        js = js_chat_shell.JS_CHAT_SHELL
        assert "async function chatRailPaint()" in js
        assert 'if (typeof chatSessionsPaint === "function")' in js
        assert "await chatSessionsPaint(); return;" in js
        # 模块没拼进来时仍有单层兜底，不让左栏空白。
        assert 'api("/api/agent/projects")' in js

    def test_load_chat_boots_before_render(self):
        js = js_chat.JS_CHAT
        boot = 'if (typeof chatSessionsBoot === "function") await chatSessionsBoot();'
        assert boot in js
        # boot 必须在 renderChatShell 之前，否则 chatLoad 读基座 key 读成空。
        assert js.index(boot) < js.index("renderChatShell(null);", js.index(boot))


class TestDispatchStartsASession:
    """V1.182：派活没会话就建一条，左栏才看得见今天这次活。

    守两件事：
    1. 派活前由后端保证有会话（没给 session_id 也不许空着落库）；
    2. 前端拿到新会话 id 要换 key、把刚才的问话搬进去、重画左栏 ——
       否则派活之后中间这段对话会因为换了 key 而「看起来没了」。
    """

    def test_start_resolves_session_before_creating_a_turn(self):
        src = _read("endpoints_agent_workspace.py")
        assert "dispatch_session(" in src
        assert src.index("dispatch_session(") < src.index("turns.start(")
        assert "given=session_id" in src
        # 新建的那个 id 要回给前端，前端才知道该切到哪条会话。
        assert '"session_id": session_id' in src

    def test_loose_rows_are_painted_with_their_own_label(self):
        js = js_chat_sessions.JS_CHAT_SESSIONS
        assert "function chatRailLoose(" in js
        assert "没归进会话的旧委派" in js
        # 空会话表不许只写「还没有会话」—— 有旧轮次就得说出来。
        assert "if (!chatRailLoose(sd, p, wrap))" in js
        # 读数不可靠时不许当 0 用：先看 readable，false 直接不画（不是画 0）。
        assert "!loose || !loose.readable || !loose.count" in js

    def test_delegate_moves_history_into_the_new_session_key(self):
        js = _read("js_chat_delegate.py")
        assert "if (r && r.session_id && r.session_id !== chatSessionId)" in js
        # 换 key 之前先把旧消息取出来，换完再写回去（否则刚发的问话丢了）。
        move = js[js.index("r.session_id !== chatSessionId"):]
        move = move[: move.index("}")]
        assert move.index("chatLoad()") < move.index("chatUseSession(")
        assert move.index("chatUseSession(") < move.index("chatSave(")
        # 左栏要重画，否则新会话要等下一次 load 才出现。
        assert 'if (typeof chatSessionsPaint === "function") chatSessionsPaint();' in js
