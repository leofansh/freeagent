"""V1.184「一条路」的守卫：配置一个真源、授权一处入口、委派总览只读。

这些断言都属于**接口契约不退化**类 —— 它们不测行为，只钉「同一件事没有第二份实现」：

- 模型 / 工作模式 / 推理档的唯一真源是 ``oc_selection.json``（不是 workbench.json）；
- 授权卡 / 提问 / 停止的唯一界面入口是对话页等待条（工作台只回显）；
- 委派总览的四段只读（改配置只能去对话页输入栏）。

起因（真机 2026-11-30）：委派总览里选了 Hy4，对话页派活按引擎默认跑成
Big Pickle —— 界面上两个页面各报一个模型，而后端两套存储互不读。
"""

from __future__ import annotations

import inspect

from freeagent.web import endpoints_agent, endpoints_agent_workspace
from freeagent.web.js_chat_ask import JS_CHAT_ASK
from freeagent.web.js_chat_controls import JS_CHAT_CONTROLS
from freeagent.web.js_chat_shell import JS_CHAT_SHELL
from freeagent.web.page import INDEX_HTML

def _body(src: str, name: str) -> str:
    """取 ``function name(...) { ... }`` 那一段（静态守卫只看函数体）。"""
    start = src.index("function " + name + "(")
    # 函数体里可能嵌套函数，按大括号配对取一段足够长的窗口即可 ——
    # 守卫只查特征串，不需要精确结尾。
    return src[start:start + 6000]


class TestConfigHasOneSource:
    """三个档位只从选择文件读、只向选择文件写（V1.184）。"""

    def test_state_reports_model_from_selection_file(self):
        src = inspect.getsource(endpoints_agent.agent_state)
        assert "oc_sel.load_selection" in src
        assert '"model": sel.model' in src
        assert '"agent": sel.agent' in src and '"variant": sel.variant' in src

    def test_prefs_save_no_longer_accepts_model(self):
        """``prefs_save`` 再收 model 就是第二个写入口 —— 两个页面各存一份的老病。"""
        src = inspect.getsource(endpoints_agent._prefs_save)
        assert 'keys = ("directory", "project_id", "mode", "session_id")' in src
        assert '"model"' not in src and '"variant"' not in src

    def test_start_falls_back_to_selection(self):
        src = inspect.getsource(endpoints_agent_workspace.agent_start)
        assert "oc_selection.load_selection" in src
        assert "getattr(sel, k" in src, "回退要读选择文件里的值"

    def test_start_does_not_write_model_back_to_prefs(self):
        """以前这里按 body 写回 workbench.json —— 每次派活都把界面选的模型抹成空。"""
        src = inspect.getsource(endpoints_agent_workspace.agent_start)
        assert '"model": str(body.get("model")' not in src


class TestAskLivesInConversation:
    """授权 / 提问 / 停止只有对话页那一处界面（工作台只回显）。"""

    def test_waiting_strip_is_mounted_and_assembled(self):
        assert "function chatAskMount(" in INDEX_HTML
        assert "function chatAskPaint(" in INDEX_HTML
        assert "JS_CHAT_ASK" not in INDEX_HTML       # 拼的是内容，不是模块名
        shell = _body(JS_CHAT_SHELL, "chatShellMount")
        assert "chatAskMount(center)" in shell
        assert "chatAskPaint()" in shell

    def test_strip_sits_between_log_and_input(self):
        fn = _body(JS_CHAT_ASK, "chatAskMount")
        assert 'center.insertBefore(box, bar)' in fn, "有输入框就摆在它前面"

    def test_strip_is_not_part_of_chat_history(self):
        """插进 #chatlog 会被 chatSave 存成一条消息，刷新后重放一张假卡。"""
        assert "chatlog" not in JS_CHAT_ASK
        assert 'id = "chat-ask"' in JS_CHAT_ASK

    def test_decide_and_stop_use_the_same_endpoints(self):
        assert '"/api/agent/decide"' in JS_CHAT_ASK
        assert '"/api/agent/stop"' in JS_CHAT_ASK
        # 三选项语义与工作台曾经那份一致（改一处就得两处一起改，所以只剩一处）。
        for text in ("允许这一次", "本会话内允许此类", "拒绝"):
            assert text in JS_CHAT_ASK

    def test_repaint_skips_when_payload_is_unchanged(self):
        """重画会抹掉人正在输入的回答（工作台 V1.35 踩过）。"""
        fn = _body(JS_CHAT_ASK, "chatAskPaint")
        assert "if (sig === chatAskSig) return;" in fn
        assert "turn.ask.request_id" in fn

    def test_workbench_is_gone_and_chat_owns_the_card(self):
        # V1.185：工作台整页删除 —— 授权 / 停止 / 注入在页面上只有对话页这一处。
        from freeagent.web.page import INDEX_HTML

        for gone in ("wb-stop", "wb-inject", "wbAsk", "wbDecide"):
            assert gone not in INDEX_HTML, f"工作台的 {gone} 不该还在页面里"
        assert 'id = "chat-ask"' in INDEX_HTML or "chat-ask" in JS_CHAT_ASK


class TestOcOverviewIsGone:
    """委派总览页整页删除（V1.185 四段只读 → V1.186 连页一起去掉）。

    四段只读曾是这个「第二份配置台」的降级方案；用户的最终目标是
    「全部集中到对话界面」，所以页与模块一起删。判据只剩两条：页面里
    没有它、导航里没有它 —— 配置仍只在输入栏那一处。
    """

    def test_page_and_modules_are_gone(self):
        import importlib.util as iu

        for name in ("freeagent.web.js_oc_selection", "freeagent.web.js_oc_cards",
                     "freeagent.web.endpoints_oc_dispatch"):
            assert iu.find_spec(name) is None, f"{name} 还在，说明没删干净"
        assert "OC_STAGES" not in INDEX_HTML
        assert '"/api/oc/dispatch"' not in INDEX_HTML

    def test_curation_list_lives_in_settings_now(self):
        from freeagent.web.js_settings_curated import JS_SETTINGS_CURATED

        assert "curatedSection()" in INDEX_HTML, "设置页没挂那块清单"
        assert '"/api/oc/curation"' in JS_SETTINGS_CURATED
        # 懒加载：展开才问引擎，否则设置页首屏被那 9 秒拖住。
        assert '"toggle"' in JS_SETTINGS_CURATED and "if (!box.open || loaded) return;" in JS_SETTINGS_CURATED


class TestControlsHaveWorkMode:
    """第五个下拉：工作模式（V1.184）—— 它是「用哪个 agent 身份跑」。"""

    def test_work_mode_selector_exists_and_writes_selection(self):
        assert 'mk("chat-ctrl-agent"' in JS_CHAT_CONTROLS
        assert 'saveSel("agent", agent.value)' in JS_CHAT_CONTROLS
        assert "隔离环境不可用，派发会失败" in JS_CHAT_CONTROLS

    def test_delegate_sends_the_three_stages(self):
        from freeagent.web.js_chat_delegate import JS_CHAT_DELEGATE

        fn = _body(JS_CHAT_DELEGATE, "chatDelegate")
        for key in ("model: p.model", "agent: p.agent", "variant: p.variant"):
            assert key in fn, "派活不带这三档，引擎就按自己的默认跑"
