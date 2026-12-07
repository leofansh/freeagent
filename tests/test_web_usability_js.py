"""Web 易用性改动的静态守卫（js_boot / js_chat / js_promises / js_contacts）。

为什么是静态守卫：测试环境跑不起真 DOM / Playwright，而这几处是「形状与
上屏文案」问题 —— 判据用源码就能钉住。真机浏览器复验走
``tests/manual/ui_walkthrough.py``（隔离库起服务后跑）。

守的三件事：

1. 对话首屏也要刷头部状态，且规则层降级在首屏就有提示和去设置的入口；
2. 页脚跨视图切换时必须清空，上一视图的终端命令不许漏到下一页；
3. Web 空态/页脚不再夹 CLI 命令语法。角色（脉络）的新建 / 改名 / 备注 /
   完成标准 / 静置 / 删除 / 合并 V1.198 起都在 Web 角色页完成，JS 里不再出现
   角色 CLI 命令（``/role-rename`` 等只留在终端说明文档里）。
"""
from __future__ import annotations

from freeagent.web.js_boot import JS_BOOT
from freeagent.web.js_chat import JS_CHAT
from freeagent.web.js_contacts import JS_CONTACTS
from freeagent.web.js_detail import JS_DETAIL
from freeagent.web.js_task_roles import JS_TASK_ROLES
from freeagent.web.js_learning import JS_LEARNING
from freeagent.web.js_chat_probe import JS_CHAT_PROBE
from freeagent.web.js_nav import JS_NAV
from freeagent.web.js_nav_groups import JS_NAV_GROUPS
from freeagent.web.js_promises import JS_PROMISES
from freeagent.web.js_chat_ask import JS_CHAT_ASK
from freeagent.web.page import INDEX_HTML


def _body(source: str, fn_name: str) -> str:
    """按大括号配平取某个函数体（与 test_chat_js 同一套够用逻辑）。"""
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
    raise AssertionError(f"{fn_name} 的大括号没配平")


class TestChatHomeShowsState:
    def test_chat_branch_refreshes_header(self):
        """对话分支原先提前 return，头部状态栏只有别的视图刷得到。"""
        assert "await refreshHeader();" in JS_BOOT, (
            "对话页切进来也要刷头部：规则层降级不能只有设置页看得到"
        )

    def test_rule_based_banner_renders_on_chat_home(self):
        body = _body(JS_CHAT, "loadChat")
        # 判据用实现名，不用 key_configured：Ollama 这类本机服务不需要 Key，
        # 凭据判据为真，不该被误报成未配置。
        assert 'h.llm === "RuleBasedProvider"' in body, (
            "首屏横幅只在真的退回规则层时出现"
        )
        assert 'load("settings")' in body, "横幅要给直达设置页的入口"
        assert "去配置模型" in body, "入口按钮文案要面向 Web 用户"

    def test_banner_fetches_health_without_blocking_chat(self):
        body = _body(JS_CHAT, "loadChat")
        assert 'api("/api/health")' in body
        # 状态读不到不能挡住对话：探针必须包在自己的 try/catch 里
        assert body.count("catch") >= 2


class TestHeaderQuietWhenAllGreen:
    """头部只报降级，不回显那些配一次就不再变的静态状态。"""

    def _header(self) -> str:
        return _body(JS_BOOT, "refreshHeader")

    def test_gate_uses_implementation_name(self):
        # 判据必须与对话横幅同口径：Ollama 不需要 Key，凭据判据会误报。
        assert 'h.llm === "RuleBasedProvider"' in self._header()

    def test_all_green_leaves_header_empty(self):
        # 只查代码，不查注释 —— 注释里解释"为什么不显示这些"本就会提到它们。
        body = "\n".join(
            line.split("//")[0] for line in self._header().splitlines()
        )
        assert ': "";' in body, "全绿时头部要留空，不占首屏地产"
        # 这些是配一次就不再变的回显 + 内部实现类名（还是历史遗留错名），
        # 都不该再上屏。
        for noise in ("已配 Key", "精力档位已启用", "DeepSeekProvider", "智能层 "):
            assert noise not in body, f"头部不该再回显静态状态/实现细节：{noise}"

    def test_error_clears_stale_warning(self):
        body = self._header()
        # 读不到状态时若留着上一次的降级文案，等于把旧事实当当前事实挂着。
        assert '$("#hdr").textContent = "";' in body, (
            "状态读不到时头部要清空，不能把上一次的降级告警继续挂着"
        )


class TestFooterDoesNotLeakAcrossViews:
    def test_footer_cleared_on_view_switch(self):
        assert '$("#foot").textContent = "";' in JS_BOOT, (
            "切视图先清页脚：否则上一视图的说明（含终端命令）会漏到下一页"
        )

    def test_roles_page_has_no_cli_role_command(self):
        """V1.198 起角色管理搬进 Web（js_roles.py），角色页 JS 里不再出现
        ``/role-rename`` 这类 CLI 命令语法；CLI 命令只留在终端说明文档里。

        Web 端点路径 ``/api/roles/merge`` 不是 CLI ``/merge`` 命令，故这里只
        断言 ``/role-*`` 命令前缀；合并动作在界面上用中文「合并到…」表达。
        """
        from freeagent.web.js_roles import JS_ROLES
        for cli in ("/role-rename", "/role-add", "/role-silence",
                    "/role-dod", "/role-del"):
            assert cli not in JS_ROLES


class TestViewSwitchRaceDoesNotPaintStaleView:
    """连续快速切视图时，上一次 load() 的异步回包晚到，会把页面画成旧视图。
    守卫：boot 层每次进入记自己的目标视图，await 回来发现已被取代就放弃重绘。"""

    def test_boot_marks_own_target_and_discards_stale_continuation(self):
        assert "const mine = next;" in JS_BOOT
        assert "const superseded = () => view !== mine;" in JS_BOOT
        # 至少在一个异步回包后作废
        assert "if (superseded()) return;" in JS_BOOT

    def test_chat_discards_continuation_after_navigating_away(self):
        body = _body(JS_CHAT, "loadChat")
        assert "view !== \"chat\"" in body, (
            "loadChat 自己还有 await；切走后回来，旧回包不许把对话壳画到新视图上"
        )


class TestWebCopyAvoidsCliSyntax:
    """Web 空态/页脚给的是 Web 可操作的出路，不甩 CLI 命令给普通用户。"""

    def test_today_empty_has_no_cli_pin_command(self):
        assert "/today-pin" not in JS_BOOT, (
            "今天空态应引导用上面的表单记事务，不再让人去终端敲 /today-pin"
        )

    def test_promises_empty_has_no_cli_syntax(self):
        assert "/promise 记" not in JS_PROMISES, (
            "承诺空态应引导在对话里记下，不再甩 /promise 命令语法"
        )

    def test_contacts_copy_has_no_cli_syntax(self):
        assert "关系=名字" not in JS_CONTACTS
        assert "/contact <名字>" not in JS_CONTACTS
        assert "/promise 记" not in JS_CONTACTS



class TestTaskRolesPicker:
    """详情页脉络归属切换（V1.199）：归属从终端 /move /unrole 搬进 Web。

    守卫：挂载函数由详情页 renderTask 调用；勾选清单 POST 到 ``/roles`` 端点；
    界面上不甩 CLI 命令语法。规则（至少留一个、角色存在性）全在服务层。
    """

    def test_detail_mounts_picker(self):
        assert "mountTaskRoles(data, head);" in JS_DETAIL

    def test_picker_posts_to_roles_endpoint(self):
        assert '"/api/task/" + encodeURIComponent(id) + "/roles"' in JS_TASK_ROLES
        assert "role_ids" in JS_TASK_ROLES

    def test_picker_has_no_cli_syntax(self):
        for cli in ("/move ", "/unrole", "/move<", "/unrole<"):
            assert cli not in JS_TASK_ROLES

    def test_picker_block_is_in_page(self):
        assert "JS_TASK_ROLES" in INDEX_HTML or "mountTaskRoles" in INDEX_HTML


class TestSessionScopeButton:
    """「本会话内允许此类」按钮（V1.138）：前端必须带 scope 到端点。

    静态守卫盯着拼进页面的 JS 串 —— 按钮文案、scope 传参、端点 body 三处
    少一处，「记住同类」就断在半路（前端点了，服务层却不知道是整会话）。
    V1.184 起这张卡在对话页等待条（``JS_CHAT_ASK``），工作台只留只读回显。
    """

    def test_session_button_is_rendered(self):
        assert "本会话内允许此类" in JS_CHAT_ASK

    def test_session_button_passes_scope(self):
        assert 'chatDecide(turn.id, true, "", "session")' in JS_CHAT_ASK

    def test_decide_posts_scope_to_endpoint(self):
        assert "async function chatDecide(id, allow, answer, scope)" in JS_CHAT_ASK
        assert "scope: scope || \"\"" in JS_CHAT_ASK


class TestLearningPage:
    """「它学会了什么」页（V1.204）：学习账从只有端点变成有界面。

    守卫四条：① 页面读 ``/api/learning`` 并 POST 到 review 端点；
    ② 三个结果按钮齐全（pass / fail / unjudged），少一个就有一种结论记不了；
    ③ 没有出处时「通过了」按不动（闸门在服务层，但限制要可见）；
    ④ 点完就地重画本段、不走 ``load(view)`` —— 组页里 view 是 "know"，
    走它会被弹回第一段。
    """

    def test_page_reads_and_posts(self):
        assert 'api("/api/learning")' in JS_LEARNING
        assert '"/api/learning/" + encodeURIComponent(r.id) + "/review"' in JS_LEARNING

    def test_three_result_buttons(self):
        for result in ("pass", "fail", "unjudged"):
            assert f'"{result}"' in JS_LEARNING

    def test_pass_disabled_without_evidence(self):
        body = _body(JS_LEARNING, "learningBtn")
        assert 'result === "pass" && !r.evidence' in body
        assert "b.disabled = true" in body

    def test_review_repaints_own_segment(self):
        body = _body(JS_LEARNING, "learningBtn")
        assert 'await renderLearning($("#root"));' in body
        assert "await load(view)" not in body

    def test_registered_in_group_and_boot(self):
        assert '["learning", "学会了什么"' in JS_NAV_GROUPS
        assert '"learning"' in JS_NAV
        assert 'if (view === "learning")' in JS_BOOT
        assert "renderLearning" in INDEX_HTML


class TestChatProbeCard:
    """对话页抽认卡（M1-b / V1.205）：到期单元要自己上门，而不是等人翻账页。

    守卫五条：① 卡从 ``/api/learning/probe`` 取、判定走 review 端点；
    ② 答案默认收起（``ans.hidden = true``）—— 先摊开就测不出回忆；
    ③ 没有出处时「答对了」禁用；④ 同一个 id 不重复弹（localStorage 记账）；
    ⑤ 只挂在 loadChat，不挂 sendChat —— 每轮都弹就成了唠叨。
    """

    def test_card_fetches_and_posts(self):
        assert 'api("/api/learning/probe")' in JS_CHAT_PROBE
        assert '"/api/learning/" + encodeURIComponent(item.id) + "/review"' in JS_CHAT_PROBE

    def test_answer_hidden_by_default(self):
        assert "ans.hidden = true;" in JS_CHAT_PROBE
        assert "acts.hidden = true;" in JS_CHAT_PROBE

    def test_pass_disabled_without_evidence(self):
        body = _body(JS_CHAT_PROBE, "probeBtn")
        assert 'result === "pass" && !item.evidence' in body

    def test_same_item_never_asked_twice(self):
        assert "if (probeSeenHas(String(item.id))) return;" in JS_CHAT_PROBE
        assert 'localStorage.setItem(probeKey(), JSON.stringify(ids));' in JS_CHAT_PROBE

    def test_mounted_only_on_loadchat(self):
        assert 'if (typeof chatProbe === "function") chatProbe();' in JS_CHAT
        assert "chatProbe()" not in _body(JS_CHAT, "sendChat")
        assert "probeCard" in INDEX_HTML



