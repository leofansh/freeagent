"""V1.194「让它做」任务稿 / V1.197 灵感卡的守卫。

从 Today AI 借鉴的是**机制**，不是文案：它首屏不摆「你能问什么」，而是
「我可以替你做哪几件小事」，点一下给你一整段写好的活，人只改两个词。
V1.197 又补两处（照它的灵感卡）：**每张卡说清交付什么**，**整组说清凭什么摆这四条**。

本仓要守住六条，缺一条这套就没意义：

1. **两组分开摆**：问句进规则层、灵感卡交给引擎 —— 发出去走的不是同一条
   路。混一组，人会把派活稿当问题发出去，再奇怪它答非所问。
2. **每条稿子自带边界**（不要改文件 / 拿不准先停下 / 没有依据不要写）。
   护栏写在稿子里才会跟着发出去；写在旁边的小字会被略过。
3. **只许写引擎真能做的**。稿子里出现「邮件」「日历」这类本仓没有通道的
   东西，就是把人骗进一次注定失败的派活 —— 反向守卫盯着这几个词。
4. **点一下只填框、不发**，与 chips 同一交互（可改再发）。
5. **每张卡写明交付什么**（``subtitle`` 一行）+ 稿子里写明交付形态与篇幅。
   缺这一段，模型交回来的东西形状每次都不一样，人还得再说一遍要什么。
6. **整组带一句真依据**（``TASK_DRAFTS_NOTE``）。推荐说不出依据就是广告；
   而且这句必须是**真的** —— 写假依据比不写更坏。
"""

from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "freeagent" / "web"

#: 稿子里至少要出现的边界措辞之一；一个都没有 = 这条稿子没护栏。
GUARDS = ("不要", "拿不准", "不确定", "宁可不写", "先停下", "只改")

#: 本仓**没有**的通道。稿子一旦承诺这些，用户点下去必然失败。
ABSENT_CHANNELS = ("邮件", "日历", "微信", "公众号", "钉钉")

#: 交付后要接的那一句（照 Today 的灵感卡：交付完在聊天里问我一句）。
FOLLOW_UPS = ("做完后", "做完", "交付后")


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class TestDraftsAreRealWork:
    """灵感卡出自服务层（一处能力一份实现），且每条都带边界。"""

    def test_service_exposes_cards(self):
        from freeagent.services.chat import TASK_DRAFTS

        assert len(TASK_DRAFTS) >= 3, "首屏「让它做」至少要摆三件真能干的活"
        for d in TASK_DRAFTS:
            assert set(d) == {"emoji", "title", "subtitle", "draft"}, (
                "四字段是卡面的全部形状；多一个字段前端不画、少一个卡就缺行"
            )
            assert all(str(v).strip() for v in d.values())
            assert len(d["draft"]) <= 160, (
                "一条稿子超过 160 字，填进输入框就把输入区撑成半屏 —— "
                "首屏给的是一段可改的活，不是一份规格书"
            )

    def test_every_draft_carries_a_guardrail(self):
        from freeagent.services.chat import TASK_DRAFTS

        missing = [d["title"] for d in TASK_DRAFTS
                   if not any(g in d["draft"] for g in GUARDS)]
        assert not missing, f"这些稿子没有边界措辞，等于放开手让它乱做：{missing}"

    def test_no_draft_promises_absent_channels(self):
        from freeagent.services.chat import TASK_DRAFTS

        bad = [(d["title"], c) for d in TASK_DRAFTS
               for c in ABSENT_CHANNELS if c in d["draft"]]
        assert not bad, (
            "稿子里出现了本仓没有的通道，点下去必然失败："
            f"{bad}（能读的只有本地目录 / 已记下的事 / 飞书这几种）"
        )

    def test_subtitle_fits_on_one_line(self):
        from freeagent.services.chat import TASK_DRAFTS

        for d in TASK_DRAFTS:
            assert len(d["subtitle"]) <= 26, (
                "副标题是卡面上唯一那句「交付什么」，超过一行会被 line-clamp "
                f"截掉等于没写：{d['title']} → {d['subtitle']}"
            )
            assert "\n" not in d["subtitle"]

    def test_each_draft_says_the_shape_of_the_delivery(self):
        """交付形态 + 篇幅写进稿子 —— 否则每次交回来的东西形状都不一样。"""
        from freeagent.services.chat import TASK_DRAFTS

        shapes = ("字以内", "清单", "贴出来", "分开列")
        for d in TASK_DRAFTS:
            assert any(s in d["draft"] for s in shapes), (
                f"这条没写交付形态，模型只能猜：{d['title']}"
            )
            assert any(f in d["draft"] for f in FOLLOW_UPS), (
                f"这条没写做完要问什么，交付完就断在半空：{d['title']}"
            )


class TestGroupNoteIsTrue:
    """整组顶上那句依据：必须有，而且要经得起核对。"""

    def test_note_says_where_it_stands(self):
        from freeagent.services.chat import TASK_DRAFTS_NOTE

        assert "本地" in TASK_DRAFTS_NOTE and "目录" in TASK_DRAFTS_NOTE, (
            "依据要能顺着去核：说清这几件只碰哪里"
        )
        assert "本仓没有" in TASK_DRAFTS_NOTE, (
            "「不碰邮件日历」要给出原因（本仓没有这些通道），否则读者以为是限制他"
        )
        assert len(TASK_DRAFTS_NOTE) <= 60, (
            "这行是卡组上方的一行小字，写长了折行、还压掉卡片"
        )


class TestMenuCarriesBothGroups:
    """接口把两组一起给前端，前端不自己编。"""

    def test_menu_returns_cards_and_note(self, tmp_path):
        from freeagent.app import build_app
        from freeagent.web.endpoints_read import chat_menu

        app = build_app(tmp_path / "a.db")
        try:
            menu = chat_menu(app)
        finally:
            app.close()

        assert menu["can_do"], "问句那组仍在（/help 也用同一份）"
        assert len(menu["drafts"]) >= 3
        assert menu["draft_note"], "那句依据跟着卡一起下发（一份真源在服务层）"
        for item in menu["drafts"]:
            for key in ("emoji", "title", "subtitle", "draft"):
                assert item[key], f"卡缺 {key}"


class TestWelcomeDrawsCards:
    """首屏两组、轨迹清晰：问句裁剪展示、卡只填不发、依据行在卡之前。"""

    def test_welcome_has_two_labelled_groups(self):
        js = _read("js_onboard.py")
        assert "想先知道点什么" in js
        assert "让它做" in js, "第二组标题要直接说清这是「让它做」的活"
        assert "派活" in js, "标题里要指路：改好点「派活」，否则稿子发出去会走聊天路由"

    def test_card_shows_symbol_title_and_subtitle(self):
        js = _read("js_onboard.py")
        assert "cw-task-e" in js and "cw-task-t" in js and "cw-task-s" in js, (
            "卡面三件：扫读锚点、标题、交付说明"
        )
        assert "esc(d.emoji" in js and "esc(d.subtitle" in js, "卡面上显示的字都要转义"
        assert "draft_note" in js, "那句依据必须在卡组上方露面，不能只存在接口里"

    def test_note_sits_above_the_cards(self):
        js = _read("js_onboard.py")
        body = js.split("const drafts = menu.drafts", 1)[1]
        assert body.index("cw-note") < body.index("cw-list"), (
            "依据行要在卡片之前 —— 读的人先知道凭什么，再看摆了什么"
        )

    def test_click_only_fills_never_sends(self):
        js = _read("js_onboard.py")
        assert "function cwFill" in js
        assert "sendChat" not in js, "点例子绝不能替人发送（与 chips 同一纪律）"
        assert "fetch(" not in js
        fill = js.split("function cwFill", 1)[1].split("function renderChatWelcome", 1)[0]
        assert "ta.value" in fill and 'new Event("input")' in fill, (
            "填框要触发 input 事件，否则草稿钩子存不下这段话"
        )

    def test_draft_text_goes_through_dataset_not_innerhtml(self):
        js = _read("js_onboard.py")
        assert "b.dataset.draft" in js, (
            "整段稿子进 dataset 不进 innerHTML —— 稿子里有引号与尖括号时不会破版"
        )

    def test_ask_group_is_trimmed_not_duplicated(self):
        js = _read("js_onboard.py")
        assert "CW_ASK_MAX = 4" in js, "首屏不是清单是入口：问句只摆前四条"
        assert "slice(0, CW_ASK_MAX)" in js
        body = js.split('JS_ONBOARD = r"""', 1)[1]   # 只看脚本本体，不看文件头注释
        assert "CAN_DO" not in body, (
            "前端不许自己再抄一份问句：一份真源在 services/chat.py"
        )

    def test_onboard_js_is_in_page(self):
        page = _read("page.py")
        assert "JS_ONBOARD" in page
        # 顺序：欢迎区要在 chat 之后（它覆盖 renderChatWelcome），且在拼装串里出现一次
        assert page.count("JS_ONBOARD") >= 2, "import + 拼接各一次"
