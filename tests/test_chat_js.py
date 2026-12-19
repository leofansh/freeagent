"""``js_chat.js`` 的**类型契约**守卫。

为什么需要它
------------
这条 bug 是在**浏览器里**实测发现的，不是测试发现的：

    出错了：(items || []).map is not a function

原因是同一个参数被当成**两种类型**用：``chatItems()`` 收整份 reply，
而 ``addMsg()`` 存历史那行按数组用 ``(items || []).map(...)``。
于是问一句就抛错；反过来从历史恢复时传的是数组，``chatItems`` 读到
``undefined`` 就静默返回 null，**任务卡片全丢**、一声不吭。

全量测试（1400+）当时**全绿**：Python 侧 ``chat_payload`` 造的 ``items``
确实是数组，接口也对；错的是浏览器里那段 JS 从未被任何测试执行过。

所以这里守的不是「行为」，是**参数类型不许再混**。静态守卫而不是跑 node：
js_chat 依赖 ``$`` / api / history / openTask 等一堆宿主，跑起来成本高，
而这个 bug 的本质就是一个名字被当两种形状用 —— 形状用源码就能钉住。

真机证据：``tools/verify_e2e.py``（跨三入口）+ 浏览器实测（问句返回
可点卡片、无报错）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parent.parent / "src" / "freeagent" / "web" / "js_chat.py"
SOURCE = JS.read_text(encoding="utf-8")
STORE = Path(__file__).resolve().parent.parent / "src" / "freeagent" / "web" / "js_chat_store.py"
SOURCE_STORE = STORE.read_text(encoding="utf-8")


def _body(fn_name: str) -> str:
    """取出某个函数的源码块（按大括号配平，够用即可）。"""
    start = SOURCE.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(SOURCE):
        if SOURCE[i] == "{":
            depth += 1
        elif SOURCE[i] == "}":
            depth -= 1
            if depth == 0:
                return SOURCE[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号没配平")


class TestChatItemsTakesAnArray:
    def test_signature_is_items_not_reply(self):
        """形参必须叫 ``items`` —— 叫 ``reply`` 就是「这里要整份 reply」的信号。"""
        body = _body("chatItems")
        assert re.search(r"function chatItems\(\s*items\s*\)", body), (
            "chatItems 的形参不该再叫 reply —— 它收的是条目数组"
        )

    def test_never_reads_dot_items_off_its_argument(self):
        """收数组就**不许**再读 ``arg.items``（那正是「收整份 reply」的痕迹）。"""
        body = _body("chatItems")
        # 去掉形参那一行的 items 之后，不该再有 items.items / reply.items
        assert not re.search(r"\b\w+\.items\b", body), (
            f"chatItems 里还在读 xxx.items —— 它收的是数组，不该再解一层：{body[:200]}"
        )

    def test_iterates_the_argument_directly(self):
        assert "items.forEach" in _body("chatItems"), (
            "chatItems 应当直接遍历形参"
        )


class TestAddMsgCallSitesPassArrays:
    """每个 ``addMsg`` 调用点，第 4 个参数都必须是**数组或 null**。"""

    def _call_args(self) -> list[str]:
        out = []
        for m in re.finditer(r"\baddMsg\(", SOURCE):
            i, depth, arg, args = m.end(), 0, [], []
            while i < len(SOURCE):
                ch = SOURCE[i]
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    if depth == 0:
                        break
                    depth -= 1
                if ch == "," and depth == 0:
                    args.append("".join(arg).strip())
                    arg = []
                else:
                    arg.append(ch)
                i += 1
            out.append("".join(arg).strip())      # 最后一个参数
        return out

    def test_no_call_site_passes_a_bare_reply(self):
        """``addMsg(..., reply)`` 是本 bug 的原始形态 —— 只传裸 reply 一律红。

        允许的形态：省略 / ``null`` / ``[]`` / ``xxx.items`` / ``m.items``。
        """
        bad = [a for a in self._call_args()
               if a in ("reply", "r", "res", "data", "resp")]
        assert not bad, f"这些调用把整份 reply 当数组传了：{bad}"

    def test_send_call_site_passes_reply_items(self):
        """送问句那一处必须显式传 ``reply.items``。

        这是回归的**原始位置**：少写 ``.items`` 就会退回「整份 reply」。
        """
        assert re.search(
            r"addMsg\(\s*\"bot\"\s*,\s*reply\.text\s*,[^)]*?reply\.items",
            SOURCE,
        ), "送问句的调用点应当传 reply.items（数组），不是整份 reply"


class TestNoMapOnANonArray:
    def test_history_store_only_maps_an_array(self):
        """``(items || []).map`` 本身没错，错在传进来的可能不是数组。

        这里锁住 ``addMsg`` 里的形参用法：它要么是数组，要么 null。
        """
        body = _body("addMsg")
        m = re.search(r"items:\s*\(items\s*\|\|\s*\[\]\)\.map", body)
        assert m, "addMsg 存历史那行应当仍是 (items || []).map —— 若被改写请重新评估"
        # 传进 chatItems 的必须同一个形参（而不是形参与别的混用）
        assert re.search(r"chatItems\(\s*items\s*\)", body), (
            "chatItems 应当收 addMsg 的 items 形参本身"
        )


class TestStaleDateRefreshOnReplay:
    """C2：回放历史时把「今天」答复里的过期日期刷新成当天。

    日期是**生成时冻进文本**的（``{view.day}``），服务端从不重渲染已存
    文本 —— 10-06 生成的答复在 10-09 回放时仍写着「10-06 今天…」。
    修法在客户端：存 ``generated_at``，回放时若与当天不等且文本以它
    开头，就改写前缀。静态守卫（与本文件其余守卫同一理由）：跑不起
    真浏览器，但这段逻辑的形状用源码就能钉住。
    """

    def test_chatDay_helper_exists(self):
        """``chatDay`` 现在住在 ``js_chat_store.py``（为守住 250 行体积守卫拆的）。

        这里刻意**读新模块**而不是放宽到「页面里有就算」 —— 后者会让这条
        断言退化成「搜一下全文」，模块真被删了也照样绿。
        """
        from freeagent.web.js_chat_store import JS_CHAT_STORE

        assert "function chatDay(" in JS_CHAT_STORE, (
            "缺本地日历日助手 chatDay"
        )

    def test_addMsg_stores_generated_at(self):
        """存历史时必须带上 meta —— 否则回放无从知道日期该不该刷新。"""
        body = _body("addMsg")
        assert "generated_at" in body, "addMsg 需要读写 meta.generated_at"
        assert re.search(r"meta:\s*meta\s*\|\|\s*null", body), (
            "addMsg 存历史那行应带上 meta（没有 meta 的老存档存 null）"
        )

    def test_addMsg_refreshes_the_stale_date(self):
        """改写必须同时满足：是 bot、日期过期，且文本以**日期或「今天」**开头。"""
        body = _body("addMsg")
        assert "meta.generated_at !== chatDay()" in body, (
            "回放时要比对 generated_at 与当天"
        )
        assert "text.indexOf(meta.generated_at) === 0" in body, (
            "只改写以日期**开头**的文本 —— 日期出现在句中的不能动"
        )
        assert "chatDay() + text.slice(meta.generated_at.length)" in body, (
            "改写应当只替换日期前缀，其余文本原样保留"
        )

    def test_addMsg_speaks_the_stale_today_in_words(self):
        """V1.335：正文改说「今天」之后，过期回放不能仍说「今天」。

        否则三天后翻历史会看到「今天有 3 件」，而人会照着它安排今天。
        改成「12 月 14 日那天」—— 既说清是哪天，也不把人引到假现在。
        """
        body = _body("addMsg")
        assert 'text.indexOf("今天") === 0' in body, (
            "新答复以「今天」开头，过期时要认这个开头"
        )
        assert "humanDay(meta.generated_at)" in body, "要换成「M 月 D 日那天」"
        assert "function humanDay" in SOURCE_STORE, "humanDay 帮手要在 store 里"

    def test_send_call_site_passes_reply_meta(self):
        """发问句那一处要把 reply 的 generated_at 传给 addMsg。"""
        assert re.search(
            r"addMsg\(\s*\"bot\"\s*,\s*reply\.text\s*,[^;]*?generated_at",
            SOURCE,
        ), "sendChat 收到答复后应把 generated_at 一并传给 addMsg"

    def test_replay_passes_stored_meta(self):
        """回放历史那一处必须把存档里的 meta 传回 addMsg。"""
        assert re.search(r"addMsg\(m\.who, m\.text, m\.cls, m\.items, false, m\.meta\)", SOURCE), (
            "renderChatShell 回放应传 m.meta"
        )


class TestChipsHistoryPurge:
    """新消息发出时，退役的建议行必须从历史里一起撤（V1.130）。

    复现：上一轮答复的建议按钮在发问时被从 DOM 摘掉，但 ``history_`` 里
    那条 ``chips`` 没撤；点「刷新」整段重放，退役建议行按老位置插回消息
    中间，历史看上去乱了。DOM 与 history_ 必须保持 1:1。
    """

    def test_send_purges_old_chips_from_history(self):
        body = _body("sendChat")
        assert 'history_.filter((m) => m.who !== "chips")' in body, (
            "发新消息时应把旧 chips 条目从 history_ 撤掉"
        )
        assert "chatSave(history_)" in body, "撤掉后必须落盘，否则刷新又读回旧行"

    def test_send_still_clears_chips_dom(self):
        body = _body("sendChat")
        assert 'querySelectorAll(".chips")' in body, (
            "旧建议按钮仍要从 DOM 摘掉（历史撤掉是配套，不是替代）"
        )


class TestTodayViewListGuard:
    """对话视图记完事不得重绘主区，把刚看到的回执流冲掉（V1.526）。

    复现：sendChat 记事务后无条件 renderList，renderList 清空 #root 重绘成
    今天列表，对话回执被覆盖，人得切回「对话」才看得到自己刚那句。收口为：
    只在当前就是「今天」视图时刷新列表；对话视图留在聊天流。
    """

    def test_today_list_refresh_only_in_today_view(self):
        body = _body("sendChat")
        assert 'reply.task_id && view === "today"' in body, (
            "对话视图记完事不得重绘主区覆盖回执；只在「今天」视图刷新列表"
        )
        assert body.index("view === \"today\"") < body.index("renderList("), (
            "守卫必须在调 renderList 之前，对话视图不许走到重绘"
        )


class TestChipsFillInput:
    """快捷提示词点一下应填进输入框供人改，而不是直接发出去（V1.132）。

    豆包/WorkBuddy 的场景标签是「起个头」——点完还能编辑再发。旧实现
    ``b.onclick = () => sendChat(s)`` 一点就发，人来不及改，也体会不到
    「这是给我填的模板」。改填框后必须 focus 并触发 input，让后续依赖
    textarea 内容的逻辑（如发送按钮置灰）同步刷新。
    """

    def test_chip_fills_input_instead_of_sending(self):
        body = _body("addChips")
        assert 'b.onclick = () => { const ta = $("#chatinput")' in body, (
            "建议按钮应把文字填进 #chatinput，而不是直接发"
        )
        assert "ta.value = s" in body, "要把建议原文填进输入框"
        assert "ta.focus()" in body, "填完要聚焦，人才知道接着能改"
        assert 'new Event("input")' in body, "触发 input 让按钮状态等联动逻辑刷新"
        assert "sendChat(s)" not in body, "填框路径不得顺手把消息发出去"


# =============================================================================
# 对话多选删除（js_chat_select.py）
# =============================================================================
from freeagent.web.js_chat_select import JS_CHAT_SELECT as _SELECT

_SELECT_SRC = _SELECT
_CHAT_SRC = JS.read_text(encoding="utf-8")


def _select_body(fn_name: str) -> str:
    start = _SELECT_SRC.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(_SELECT_SRC):
        if _SELECT_SRC[i] == "{":
            depth += 1
        elif _SELECT_SRC[i] == "}":
            depth -= 1
            if depth == 0:
                return _SELECT_SRC[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号没配平")


class TestChatSelectWiring:
    """钩子必须在位 —— 少了它们，功能在界面上根本不出现。"""

    def test_module_registered_in_page(self):
        from freeagent.web.page import INDEX_HTML
        assert "chatPickPaint" in INDEX_HTML, (
            "js_chat_select 没进页面 —— 多选删除整块都不会出现"
        )

    def test_loadChat_calls_paint_hook(self):
        body = _chat_body("loadChat")
        assert "chatPickPaint();" in body, (
            "loadChat 末尾必须调 chatPickPaint —— 否则渲染出的消息没有复选框"
        )

    def test_tools_menu_has_entry_button(self):
        from freeagent.web.js_chat_search import JS_CHAT_SEARCH

        assert "function chatToolsMount" in JS_CHAT_SEARCH
        assert "chatEnterPick" in JS_CHAT_SEARCH, (
            "「多选删除」入口要在右上角对话工具菜单里"
        )

    def test_nav_leaves_pick_mode(self):
        from freeagent.web.js_boot import JS_BOOT
        assert 'chatPickExit(false)' in JS_BOOT, (
            "导航离开对话时要退掉选择模式（js_boot 的钩子）"
        )


class TestChatSelectSemantics:
    """删除语义：删所选 / 删到此为止 / 重渲染 / 落盘。"""

    def test_delete_persists_and_rerenders(self):
        body = _select_body("chatPickDelete")
        assert "chatSave(history_)" in body, "删除必须落盘（localStorage）"
        assert 'load("chat")' in body, "删除后必须整段重渲染，不局部摘 DOM"

    def test_delete_to_here_requires_exactly_one(self):
        body = _select_body("chatPickDeleteToHere")
        assert "chatPicked.size !== 1" in body, (
            "「删到此为止」的锚点必须唯一 —— 勾多条时不猜、不默认取最早"
        )
        assert "confirm(" in body, (
            "删一整段必须二次确认：这一刀下去删的是一条，是一段"
        )

    def test_delete_to_here_keeps_prefix(self):
        body = _select_body("chatPickDelete")
        assert "history_.slice(0, fromIndex)" in body, (
            "删到此为止 = 保留锚点之前的所有（不含锚点）"
        )

    def test_checkbox_stops_propagation(self):
        body = _select_body("chatPickPaint")
        assert "e.stopPropagation()" in body, (
            "勾选不许冒泡到消息里的事务卡片（那会打开任务详情）"
        )

    def test_toolbar_lives_outside_the_log(self):
        """工具条不能挂进 #chatlog —— 历史条目与 log 子节点 1:1，
        工具条混进去会让「第 N 条」在数组和界面里指的不是同一条。"""
        body = _select_body("chatPickPaint")
        assert 'wrap.insertBefore(bar, $("#chatlog"))' in body, (
            "工具条应插在 chat wrapper 里、log 之前 —— 不占 log 子节点"
        )

    def test_refs_rebuilt_after_delete(self):
        body = _select_body("chatPickDelete")
        assert "chatPickRebuildRefs()" in body, (
            "删完必须重建 lastItemIds —— 否则「第二个」指向已删的消息"
        )

    def test_paint_is_noop_outside_pick_mode(self):
        body = _select_body("chatPickPaint")
        assert "if (!chatPickMode) return;" in body, (
            "非选择模式必须 no-op（loadChat 无条件调它）"
        )


def _chat_body(fn_name: str) -> str:
    """从 js_chat.py 取函数体（与 _body 同逻辑，但读聊天源）。"""
    start = _CHAT_SRC.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(_CHAT_SRC):
        if _CHAT_SRC[i] == "{":
            depth += 1
        elif _CHAT_SRC[i] == "}":
            depth -= 1
            if depth == 0:
                return _CHAT_SRC[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号没配平")


# =============================================================================
# 消息级操作：复制 / 编辑 / 删除（js_chat_msg_actions.py，V1.177）
# =============================================================================
from freeagent.web.js_chat_msg_actions import JS_CHAT_MSG_ACTIONS as _MSG_ACTIONS

_MSG_SRC = _MSG_ACTIONS


def _actions_body(fn_name: str) -> str:
    start = _MSG_SRC.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(_MSG_SRC):
        if _MSG_SRC[i] == "{":
            depth += 1
        elif _MSG_SRC[i] == "}":
            depth -= 1
            if depth == 0:
                return _MSG_SRC[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号没配平")


class TestChatMsgActionsWiring:
    """模块进页面 + 事件委托 + 三个按钮接线。"""

    def test_module_registered_in_page(self):
        from freeagent.web.page import INDEX_HTML
        assert "chatMsgAttach" in INDEX_HTML, (
            "js_chat_msg_actions 没进页面 —— 消息级操作整块都不会出现"
        )

    def test_hover_delegation_on_chatlog(self):
        assert 'document.addEventListener("mouseover"' in _MSG_SRC, (
            "靠顶层 mouseover 事件委托覆盖所有渲染时机，不改满 250 行的 js_chat.py"
        )
        assert 'closest("#chatlog > .msg")' in _MSG_SRC, (
            "只在消息行上挂操作条，不碰工具条 / 欢迎区"
        )

    def test_three_buttons_present(self):
        body = _actions_body("chatMsgAttach")
        # 静态符号走 el() 第三参 innerHTML 合规；三个操作各有中文 title。
        assert "⧉" in body and "复制这条消息" in body, "复制按钮"
        assert "✎" in body and "编辑这条消息" in body, "编辑按钮"
        assert "✕" in body and "删除这条消息" in body, "删除按钮"

    def test_edit_only_for_own_messages(self):
        body = _actions_body("chatMsgAttach")
        assert 'history_[idx].who === "me"' in body, (
            "编辑只对『我说的』有意义 —— bot 答复改了也不会重问"
        )

    def test_buttons_stop_propagation(self):
        # 三个 onclick 都必须拦冒泡（事务卡片 onclick / 点外面关闭监听）。
        assert _MSG_SRC.count("e.stopPropagation()") >= 3, (
            "复制 / 编辑 / 删除三个按钮都要 stopPropagation"
        )

    def test_pick_mode_disables_actions(self):
        body = _actions_body("chatMsgAttach")
        assert "typeof chatPickMode !== \"undefined\" && chatPickMode" in body, (
            "多选模式下勾选是唯一交互，这组按钮会让锚点变乱"
        )


class TestChatMsgActionsSemantics:
    """下标映射 / 复制降级 / 删除复用单真源 / 编辑回填。"""

    def test_index_filters_non_history_children(self):
        body = _actions_body("chatMsgRowIndex")
        assert 'c.classList.contains("msg")' in body
        assert 'c.classList.contains("chips")' in body
        assert "rows.indexOf(row)" in body, (
            "先滤掉 .chat-status 等非 history 子节点，再取下标"
        )

    def test_copy_has_fallback_and_fails_closed(self):
        body = _actions_body("chatMsgAttach")
        assert "navigator.clipboard.writeText" in body, "优先用现代剪贴板 API"
        assert 'document.execCommand("copy")' in body, "权限不给时降级老接口"
        assert "复制没成功" in body, "两条路都不通要如实说，不装成功（fail-closed）"

    def test_delete_reuses_single_source_of_truth(self):
        body = _actions_body("chatMsgAttach")
        assert "chatPicked.clear()" in body and "chatPicked.add(idx)" in body
        assert "chatPickDelete(null)" in body, (
            "删除必须复用 chatPickDelete 的 filter 路径 —— history_ 截断只此一份"
        )

    def test_edit_reuses_truncate_and_refills_input(self):
        body = _actions_body("chatMsgAttach")
        assert "await chatPickDelete(idx)" in body, (
            "编辑 = 删这条及之后（slice 路径）+ 回填，不另写截断逻辑"
        )
        assert '$("#chatinput")' in body and "ta.value = text" in body, (
            "await 后直接回填到新输入框（return load 保证建好）"
        )
        assert 'ta.dispatchEvent(new Event("input"))' in body, (
            "触发 input 让联动逻辑刷新"
        )

    def test_chatPickDelete_returns_promise_for_await(self):
        body = _select_body("chatPickDelete")
        assert 'return load("chat");' in body, (
            "chatPickDelete 必须返回 load 的 Promise，编辑才能 await 到新输入框"
        )

    def test_regenerate_only_on_the_last_bot_message(self):
        body = _actions_body("chatMsgAttach")
        assert 'history_.forEach((m, i) => { if (m.who === "bot") lastBot = i; });' in body, (
            "「最后一条答复」按 bot 下标算 —— 答复后面常跟一行 chips，用长度判就永远不出现"
        )
        assert 'history_[idx].who === "bot" && idx === lastBot' in body
        assert "history_.length - 1" not in body, (
            "别再退回「DOM 最后一行」的判法：chips 才是 history_ 的最后一项"
        )
        assert '"↻"' in body

    def test_regenerate_truncates_at_the_previous_me_message(self):
        body = _actions_body("chatMsgAttach")
        assert "let u = lastBot - 1;" in body, (
            "起点取 history_ 的 bot 下标，不取 DOM 行下标 —— 两者不一致过一次，截到了上上句"
        )
        assert 'while (u >= 0 && history_[u].who !== "me") u--;' in body, (
            "继续往上跳过 chips 等非人话项"
        )
        assert "await chatPickDelete(u)" in body, (
            "截断仍走唯一写入口；顺序必须是先截断再回填重发"
        )
        assert "sendChat()" in body, "回填后重发，不替人另写一遍发送逻辑"

    def test_dynamic_text_never_enters_innerHTML(self):
        # 这段 JS 里所有动态内容走 .value / textContent / confirm / toast；
        # el() 第三参只用静态符号。出现 innerHTML 就是给 XSS 开了口子。
        assert "innerHTML" not in _MSG_SRC, (
            "消息级操作不该出现 innerHTML —— 动态文本一律 value/textContent"
        )


# =============================================================================
# 滚动跟随与「回到最新」浮标（js_chat_scroll.py，V1.189）
# =============================================================================
from freeagent.web.js_chat_scroll import JS_CHAT_SCROLL as _SCROLL

_SCROLL_SRC = _SCROLL
_PAGE_SRC = (Path(__file__).resolve().parent.parent / "src" / "freeagent"
             / "web" / "page.py").read_text(encoding="utf-8")


def _scroll_body(fn_name: str) -> str:
    start = _SCROLL_SRC.index(f"function {fn_name}(")
    depth, i = 0, start
    while i < len(_SCROLL_SRC):
        if _SCROLL_SRC[i] == "{":
            depth += 1
        elif _SCROLL_SRC[i] == "}":
            depth -= 1
            if depth == 0:
                return _SCROLL_SRC[start:i + 1]
        i += 1
    raise AssertionError(f"{fn_name} 的大括号没配平")


class TestChatScrollSticksToBottom:
    """往上翻时不许把人拽回底部；跟随只发生在「黏在底部」时。"""

    def test_module_overrides_after_chat(self):
        assert _PAGE_SRC.index("JS_CHAT,") < _PAGE_SRC.index("JS_CHAT_SCROLL,"), (
            "同名 chatScroll 靠「后声明者胜」覆盖，拼装顺序反了就等于没接管"
        )

    def test_scroll_follows_only_when_sticky(self):
        body = _scroll_body("chatScroll")
        assert "if (chatStick) {" in body, "只有黏在底部才跟随"
        assert "log.scrollTop = log.scrollHeight;" in body
        # 修前是「无条件滚到底」—— 那一行之所以害人，是因为它在 if 外面。
        assert body.index("if (chatStick) {") < body.index("log.scrollTop = log.scrollHeight;"), (
            "滚到底必须在 chatStick 分支里"
        )

    def test_new_content_counted_when_not_sticky(self):
        body = _scroll_body("chatScroll")
        assert "else if (grew) {" in body and "chatPending += 1;" in body, (
            "没跟随时才记「还有几条没看见」"
        )

    def test_log_rebuild_resets_stickiness(self):
        body = _scroll_body("chatScroll")
        assert "if (log !== chatLogRef)" in body, (
            "#chatlog 每次 renderChatShell 都重建，换容器要复位黏性，否则新会话开头不滚到底"
        )

    def test_scroll_listener_is_capture_on_document(self):
        assert 'document.addEventListener("scroll"' in _SCROLL_SRC, (
            "scroll 不冒泡，只能捕获阶段听"
        )
        assert "}, true);" in _SCROLL_SRC, "必须是捕获阶段"
        assert 'document.getElementById("chatlog")' in _SCROLL_SRC, (
            "#chatlog 会重建，监听绑在 document 上才对，不许绑到具体容器"
        )

    def test_bell_returns_to_bottom_and_has_hidden_rule(self):
        body = _scroll_body("chatBellMount")
        assert "chatStick = true; chatPending = 0; chatScroll();" in body, (
            "点浮标 = 恢复跟随 + 清零 + 滚到底，走同一个 chatScroll"
        )
        css = (Path(__file__).resolve().parent.parent / "src" / "freeagent"
               / "web" / "style_chat.py").read_text(encoding="utf-8")
        assert ".chat-bell[hidden] { display: none; }" in css, (
            "本组样式自带 display，会压过 hidden 属性（V1.119 同一坑）"
        )


# =============================================================================
# 消息时间戳（js_chat_ts.py，V1.190）
# =============================================================================
from freeagent.web.js_chat_ts import JS_CHAT_TS as _TS

_TS_SRC = _TS

_TS_WRITE = _TS_SRC[_TS_SRC.index("var addMsgTsBase"):_TS_SRC.index("function chatTsLabel")]


class TestChatTimestamps:
    """ts 只由「新消息写入」那一刻记；回放与旧数据不编时间。"""

    def test_ts_written_when_a_new_message_is_pushed(self):
        assert "var addMsgTsBase = addMsg;" in _TS_SRC and "addMsg = function" in _TS_SRC, (
            "覆盖 addMsg —— history_ 的 push 只在这一处发生，时间只能在那一刻打"
        )
        assert "if (store !== false) {" in _TS_WRITE, "回放（store=false）不补时间"
        assert 'last.who === "me" || last.who === "bot"' in _TS_WRITE, (
            "chips 是建议行、不是谁说的话，不该有时间"
        )
        assert "last.ts = new Date().toISOString();" in _TS_WRITE
        assert "chatSave(history_);" in _TS_WRITE, (
            "addMsg 里刚存过一次（那次还带 ts），补完要再存一次"
        )

    def test_does_not_wrap_chatSave(self):
        # 切会话 / 迁移也调 chatSave，那里末项是旧消息 —— 在那里补 ts 等于编时间。
        assert "chatSave = function" not in _TS_SRC, (
            "必须包 addMsg；包 chatSave 会给旧消息补上「刚刚」的假时间"
        )

    def test_paint_reuses_the_single_index_mapping(self):
        body = _TS_SRC[_TS_SRC.index("function chatTsPaint"):]
        assert "chatMsgRowIndex(row)" in body, (
            "下标走消息级操作那一份（V1.188 踩过：两份 DOM 下标会错位）")
        assert "history_[idx]" in body

    def test_missing_ts_renders_nothing(self):
        body = _TS_SRC[_TS_SRC.index("function chatTsPaint"):]
        assert "if (!ts) return;" in body, (
            "老历史没有 ts 就不显示，不拿相邻条目凑"
        )
        assert 'row.querySelector(".msg-ts")' in body, "已画过的行不重复追加"

    def test_same_day_hides_the_date(self):
        body = _TS_SRC[_TS_SRC.index("function chatTsLabel"):_TS_SRC.index("function chatTsPaint")]
        assert "toDateString() ===" in body, (
            "当天只写时分；跨天才补「月-日」，否则昨天与今天分不开"
        )

    def test_no_innerHTML_and_no_html_injection(self):
        assert "innerHTML" not in _TS_SRC

    def test_paint_is_triggered_by_the_render_hook(self):
        assert "chatTsPaint();" in _SCROLL_SRC, (
            "addMsg / addChips / 回放都会走到 chatScroll，时间在那儿统一刷"
        )


# =============================================================================
# 输入框草稿（js_chat_draft.py，V1.191）
# =============================================================================
from freeagent.web.js_chat_draft import JS_CHAT_DRAFT as _DRAFT

_DRAFT_SRC = _DRAFT


class TestChatDraft:
    """没发出去的话不许丢；发出去之后不许残留成「幽灵草稿」。"""

    def test_uses_event_delegation_not_function_wrapping(self):
        # 走查实测：buildBar 不是每次重画都再跑一遍，包它等于什么都没挂上
        # （输入框 oninput 仍是 null、localStorage 一条草稿都没有）。
        assert "buildBar = function" not in _DRAFT_SRC, (
            "不许再包 buildBar —— 它不是每次重画都跑，包了等于没挂"
        )
        assert 'document.addEventListener("input"' in _DRAFT_SRC
        assert 'e.target.id === "chatinput"' in _DRAFT_SRC

    def test_draft_is_scoped_to_the_session(self):
        assert "function chatDraftKey() { return chatKey() + \".draft\"; }" in _DRAFT_SRC, (
            "草稿跟着会话走（chatKey 是会话 key 的唯一拼法）；否则切会话就把话带错了"
        )

    def test_empty_value_removes_the_key(self):
        assert 'if (!ta.value) localStorage.removeItem(chatDraftKey());' in _DRAFT_SRC, (
            "清空输入框要真删 key，否则下次进来又冒出一条旧草稿"
        )

    def test_clear_only_when_there_is_text(self):
        assert "function chatDraftHasText()" in _DRAFT_SRC
        assert "&& chatDraftHasText()) chatDraftClear();" in _DRAFT_SRC, (
            "空回车啥也没发，不该顺手抹掉草稿"
        )
        assert 'e.key === "Enter" && !e.shiftKey' in _DRAFT_SRC, "Shift+回车是换行，不清"

    def test_restore_does_not_overwrite_typed_text(self):
        body = _DRAFT_SRC[_DRAFT_SRC.index("function chatDraftRestore"):_DRAFT_SRC.index("function chatDraftHasText")]
        assert "if (!ta || ta.value) return;" in body, (
            "输入框里已经有人打了字就不能覆盖"
        )
        assert 'new Event("input", {bubbles: true})' in body, "填回后要触发一次 input 让行高跟上"

    def test_restore_is_triggered_by_the_render_hook(self):
        assert "chatDraftRestore();" in _SCROLL_SRC, (
            "切视图回来 / 切会话会整块重画，重画之后补一次"
        )


# =============================================================================
# 长答复折叠（js_chat_fold.py，V1.191）
# =============================================================================
from freeagent.web.js_chat_fold import JS_CHAT_FOLD as _FOLD

_FOLD_SRC = _FOLD


class TestChatFold:
    """按像素高度折（不按字数），只折答复，展开是常显按钮。"""

    def test_threshold_is_pixels_not_characters(self):
        assert "var CHAT_FOLD_MAX = 260;" in _FOLD_SRC
        assert "b.scrollHeight <= CHAT_FOLD_MAX" in _FOLD_SRC, (
            "同一字数在 691 窄栏是 12 行、宽屏 6 行；按字数折会在宽屏上白折"
        )

    def test_only_bot_bubbles_fold(self):
        assert 'querySelectorAll(".msg.bot .bubble")' in _FOLD_SRC, (
            "自己说的话再长也是自己打的，不替他省屏幕"
        )

    def test_measures_once_per_row_and_is_idempotent(self):
        assert "if (b.dataset.fold) return;" in _FOLD_SRC, (
            "量过就不再量 —— 每次 chatScroll 都跑到这里"
        )
        assert 'b.classList.add("is-folded")' in _FOLD_SRC

    def test_toggle_button_is_separate_from_hover_actions(self):
        assert 'el("button", "chat-fold", "展开全文")' in _FOLD_SRC, (
            "展开常显，不藏进 hover 的 .msg-acts 里"
        )
        assert "e.stopPropagation()" in _FOLD_SRC
        assert "chatFoldToggle(b, more)" in _FOLD_SRC

    def test_css_fold_rule_exists_with_soft_edge(self):
        from freeagent.web.style_chat_fold import STYLE_CHAT_FOLD_CSS
        assert ".msg.bot .bubble.is-folded {" in STYLE_CHAT_FOLD_CSS
        assert "mask-image: linear-gradient" in STYLE_CHAT_FOLD_CSS, (
            "底部要渐隐，否则看着像文字被硬切断，人会以为丢内容"
        )
        assert "STYLE_CHAT_FOLD_CSS" in (Path(__file__).resolve().parent.parent
                                         / "src" / "freeagent" / "web" / "page.py").read_text(encoding="utf-8")

    def test_paint_is_triggered_by_the_render_hook(self):
        assert "chatFoldPaint();" in _SCROLL_SRC, (
            "排版后立刻量高度：放进 chatScroll 才拿得到真实 scrollHeight"
        )



