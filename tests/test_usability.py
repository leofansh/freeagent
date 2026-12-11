"""V1.132 易用性五件套的静态守卫。

为什么是静态断言：这些模块全是拼进单页 HTML 的 JS 字符串，没有可单测的
Python 逻辑；真正的行为靠浏览器走查。静态守卫钉住的是**接线** —— 函数有没有
进页面、按钮接的是不是它、转义有没有漏，这类改错最不容易被发现。

为什么不用子任务 / 真实浏览器跑在这里：本仓测试纪律是「时间可注入、不依赖
外部进程」；浏览器走查单独做，不进 pytest。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from freeagent.web.js_chat import JS_CHAT
from freeagent.web.js_boot import JS_BOOT
from freeagent.web.markup import PAGE_MARKUP
from freeagent.web.js_chat_search import JS_CHAT_SEARCH
from freeagent.web.js_chat_delegate import JS_CHAT_DELEGATE
from freeagent.web.js_chat_shell import JS_CHAT_SHELL
from freeagent.web.js_chat_controls import JS_CHAT_CONTROLS
from freeagent.web.js_chat_sessions import JS_CHAT_SESSIONS
from freeagent.web.js_chat_title import JS_CHAT_TITLE
from freeagent.web.js_chat_side import JS_CHAT_SIDE
from freeagent.web.js_chat_files import JS_CHAT_FILES
from freeagent.web.js_chat_projects import JS_CHAT_PROJECTS
from freeagent.web.js_chat_project_edit import JS_CHAT_PROJECT_EDIT
from freeagent.web.js_chat_intake import JS_CHAT_INTAKE
from freeagent.web.js_settings import JS_SETTINGS
from freeagent.web.js_vision import JS_VISION
from freeagent.web.js_settings_groups import JS_SETTINGS_GROUPS
from freeagent.web.js_feishu_config import JS_FEISHU_CONFIG
from freeagent.web.js_nav import JS_NAV
from freeagent.web.page import INDEX_HTML
from freeagent.web.style_chat import STYLE_CHAT_CSS
from freeagent.web.style_chat_bar import STYLE_CHAT_BAR_CSS
from freeagent.web.style_contrast import STYLE_CONTRAST_CSS
from freeagent.web.style_nav import STYLE_NAV_CSS
from freeagent.web.style_usability import STYLE_USABILITY_CSS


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


def _css_rule(source: str, selector: str) -> str:
    """取一条 CSS 规则的声明体（从选择器到配平的右大括号）。"""
    start = source.index(selector)
    end = source.index("}", start)
    return source[start:end + 1]


class TestCompactModeRemoved:
    """V1.159：简洁模式已删 —— 它在对话页没有 .wb-view 作用域，点下去毫无效果。

    工作台步骤清单自带「展开全部 N 步 / 收起」的局部开关（V1.130），
    全局 toggle 是冗余的第二真源；连同 localStorage 偏好一起拆干净。
    """

    def test_no_compact_button_or_state_in_the_page(self):
        assert "compact-btn" not in INDEX_HTML
        assert "fa_compact" not in INDEX_HTML
        assert "body.compact" not in INDEX_HTML
        assert "body.compact" not in STYLE_USABILITY_CSS
        assert not (_SRC / "web" / "js_compact.py").exists()


class TestChatSearch:
    """对话内搜索：Ctrl+F、逐条跳、高亮前还原、动态文本走 textContent。"""

    def test_functions_present(self):
        for fn in ("chatSearchOpen", "chatSearchClear", "chatSearchRun",
                   "chatSearchMark", "chatSearchStep", "chatSearchClose"):
            assert f"function {fn}(" in JS_CHAT_SEARCH, f"缺 {fn}"

    def test_ctrl_f_scoped_to_chat(self):
        assert 'addEventListener("keydown"' in JS_CHAT_SEARCH
        assert 'view !== "chat"' in JS_CHAT_SEARCH
        assert "e.preventDefault()" in JS_CHAT_SEARCH

    def test_highlight_restores_original(self):
        clear = _body(JS_CHAT_SEARCH, "chatSearchClear")
        assert "b.dataset.faOrig" in clear
        assert "delete b.dataset.faOrig" in clear
        run = _body(JS_CHAT_SEARCH, "chatSearchRun")
        assert "chatSearchClear()" in run, "搜索前必须还原上次高亮，否则 mark 嵌套"
        assert 'b.dataset.faOrig = raw' in run

    def test_dynamic_text_not_innerhtml(self):
        run = _body(JS_CHAT_SEARCH, "chatSearchRun")
        assert "m.textContent = raw.slice" in run
        assert "innerHTML" not in run, "命中词来自人的输入，不能进 innerHTML"

    def test_delegate_from_chat_is_a_confirmed_explicit_action(self):
        """V1.152 起派活先给人看一眼；V1.183 换成自建卡（要放隐私勾选）。"""
        fn = _body(JS_CHAT_DELEGATE, "chatDelegate")
        assert "chatConfirmCard" in fn, "确认卡是派活的前置，不许绕过"
        assert "window.confirm" not in fn, "原生 confirm 放不下勾选框"
        assert '"/api/agent/state"' in fn and '"/api/agent/start"' in fn
        assert "force: true" in fn, "人点了交给它就是显式推翻规则"
        card = _body(JS_CHAT_DELEGATE, "chatConfirmCard")
        assert "档位" in card and "目录" in card
        assert "chat-confirm-inject" in card, "隐私勾选就在这张卡上"
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        # V1.180：菜单里那个更弱的旧入口已收；派活只有输入栏一枚按钮。
        assert "交给它执行" not in tools
        assert "V1.180" in tools

    def test_search_lives_in_the_chat_tools_menu(self):
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        assert "chatSearchOpen" in tools, "搜索必须接上搜索面板"
        assert "查找对话内容" in tools
        bar = _body(JS_CHAT, "buildBar")
        assert "搜索" not in bar, "搜索不再是输入栏上的独立按钮"

    def test_close_listeners_read_live_dom_not_captured_nodes(self):
        """V1.160 补记：关闭监听只绑一次，回调里必须现查 DOM。

        renderChatShell 每次重建 .chat，闭包捕获的 menu/btn 重绘后已不在文档里，
        Esc / 点外关闭会永久失效（V1.142 文件清单同一类坑）。静态守卫钉住
        「回调里现查 #chat-tool-menu / #chat-more-btn」，防以后改回捕获旧节点。
        """
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        bound = tools[tools.index("if (!chatToolsBound)"):]
        # 两个关闭回调各自现查当前 DOM，不直接用外层的 menu / btn。
        assert bound.count('const m = $("#chat-tool-menu"), mb = $("#chat-more-btn")') == 2
        assert bound.count("if (m) m.hidden = true") == 2
        assert bound.count('if (mb) mb.setAttribute("aria-expanded", "false")') == 2
        # 回调里不许直接改外层捕获的 menu / btn。
        keydown = bound[bound.index('"keydown"'):]
        assert "menu.hidden" not in keydown and "btn.setAttribute" not in keydown

    def test_scripts_assembled_in_order(self):
        assert JS_CHAT_SEARCH in INDEX_HTML
        # 搜索依赖 chat 建立的 #chatlog / .msg .bubble 结构，必须排在 chat 之后。
        assert INDEX_HTML.index(JS_CHAT) < INDEX_HTML.index(JS_CHAT_SEARCH)


class TestChatToolsInHeader:
    """V1.178：「···」从 .chat 右上角挪进页头槽位。

    多选工具条与顶部横幅都占 .chat 顶部，绝对定位的「···」会被挤到边缘、
    看着像工具条的最后一个按钮。页头是稳定的工具位，和「刷新」同组，
    只随视图显隐，不再与正文争位置。纯接线守卫，行为靠浏览器走查。
    """

    def test_slot_sits_in_nav_next_to_refresh(self):
        assert 'id="chat-tools-slot"' in PAGE_MARKUP
        nav = PAGE_MARKUP[PAGE_MARKUP.index("<nav id=\"nav\""):PAGE_MARKUP.index("</nav>")]
        assert nav.index("chat-tools-slot") < nav.index('id="refresh"')
        assert "spacer" in nav

    def test_mount_uses_slot_not_chat_anchor(self):
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        assert 'const slot = $("#chat-tools-slot")' in tools
        assert "slot.appendChild(box)" in tools
        assert 'document.querySelector(".chat")' not in tools, "旧锚点已移除"
        assert 'chat.appendChild(box)' not in tools

    def test_visible_only_on_chat_view(self):
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        assert 'box.hidden = typeof view !== "undefined" && view !== "chat"' in tools
        load = _body(JS_BOOT, "load")
        # 一行同时管显隐：重进对话页时 view === "chat" 自然放开，
        # 不需要第二段冗余的 ct.hidden = false（那行还把 js_boot 顶破 250 行）。
        assert 'chatTools.hidden = view !== "chat"' in load
        assert "ct.hidden = false" not in load, "显隐只靠一处，不留第二真源"

    def test_old_floating_placement_is_gone(self):
        css = _css_rule(STYLE_CHAT_CSS, ".chat-tools")
        assert "position: absolute" not in css
        assert "top: 0" not in css and "right: 0" not in css
        assert "position: relative" in css and "display: inline-flex" in css
        menu = _css_rule(STYLE_CHAT_CSS, ".chat-tool-menu")
        assert "top: calc(100% + 8px)" in menu, "浮层改从页头向下弹"
        assert "right: 0" in menu


class TestChatSide:
    """V1.179：对话右栏借工作台的三块只读事实，不借动作控件。

    工作台是授权卡 / 停止 / 步骤 / 账的唯一真源；对话页再摆一份动作就是
    第二个真源，且要接审批链。这里只钉「摆什么、从哪读、读不到怎么说」。
    """

    def test_module_assembled_and_local_paint_removed(self):
        assert JS_CHAT_SIDE in INDEX_HTML
        assert INDEX_HTML.index(JS_CHAT_SHELL) < INDEX_HTML.index(JS_CHAT_SIDE)
        assert INDEX_HTML.index(JS_CHAT_SIDE) < INDEX_HTML.index(JS_BOOT)
        assert "function chatSidePaint(" in JS_CHAT_SIDE
        # 本地那份读的是不存在的 turn.touched_files，删掉才不留第二真源。
        assert "function chatSidePaint(" not in JS_CHAT_SHELL
        assert "touched_files" not in JS_CHAT_SIDE
        # 三处调用点（挂载 / 切项目 / 轮询）不变。
        assert JS_CHAT_SHELL.count("chatSidePaint()") == 3

    def test_reads_state_not_new_endpoints(self):
        side = _body(JS_CHAT_SIDE, "chatSidePaint")
        for key in ('st.engine', 'st.usage', 'st.ledger', 'turn.files', 'turn.commands'):
            assert key in side
        assert '"/api/agent/state"' in side
        assert '"/api/agent/stop"' not in JS_CHAT_SIDE
        assert '"/api/agent/decide"' not in JS_CHAT_SIDE
        # 定位（V1.185）：右栏自己调那一个受控端点 —— 工作台整页要下线，
        # 不能再靠 wbReveal 转发。端点仍然只有一个，不是第二套实现。
        assert '"/api/agent/reveal"' in JS_CHAT_SIDE
        assert JS_CHAT_SIDE.count('"/api/agent/reveal"') == 1

    def test_locate_calls_reveal_endpoint_not_a_borrowed_helper(self):
        row = _body(JS_CHAT_SIDE, "chatSideLocateRow")
        reveal = _body(JS_CHAT_SIDE, "chatSideReveal")
        # 不许再留一根指向已删函数的手：工作台删了 wbReveal 就没人接。
        assert 'typeof wbReveal === "function"' not in reveal
        assert "wbReveal(" not in reveal
        assert '"/api/agent/reveal"' in reveal and "JSON.stringify({ path: path })" in reveal
        assert "loc.dataset.path = path" in row, "路径放 dataset，不进 innerHTML"
        assert "esc(path)" in row and 'el("div", "chat-side-file", path)' not in row

    def test_ledger_three_states_words(self):
        # V1.185：工作台整页下线，三态文案只剩这一份 —— 不再与它逐字比对，
        # 但仍要逐句钉住：这是读不到改动账时人唯一能看到的解释。
        side = _body(JS_CHAT_SIDE, "chatSideLedger")
        for phrase in ("别把「没记录」当成「没改」。", "这不等于没做事。", "至少这么多"):
            assert phrase in side, f"账三态文案丢了：{phrase}"
        assert "state === \"unreadable\"" in side and "state === \"none\"" in side
        assert "diff" not in side.lower(), "账只有路径+次数，不编逐行差异"

    def test_engine_line_hides_internal_details_and_token_three_states(self):
        eng = _body(JS_CHAT_SIDE, "chatSideEngine")
        assert 'el("div", "chat-side-lbl", "引擎")' in eng
        assert '"状态："' in eng and "esc(eng.status" in eng
        assert 'u.state === "ok"' in eng and "Token 输入 " in eng
        assert "Token 读不到：" in eng and "esc(u.reason" in eng
        for detail in ("pid", "session_id", "eng.directory"):
            assert detail not in eng, "V1.136：底座内部细节不摆前台"

    def test_two_change_labels_are_separate_and_repaint_clears(self):
        side = _body(JS_CHAT_SIDE, "chatSidePaint")
        first = 'el("div", "chat-side-lbl", "产物（本轮）")'
        second = 'el("div", "chat-side-lbl", "变更（本会话）")'
        assert first in side and second in side
        assert side.index(first) < side.index(second), "两个口径按这个顺序上屏"
        assert 'box.textContent = ""' in side, "切视图 / 重入不能重复堆右栏"

    def test_answer_carries_its_own_label_and_not_ledger_look(self):
        """V1.184：答复正文原先紧跟账卡、同底同边，被读成「变更」的第二条。

        真机截图里那段英文答复就长在「变更（本会话）」下面，中间没有任何分隔。
        钉住两件事：它前面有自己那行标签；它不再是灰卡（白底 + 左侧 accent）。
        """
        side = _body(JS_CHAT_SIDE, "chatSidePaint")
        label = 'el("div", "chat-side-lbl", "引擎的回答")'
        pre = 'el("pre", "chat-side-answer")'
        assert label in side and pre in side
        assert side.index("if (turn.text)") < side.index(label) < side.index(pre)
        rule = _css_rule(STYLE_CHAT_CSS, ".chat-side-answer")
        assert "border-left: 3px solid var(--accent)" in rule
        assert "background: var(--card)" in rule, "白底才与账卡分开"

    def test_css_is_chat_scoped(self):
        rule = _css_rule(STYLE_CHAT_CSS, ".chat-side-row")
        assert "display: flex" in rule and "gap:" in rule
        assert ".chat-locate" in STYLE_CHAT_CSS
        assert ".wb-locate {" not in STYLE_CHAT_CSS, "工作台规则限 .wb-view，搬来不会生效"


class TestChatShell:
    """对话页三栏外壳（V1.159）：中栏为主，两侧默认收起、按需从「…」打开。"""

    def test_shell_wraps_center_and_is_wired(self):
        shell = _body(JS_CHAT_SHELL, "chatShellMount")
        assert 'el("div", "chat-shell")' in shell
        assert "chat-rail" in shell and "chat-side" in shell
        assert "chatRailPaint()" in shell and "chatSidePaint()" in shell
        bar = _body(JS_CHAT, "renderChatShell")
        assert "chatShellMount()" in bar

    def test_panels_use_read_only_endpoints(self):
        rail = _body(JS_CHAT_SHELL, "chatRailPaint")
        side = _body(JS_CHAT_SIDE, "chatSidePaint")
        assert '"/api/agent/projects"' in rail and '"/api/agent/project_select"' in rail
        assert '"/api/agent/state"' in side

    def test_bar_has_project_model_mode_selectors(self):
        # V1.184：控件搬到 js_chat_controls（shell 贴 250 行上限），并加工作模式一档。
        fn = _body(JS_CHAT_CONTROLS, "chatBarControls")
        # 项目是按钮（豆包式面板挂载点），其余四个仍是原生 select。
        for sel in ("chat-ctrl-project", "chat-ctrl-agent", "chat-ctrl-model",
                    "chat-ctrl-mode", "chat-ctrl-variant"):
            assert f'"{sel}"' in fn
        assert 'el("button", "chat-ctrl chat-proj-btn")' in fn
        assert "chatProjMount(proj" in fn, "项目选择器交给面板模块挂载"
        assert '"/api/agent/prefs_save"' in fn and '"/api/oc/options"' in fn
        shell = _body(JS_CHAT_SHELL, "chatShellMount")
        assert "chatBarControls()" in shell

    def test_model_selector_starts_with_engine_default(self):
        """V1.184：没保存过模型时不许让浏览器默认选中某一项。

        真机现场：输入栏写着「Hy4 flash Free」，`/api/agent/start` 收到的
        model 却是空串（workbench_turns 的 model 列历来都是空），引擎按自己的
        默认跑成了 Big Pickle —— 显示值与实际值不同源就是骗人。
        现在显示值来自选择文件（``selNow``），空就是空。
        """
        assert '[["", "引擎默认（不指定）"]].concat(' in JS_CHAT_CONTROLS
        assert 'fill(model, modelOpts, selNow.model || "")' in JS_CHAT_CONTROLS
        assert "fill(model, (oc.model" not in JS_CHAT_CONTROLS, "别退回让浏览器选第一项"

    def test_bar_order_puts_variant_next_to_model(self):
        """V1.164 / V1.184：都插在箭头前，声明顺序即显示顺序。

        顺序为 项目 / 工作模式 / 模型 / 推理档 / 授权档 —— 工作模式紧跟项目
        （它决定「用哪个 agent 身份跑」，比模型更靠前）。
        """
        fn = _body(JS_CHAT_CONTROLS, "chatBarControls")
        markers = ('const proj = el(', 'const agent = mk("chat-ctrl-agent"',
                   'const model = mk("chat-ctrl-model"',
                   'const variant = mk("chat-ctrl-variant"',
                   'const mode = mk("chat-ctrl-mode"')
        order = [fn.index(m) for m in markers]
        assert order == sorted(order), "显示顺序须为 项目 / 工作模式 / 模型 / 推理档 / 授权档"

    def test_variant_selector_cascades_and_has_no_fake_choice(self):
        """V1.163 / V1.184：推理档常驻，但无可用档位时置灰、不造假选择；换模型清档。

        换模型写 selection（后端 ``clear_from`` 负责清下游档位），随后重拉档位重填。
        """
        fn = _body(JS_CHAT_CONTROLS, "chatBarControls")
        # 选项依附 oc.variant 段；空值项恒在，靠是否有非空档决定是否禁用。
        assert "oc.variant && oc.variant.options" in fn
        assert "usableVariants = variantOpts.filter((o) => o.value)" in fn
        assert "variant.disabled = usableVariants.length === 0" in fn
        assert '"当前模型没有可选推理档"' in fn
        # 重填前清空，换模型重列不堆积旧档位。
        assert "sel.textContent = \"\"" in fn
        # 换模型：写选择文件（服务端 clear_from 清档），并重拉该模型档位重填。
        assert 'await saveSel("model", model.value)' in fn
        assert "const fresh = await api(\"/api/oc/options\")" in fn
        assert 'variant.onchange = () => saveSel("variant", variant.value)' in fn
        assert '"/api/oc/selection"' in fn, "三档走选择文件这一个写入口"

    def test_panels_start_hidden_and_toggle_has_one_source(self):
        """V1.159：第一眼只有对话；栏内按钮与「…」菜单共用同一开合函数。"""
        shell = _body(JS_CHAT_SHELL, "chatShellMount")
        assert "left.hidden = true" in shell and "right.hidden = true" in shell
        toggle = _body(JS_CHAT_SHELL, "chatPanelToggle")
        assert "panel.hidden = !open" in toggle
        assert 'chatPanelToggle("rail", false)' in shell
        assert 'chatPanelToggle("side", false)' in shell
        assert "left.hidden = !" not in shell and "right.hidden = !" not in shell

    def test_chat_tools_menu_can_open_both_panels(self):
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        assert 'chatPanelToggle("rail")' in tools and 'chatPanelToggle("side")' in tools
        assert "打开工作区" in tools and "打开产物" in tools
        # 菜单文案每次打开都按当前状态刷新，不能写着"打开"点了却关掉。
        assert "railItem.textContent = rail.hidden" in tools
        assert "sideItem.textContent = side.hidden" in tools

    def test_shell_fills_the_window(self):
        """撑满靠 CSS :has，不靠 JS 切视图；不支持时静默保持旧宽度。"""
        assert ".wrap:has(.chat-shell)" in STYLE_CHAT_CSS
        assert "max-width: none" in STYLE_CHAT_CSS
        # 面板按钮是栏内标题，不再用虚线 ghost 当占位符。
        assert ".chat-panel-close" in STYLE_CHAT_CSS

    def test_narrow_window_opens_one_panel_at_a_time(self):
        """V1.160：窄屏开一侧自动收另一侧，阈值按视口宽算、不记"后开哪个"。"""
        assert "const CHAT_NARROW = 1000" in JS_CHAT_SHELL
        toggle = _body(JS_CHAT_SHELL, "chatPanelToggle")
        assert "window.innerWidth < CHAT_NARROW" in toggle
        assert "if (open &&" in toggle, "只在打开时互斥，关闭不影响另一侧"
        assert "other.hidden = true" in toggle
        assert 'which === "rail" ? $("#chat-side") : $("#chat-rail")' in toggle

    def test_center_can_shrink_without_overflow(self):
        """V1.160：min-width:0 是 flex 子项不撑破视口的根因修复。"""
        assert ".chat-shell > .chat" in STYLE_CHAT_CSS
        assert "min-width: 0" in STYLE_CHAT_CSS

    def test_paint_clears_data_area_not_toggle_buttons(self):
        """V1.170：paint 前清空数据区容器，不连收起按钮一起清。"""
        shell = JS_CHAT_SHELL
        mount = _body(shell, "chatShellMount")
        assert "chat-rail-body" in mount
        assert "chat-side-body" in mount
        assert "left.appendChild(railBody)" in mount
        assert "right.appendChild(sideBody)" in mount
        for fn, box_id in (("chatRailPaint", "#chat-rail-body"),
                           ("chatSidePaint", "#chat-side-body")):
            # V1.179：右栏渲染拆到独立模块，调用点仍在 shell 上、函数体在 side 里。
            body = _body(JS_CHAT_SIDE if fn == "chatSidePaint" else shell, fn)
            assert f'$("{box_id}")' in body
            clear = body.index('box.textContent = "";')
            assert clear < body.index("appendChild")


class TestChatProjects:
    """V1.165：对话页豆包式项目面板——选项目 + 创建项目，共用同一写入口。"""

    def test_module_is_assembled(self):
        # 拼进页面的是 JS 源码内容，不是 Python 变量名。
        assert "function chatProjMount(" in INDEX_HTML, "模块须拼进页面才生效"

    def test_panel_has_two_entries_and_search(self):
        # V1.167 简化：只剩「不使用项目」+「选择本地文件夹」两条入口，
        # 删掉「＋创建新项目」表单路径（最终都走 project_save）。
        assert '"📁 选择本地文件夹"' in JS_CHAT_PROJECTS
        assert '"不使用项目"' in JS_CHAT_PROJECTS
        assert '"＋ 创建新项目"' not in JS_CHAT_PROJECTS, "表单路径已删"
        assert 'id = "chat-proj-filter"' in JS_CHAT_PROJECTS, "有搜索框"

    def test_reuses_same_endpoints_not_a_second_write_path(self):
        assert '"/api/agent/project_select"' in JS_CHAT_PROJECTS
        assert '"/api/agent/project_save"' in JS_CHAT_PROJECTS
        assert '"/api/agent/dirs?path="' in JS_CHAT_PROJECTS, "目录浏览复用既有端点"

    def test_close_listeners_read_live_dom(self):
        """V1.160 教训：重绘后节点不在文档里，回调不能捕获旧节点。"""
        bind = _body(JS_CHAT_PROJECTS, "chatProjBindClose")
        assert 'const p = $("#chat-proj-panel")' in bind
        assert "chatProjBound" in bind, "监听只绑一次"

    def test_dynamic_text_is_escaped(self):
        assert "esc(it.name" in JS_CHAT_PROJECTS
        assert "esc(it.directory" in JS_CHAT_PROJECTS
        assert "esc(data.path" in JS_CHAT_PROJECTS
        assert "esc(name)" in JS_CHAT_PROJECTS

    def test_dir_browser_has_quick_places_and_drives(self):
        """V1.168：跨盘纯点击——后端早返回 places/drives，轻量面板也须画。"""
        fn = _body(JS_CHAT_PROJECTS, "chatProjDirsLoad")
        assert "data.places" in fn, "画快捷位置"
        assert "data.drives" in fn, "画盘符（跨盘痛点的根因）"
        assert fn.count("chatProjDirsLoad(pl.path)") == 1, "快捷位置点下去仍走同一校验"
        assert fn.count("chatProjDirsLoad(d)") == 1, "盘符点下去仍走同一校验"
        assert "esc(pl.label" in fn and "esc(d)" in fn, "动态文本仍转义"

    def test_panel_inner_clicks_do_not_bubble_to_close_listener(self):
        """点目录 chip/行会重绘 area 把 e.target 移出 DOM，冒泡到 document 的
        关闭监听里 wrap.contains(e.target) 就成 false → 面板被误关（真实鼠标点击才暴露）。
        故面板内点击统一拦在 panel 层，不冒泡到 document。"""
        mount = _body(JS_CHAT_PROJECTS, "chatProjMount")
        assert 'panel.addEventListener("click"' in mount, "面板内点击拦在 panel 层"
        assert "ev.stopPropagation()" in mount, "不冒泡到 document 关闭监听"


class TestChatIntake:
    """V1.171：对话页「派活」按钮 —— 显式入口，确认闸门不绕过。"""

    def test_module_is_assembled(self):
        assert "function chatIntakeMount(" in INDEX_HTML

    def test_dispatch_button_is_wired_in_toolbar(self):
        # V1.184：按钮随控件一起搬进 js_chat_controls。
        controls = JS_CHAT_CONTROLS
        assert "chat-ctrl-dispatch" in controls
        assert "派活" in controls
        assert "chatIntakeMount(dispatch)" in controls

    def test_dispatch_has_one_entry_point(self):
        """V1.180：菜单里那个不认项目的旧入口已删，派活只有输入栏一枚按钮。"""
        tools = _body(JS_CHAT_SEARCH, "chatToolsMount")
        assert "交给它执行" not in tools
        assert "chatDelegate" not in tools, "菜单不许再挂一个跳过认项目的派活入口"
        assert "chatIntakeMount(dispatch)" in JS_CHAT_CONTROLS
        # 按钮就在输入栏这一行（V1.185 删工作台后，这是唯一的派活入口）。
        assert '"派活"' in JS_CHAT_CONTROLS or "'派活'" in JS_CHAT_CONTROLS

    def test_reuses_existing_endpoints_not_a_second_write_path(self):
        src = JS_CHAT_INTAKE
        assert 'post("/api/agent/intake"' in src
        assert 'api("/api/agent/projects")' in src
        assert 'post("/api/agent/prefs_save"' in src

    def test_progress_query_no_longer_blocked_and_confirm_gate_untouched(self):
        src = JS_CHAT_INTAKE
        # V1.173：点派活 = 明确派遣意图，含进度词也照派——不再拦。
        assert "CHAT_INTAKE_PROGRESS" not in src
        assert "这是查进度" not in src
        assert "V1.173" in src
        # 判非委派也照派：chatDelegate 出现 2 次（apply 里 + else 里）。
        assert src.count("await chatDelegate();") == 2
        # 确认闸门仍交 chatDelegate —— 本模块不复制 确认弹窗 / 不直接 post start。
        assert "window.confirm" not in src
        assert 'post("/api/agent/start"' not in src

    def test_carry_survives_redraw(self):
        # 追问上下文留模块级（V1.142 教训：跟着 DOM 走会点一下就没了）。
        assert "let chatIntakeCarry = null;" in JS_CHAT_INTAKE
        assert "chatIntakeCarry = res.carry" in JS_CHAT_INTAKE

    def test_dispatch_sits_last_before_arrow(self):
        """V1.172 人性布局：派活是动作、紧挨发送箭头，排在全部配置下拉之后。"""
        fn = _body(JS_CHAT_CONTROLS, "chatBarControls")
        mode = fn.index('const mode = mk("chat-ctrl-mode"')
        dispatch = fn.index("const dispatch = el(")
        insert = fn.index("tools.insertBefore(dispatch, arrow)")
        assert mode < dispatch < insert, "派活须在授权档之后创建、并插在发送箭头前"


class TestChatStaysOnDispatch:
    """V1.175：派活后留对话页，右栏接住进度 / 答复 / 改动，不跳工作台。"""

    def test_delegate_no_longer_jumps_to_workbench(self):
        fn = _body(JS_CHAT_DELEGATE, "chatDelegate")
        assert 'load("workbench")' not in fn
        assert 'chatPanelToggle("side", true)' in fn
        assert "chatSidePaint()" in fn

    def test_side_panel_shows_answer_commands_and_polls(self):
        fn = _body(JS_CHAT_SIDE, "chatSidePaint")
        assert "turn.text" in fn and "chat-side-answer" in fn
        assert "turn.commands" in fn and "chat-side-lbl" in fn
        assert 'turn.status === "running"' in fn
        assert "chatSideArm()" in fn
        arm = _body(JS_CHAT_SHELL, "chatSideArm")
        assert "setInterval" in arm and 'indexOf(st.turn.status) < 0' in arm
        assert "clearInterval(chatSideTimer)" in arm

    def test_ask_card_is_a_signpost_not_a_fake_button(self):
        fn = _body(JS_CHAT_SIDE, "chatSidePaint")
        assert "turn.ask" in fn and "chat-side-ask" in fn
        # V1.184 起授权入口只有对话页等待条；V1.185 删工作台后不许再指回委派总览。
        assert "等待条" in fn
        assert "委派总览" not in fn
        # 授权闸门没搬：右栏不直接 post decide / 不放允许拒绝按钮。
        assert "/api/agent/decide" not in fn


class TestButtonHierarchy:
    """按钮层级（V1.148）：主动作 / 工具 / 开关三种角色，样式必须成套。"""

    def test_chat_bar_has_send_arrow_and_paste(self):
        """V1.150：左 + 右 ↑（OpenCode 骨架）；回车仍是主路径，图片可直接粘。

        V1.187：↑ 改**描边**（``btn send-arrow``），实心主色只留给「派活」——
        两个实心绿按钮并排时人分不清主次（豆包 / WorkBuddy 的输入栏只有一个实心动作）。
        """
        bar = _body(JS_CHAT, "buildBar")
        assert 'el("button", "btn send-arrow", "↑")' in bar
        assert 'el("button", "btn primary send-arrow"' not in bar, "实心留给派活，箭头别再抢"
        assert "chatsend" in bar and "sendChat()" in bar
        assert "ta.onpaste" in bar and 'it.type.indexOf("image/")' in bar
        assert "doVision(blob)" in bar, "粘贴的图片走同一条识别链路"
        assert 'e.key === "Enter" && !e.shiftKey' in bar

    def test_attachment_is_plus_and_bar_has_no_tool_buttons(self):
        bar = _body(JS_CHAT, "buildBar")
        for tool in ("搜索", "清空", "多选删除"):
            assert f'el("button", "btn ghost", "{tool}")' not in bar, (
                f"{tool} 已收进右上角 … 菜单，不该占输入栏"
            )
        assert 'vbar.id = "visionbar"' in bar, "附件入口要挂在输入框左侧"

    def test_nav_uses_the_same_button_language(self):
        assert 'class="btn ghost">刷新' in PAGE_MARKUP

    def test_ghost_css_is_global(self):
        assert ".btn.ghost {" in STYLE_NAV_CSS, "ghost 不能只认 nav，要跨区域一致"

    def test_ghost_button_is_solid_not_dashed(self):
        """V1.162：虚线像没填完的占位符；次级按钮改实线 + 字色提一档。"""
        ghost = _css_rule(STYLE_NAV_CSS, ".btn.ghost {")
        assert "dashed" not in ghost, "虚线像占位符，已改实线"
        assert "color: var(--ink-2)" in ghost, "字色从 ink-3 提到 ink-2"
        assert "border-style" not in ghost, "button 默认即实线，不必再声明 border-style"


class TestContrastCSS:
    """V1.162：正文里真正要读的弱文本从 ink-3 提一档到 ink-2。"""

    def test_contrast_module_is_assembled(self):
        assert STYLE_CONTRAST_CSS in INDEX_HTML

    def test_readable_text_lifted_without_touching_global_token(self):
        assert "color: var(--ink-2)" in STYLE_CONTRAST_CSS
        for sel in (".meta", ".empty", ".disclaimer", ".acts .lbl",
                    ".section-label", "dt"):
            assert sel in STYLE_CONTRAST_CSS, f"{sel} 是正文要读的文本，应提一档"
        # 不全局改 --ink-3：那会抹平层级（导航分组 / 米黄警示仍用它）。
        assert "--ink-3:" not in STYLE_CONTRAST_CSS

    def test_contrast_comes_after_base_style(self):
        # 靠拼装顺序覆盖 style.py 里的 ink-3 规则（style.py 已满 250 行不能加）。
        from freeagent.web.style import STYLE_CSS
        assert INDEX_HTML.index(STYLE_CSS) < INDEX_HTML.index(STYLE_CONTRAST_CSS)

    def test_attachment_plus_replaces_the_lone_vision_pill(self):
        load = _body(JS_VISION, "loadVisionBar")
        assert 'el("button", "btn ghost attach", "+")' in load
        assert "attach-menu" in load and "attach-image" in load
        assert 'el("button", "chip", "📷 拍照识物")' not in load, "独立的拍照胶囊已收进 + 菜单"
        assert "visionOutsideBound" in load, "点外面/esc 关闭的监听只绑一次"
        # V1.150/151：快捷键与分组入口都必须是真能用的，不摆没有的能力。
        assert "Ctrl+U" in load and 'e.key.toLowerCase() === "u"' in load
        assert "attach-paste" in load and "Ctrl+V" in load
        for view in ("roles", "services", "feishu"):
            assert f'"{view}"' in load, f"+ 菜单要能直达 {view}"


class TestSettingsGroups:
    """设置分组成折叠清单：一组一行（组名 + 现值 + ›），点开才见控件（V1.195）。

    原来这里钉的是「三个 section-label 标题按顺序挂进 form.set」。用户要求
    「把所有设置放在一起」之后形状变了：标题变成一整行 summary，右侧带现值。
    约束的实质（字段吃 form.set 的样式）没变，所以改口径而不是删守卫。
    """

    def test_group_summary_carries_title_value_and_chevron(self):
        body = _body(JS_SETTINGS_GROUPS, "settingsGroup")
        assert 'el("details", "setg")' in body
        for cls in ("setg-t", "setg-v", "setg-x"):
            assert f'"{cls}"' in body, "一行的三件套：组名 / 现值 / ›"
        # summary 也要转义：组名与现值都可能带用户数据（模型名、路径）。
        assert "esc(title)" in body and "esc(value" in body
        # 现值要能后填（通道组等 /api/feishu/config 回来才填），所以单独留一个入口。
        assert "function settingsSetValue" in JS_SETTINGS_GROUPS

    def test_five_groups_in_order(self):
        # 前四个有控件、挂进 form.set；后两个只读、挂 root（里面没有可提交的字段）。
        g = JS_SETTINGS
        positions = [g.index(f'settingsGroup("{x}"') for x in ("模型与引擎", "运行与排序")]
        assert positions == sorted(positions), "可改的前两组顺序错乱"
        assert "f.appendChild(settingsGroup(" in g
        # 通道组与委派组各自异步取数，名字不在这里写死 ——
        # 它们要等各自接口回来才知道现值，所以自己管自己。
        assert "f.appendChild(settingsChannelGroup())" in g
        assert "f.appendChild(delegateProjectsGroup())" in g
        assert g.index("f.appendChild(settingsChannelGroup())") < \
            g.index("f.appendChild(delegateProjectsGroup())")
        assert "root.appendChild(settingsDataGroup(d))" in g, (
            "只读两组必须在表单之外 —— 混进 form.set 会让「保存」看起来能保存「配置文件在哪」"
        )
        assert "root.appendChild(settingsAboutGroup(d))" in g
        assert 'settingsGroup("数据与备份"' in JS_SETTINGS_GROUPS
        assert 'settingsGroup("关于与位置"' in JS_SETTINGS_GROUPS

    def test_delegate_whitelist_lives_in_settings(self):
        """委派白名单是三端共用的准入边界，写入口只在设置页（V1.253）。

        反守卫：飞书通道页不许再挂这块面板 —— 挂在状态页会被当成飞书专属
        配置，也和该页「只读状态与日志」的定位冲突。
        """
        from freeagent.web.js_feishu import JS_FEISHU

        assert "delegateProjectsGroup()" in JS_SETTINGS
        assert "/api/delegate/projects" not in JS_FEISHU, (
            "飞书通道页不该再拉委派白名单接口"
        )
        assert "delegateProjectsView" not in JS_FEISHU, (
            "飞书通道页不该再挂委派白名单面板"
        )

    def test_channel_group_has_one_write_entry(self):
        """凭据只许有一个写入口：设置页的通道组。

        反守卫：飞书通道页别再调 `feishuConfigForm` —— 两个页面都能改同一份
        凭据，就是两个写入口（V1.183 才刚把工作台那排控件收掉）。
        """
        from freeagent.web.js_feishu import JS_FEISHU

        assert "function settingsChannelGroup" in JS_FEISHU_CONFIG
        assert "feishuConfigForm" in JS_FEISHU_CONFIG
        assert "settingsChannelGroup()" in JS_SETTINGS
        assert "feishuConfigForm(" not in JS_FEISHU, (
            "飞书通道页不该再有配置表单 —— 写入口只在设置页的通道组"
        )
        # 走查能看出「去哪改」：通道页要指路，否则人会以为配置丢了。
        assert "设置" in JS_FEISHU

    def test_script_assembled_before_settings(self):
        assert JS_SETTINGS_GROUPS in INDEX_HTML
        assert INDEX_HTML.index(JS_SETTINGS_GROUPS) < INDEX_HTML.index(JS_SETTINGS)

    def test_script_assembled_before_settings(self):
        assert JS_SETTINGS_GROUPS in INDEX_HTML
        assert INDEX_HTML.index(JS_SETTINGS_GROUPS) < INDEX_HTML.index(JS_SETTINGS)



_SRC = Path(__file__).resolve().parent.parent / "src" / "freeagent"


def _js_clean(name: str) -> str:
    """取 JS 模块的上屏串并剥掉注释 —— 注释里的品牌名按决策保留。"""
    raw = (_SRC / "web" / name).read_text(encoding="utf-8")
    body = raw.split('r"""', 1)[1].rsplit('"""', 1)[0]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"(?<!:)//[^\n]*", "", body)
    return body


def _py_strings(rel: str) -> str:
    """取 Python 模块的字符串字面量 —— 不含注释，只含可能上屏的文案。"""
    tree = ast.parse((_SRC / rel).read_text(encoding="utf-8"))
    return "\n".join(
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    )


class TestEngineNotHighlighted:
    """V1.136：底座不突出显示 —— 用户可见文案不点名引擎品牌，顶栏不摆内部细节。

    注释 / 故障排查文档 / CLI 命令表 / 执行器事实名里的品牌名按决策保留，
    所以这里只扫 JS 上屏串（剥注释）与 Python 字符串字面量（不含注释），
    逐模块钉死旧文案不再出现、新中性文案在位。
    """

    #: (JS 模块, 必须消失的旧串, 必须出现的新串)
    _JS_CASES = (
        ("js_delegate_projects.py", ("读不到 OpenCode", "OpenCode 里还没有",
                                      "OpenCode 注册表", "白名单（OpenCode"),
         ("读不到后台引擎", "后台引擎的项目注册表")),
        ("js_settings_curated.py", ("改 OpenCode 的配置", "OpenCode Desktop",
                                    "配置要靠 OpenCode 桌面端"),
         ("配凭据请在引擎的桌面端里做",)),
        ("js_delegate_projects.py", ("tools\\run_feishu.bat",
                                     "python -m freeagent.delegate"),
         ("「后台服务」里重启桥接与执行器",)),
    )

    #: (相对 src/freeagent 的路径, 必须消失的旧串, 必须出现的新串)
    _PY_CASES = (
        ("web/endpoints_oc_selection.py", ("或 OpenCode 已更新",), ("或后台引擎已更新",)),
        ("web/endpoints_oc_selection_write.py", ("或 OpenCode 不再提供",), ("或后台引擎不再提供",)),
        ("web/endpoints_delegate_action.py", ("opencode 继续干活",), ("它继续干活",)),
        ("services/oc_discovery.py", ("OpenCode 没起来", "查不到 OpenCode 的工作模式列表",
                                      "先在 OpenCode 里登录", "OpenCode 的 /provider"),
         ("后台引擎没起来",)),
        ("services/capability.py", ("让 opencode 改", "交给 opencode 做", "让 opencode 看看"),
         ("让它改", "交给引擎做")),
        ("services/svcs.py", ("交给 opencode；执行期逐次授权",), ("交给后台引擎",)),
        # V1.207：「交给它改代码」那句原在 `_menu_help_text()` 里（那屏「照着发」
        # 的命令已整段删除），现在中性文案的落点是能力卡与入口卡上的「让它改代码」。
        ("feishu/bridge.py", ("让 opencode 改代码", "opencode 继续干活", "交给 opencode 改代码"),
         ("让它改代码",)),
        ("feishu/sender.py", ("被 opencode 判成复杂任务",), ("被判成复杂任务",)),
        ("delegate.py", ("或 OpenCode 已更新。请到「编程」页签",),
         ("或后台引擎已更新", "请到「委派总览」页")),
        ("services/engine_errors.py", ("在「编程」页签",), ("在「委派总览」页",)),
    )

    def test_js_onscreen_text_has_no_engine_brand(self):
        for name, gone, kept in self._JS_CASES:
            body = _js_clean(name)
            for old in gone:
                assert old not in body, f"{name} 仍在上屏串里露出品牌/内部细节：{old}"
            for new in kept:
                assert new in body, f"{name} 丢了应保留的中性文案：{new}"

    def test_py_user_text_has_no_engine_brand(self):
        for rel, gone, kept in self._PY_CASES:
            blob = _py_strings(rel)
            for old in gone:
                assert old not in blob, f"{rel} 仍有用户可见旧文案：{old}"
            for new in kept:
                assert new in blob, f"{rel} 丢了中性文案：{new}"

    def test_facts_and_fault_hints_kept(self):
        """允许保留的例外不能误伤：执行器事实名 / 故障排查命令 / 审批 subject。"""
        # 执行器事实名：test_capability_route 钉的就是它。
        assert "问 opencode 在不在" in _py_strings("services/capability.py")
        # 故障排查提示：品牌名留在排障文档里（用户决策）。
        assert "opencode --version" in _py_strings("services/engine_host.py")
        # 审批卡 subject 属闸门语义区，本轮不动。
        assert "opencode 想" in _py_strings("services/approval.py")


class TestWorkbenchIsGone:
    """V1.185：工作台整页下线 —— 配置与动作只剩对话页那一处。

    这组断言是**反向守卫**：删掉的页不许被悄悄加回来。V1.183 那版还留着
    一行只读摘要（`wb-config`），V1.185 连那一行也随页删除，所以这里钉的是
    「模块没了、导航没了、配置仍在对话页」。
    """

    def test_page_modules_are_removed(self):
        for gone in ("JS_WORKBENCH", "JS_WORKBENCH_PAGE", "JS_WORKBENCH_CARD",
                     "JS_WORKBENCH_SIDE", "STYLE_WORKBENCH_CSS", "loadWorkbench"):
            assert gone not in INDEX_HTML, f"工作台又被拼回页面：{gone}"

    def test_nav_entry_is_removed(self):
        assert 'data-view="workbench"' not in PAGE_MARKUP
        assert '"workbench"' not in JS_NAV

    def test_config_lives_only_in_the_chat_bar(self):
        # 配置的唯一写入口：输入栏那四个下拉（模型 / 工作模式 / 推理档 / 授权档）。
        for sel in ("chat-ctrl-model", "chat-ctrl-agent", "chat-ctrl-variant",
                    "chat-ctrl-mode"):
            assert f'mk("{sel}"' in JS_CHAT_CONTROLS or f'"{sel}"' in JS_CHAT_CONTROLS
        assert 'post("/api/oc/selection"' in JS_CHAT_CONTROLS
        assert 'post("/api/agent/prefs_save"' in JS_CHAT_CONTROLS


class TestWorkbenchCapabilitiesMovedToChat:
    """V1.185：工作台独有能力搬进对话页，一件都不能掉。

    逐件钉住：项目档案（改名 / 备注 / 移出）、步骤清单、上下文背景、
    复制 / 导出、工作区文件、定位 —— 每一样都得在对话页找得到，
    否则「删工作台」就等于删功能。
    """

    def test_project_archive_can_be_edited_in_chat(self):
        edit = JS_CHAT_PROJECT_EDIT
        assert 'post("/api/agent/project_update"' in edit
        assert 'post("/api/agent/project_delete"' in edit
        assert "note" in edit, "备注会带进引擎背景，必须能改"
        assert "磁盘目录和跑过的记录都不动" in edit, "移出档案的边界要说清"
        # 入口挂项目面板里（不是另开一处）。
        assert "chatProjEditOpen" in JS_CHAT_PROJECTS

    def test_steps_and_context_note_moved(self):
        side = JS_CHAT_SIDE
        assert "chatSideSteps" in side and "CHAT_STEP_COLLAPSE_AT" in side
        assert "chatStepLabel" in side
        assert "turn.context_note" in side, "「它带了什么」必须可见"

    def test_copy_and_export_moved(self):
        side = JS_CHAT_SIDE
        assert "chatCopyAnswer" in side and "chatExportAnswer" in side
        assert "navigator.clipboard" in side
        assert 'type: "text/markdown;charset=utf-8"' in side

    def test_workspace_files_moved(self):
        files = JS_CHAT_FILES
        assert 'api("/api/agent/files?path=")' in files
        assert 'data.state === "no_dir"' in files and 'data.state === "gone"' in files, (
            "读不到不许画成空列表"
        )
        assert "chatSideFilesPaint(box)" in JS_CHAT_SIDE


class TestDelegateConfirmCard:
    """V1.183：派活确认卡自带隐私勾选，勾掉就不带私人记录。"""

    def test_card_owns_the_inject_switch(self):
        card = _body(JS_CHAT_DELEGATE, "chatConfirmCard")
        assert "chat-confirm-inject" in card
        assert "box.checked = true" in card, "默认开，与后端默认一致"
        # 目录 / 原话都来自人和文件系统，不许进 innerHTML。
        assert "val.textContent" in card
        assert "val.innerHTML" not in card

    def test_inject_is_passed_through_on_confirm(self):
        fn = _body(JS_CHAT_DELEGATE, "chatDelegate")
        assert "inject: ans.inject" in fn, "勾掉却没传给后端 = 隐私开关是假的"
        assert "if (!ans.ok) return;" in fn, "取消就必须不派发"

    def test_old_location_is_cleaned(self):
        # 旧位置留一份副本就会有两套确认逻辑，改一处忘一处。
        assert "function chatDelegate(" not in JS_CHAT_SEARCH
        assert "chatDelegate" in INDEX_HTML

    def test_confirm_mask_is_styled(self):
        for cls in (".chat-mask", ".chat-mask-card", ".chat-mask-acts"):
            assert cls in STYLE_CHAT_CSS


class TestChatRailAsksEachProjectByItsOwnDirectory:
    """V1.184：左栏每个项目组按**自己的**目录去问会话。

    真机现场：openmos 与 freeagent 两个组下摆着**同一条**会话、**同一条**
    「没归进会话的旧委派」读数。根因不是会话串了目录，是左栏压根没按组目录
    去问 —— 项目档案的字段叫 ``directory``（``_project_out``），前端写的是
    ``p.path``（恒为 undefined）→ 目录参数成了空串 → 后端 ``agent_sessions``
    见空目录就回退成 prefs 的「当前项目」，于是每组都显示那一份。
    """

    def test_sessions_are_asked_per_project_directory(self):
        assert "/api/agent/sessions?directory=" in JS_CHAT_SESSIONS
        assert "encodeURIComponent(p.directory" in JS_CHAT_SESSIONS
        # 注释里会提到错的写法，这里钉的是**用到的表达式**不许再取 p.path。
        assert "p.path ||" not in JS_CHAT_SESSIONS, "字段是 directory；空串会让后端回退成当前项目"
        assert "p.path)" not in JS_CHAT_SESSIONS

    def test_fallback_paint_uses_the_same_field(self):
        # js_chat_shell 的单层兜底与正式实现同一口径，免得两处说两种话。
        assert "p.directory" in JS_CHAT_SHELL
        assert "p.path ||" not in JS_CHAT_SHELL


class TestDispatchReceiptIsHonest:
    """V1.184：派发那一刻的回执不替这一轮保证「正在跑」。

    真机上 12 秒后引擎自己报了 interrupted（``session.idle`` outcome=interrupted
    → STOPPED「引擎被中断」），气泡却还写着「正在后台跑」，与右栏
    「最近一轮：stopped」当面冲突。回执只说到哪儿看，状态只认右栏那一份 state。
    """

    def test_receipt_points_to_the_side_panel_instead_of_promising_a_run(self):
        # 注释里会解释为什么删掉那句话，所以钉的是**回执文案字面量**。
        assert '"正在后台跑"' not in JS_CHAT_DELEGATE
        assert 'addMsg("bot", "已交给引擎 —— 进度与结果看右栏"' in JS_CHAT_DELEGATE


class TestChatBarNotSqueezed:
    """V1.187：输入栏在窄屏里不许把控件压扁、挤出视口。

    691px 实测的真 bug：``.chatbar-tools`` 是 ``display:flex`` 且不换行，flex 子项
    默认 ``min-width:auto`` 可被收缩 → 发送箭头只剩 **11px** 宽、``right=696``
    （clientWidth=676），鼠标和触屏都点不到，只剩回车能发。「派活」同样被压成
    30px，两个字竖排、高 55px 溢出输入框底边。修法两条：工具行允许换行 + 子项
    ``flex: 0 0 auto`` 绝不压缩。这一组规则在 ``style_chat_bar.py``（撞 250 行上限拆出）。
    """

    def test_tool_row_wraps_and_children_never_shrink(self):
        assert "flex-wrap: wrap" in STYLE_CHAT_BAR_CSS, "窄屏要能换行，不许硬挤"
        assert ".chatbar-tools > * { flex: 0 0 auto; }" in STYLE_CHAT_BAR_CSS, (
            "子项不许被压缩 —— 不写这条，箭头/派活就会被挤成十几像素"
        )
        # 恢复成不换行就会把这个真 bug 放回来。
        assert "flex-wrap: nowrap" not in STYLE_CHAT_BAR_CSS

    def test_dispatch_sits_right_and_never_breaks_into_two_lines(self):
        assert "white-space: nowrap" in STYLE_CHAT_BAR_CSS, "「派活」两个字不许竖排"
        assert "margin-left: auto" in STYLE_CHAT_BAR_CSS, "主按钮靠右、与选择器分开"
        # 实心只此一处：派活带 primary，↑ 只有描边，两个同级浅色按钮人就分不出主次。
        assert 'el("button", "btn primary chat-ctrl chat-dispatch-btn", "派活")' in JS_CHAT_CONTROLS

    def test_send_arrow_is_outlined_not_primary(self):
        # 一个输入栏只留一个实心动作（派活）；↑ 退成描边，仍在同一位置同尺寸。
        assert "border: 1px solid var(--accent)" in STYLE_CHAT_BAR_CSS
        assert 'el("button", "btn send-arrow"' in _body(JS_CHAT, "buildBar")

    def test_variant_selector_hides_when_no_tier_is_usable(self):
        # 引擎没就绪时档位清单是空的，原来摆一个空白胶囊（宽 38），点开也没东西。
        assert "variant.hidden = usableVariants.length === 0" in JS_CHAT_CONTROLS
        assert "variant.hidden = usable.length === 0" in JS_CHAT_CONTROLS

    def test_new_modules_are_wired_into_the_page(self):
        # 常量名不会进页面，拼的是内容：CSS 片段与 JS 函数名都得真出现在 INDEX_HTML。
        assert ".chatbar-tools > * { flex: 0 0 auto; }" in INDEX_HTML
        assert "chatAutoTitle" in INDEX_HTML, "命名函数没拼进页面 = 调用时报未定义"


class TestSessionAutoTitle:
    """V1.187：会话标题自动取第一句人话 —— 只补占位名，绝不覆盖人改过的。

    左栏两行都写「未命名」时人分不出哪条是哪件事；豆包与 WorkBuddy 都是
    「第一句话就是标题」。写入仍只走 ``session_rename`` 一个口子。
    """

    def test_only_placeholder_titles_are_filled(self):
        assert "新会话|未命名" in JS_CHAT_TITLE
        assert "session_rename" in JS_CHAT_TITLE
        assert "chatSessionsPaint()" in JS_CHAT_TITLE, "改完名字要重画左栏，否则看不见"

    def test_rename_goes_through_the_single_write_entry(self):
        # 一处状态一个真源：命名只许走这一个端点，不许自己写 localStorage。
        assert JS_CHAT_TITLE.count('post("/api/agent/session_rename"') == 1
        assert "chatSave(" not in JS_CHAT_TITLE

    def test_boot_names_before_the_migration_early_return(self):
        # 有会话时 chatSessionsBoot 会在迁移那步 return —— 命名必须在它之前跑，
        # 否则「库里已经有会话」这种最常见的情况永远命不到名。
        body = _body(JS_CHAT_SESSIONS, "chatSessionsBoot")
        assert "chatAutoTitle(rows)" in body
        assert body.index("chatAutoTitle(rows)") < body.index("if (!old || rows.length) return;")

    def test_delegate_names_with_the_brief(self):
        # 派活没有聊天消息，只能拿 brief 起名（缺省参数传 null 让它自取 state）。
        assert "chatAutoTitle(null, text)" in JS_CHAT_DELEGATE


class TestRestoredHistoryIsRendered:
    """V1.187：从 localStorage 恢复出来的历史也要画。

    真 bug（隔离库实测）：``renderChatShell`` 原本只在 ``history_`` **已经非空**的
    else 分支里 forEach，而首次进入页面 ``history_`` 是空的 —— 进的是「恢复」分支：
    把 localStorage 读进 ``history_``，然后**不渲染**。结果对话区一片空白，连欢迎区
    都不摆（因为 ``history_.length`` 已经非 0），看着像页面坏了。
    """

    def test_single_render_loop_runs_after_the_restore_block(self):
        body = _body(JS_CHAT, "renderChatShell")
        assert body.count("history_.forEach") == 1, "渲染只许一处；两处就是两条真源"
        assert body.index("history_.forEach") > body.index("if (saved) history_ = saved;"), (
            "渲染必须在恢复之后无条件跑，放进 else 就会漏掉首次进入"
        )
        assert "} else {" not in body, "恢复与渲染不许二选一"
