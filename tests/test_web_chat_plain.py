"""V1.192「简约覆盖层」的静态守卫。

为什么守这些，而不是守颜色值：

1. **拼装顺序**：覆盖层靠「后声明者胜」生效。它一旦被挪到别处（比如有人
   按字母序重排 page.py 的 import），页面看起来「什么都没变」，但不是 bug、
   也不会报错 —— 只有对着截图才发现。这类退化必须静态挡住。
2. **去壳的三条**：bot 气泡去底/去描边/限宽，是这一版对着豆包做的最主要
   减法；任何一条被改回去，长答复就又变成「一张被框住的卡」。
3. **首屏不摆空壳**：`chatBarControls` 先插空 select 后填选项（异步三个接口），
   不藏起来的话打开页面几秒内是几个无字白方块。守卫的是「先藏、填好再显」
   这个次序，不是具体文案。

不守具体 px 值：间距/尺寸会随后的微调变，把它钉死等于每调一次都要改测试。
"""

from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "freeagent" / "web"


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class TestPlainLayerIsLast:
    """覆盖层必须是 CSS 拼接链的最后一环。"""

    def test_plain_css_comes_after_steps_css(self):
        page = _read("page.py")
        plain = page.index("STYLE_CHAT_PLAIN_CSS")
        steps = page.index("STYLE_CHAT_STEPS_CSS")
        close = page.index("</style>")
        assert steps < plain < close, (
            "STYLE_CHAT_PLAIN_CSS 必须拼在 STYLE_CHAT_STEPS_CSS 之后、</style> 之前："
            "它是覆盖层，顺序反了等于没改（后声明者胜）"
        )


class TestPlainRulesSurvive:
    """这一版的减法本身：bot 答复不套壳、正文限宽、输入区无边框只留焦点环。"""

    def test_bot_bubble_has_no_shell(self):
        css = _read("style_chat_plain.py")
        assert ".msg.bot .bubble" in css
        # 去底 / 去描边 / 去圆角三件一起写才有意义：只去掉一种，剩下的仍像壳
        assert "background: transparent" in css
        assert ".msg.bot { max-width: 780px; }" in css, (
            "答复要限宽：1920 窗口下行长到 1400px 时眼睛回行找不到起点"
        )

    def test_input_area_uses_focus_ring_not_border(self):
        css = _read("style_chat_plain.py")
        assert "0 0 0 2px var(--accent-soft)" in css, (
            "输入区平时无边框，焦点必须仍可见 —— 简约不等于拿走键盘焦点环"
        )
        assert ".chatbar:focus-within" in css

    def test_only_one_solid_action_in_bar(self):
        css = _read("style_chat_plain.py")
        assert "#chat-ctrl-dispatch" in css
        assert ".chatbar .send-arrow" in css, (
            "↑ 要退成浅底：与派活同为绿色时，两个绿点让人分不清主次"
        )


class TestFirstPaintHasSomething:
    """首屏那几秒：占位而不是空白；控件填好才显形。"""

    def test_shell_draws_loading_placeholder(self):
        js = _read("js_chat.py")
        assert "renderChatEmpty" in js, (
            "空对话必须交给 renderChatEmpty：/api/chat 未返回时不给占位就是整片白"
        )
        empty = _read("js_chat_empty.py")
        assert "chat-loading" in empty and "renderChatWelcome" in empty
        css = _read("style_chat_plain.py")
        assert ".chat-loading" in css

    def test_controls_hidden_until_filled(self):
        js = _read("js_chat_controls.py")
        assert "s.hidden = true" in js, "空壳期不能把空下拉摆出来"
        assert "sel.hidden = false" in js, "fill() 之后要显形，否则永远不出现"
        assert "proj.hidden = true" in js
        assert "proj.hidden = false" in js
