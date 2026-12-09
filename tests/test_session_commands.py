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

import io

import pytest

from freeagent.app import App
from freeagent.cli.app import (
    CHANNEL_FEISHU,
    CHANNEL_TERMINAL,
    CHANNEL_WEB,
    Repl,
    _ChannelCtx,
)
from freeagent.services.channel import ChannelService


def _repl(app: App, chat_id: str = "oc_main") -> Repl:
    return Repl(
        app,
        out=io.StringIO(),
        channel_ctx=_ChannelCtx(
            chat_id=chat_id, sender_open_id="ou_alice", channel=CHANNEL_FEISHU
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

        各算一次（比如一边按 channel 过滤、一边不过滤）就会「照着序号敲过去
        却是另一条」—— 那种错不抛异常，只答非所问。
        """
        log = app.conversations
        # 先垫一条别的通道，逼出「过滤没过滤」的差别
        log.open(CHANNEL_TERMINAL, "terminal:local", title="终端那条")
        repl = _repl(app)
        _run(repl, "/session new 甲")
        _run(repl, "/session new 乙")

        out = _run(repl, "/session use 2")
        assert "甲" in out, "第 2 条应当是「甲」，终端那条不该占位"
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

    def test_use_refuses_a_conversation_from_another_channel(self, app: App) -> None:
        """跨通道切换会让流水合并而指代不合并 —— 断在半截还不说原因。

        所以这里**明确拒绝**并指出原通道：那是一条能走的路，不是死胡同。
        """
        from freeagent.domain import FreeAgentError
        from freeagent.web import endpoints_sessions_write as w

        feishu = app.conversations.open("feishu", "oc_1", title="飞书那条")
        with pytest.raises(FreeAgentError) as caught:
            w.session_use(app, feishu.id)
        assert "feishu" in str(caught.value)

    def test_rename_rejects_an_empty_title(self, app: App) -> None:
        from freeagent.domain import FreeAgentError
        from freeagent.web import endpoints_sessions_write as w

        conv = app.conversations.open(CHANNEL_WEB, w.KEY, title="有名字")
        with pytest.raises(FreeAgentError):
            w.session_rename(app, conv.id, {"title": "   "})

    def test_switch_forgets_web_repl_references(self, app: App) -> None:
        from freeagent.web import endpoints_sessions_write as w

        app.web_repl = _repl(app, chat_id="web")
        app.web_repl._last_items = ["task-1"]
        w.session_new(app, {})
        assert app.web_repl._last_items == []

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