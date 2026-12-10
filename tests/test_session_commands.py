"""`/session` 一族：看、开新的、切回去（设计文档 §〇.10.6 / V1.243）。

守的是什么
----------
前两刀把「哪句话属于哪条会话」修好了（绑定表 + 分桶），但**用户手里没有
一个把光标挪开的东西**：飞书里能靠「右键创建话题」分叉，可那条路要求先有
一条带上下文的根消息，终端与 Web 更是完全没有。于是会话是对象、却只有
一条 —— 这个模块钉的就是那个缺口。

四条，每条都对着一个「不报错但答错」的失败方式：

1. **`/session new` 换绑定、不删旧会话**：旧的那条 `use` 得回来；
2. **`/session use <序号>` 与 `list` 用同一份计算** —— 序号是「这一刻这一屏
   的第几条」，两处各算一次就会出现「照着序号敲过去却是另一条」；
3. **切会话必须丢指代**：`_last_items` / `_pending` / `_plan` 属于上一条线，
   跟着走就会让新会话的第一句「第二个」指到旧会话的事务上；
4. **通道层要回收那个桶**：Repl 自己只知道「刚切过」，收掉 `_repls[key]`
   只有持有它的 `ChannelService` 能做。
"""

from __future__ import annotations

import dataclasses
import io

import pytest

from freeagent.app import App
from freeagent.cli.app import (
    CHANNEL_FEISHU,
    CHANNEL_TERMINAL,
    CHANNEL_WEB,
    Repl,
    _ChannelCtx,
    _Pending,
)
from freeagent.services.channel import ChannelService


def _repl(app: App, chat_id: str = "oc_main", *, channel: str = CHANNEL_FEISHU) -> Repl:
    return Repl(
        app,
        out=io.StringIO(),
        channel_ctx=_ChannelCtx(
            chat_id=chat_id, sender_open_id="ou_alice", channel=channel
        ),
    )


def _run(repl: Repl, line: str) -> str:
    repl.handle(line, check_reminders=False)
    text = repl.out.getvalue()
    repl.out = io.StringIO()
    return text


class TestList:
    def test_empty_says_so_instead_of_printing_a_header(self, app: App) -> None:
        out = _run(_repl(app), "/session")
        assert "还没有会话" in out

    def test_lists_newest_first_and_marks_the_current_one(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 修报价单")
        _run(repl, "/session new 周报")
        out = _run(repl, "/session")
        assert out.index("周报") < out.index("修报价单"), "新的必须在前"
        assert "周报" in out.split("\n")[1], "「←现在」应当标在最新那条上"


class TestNew:
    def test_old_conversation_survives_and_stays_reachable(self, app: App) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 第一条")
        first = log.by_key(CHANNEL_FEISHU, "oc_main")
        _run(repl, "/session new 第二条")
        second = log.by_key(CHANNEL_FEISHU, "oc_main")

        assert first is not None and second is not None
        assert first.id != second.id, "开新线必须换一条会话"
        assert log.by_id(first.id) is not None, "旧会话不删，切得回去"

    def test_title_is_taken_from_the_rest_of_the_line(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 销售 周报 初稿")
        assert app.conversations.by_key(CHANNEL_FEISHU, "oc_main").title == (
            "销售 周报 初稿"
        )


class TestUse:
    def test_switches_back_and_shows_the_tail_of_that_line(self, app: App) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 第一条")
        old = log.by_key(CHANNEL_FEISHU, "oc_main")
        log.append(old.id, "user", "修报价单那件事怎么说了")
        log.append(old.id, "bot", "还等着对方回合同条款")
        _run(repl, "/session new 第二条")

        out = _run(repl, "/session use 2")
        assert log.by_key(CHANNEL_FEISHU, "oc_main").id == old.id
        assert "修报价单那件事怎么说了" in out, "摆原文而不是摘要，用户才认得出"
        assert "还等着对方回合同条款" in out

    def test_number_is_the_one_printed_by_list(self, app: App) -> None:
        """``use`` 与 ``list`` 必须用同一份计算。

        各算一次（比如一边按通道过滤、一边不过滤）就会「照着序号敲过去
        却是另一条」—— 那种错不抛异常，只答非所问。V1.247 取消通道过滤后，
        列表里会出现别的通道的行，这条就更要紧：序号必须来自**同一屏**。
        """
        log = app.conversations
        log.open(CHANNEL_TERMINAL, "terminal:local", title="终端那条")
        repl = _repl(app)
        _run(repl, "/session new 甲")
        _run(repl, "/session new 乙")

        out = _run(repl, "/session use 2")
        assert "甲" in out, "第 2 条应当是「甲」"
        assert log.by_key(CHANNEL_FEISHU, "oc_main").title == "甲"

    def test_out_of_range_says_how_many_there_are(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 只有这条")
        out = _run(repl, "/session use 9")
        assert "没有第 9 条" in out and "1 条" in out

    def test_non_number_is_usage_not_a_crash(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 甲")
        assert "/session use" in _run(repl, "/session use 甲")

    def test_bare_number_is_the_same_as_use(self, app: App) -> None:
        """看着一屏编号，手就会直接敲数字 —— `/session 1` 不该回「用法」。"""
        repl = _repl(app)
        _run(repl, "/session new 甲")
        _run(repl, "/session new 乙")
        out = _run(repl, "/session 2")
        assert "甲" in out and "用法" not in out


class TestIdPrefix:
    """卡片按钮带**会话 id**，不带序号（V1.251）。

    为什么不能带序号：卡片发出去到用户点下来之间，列表可能已经变了（新来
    一句话就把顺序顶掉）。序号是「那一刻那一屏的第几条」，跨消息用会指到
    别人那条线上，而且**不报错** —— 用户只会觉得「怎么答得不对」。
    """

    def test_the_whole_id_switches_the_position(self, app: App) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 甲")
        first = log.by_key(CHANNEL_FEISHU, "oc_main")
        _run(repl, "/session new 乙")

        out = _run(repl, f"/session {first.id}")
        assert "甲" in out
        assert log.by_key(CHANNEL_FEISHU, "oc_main").id == first.id

    def test_use_with_a_prefix_goes_the_same_way(self, app: App) -> None:
        """`/session use <前缀>` 与 `/session <前缀>` 是同一件事。"""
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 甲")
        first = log.by_key(CHANNEL_FEISHU, "oc_main")
        _run(repl, "/session new 乙")

        out = _run(repl, f"/session use {first.id[:6]}")
        assert "甲" in out
        assert log.by_key(CHANNEL_FEISHU, "oc_main").id == first.id

    def test_unknown_prefix_says_so_and_leaves_the_position_alone(
        self, app: App
    ) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 甲")
        before = log.by_key(CHANNEL_FEISHU, "oc_main")

        out = _run(repl, "/session deadbeef")
        assert "没有 id 以 deadbeef 开头" in out
        assert log.by_key(CHANNEL_FEISHU, "oc_main").id == before.id

    def test_an_ambiguous_prefix_is_refused_rather_than_guessed(
        self, app: App, monkeypatch
    ) -> None:
        """撞上多条时**不猜**：猜错是把人扔到另一条线上，只能说「再给几位」。"""
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 甲")
        real = log.list_recent
        base = real(limit=1)[0]
        twins = (
            dataclasses.replace(base, id="abcd1111-0000-0000-0000-000000000001"),
            dataclasses.replace(base, id="abcd2222-0000-0000-0000-000000000002"),
        )
        monkeypatch.setattr(log, "list_recent", lambda **_: twins)

        out = _run(repl, "/session abcd")
        assert "2 条" in out and "再给几位" in out


class TestDrawerCard:
    """飞书里 `/session` 是一张**能点的卡**，不是一屏命令教学（V1.251）。

    V1.231/235 同一条判据：已经能点的东西再印一遍「用法：…」，就是把交互
    写成拼写课。终端没有卡片，那里照旧打印 —— 所以这两条要成对钉住，
    否则「顺手删掉那行」会把终端也改哑。
    """

    def test_push_channel_offers_buttons_and_no_usage_line(self, app: App) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 修报价单")

        out = _run(repl, "/session")
        conv = log.by_key(CHANNEL_FEISHU, "oc_main")
        assert "用法" not in out
        assert repl._last_suggestions_note.startswith("会话")
        assert len(repl._last_suggestions) == 1
        label, cmd, cid = repl._last_suggestions[0]
        assert label.startswith("1. ") and "修报价单" in label
        assert cmd == "/session", "合成的是 `/session <id>`"
        assert cid == conv.id, "按钮必须带 id —— 序号跨消息会指到别人那条"

    def test_the_button_marks_the_current_line(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 甲")
        _run(repl, "/session new 乙")
        _run(repl, "/session")
        labels = [label for label, _cmd, _cid in repl._last_suggestions]
        assert "（现在）" in labels[0], "标在最新那条（也就是当前这条）上"

    def test_at_most_five_buttons_even_with_many_lines(self, app: App) -> None:
        """一屏八个按钮谁都不看 —— 正文仍列满，卡片只挂最近五条。"""
        repl = _repl(app)
        for i in range(7):
            _run(repl, f"/session new 第{i}条")
        out = _run(repl, "/session")
        assert len(repl._last_suggestions) == 5
        assert out.count("第"), "正文不该跟着一起缩水"

    def test_terminal_still_prints_the_usage_line(self, app: App) -> None:
        repl = _repl(app, chat_id="terminal:local", channel=CHANNEL_TERMINAL)
        _run(repl, "/session new 甲")
        out = _run(repl, "/session")
        assert "用法" in out
        assert repl._last_suggestions == (), "终端没有卡片，挂了也没人看得见"


class TestRename:
    def test_renames_the_current_one(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 临时")
        _run(repl, "/session rename 报价单修订")
        assert app.conversations.by_key(CHANNEL_FEISHU, "oc_main").title == (
            "报价单修订"
        )


class TestWebReadPort:
    """Web「我们聊过什么」（`GET /api/sessions`）。

    这一面刻意**没有**动作：一期只读（删除的判据是「后果能否撤销」，见
    §〇.10.7）。所以这里钉的是投影的形状，不是交互。
    """

    def _payload(self, app: App) -> dict:
        from freeagent.web import endpoints_sessions

        return endpoints_sessions.sessions(app, {})

    def test_marks_only_the_conversation_a_position_points_at(self, app: App) -> None:
        log = app.conversations
        _old = log.open(CHANNEL_FEISHU, "oc_1", title="旧的")
        new = log.reopen(CHANNEL_FEISHU, "oc_1", title="新的")

        by_title = {c["title"]: c for c in self._payload(app)["items"]}
        assert by_title["新的"]["current"] is True
        assert by_title["旧的"]["current"] is False, (
            "「现在」回答的是「有没有位置指着它」，不是「最近活跃」——"
            "后者已经由排序表达了"
        )
        assert by_title["新的"]["id"] == new.id

    def test_carries_the_tail_and_a_turn_count(self, app: App) -> None:
        log = app.conversations
        conv = log.open(CHANNEL_FEISHU, "oc_9", title="报价单")
        for i in range(5):
            log.append(conv.id, "user", f"第{i}句")

        item = self._payload(app)["items"][0]
        assert item["turn_count"] == 5
        assert [t["text"] for t in item["turns"]] == ["第2句", "第3句", "第4句"], (
            "只带最后三句，且按时间正序 —— 读的人从上往下看"
        )

    def test_is_read_only(self) -> None:
        from freeagent.web import routes, routes_write

        assert "/api/sessions" in routes.READ_ROUTES
        posts = getattr(routes_write, "WRITE_ROUTES", {})
        assert "/api/sessions" not in posts, "读口不该带写入口"


class TestWebWritePort:
    """Web 的会话写口（`/api/sessions/new`、`/<id>/use`、`/<id>/rename`）。

    只测**规则**，不测 HTTP 机制 —— 路由怎么派是 `server.py` 的事；这里要钉的
    是「哪些会话允许切、切完指代有没有清、空标题收不收」。
    """

    def test_new_moves_the_web_position_and_keeps_the_old_line(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        log = app.conversations
        first = log.open(CHANNEL_WEB, w.KEY, title="旧的")
        w.session_new(app, {"title": "新的"})

        now = log.by_key(CHANNEL_WEB, w.KEY)
        assert now is not None and now.id != first.id
        assert log.by_id(first.id) is not None, "旧线不删，切得回去"

    def test_use_switches_back(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        log = app.conversations
        old = log.open(CHANNEL_WEB, w.KEY, title="旧的")
        w.session_new(app, {"title": "新的"})
        w.session_use(app, old.id)
        assert log.by_key(CHANNEL_WEB, w.KEY).id == old.id

    def test_use_may_reach_a_conversation_from_another_channel(self, app: App) -> None:
        """跨通道可切（V1.247 改了 V1.244 的规矩）。

        V1.244 拒的理由是「流水合并了、指代不合并」——那时状态按位置存。
        v43 起状态键是会话 id，切过去读到的是**那条线自己的**待答状态，
        拒绝的理由随之消失。留下这条钉子，免得有人凭旧注释把限制加回来。
        """
        from freeagent.web import endpoints_sessions_write as w

        feishu = app.conversations.open(CHANNEL_FEISHU, "oc_1", title="飞书那条")
        w.session_use(app, feishu.id)
        assert app.conversations.by_key(CHANNEL_WEB, w.KEY).id == feishu.id

    def test_rename_rejects_an_empty_title(self, app: App) -> None:
        from freeagent.domain import FreeAgentError
        from freeagent.web import endpoints_sessions_write as w

        conv = app.conversations.open(CHANNEL_WEB, w.KEY, title="有名字")
        with pytest.raises(FreeAgentError):
            w.session_rename(app, conv.id, {"title": "   "})

    def test_switch_carries_the_target_line_state(self, app: App) -> None:
        """切过线要接上**新线**的状态，不是清空了事（v43 起两者不同）。"""
        from freeagent.web import endpoints_sessions_write as w

        app.web_repl = _repl(app, chat_id="web")
        app.web_repl._last_items = ["task-1"]
        w.session_new(app, {})
        assert app.web_repl._last_items == [], "上一条线的指代不能跟过来"

    def test_write_paths_are_not_on_the_read_table(self) -> None:
        from freeagent.web import routes

        for path in (
            "/api/sessions/new",
            "/api/sessions/x/use",
            "/api/sessions/x/rename",
        ):
            assert path not in routes.READ_ROUTES, (
                "改绑定的动作不能挂在 GET 上（浏览器预取、<img src> 都会自动发）"
            )


class TestReferencesDoNotFollow:
    def test_new_session_forgets_what_second_meant(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 甲")
        repl._last_items = ["task-1", "task-2"]
        repl._plan = ["第一步"]

        _run(repl, "/session new 乙")

        assert repl._last_items == [], "换线之后「第二个」不该还指着上一条线"
        assert repl._plan == []
        assert repl._pending is None

    def test_channel_drops_the_bucket_after_a_switch(self, app: App) -> None:
        """旗子是 Repl 立的，回收只能由持有 `_repls` 的通道层做。"""
        service = ChannelService(app, allowed_senders={"ou_alice"})
        service.handle("oc_main", "ou_alice", "你好")
        assert "oc_main" in service._repls

        service.handle("oc_main", "ou_alice", "/session new 乙")
        assert "oc_main" not in service._repls, (
            "切过会话就该换一个 Repl —— 旧的那个带着上一条线的指代"
        )

    def test_a_switch_then_a_question_does_not_reach_back(self, app: App) -> None:
        service = ChannelService(app, allowed_senders={"ou_alice"})
        service.handle("oc_main", "ou_alice", "你好")
        old = service._repls["oc_main"]
        old._last_items = ["task-1", "task-2"]

        service.handle("oc_main", "ou_alice", "/session new 乙")
        service.handle("oc_main", "ou_alice", "第二个呢")
        assert service._repls["oc_main"]._last_items == [] or (
            "task-1" not in service._repls["oc_main"]._last_items
        )


class TestHandoff:
    """跨端续聊（V1.247）：状态属于**线**，不属于位置。

    这一刀之前「切过去上下文就断了」是真的：状态按 `chat_id` 存，Web 的位置
    是 `"web"`、飞书是 `oc_…`，切过去读的是一行空的。现在键是会话 id，
    两个位置看同一条线时读到**同一行**，于是「在飞书问一半、到电脑上接着
    答」成立 —— 而且没有同步协议，就是同一行。
    """

    def _feishu_repl(self, app: App) -> Repl:
        return _repl(app, chat_id="oc_handoff")

    def test_web_sees_the_waiting_question_of_a_feishu_line(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w
        from freeagent.web.commands import _web_repl

        # 飞书这边问出去了一句「这句归哪条脉络」，还没答。
        feishu = self._feishu_repl(app)
        feishu._pending = _Pending("把季度报表发给张总", "action", ())
        feishu._persist_state()
        conv = app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff")

        # 到电脑上切到这条线：它应该看见「还有一句在等你答」。
        app.web_repl = _web_repl(app)
        w.session_use(app, conv.id)
        assert app.web_repl._pending is not None
        assert app.web_repl._pending.text == "把季度报表发给张总"

    def test_answering_in_web_lands_on_the_line(self, app: App) -> None:
        """接上之后在 Web 里答一句 —— 落到那条线上，不被当成新事务。"""
        from freeagent.web import endpoints_sessions_write as w
        from freeagent.web.commands import _web_repl

        role = app.roles.create("工作")
        feishu = self._feishu_repl(app)
        feishu._pending = _Pending("把季度报表发给张总", "action", ())
        feishu._persist_state()
        conv = app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff")

        app.web_repl = _web_repl(app)
        w.session_use(app, conv.id)
        app.web_repl.handle(role.name, check_reminders=False)

        titles = [t.title for t in app.tasks.list_all()]
        assert any("季度报表" in t for t in titles), "回答该落到原来那句话上"
        assert role.name not in titles, "角色名被记成事务 = 追问白问了"

    def test_plan_mode_follows_the_line(self, app: App) -> None:
        """规划是**这条线**的状态：切过去要让 `is_planning` 跟着真。"""
        from freeagent.web import endpoints_sessions_write as w
        from freeagent.web.commands import _web_repl, is_planning
        from freeagent.cli.app import MODE_PLAN

        feishu = self._feishu_repl(app)
        feishu._mode = MODE_PLAN
        feishu._plan = ["先看报价单"]
        feishu._persist_plan()
        conv = app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff")

        app.web_repl = _web_repl(app)
        w.session_use(app, conv.id)
        assert is_planning(app) is True, "切过去还在规划中，不能悄悄退回 build"

    def test_the_other_line_keeps_its_own_state(self, app: App) -> None:
        """切走**不删**上一条线的状态：切回来接得上（位置口径的旧行为是删）。"""
        repl = self._feishu_repl(app)
        repl._pending = _Pending("A 线在等回答", "action", ())
        repl._persist_state()
        first = app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff")

        _run(repl, "/session new B 线")
        assert app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff").id != first.id

        # 切回 A：`/session use` 的序号来自同一屏，A 是第 2 条。
        out = _run(repl, "/session use 2")
        assert app.conversations.by_key(CHANNEL_FEISHU, "oc_handoff").id == first.id
        assert "A 线在等回答" in out, (
            "切回来要提醒「这条还有一句在等你答」—— 否则用户不知道刚才答到哪"
        )

    def test_list_shows_other_channels_with_a_label(self, app: App) -> None:
        """列表不按通道过滤（否则切走的那条会从屏上消失，切错了也回不来）。"""
        app.conversations.open(CHANNEL_TERMINAL, "terminal:local", title="终端那条")
        out = _run(_repl(app), "/session")
        assert "终端那条" in out
        assert "[终端]" in out, "多通道同屏时必须标出处，否则认不出哪条是哪条"


class TestArchive:
    """归档（V1.248）：收起来，但一句都不删。

    与「删除」分开守：这一组钉的是**可撤销**的那一半 —— 归档之后流水还在、
    `unarchive` 放得回来；序号仍是「上一屏的第几条」（`list all` 之后
    `archive 10` 必须认那一屏，否则收错会话而且不报错）。
    """

    def test_archived_line_leaves_the_default_view_but_not_the_database(
        self, app: App
    ) -> None:
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 要收起来的")
        target = log.by_key(CHANNEL_FEISHU, "oc_main")
        log.append(target.id, "user", "这句话必须还在")

        out = _run(repl, "/session archive 1")
        assert "已归档" in out
        assert "要收起来的" not in _run(repl, "/session"), "归档了就不该出现在默认屏"
        assert "要收起来的" in _run(repl, "/session list all"), "但 list all 里要看得到"

        back = log.by_id(target.id)
        assert back is not None, "归档不是删除：行必须还在"
        assert back.archived_at, "归档时间要落库"
        assert log.recent(target.id), "流水一句都不能少"

    def test_archiving_the_bound_line_moves_the_position_away(self, app: App) -> None:
        """正被指着的线被收起来 → 位置先挪到新线。

        不挪的症状：`/session list` 里「现在」标记凭空消失，没有一句话解释。
        """
        log = app.conversations
        repl = _repl(app)
        _run(repl, "/session new 正指着的")
        before = log.by_key(CHANNEL_FEISHU, "oc_main")

        out = _run(repl, "/session archive 1")
        after = log.by_key(CHANNEL_FEISHU, "oc_main")
        assert before.id != after.id, "位置不能继续指着一条看不见的线"
        assert "开了一条新的" in out, "换了线必须说出来"
        assert log.by_id(before.id).archived_at

    def test_unarchive_puts_it_back(self, app: App) -> None:
        repl = _repl(app)
        _run(repl, "/session new 放回来")
        _run(repl, "/session archive 1")
        # 归档的那条已不在默认屏 —— 要放回来先看一眼全部（这正是 `list all`
        # 存在的理由：看不见的东西没法恢复）。
        assert "放回来" not in _run(repl, "/session")
        out = _run(repl, "/session list all")
        assert "（已归档 2026-" in out, (
            "归档行要标出来，还得带上「什么时候收的」—— 只写「已归档」回答不了"
            "「这条是不是早该删了」，而那是用户看这一屏的真实问题"
        )
        # 序号从屏上读，不猜 —— 归档那条现在是第几条，由列表自己说。
        idx = next(
            line.split(".")[0].strip()
            for line in out.splitlines()
            if "放回来" in line
        )
        assert "放回" in _run(repl, f"/session unarchive {idx}")
        assert "放回来" in _run(repl, "/session"), "放回来之后要回到默认屏"

    def test_numbers_follow_the_screen_you_just_printed(self, app: App) -> None:
        """`list all` 之后敲 `archive 2`，认的是**那一屏**的第 2 条。

        两屏的第 2 条是**不同**的会话（一屏含归档）。各子命令自己按默认屏算
        不会抛异常，只会**收错会话** —— 而用户以为收的是眼前第 2 条。
        """
        log = app.conversations
        for i in (1, 2, 3):
            log.open(CHANNEL_TERMINAL, f"terminal:{i}", title=f"线{i}")
        # 先把「线3」收起来，让两屏错开一位：默认屏 = 线2、线1；全部屏 = 线3、线2、线1
        third = [c for c in log.list_recent(limit=50) if c.title == "线3"][0]
        log.archive(third.id)

        repl = _repl(app)
        _run(repl, "/session list all")
        out = _run(repl, "/session archive 2")

        archived = [c for c in log.list_recent(limit=50, include_archived=True)
                    if c.archived_at]
        names = sorted(c.title for c in archived)
        assert names == ["线2", "线3"], f"收错了：{names}"
        assert "线2" in out

    def test_archiving_does_not_bump_it_to_the_top(self, app: App) -> None:
        """归档是「收进抽屉」，不是「又聊了一句」—— 不该改 `updated_at`。"""
        log = app.conversations
        conv = log.open(CHANNEL_TERMINAL, "terminal:local", title="老线")
        before = conv.updated_at
        log.archive(conv.id)
        assert log.by_id(conv.id).updated_at == before

    def test_archive_is_idempotent_and_keeps_the_first_time(self, app: App) -> None:
        """重复归档不刷新「什么时候收起来的」。

        用一个**每次问都往前走一秒**的时钟来验，而不是 ``time.sleep`` ——
        睡一秒只证明「两次调用相隔一秒」，证明不了那条 `AND archived_at = ''`
        的守卫在起作用（时钟真走了，守卫没写在 SQL 里，断言照样会绿）。
        """
        import datetime

        from freeagent.services.conversation_log import ConversationLog

        class _Tick:
            def __init__(self) -> None:
                self.t = datetime.datetime(2026, 1, 1, 12, 0, 0)

            def now(self):
                self.t += datetime.timedelta(seconds=1)
                return self.t

        log = ConversationLog(app.conn, _Tick())
        conv = log.open(CHANNEL_TERMINAL, "terminal:tick", title="线")
        log.archive(conv.id)
        first = log.by_id(conv.id).archived_at
        log.archive(conv.id)
        assert log.by_id(conv.id).archived_at == first, "重复归档不该刷新时间"


class TestArchiveOnWeb:
    def test_default_view_hides_archived_and_all_shows_them(self, app: App) -> None:
        from freeagent.web import endpoints_sessions as read

        log = app.conversations
        conv = log.open(CHANNEL_WEB, "web", title="收起来的那条")
        log.archive(conv.id)

        assert read.sessions(app, {})["items"] == []
        items = read.sessions(app, {"all": ["1"]})["items"]
        assert [i["archived"] for i in items] == [True]

    def test_use_brings_an_archived_line_back(self, app: App) -> None:
        """「在这条上接着说」= 要用它了，顺手放回列表。

        不放回的症状：切换成功，但「现在」标记指向一条默认视图里看不见的
        会话 —— 用户以为没切过去。
        """
        from freeagent.web import endpoints_sessions_write as w
        from freeagent.web.commands import _web_repl

        conv = app.conversations.open(CHANNEL_WEB, "web", title="归档的")
        app.conversations.archive(conv.id)
        app.web_repl = _web_repl(app)
        w.session_use(app, conv.id)
        assert not app.conversations.by_id(conv.id).archived_at

    def test_archiving_the_current_web_line_moves_it_away(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w
        from freeagent.web.commands import _web_repl

        conv = app.conversations.open(CHANNEL_WEB, "web", title="正指着的")
        app.web_repl = _web_repl(app)
        w.session_archive(app, conv.id)
        bound = app.conversations.by_key(CHANNEL_WEB, "web")
        assert bound.id != conv.id, "位置不能继续指着一条看不见的线"
        assert app.conversations.by_id(conv.id).archived_at


class TestPurge:
    """删除（V1.249 / 〇.10.13）：唯一撤不回来的那一个。

    三条钉：**必须先看后果**（不带 confirm 一句都不删）、**有位置指着就不删**
    （删绑定等于悄悄改身份，那一步得人来做）、**删得干净**（流水/根登记/状态
    行都不留孤儿）。
    """

    def _line(self, app: App, title: str = "要删的那条") -> str:
        """造一条「不在任何位置上」的线：先绑 web 再 reopen 走。"""
        log = app.conversations
        conv = log.open(CHANNEL_WEB, "web", title=title)
        log.append(conv.id, "user", "第一句")
        log.append(conv.id, "bot", "第二句")
        log.reopen(CHANNEL_WEB, "web", title="新的那条")
        return conv.id

    def test_without_confirm_nothing_is_deleted(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        cid = self._line(app)
        out = w.session_purge(app, cid, {})
        assert out["ok"] is False and out["need"] == "confirm"
        assert out["will_delete"]["turns"] == 2, "先得说清会删掉几句"
        assert app.conversations.by_id(cid) is not None, "没确认就不许动"

    def test_with_confirm_it_is_really_gone(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        cid = self._line(app)
        out = w.session_purge(app, cid, {"confirm": True})
        assert out["ok"] is True and out["deleted"]["turns"] == 2
        assert app.conversations.by_id(cid) is None
        left = app.conn.execute(
            "SELECT COUNT(*) FROM conversation_turns WHERE conversation_id = ?",
            (cid,),
        ).fetchone()[0]
        assert left == 0, "流水要跟着走（ON DELETE CASCADE）"

    def test_a_bound_line_is_refused_and_says_what_to_do(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        conv = app.conversations.open(CHANNEL_WEB, "web", title="正指着的")
        with pytest.raises(Exception) as err:
            w.session_purge(app, conv.id, {"confirm": True})
        assert "先切到别的会话" in str(err.value)
        assert app.conversations.by_id(conv.id) is not None, "拒绝就必须一句不删"

    def test_state_rows_for_that_line_go_too(self, app: App) -> None:
        """`repl_state` / `plan_sessions` 没有外键，不显式删就留孤儿行。"""
        from freeagent.web import endpoints_sessions_write as w

        cid = self._line(app)
        app.conn.execute(
            "INSERT INTO repl_state (session_key, pending_text, pending_kind,"
            " last_items, updated_at) VALUES (?, '', '', '[]', '2026-01-01T00:00:00')",
            (cid,),
        )
        app.conn.commit()
        w.session_purge(app, cid, {"confirm": True})
        left = app.conn.execute(
            "SELECT COUNT(*) FROM repl_state WHERE session_key = ?", (cid,)
        ).fetchone()[0]
        assert left == 0

class TestDeleteInChat:
    """「删掉这条会话」在聊天里问起来 → 只给去处（V1.251）。

    删除是这条线唯一撤不回来的动作，只有 Web 入口、要两次点头（V1.249）。
    但它**没有命令**，于是这句话此前会走 `_natural` 被记成一条事务 ——
    用户会以为自己已经删了。这组钉两件：认出来时指到网页、且**一句不建**；
    只是「提了一句」的句子不许被这条规则截走（V1.229 的老坑）。
    """

    def test_asking_to_delete_points_at_the_web_and_creates_nothing(
        self, app: App
    ) -> None:
        repl = _repl(app)
        out = _run(repl, "删掉这条会话")
        assert "网页" in out and "回顾" in out, "要说清去哪儿删"
        assert app.tasks.list_all() == [], "不许把这句话记成一件正事"

    def test_punctuation_and_case_do_not_defeat_it(self, app: App) -> None:
        repl = _repl(app)
        assert "网页" in _run(repl, "删掉会话。")
        assert "网页" in _run(repl, "Delete this session")

    def test_a_sentence_that_merely_mentions_it_is_still_a_task(
        self, app: App
    ) -> None:
        """整句封闭集，不是包含匹配 —— 多一个字就该走记事那条路。"""
        repl = _repl(app)
        out = _run(repl, "删掉会话之前的草稿先看一眼")
        assert "回顾" not in out, "这不是一个删除请求，别截走"
