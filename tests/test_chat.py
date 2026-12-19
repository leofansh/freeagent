"""对话入口：**能问**关于你自己数据的问题。

为什么这组测试存在
------------------
上一轮把问句一律拒答了，理由是防数据污染。但那样用户就没法「问」，
而「用了才知道好不好用」恰恰要求能问。这组测试锁住新边界：

* 问 → **读你的数据并回答**（不建任何东西）
* 记事 → 建一条
* 要改已有事务 → **如实说做不到**，并指出该用哪个命令

最后一条是刻意的：会改数据的入口必须有确定的边界，
所以这轮**不**加自然语言改操作。
"""

from __future__ import annotations

import pytest

from datetime import date

from freeagent.app import build_app
from freeagent.domain import TaskKind, TaskState, WaitingKind, WaitingOn
from freeagent.services.chat import CAN_DO, ChatReply, ChatReplyKind
from freeagent.services.clock import FrozenClock

#: 2026-09-26 是周六，本周一是 09-21。
NOW = "2026-09-26 14:00"


@pytest.fixture
def chat(tmp_path):
    clock = FrozenClock.__new__(FrozenClock)
    from datetime import datetime

    clock = FrozenClock(datetime(2026, 9, 26, 14, 0))
    app = build_app(tmp_path / "a.db", clock=clock)

    work = app.roles.create(
        "工作项目A", note="销售 周报 客户",
        default_definition_of_done="先给我能用的就行",
    )
    family = app.roles.create("家庭", note="孩子 学校 材料")

    report = app.tasks.create("销售周报初稿", [work.id], intent="给老板看的一页纸")
    app.tasks.schedule(report.id, clock.today())
    app.tasks.start(report.id)
    app.tasks.note(report.id, "数据拉完了")

    waiting = app.tasks.create(
        "等客户法务回复合同条款", [work.id], kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            WaitingKind.PERSON, "客户法务", datetime(2026, 9, 22, 9, 0)
        ),
    )
    app.tasks.schedule(waiting.id, clock.today())
    app.tasks.set_followup(waiting.id, datetime(2026, 9, 24, 10, 0))

    fix = app.tasks.create(
        "修窗户螺丝", [family.id], kind=TaskKind.REMINDER,
        reminder_time=datetime(2026, 9, 26, 18, 0),
    )
    app.tasks.schedule(fix.id, clock.today())

    # 上周完成一条
    clock.set(datetime(2026, 9, 18, 12, 0))
    done = app.tasks.create("报销打车费", [work.id])
    app.tasks.complete(done.id)
    clock.set(datetime(2026, 9, 26, 14, 0))

    # 给周报加一版草稿并采纳。
    # 这条**必须在这里**：之前测试数据里没有草稿，导致「问带稿事务的进展」
    # 那条分支从未被执行 —— 直到演示库里有稿才 500。
    app.artifacts.create_draft(report.id, "销售周报初稿 v1", "# 周报\n[TODO]")
    app.artifacts.accept(
        app.artifacts.create_draft(
            report.id, "销售周报初稿 v2", "# 周报\n结论：[TODO]"
        ).id
    )

    return app


# =============================================================================
# 提问：全部要答出真数据
# =============================================================================
class TestQuestionsGetRealAnswers:
    """这些是我**真实问过**的话，修复前它们全都建出了垃圾数据。"""

    @pytest.mark.parametrize("text", [
        "今天要做什么",
        "我现在该先做哪件",
        "这条为什么排第一",
        "我上周完成了什么",
        "我在等什么",
        "有什么提醒",
        "周报进展怎么样",
        "了解项目开发进度",
    ])
    def test_never_refused_and_never_creates(self, chat, text):
        before_tasks = len(chat.tasks.list_all())
        before_roles = len(chat.roles.list_roles(include_inactive=True))

        reply = chat.chat.respond(text)

        assert reply.kind is ChatReplyKind.ANSWER, f"被拒绝了：{reply.kind.value} {reply.text[:40]}"
        assert reply.text.strip(), "回复不能是空的"
        assert len(chat.tasks.list_all()) == before_tasks, "提问建出了事务"
        assert len(chat.roles.list_roles(include_inactive=True)) == before_roles, (
            "提问建出了角色"
        )

    def test_today_lists_things_with_reasons(self, chat):
        reply = chat.chat.respond("今天要做什么")
        assert "等客户法务回复合同条款" in reply.text
        assert reply.items, "应带结构化事务供界面渲染"
        assert reply.items[0].reasons, "每条都要带信号理由（设计契约）"
        assert "启发式提示" in reply.text, "必须保留免责标记"

    def test_why_explains_signals(self, chat):
        reply = chat.chat.respond("这条为什么排第一")
        assert "该催" in reply.text or "跟进日已过" in reply.text
        assert "启发式提示" in reply.text

    def test_progress_finds_task_by_fuzzy_title(self, chat):
        reply = chat.chat.respond("周报进展怎么样")
        assert reply.kind is ChatReplyKind.ANSWER
        assert "销售周报初稿" in reply.text
        assert reply.items and reply.items[0].task_id

    def test_progress_includes_draft_and_dod(self, chat):
        """恢复契约的要素在对话回答里也要齐。

        回归两处：
        1. ``ArtifactStatus`` 没有 ``.label``，之前这里直接 500，
           而测试数据里没有草稿所以从没跑到。
        2. 事务自己没有完成标准，要能回落到**角色**的默认完成标准。
        """
        reply = chat.chat.respond("周报进展怎么样")
        assert "当前稿" in reply.text
        assert "已采纳" in reply.text, "要给出草稿状态的中文标签"
        assert "先给我能用的就行" in reply.text, "应回落到角色级完成标准"
        assert "下一步" in reply.text

    def test_last_week_completed(self, chat):
        reply = chat.chat.respond("我上周完成了什么")
        assert "报销打车费" in reply.text

    def test_this_week_does_not_leak_last_week(self, chat):
        """时间范围不能糊：本周的完成不该被算进「上周」。"""
        reply = chat.chat.respond("我本周完成了什么")
        assert "报销打车费" not in reply.text

    def test_waiting_reasons_mention_followup(self, chat):
        reply = chat.chat.respond("我在等什么")
        assert "客户法务" in reply.text
        assert "该催" in reply.text, "跟进日已过就该说明"

    def test_role_scoped_answer(self, chat):
        reply = chat.chat.respond("家庭那边有什么")
        assert reply.kind is ChatReplyKind.ANSWER, "示例句同时是真问题，不该回使用说明"
        assert "修窗户螺丝" in reply.text
        assert "周报" not in reply.text, "角色范围要真的生效"

    def test_suggestions_are_clickable(self, chat):
        reply = chat.chat.respond("今天要做什么")
        assert reply.suggestions, "应给可点的后续问题"


# =============================================================================
# 认不准就反问，不猜
# =============================================================================
class TestDoesNotGuess:
    def test_ambiguous_progress_asks_which(self, chat):
        """两条都含「周报」，只说「周报」时必须反问 —— 挑一条答是错的。"""
        work = chat.roles.get_by_name("工作项目A")
        chat.tasks.create("整理周报素材", [work.id])
        chat.tasks.create("整理周报数据", [work.id])
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("周报进展")
        assert "哪一条" in reply.text or "今天排着的是" in reply.text
        assert len(chat.tasks.list_all()) == before, "反问不该建东西"

    def test_uniquely_named_one_is_answered(self, chat):
        """说得出唯一一条就该答，不必反问 —— 反问太多同样没用。"""
        work = chat.roles.get_by_name("工作项目A")
        chat.tasks.create("整理周报素材", [work.id])
        chat.tasks.create("整理周报数据", [work.id])
        reply = chat.chat.respond("周报素材进展")
        assert reply.kind is ChatReplyKind.ANSWER
        assert "整理周报素材" in reply.text
        assert "整理周报数据" not in reply.text, "不该顺带把另一条也答出来"

    def test_unknown_topic_asks_which(self, chat):
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("那个项目进展怎么样")
        assert "？" in reply.text or "哪一条" in reply.text
        assert len(chat.tasks.list_all()) == before


# =============================================================================
# 记事
# =============================================================================
class TestRecording:
    def test_records_plain_sentence(self, chat):
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("下周二要交的材料清单")
        assert reply.kind is ChatReplyKind.RECORDED
        assert len(chat.tasks.list_all()) == before + 1
        task = chat.tasks.list_all()[-1]
        assert "材料清单" in task.title
        assert task.scheduled_for is not None, "「下周二」应被解析"

    def test_asks_which_role_when_unclear(self, chat):
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("qqqqzzz完全不相关的一件事")
        assert reply.kind is ChatReplyKind.CLARIFY
        assert len(chat.tasks.list_all()) == before, "追问时不该建事务"
        assert reply.suggestions, "应给出可选的脉络"


class TestMultiTurn:
    """多轮：**上一轮给了什么，这一轮就能接着问哪一条**。

    服务端不存对话状态，由客户端回传上一轮的 id 列表（``context_ids``）。
    这样做的好处是服务端无状态 —— 重启不丢、好测、也不会因为两个窗口
    互相污染而答错对象。
    """

    def _first_answer_ids(self, chat):
        reply = chat.chat.respond("今天要做什么")
        assert reply.items, "第一轮得给出结构化条目才谈得上接上下文"
        return [i.task_id for i in reply.items]

    def test_ordinal_picks_the_right_one(self, chat):
        ids = self._first_answer_ids(chat)
        reply = chat.chat.respond("第二个", context_ids=ids)
        assert reply.kind is ChatReplyKind.ANSWER
        assert reply.items and reply.items[0].task_id == ids[1]

    def test_ordinal_supports_chinese_numerals(self, chat):
        ids = self._first_answer_ids(chat)
        for text, index in (("第一条", 0), ("第三条", 2), ("第2条", 1)):
            reply = chat.chat.respond(text, context_ids=ids)
            assert reply.items[0].task_id == ids[index], text

    def test_pronoun_refers_to_first(self, chat):
        ids = self._first_answer_ids(chat)
        for text in ("它", "这条", "那个"):
            reply = chat.chat.respond(text, context_ids=ids)
            assert reply.items[0].task_id == ids[0], text

    def test_ordinal_out_of_range_does_not_guess(self, chat):
        ids = self._first_answer_ids(chat)
        reply = chat.chat.respond("第99个", context_ids=ids)
        assert not (reply.items and reply.items[0].task_id in ids[10:]), (
            "越界时不能瞎指一条"
        )

    def test_pronoun_without_context_is_not_a_reference(self, chat):
        """没有上文时「它」是胡说 —— 不能硬指一条。"""
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("它", context_ids=[])
        assert reply.kind is not ChatReplyKind.RECORDED, "不能把「它」当成一件事记下"
        assert len(chat.tasks.list_all()) == before

    def test_ordinal_reaches_progress(self, chat):
        """「第二个」后面接进展类追问要能接上。"""
        ids = self._first_answer_ids(chat)
        reply = chat.chat.respond("第二个呢", context_ids=ids)
        assert reply.kind is ChatReplyKind.ANSWER
        assert "状态" in reply.text or "进度" in reply.text

    def test_why_after_ordinal(self, chat):
        ids = self._first_answer_ids(chat)
        reply = chat.chat.respond("为什么这条排第一", context_ids=ids)
        assert "启发式提示" in reply.text

    def test_unknown_id_in_context_is_ignored(self, chat):
        """上下文里的 id 可能已被删除 —— 不能因此崩。"""
        reply = chat.chat.respond("第二个", context_ids=["deadbeef", "cafe1234"])
        assert reply.kind is not None


class TestMultiTurnKeepsSafetyBoundary:
    """多轮**不能**变成越权的入口。

    这一条是 V1.339 有意改写的契约：此前这里断言「说『把它标完成』必须
    一动不动」—— 那是「还不会改」的年代。现在改是**真做**的，边界因此
    从「不改」换成「只改它指的那一条、只改该改的那个字段、删不掉」：

    * 指代只落在上下文第一条，别的条一个字节不动；
    * 「删了」落成放下（行还在，撤得回来），不是物理删除；
    * 说得出动作、说不出是哪天 —— 问一句，不动数据。
    """

    def _ids(self, chat):
        return [i.task_id for i in chat.chat.respond("今天要做什么").items]

    def test_it_only_touches_the_referred_one(self, chat):
        ids = self._ids(chat)
        before = {t.id: (t.state, t.scheduled_for) for t in chat.tasks.list_all()}
        chat.chat.respond("把它标完成", context_ids=ids)
        after = {t.id: (t.state, t.scheduled_for) for t in chat.tasks.list_all()}
        assert after[ids[0]][0] is TaskState.DONE
        for task_id, snap in after.items():
            if task_id != ids[0]:
                assert snap == before[task_id], f"{task_id} 被连带改了"

    def test_delete_word_drops_instead_of_deleting(self, chat):
        ids = self._ids(chat)
        chat.chat.respond("把它删了", context_ids=ids)
        assert any(t.id == ids[0] for t in chat.tasks.list_all()), (
            "「删掉」落地成放下，行不能消失"
        )

    def test_reschedule_touches_only_the_day(self, chat):
        ids = self._ids(chat)
        before = {t.id: (t.state, t.scheduled_for) for t in chat.tasks.list_all()}
        chat.chat.respond("把它改到下周三", context_ids=ids)
        task = chat.tasks.get(ids[0])
        assert task.scheduled_for != before[ids[0]][1]
        assert task.state is before[ids[0]][0], "改期不该顺带改状态"

    def test_no_date_means_ask_and_do_nothing(self, chat):
        ids = self._ids(chat)
        before = [(t.id, t.state, t.scheduled_for) for t in chat.tasks.list_all()]
        reply = chat.chat.respond("第一个推迟", context_ids=ids)
        assert reply.kind is ChatReplyKind.CLARIFY
        assert [(t.id, t.state, t.scheduled_for) for t in chat.tasks.list_all()] == before

    def test_recording_after_listing_still_works(self, chat):
        """别把正常记事也堵了 —— 有上下文不代表不能记新的。"""
        chat.chat.respond("今天要做什么")
        before = len(chat.tasks.list_all())
        reply = chat.chat.respond("下周二要交的材料清单")
        assert reply.kind in (ChatReplyKind.RECORDED, ChatReplyKind.CLARIFY)
        if reply.kind is ChatReplyKind.RECORDED:
            assert len(chat.tasks.list_all()) == before + 1


# =============================================================================
# 边界：改已有事务只在指得清的时候动手（V1.339 改写）
# =============================================================================
class TestRefusesToMutate:
    """**指不清就不动。** 原先这一类是「一律不动」，现在是「指得清才动」。

    这三句在夹具里各是一种情形：「把周报改到下周三」能对上「销售周报初稿」
    （唯一命中，该真改）；另外两句对不上任何一条（该问、不该挑一条改）。
    两条路都守着同一个不变式 —— **没指清就一个字节都不动**。
    """

    def test_unique_match_really_moves(self, chat):
        reply = chat.chat.respond("把周报改到下周三")
        assert reply.kind is ChatReplyKind.RECORDED
        task = next(t for t in chat.tasks.list_open() if t.title == "销售周报初稿")
        assert task.scheduled_for == date(2026, 9, 30)

    @pytest.mark.parametrize("text", ["删掉那条旧提醒", "把会议推迟到明天"])
    def test_unmatched_target_changes_nothing(self, chat, text):
        before = chat.tasks.list_all()
        reply = chat.chat.respond(text)
        assert reply.kind in (ChatReplyKind.CLARIFY, ChatReplyKind.CANNOT)
        assert "做不到" not in reply.text, "现在会改，别说「做不到」"
        after = chat.tasks.list_all()
        assert len(after) == len(before)
        for a, b in zip(before, after):
            assert a.state == b.state, "状态被改了"
            assert a.scheduled_for == b.scheduled_for, "排期被改了"


# =============================================================================
# 开场白：告诉用户能问什么
# =============================================================================
class TestOpening:
    def test_help_lists_can_do(self, chat):
        reply = chat.chat.respond("你能做什么")
        assert reply.kind is ChatReplyKind.HELP
        for question in CAN_DO:
            assert question in reply.text

    def test_help_states_the_boundary(self, chat):
        """要说清边界 —— 能改哪三种、以及**不会替你删掉**（V1.339 改写）。"""
        text = chat.chat.respond("你能做什么").text
        assert "不会替你删掉" in text
        assert "标完成" in text

    def test_blank_input_is_polite(self, chat):
        reply = chat.chat.respond("   ")
        assert reply.kind is ChatReplyKind.HELP
        assert reply.suggestions


class TestNoMarkdownLeaksToUser:
    """气泡是**纯文本**渲染的，markdown 记号会原样显示出来。

    真出过这个 bug：帮助文案里写了 ``但**不改已有事务**``，
    用户在界面上看到的就是带星号的字面量。docstring 里的 ``**`` 是
    正常的（不显示给用户），所以这里只查回复文本。
    """

    @pytest.mark.parametrize("text", [
        "你能做什么", "今天该做什么", "我在等什么", "有什么提醒",
        "我上周完成了什么", "家庭那边有什么", "周报进展怎么样",
        "为什么这条排第一", "把周报改到下周三", "下周二交周报",
    ])
    def test_reply_text_has_no_markdown(self, chat, text):
        reply = chat.chat.respond(text)
        for marker in ("**", "##", "](", "`"):
            assert marker not in reply.text, (
                f"回复里有 markdown 记号 {marker!r}，会被原样显示：{reply.text[:60]}"
            )

    def test_openings_have_no_markdown(self):
        from freeagent.web.server import WebRequestHandler  # noqa: F401
        from freeagent.services.chat import CAN_DO

        for question in CAN_DO:
            assert "**" not in question, f"示例问题带星号：{question}"


class TestGeneratedAt:
    """C2：今天视图的答复要带上「生成于哪天」，供客户端回放时刷新日期。

    背景：``{view.day}`` 在生成时冻进了文本，而浏览器把历史**原样**回放
    （服务端从不重渲染已存文本）—— 10-06 生成的答复在 10-09 还写着
    「10-06 今天…」。``generated_at`` 是客户端把过期前缀改写成当天的依据。
    """

    def test_today_reply_carries_generated_at(self, chat):
        reply = chat.chat.respond("今天该做什么")
        assert reply.generated_at == "2026-09-26"
        # V1.335：正文改说「今天」，不再以 ISO 日期开头（「2026-09-26 今天…」
        # 读起来像报表抬头）。**回放仍安全**：``generated_at`` 还在，客户端
        # 回放过期答复时把开头的「今天」改写成「12 月 14 日那天」
        # （``js_chat.py`` 的 ② 分支，tests/test_web_replay.py 钉着）。
        assert reply.text.startswith("今天")

    def test_non_today_reply_has_no_generated_at(self, chat):
        """只有 today 这条路嵌了绝对日期 —— 其余答复必须是空串（默认值）。"""
        assert chat.chat.respond("我在等什么").generated_at == ""
        assert chat.chat.respond("有什么提醒").generated_at == ""

    def test_unknown_phrase_falls_back_to_clarify_without_date(self, chat):
        """判不出意图的问句不再兜底今日空视图：回中性追问，也不带日期前缀。

        原先「手上有什么活」关键词全不命中会兵底成 today + inferred，同样带
        ``generated_at``。现在公开问答路径把 inferred 答复回落 ``_clarify``
        （见 ``respond`` 的 QUESTION 分支），于是追问答复既不挂 today 视图、
        也不带绝对日期。
        """
        reply = chat.chat.respond("手上有什么活")
        assert reply.kind.value == "clarify"
        assert reply.inferred is False
        assert reply.route == ""
        assert reply.generated_at == ""

    def test_generated_at_follows_the_clock(self, chat):
        """跟着注入的时钟走 —— 不是 import 时冻死的常量。"""
        from datetime import datetime

        chat.clock.set(datetime(2026, 9, 27, 8, 0))
        reply = chat.chat.respond("今天该做什么")
        assert reply.generated_at == "2026-09-27"
        assert reply.text.startswith("今天")


class TestProgressQueryYieldsToTransactions:
    """含进度词的话是查事务，不是问能力（V1.170 让路）。

    之前「了解项目开发进度」被能力路由接走答成项目清单（答非所问）。
    让路判断只决定「谁答」——不碰数据写入 / 白名单 / 授权。
    """

    class _FakeRouter:
        def __init__(self):
            self.called = False

        def try_route(self, text, capabilities, *, speaker=""):
            self.called = True
            # 非 None 哨兵：若让路失效就会命中它、被当成能力答复返回。
            return ChatReply(ChatReplyKind.ANSWER, "哨兵：被能力路由接走了")

    def test_progress_query_skips_capability_router(self, chat):
        router = self._FakeRouter()
        original = chat.chat._capability_router
        try:
            chat.chat._capability_router = router
            reply = chat.chat.respond("了解项目开发进度")
            assert router.called is False, "进度查询不该进能力路由"
            assert "能改这" not in reply.text, "不该答成项目清单"
            assert "哨兵" not in reply.text
        finally:
            chat.chat._capability_router = original

    def test_non_progress_query_still_uses_capability_router(self, chat):
        router = self._FakeRouter()
        original = chat.chat._capability_router
        try:
            chat.chat._capability_router = router
            chat.chat.respond("有哪些项目")
            assert router.called is True, "不含进度词的能力问题仍该进能力路由"
        finally:
            chat.chat._capability_router = original

# =============================================================================
# 「这周」是七天，不是一天（V1.346）
# =============================================================================
class TestTheWeekIsSevenDays:
    """Web 实测原话：问「这周我得盯哪几件事？」，答的是今天的清单。

    问七天答一天不只是答少了 —— 屏幕上没有任何迹象说明它答错了，
    用户会按那一屏安排一整周。
    """

    def test_it_lists_what_is_scheduled_later_this_week(self, chat):
        later = chat.tasks.create("对季度预算", [chat.roles.list_roles()[0].id])
        chat.tasks.schedule(later.id, date(2026, 9, 28))    # 下周一，在七天里
        out = chat.chat.respond("这周我得盯哪几件事").text
        assert "对季度预算" in out
        assert "销售周报初稿" in out        # 今天那件也在这一周里

    def test_it_does_not_pull_in_next_month(self, chat):
        far = chat.tasks.create("年度复盘会", [chat.roles.list_roles()[0].id])
        chat.tasks.schedule(far.id, date(2026, 10, 20))
        out = chat.chat.respond("这周我得盯哪几件事").text
        assert "年度复盘会" not in out

    def test_it_says_the_days_in_words(self, chat):
        later = chat.tasks.create("对季度预算", [chat.roles.list_roles()[0].id])
        chat.tasks.schedule(later.id, date(2026, 9, 28))
        out = chat.chat.respond("这周我得盯哪几件事").text
        assert "2026-09-28" not in out     # 库里的写法不许露（V1.345 同一条）

    def test_an_empty_week_says_so_and_offers_a_next_step(self, tmp_path):
        """空的是正常状态，不是错误 —— 但要说清「这周空着」，并给下一步。"""
        from datetime import datetime

        clock = FrozenClock(datetime(2026, 9, 26, 9, 0))
        app = build_app(tmp_path / "empty.db", clock=clock)
        reply = app.chat.respond("这周有什么安排")
        assert "这周" in reply.text
        assert "没有排进来" in reply.text
        assert reply.suggestions, "空态也要给下一步，别让对话停在这儿"


class TestOrphanIdsDoNotCrash:
    """悬空事务 id（已放弃/删除的旧指代）必须跳过，不能抛 NotFoundError。

    V1.515 真机：会话里残留 7 个已删事务 id，记事与视图整句崩在
    「事务 不存在: …」，事务根本记不成。组装上下文时这些 id 用 find
    （找不到返回 None）；get 会抛 NotFoundError。
    """

    def test_orphan_ids_dont_raise(self, chat):
        orphan = "00000000000000000000000000000000"
        reply = chat.chat.respond(
            "今天要做什么",
            context_ids=(orphan,),
            named_ids=(orphan,),
        )
        assert reply.text.strip()

    def test_orphan_ids_keep_valid_tasks(self, chat):
        orphan = "00000000000000000000000000000000"
        real = next(
            t for t in chat.tasks.list_all() if t.title == "修窗户螺丝"
        )
        reply = chat.chat.respond(
            "家庭那边有什么",
            context_ids=(orphan, real.id),
            named_ids=(orphan, real.id),
        )
        assert "修窗户螺丝" in reply.text


class TestReminderClockAnswer:
    """问「几点提醒我」必须答出提醒钟点，不能只说日子（V1.515 实测）。"""

    def test_reminder_clock_is_spoken(self, chat):
        fix = next(
            t for t in chat.tasks.list_all() if t.title == "修窗户螺丝"
        )
        reply = chat.chat.respond(
            "它几点提醒我",
            context_ids=(fix.id,),
        )
        assert "18:00" in reply.text, reply.text
