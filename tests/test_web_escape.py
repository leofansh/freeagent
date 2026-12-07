"""``esc()`` 的 HTML 转义契约守卫（``web/js_core.py``）。

为什么需要它
------------
这条 bug 是在**浏览器里**看出来的，不是测试发现的 —— 页面上写的是：

    改代码的说法：「让 opencode 改 <项目" “要做的事”」。

``esc()`` 把 ``>`` 转义成了 ``&quot;`` —— 那是**引号**的实体，不是 ``>`` 的。
于是 ``<项目>`` 先进 HTML 成 ``&lt;项目&quot;``，浏览器再解码成 ``<项目"``：
尖括号的**右半边凭空变成了引号**。凡是文本里带 ``>`` 的地方全中招。
Python 侧一直是对的（``test_capability_route`` 只断言子串），所以测试全绿。

``esc()`` 还被用在**属性**位置（``js_oc_selection`` 的 ``value="..."``、
``js_vision`` 的 ``href="..."``），所以真正的 ``"`` 也必须转义 —— 原实现
恰好漏了它、又把 ``>`` 错当成它，两个洞一起补。

静态守卫而不是跑 node：测试环境跑不起真 DOM，而这两个映射用源码就能钉死。
真机证据：浏览器实测「你能做什么」现在渲染出 ``<项目>``（不再是 ``<项目"``）。
"""
from __future__ import annotations

import re
from pathlib import Path

from freeagent.web.js_core import JS_CORE

_WEB_JS_DIR = Path(__file__).resolve().parent.parent / "src" / "freeagent" / "web"

#: 委派面板是唯一有意渲染 markdown 子集的前端（``mdish`` 解析 ``**加粗**``），
#: 源码里有 ``/\*\*/`` 正则 —— 它不适用「上屏串不许有 **」这条判。
_MDISH_MODULES = {"js_delegate_live.py"}

#: 顺序即 esc() 里 replace 链的顺序 —— ``&`` 必须最先，否则后面注入的
#: 实体（如 ``&gt;``）会被再转一次成 ``&amp;gt;``。
MAPPINGS = (
    ('.replace(/&/g, "&amp;")', "& 转 &amp;，且必须最先做"),
    ('.replace(/</g, "&lt;")', "< 转 &lt;"),
    ('.replace(/>/g, "&gt;")', "> 转 &gt;"),
    ('.replace(/"/g, "&quot;")', '" 转 &quot;（esc 也用在属性里）'),
)


class TestEscMapsTheRightEntities:
    def test_every_mapping_is_present(self):
        for snippet, why in MAPPINGS:
            assert snippet in JS_CORE, f"esc() 缺了这条：{snippet} —— {why}"

    def test_gt_is_not_mistaken_for_a_quote(self):
        """回归：``>`` 曾被转义成 ``&quot;``，把 ``<项目>`` 渲染成 ``<项目"``。"""
        assert '.replace(/>/g, "&quot;")' not in JS_CORE, (
            '> 不能转成 &quot;（那是引号的实体）—— 会让 <项目> 显示成 <项目"'
        )

    def test_amp_is_escaped_first(self):
        idx = [JS_CORE.index(s) for s, _ in MAPPINGS]
        assert idx == sorted(idx), (
            "转义顺序必须是 & 最先 —— 否则先注入的 &gt; 会被 & 规则二次转义"
        )


class TestChatRenderEscapes:
    """对话右栏渲染里的原文（引擎输出 / 本机目录名）不许进 ``innerHTML``。

    工作台整页下线（V1.185），这套转义守卫不能跟着掉 —— 同样的路径、
    命令、步骤名、答复正文现在由 ``js_chat_side`` / ``js_chat_files`` 渲染。
    照 V1.116 那条教训：原文一律过 ``esc`` 或 ``textContent``。
    """

    def test_file_paths_are_escaped(self):
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        assert 'el("span", "chat-side-file", esc(path))' in JS_CHAT_SIDE
        assert "loc.dataset.path = path" in JS_CHAT_SIDE

    def test_commands_are_escaped(self):
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        assert 'esc(typeof c === "string" ? c : (c.text || ""))' in JS_CHAT_SIDE

    def test_workspace_file_names_are_escaped(self):
        from freeagent.web.js_chat_files import JS_CHAT_FILES

        assert "esc(e.name)" in JS_CHAT_FILES
        assert 'el("div", "chat-side-file", e.name)' not in JS_CHAT_FILES

    def test_step_name_and_target_are_escaped(self):
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        assert "esc(s.name" in JS_CHAT_SIDE
        assert "esc(s.target)" in JS_CHAT_SIDE

    def test_answer_goes_through_textcontent(self):
        from freeagent.web.js_chat_side import JS_CHAT_SIDE

        assert "pre.textContent = turn.text" in JS_CHAT_SIDE
        assert ".innerHTML = turn" not in JS_CHAT_SIDE

    def test_model_labels_are_escaped(self):
        from freeagent.web.js_chat_controls import JS_CHAT_CONTROLS

        # 对话页下拉走 option + textContent（不是 innerHTML），标签再怪也进不了 DOM。
        assert "o.textContent = label" in JS_CHAT_CONTROLS

    def test_decide_and_stop_live_only_in_chat(self):
        from freeagent.web.js_chat_ask import JS_CHAT_ASK
        from freeagent.web.page import INDEX_HTML

        # V1.184：批卡 / 答问 / 停止只在对话页等待条上；V1.185 起工作台整页已删。
        assert "chatDecide(turn.id" in JS_CHAT_ASK
        assert "chatStop(turn.id)" in JS_CHAT_ASK
        assert "wbDecide" not in INDEX_HTML and "wb-stop" not in INDEX_HTML
def _js_body(path: Path) -> str:
    """取模块里 ``r\"\"\"...\"\"\"`` 包住的那段 JS；纯 Python 模块返回空串。"""
    raw = path.read_text(encoding="utf-8")
    if 'r"""' not in raw:
        return ""
    return raw.split('r"""', 1)[1].rsplit('"""', 1)[0]


class TestNoMarkdownEmphasisInJs:
    """上屏 JS 串里不许留 ``**`` —— 前端不解析 markdown，星号会原样印出。

    与 ``test_web_oc_selection.py`` 里那条同义守卫同根，但那条只覆盖两个
    oc 模块；这里扫整个 web 包，免得新页面再犯一次。注释里用 ``**`` 强调
    是合理的，所以先剥 ``//`` 与 ``/* */`` 再断言。
    """

    def test_all_onscreen_js_has_no_literal_asterisks(self):
        offenders: list[str] = []
        for path in sorted(_WEB_JS_DIR.glob("js_*.py")):
            if path.name in _MDISH_MODULES:
                continue
            body = _js_body(path)
            body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
            body = re.sub(r"(?<!:)//[^\n]*", "", body)
            if "**" in body:
                offenders.append(path.name)
        assert not offenders, (
            "这些 JS 上屏串里出现了 **（界面不解析 markdown，会印出字面星号）："
            + ", ".join(offenders)
        )
