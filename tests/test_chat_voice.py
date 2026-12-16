"""答复像人说话，不像查询结果（V1.335）。

来由是用户的一张真机截图 —— 他问「今天有什么安排?」，拿到的是：

    2026-12-14 有 1 件事，按信号排：
    1. 明天下午三点给张总回电话（23 分）—— 排在今天
    （启发式提示，不是评分）

他的评价只有一句：**「感觉还是像个工具，不是和一个智能体在交流」**。
这句话是对的，而且不是文风问题 —— 那三段分别暴露了三件内部事实：

* ``2026-12-14`` 是数据库里的日期，人问的是「今天」；
* 「按信号排」是排序模块的口径名，用户不知道什么叫信号；
* ``（23 分）`` 是打分器的输出。**分数是内部信号**，用户要知道的是
  「哪件先动、为什么」，给个分数等于让他去理解我们的实现。

所以这一刀只改「怎么说」，不动「排什么」：视图、权重、顺序一个字节都不变。
"""

from __future__ import annotations

import io
from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.services.capture import strip_write_prefix
from freeagent.services.sorting import DISCLAIMER_MARKER as DISCLAIMER_NEEDLE
from freeagent.services.clock import FrozenClock


@pytest.fixture
def app(tmp_path):
    clock = FrozenClock(datetime(2026, 9, 26, 14, 0))
    return build_app(tmp_path / "a.db", clock=clock)


@pytest.fixture
def one(app):
    """今天只有一件 —— 单件不该被编成列表。"""
    role = app.roles.create("工作", note="")
    task = app.tasks.create("给张总回电话", [role.id])
    app.tasks.schedule(task.id, app.clock.today())
    return app


@pytest.fixture
def many(app):
    """今天三件 —— 多件才需要编号。"""
    role = app.roles.create("工作", note="")
    for title in ("给张总回电话", "修窗户螺丝", "写销售周报"):
        task = app.tasks.create(title, [role.id])
        app.tasks.schedule(task.id, app.clock.today())
    return app


class TestOneThing:
    def test_one_thing_is_not_a_list(self, one):
        """只有一件时不分条编号 —— 一条编号列表是报表的形状，不是说话的形状。"""
        text = one.chat.respond("今天有什么安排").text
        assert "今天就一件：" in text
        assert "1." not in text

    def test_no_score_in_the_answer(self, one):
        """分数不进答复。"""
        text = one.chat.respond("今天有什么安排").text
        assert " 分）" not in text and "分，" not in text
        assert "按信号排" not in text

    def test_still_says_it_is_a_heuristic(self, one):
        """免责标记一字不改地留着（12.x 契约：排序必须自报「不是评分」）。"""
        assert DISCLAIMER_NEEDLE in one.chat.respond("今天有什么安排").text


class TestManyThings:
    def test_many_things_are_numbered_with_a_count(self, many):
        text = many.chat.respond("今天有什么安排").text
        assert text.startswith("今天有 3 件")
        assert "\n1. " in text and "\n3. " in text

    def test_each_line_keeps_its_reason(self, many):
        text = many.chat.respond("今天有什么安排").text
        assert "—— " in text, "理由要跟在同一行，不能只留标题"

    def test_disclaimer_is_the_last_line(self, many):
        lines = many.chat.respond("今天有什么安排").text.splitlines()
        assert lines[-1].startswith("（")
        assert DISCLAIMER_NEEDLE in lines[-1]


class TestEmptyDay:
    def test_empty_day_does_not_start_with_an_iso_date(self, app):
        text = app.chat.respond("今天有什么安排").text
        assert text.startswith("今天没有排进来的事务")
        assert "2026-09-26" not in text


class TestWhy:
    def test_why_does_not_lead_with_a_score(self, many):
        reply = many.chat.respond("为什么这条排第一")
        assert "分，来自" not in reply.text
        assert "排在这儿，是因为" in reply.text
        assert DISCLAIMER_NEEDLE in reply.text


class TestDayWords:
    """日期说人话：今天 / 明天 / 昨天 / 具名日期。"""

    def test_today_tomorrow_yesterday(self, app):
        day = app.chat._day_words
        assert day(date(2026, 9, 26)) == "今天"
        assert day(date(2026, 9, 27)) == "明天"
        assert day(date(2026, 9, 25)) == "昨天"

    def test_week_words_are_used_when_they_are_shorter(self, app):
        """V1.389：两周之内说「后天 / 周五 / 下周四」，比月日好认。

        ``9-26`` 是周六，``10-1`` 是下周四 —— 老板心里想的就是「下周四」，
        让他去把「10 月 1 日」换算一遍，那一步本该我做。
        """
        day = app.chat._day_words
        assert day(date(2026, 9, 28)) == "后天"
        assert day(date(2026, 9, 29)) == "大后天"
        assert day(date(2026, 9, 27)) == "明天"
        assert day(date(2026, 10, 1)) == "下周四"

    def test_far_dates_are_named(self, app):
        """两周以外仍写月日 —— 相对词到那儿就不准了（「下下下周四」没人这么说）。"""
        assert app.chat._day_words(date(2026, 10, 20)) == "10 月 20 日"


class TestLists:
    """列表类回答（V1.337）：一处一句地去掉内部术语与 ``%m-%d`` 时戳。"""

    def test_waiting_headline_has_no_slash(self, app):
        """「在等别人/别的东西」是代码里的二选一，人不这么说话。"""
        from freeagent.domain import TaskKind, WaitingKind, WaitingOn

        role = app.roles.create("工作", note="")
        task = app.tasks.create(
            "等客户法务回复", [role.id], kind=TaskKind.WAIT,
            waiting_on=WaitingOn(WaitingKind.PERSON, "客户法务", datetime(2026, 9, 20, 9, 0)),
        )
        app.tasks.schedule(task.id, app.clock.today())
        text = app.chat.respond("我在等什么").text
        assert "别人/别的东西" not in text
        assert "在等回话" in text

    def test_reminder_stamp_is_human(self, app):
        from freeagent.domain import TaskKind

        role = app.roles.create("家里", note="")
        task = app.tasks.create(
            "交物业费", [role.id], kind=TaskKind.REMINDER,
            reminder_time=datetime(2026, 9, 26, 20, 0),
        )
        app.tasks.schedule(task.id, app.clock.today())
        text = app.chat.respond("有什么提醒").text
        assert "今天 20:00" in text
        assert "09-26" not in text

    def test_closed_stamp_is_human(self, app):
        from freeagent.domain import TaskKind

        role = app.roles.create("工作", note="")
        task = app.tasks.create("报销打车费", [role.id], kind=TaskKind.ACTION)
        app.tasks.complete(task.id)
        text = app.chat.respond("我今天完成了什么").text
        assert "09-26" not in text
        assert "已完成" in text

    def test_progress_does_not_print_field_names(self, many):
        text = many.chat.respond("给张总回电话的进展怎么样").text
        assert "形状" not in text
        assert "状态：" in text

    def test_progress_note_stamps_are_human(self, many):
        """``progress_note`` 存的是 ``12-14 08:30`` 这种库里格式，呈现层改写。"""
        assert many.chat._human_stamps("12-14 08:30 开始处理") == "12 月 14 日 08:30 开始处理"


class TestReceipt:
    """记完事的回执（V1.336）：原来长这样 ——

        已记下 —— 形状 动作，角色 工作，排到 2026-12-18。id bfac9ce1

    「形状」是领域模型的字段名、``2026-12-18`` 是库里的日期、``id`` 是给程序
    用的，而**标题反倒没回一遍** —— 用户得自己确认「我刚才那句它记成什么了」。
    """

    def test_receipt_leads_with_the_title(self, app):
        text = app.chat.respond("周五前把合同发给张总").text
        assert text.startswith("已记下：周五前把合同发给张总")

    def test_receipt_has_no_id_or_field_names(self, app):
        text = app.chat.respond("周五前把合同发给张总").text
        assert "id " not in text, "8 位 id 是给程序用的，不该在回执里露出来"
        assert "形状" not in text and "角色 " not in text

    def test_receipt_speaks_the_date_in_words(self, app):
        text = app.chat.respond("周五前把合同发给张总").text
        assert "2026-" not in text
        # V1.389：两周之内说「下周五」，比「10 月 2 日」少一步换算。
        assert "排到下周五" in text

    def test_receipt_keeps_the_scheduled_warning(self, app):
        """没排期的那些仍要明说 —— 否则用户以为没记上，会再记一遍。

        V1.367 起说人话：「还没排日子，今天不用惦记它」—— 原来那句
        「今天这一屏里不会出现」是界面结构的话，老板不看结构。
        """
        text = app.chat.respond("把上季度的客户名单整理一版").text
        assert "还没排日子" in text
        assert "不用惦记" in text


class TestWritePrefix:
    """「记一件事：……」这类开场白不进标题（V1.336）。"""

    def test_prefix_is_stripped(self):
        assert strip_write_prefix("记一件事：周五前把合同发给张总") == "周五前把合同发给张总"
        assert strip_write_prefix("记住，明天十点开会") == "明天十点开会"

    def test_short_remainder_is_not_stripped(self):
        """剥完只剩三个字，说明那句话本身就是内容 —— 不剥。"""
        assert strip_write_prefix("记住交材料") == "记住交材料"

    def test_plain_sentence_is_untouched(self):
        assert strip_write_prefix("明天下午三点给张总回电话") == "明天下午三点给张总回电话"

    def test_the_task_title_lands_clean(self, app):
        app.chat.respond("记一件事：周五前把合同发给张总")
        titles = [t.title for t in app.tasks.list_all()]
        assert titles == ["周五前把合同发给张总"], titles


class TestOneReceiptTwoEntries:
    """同一句话，飞书与 Web 必须回同一句（V1.338）。

    来由是用户的真机测试：Web 那边 V1.336 已经改成「已记下：标题 —— …」，
    飞书那条路仍在念
    ``形状 动作｜状态 待办｜角色 工作 / 已排到 2026-12-18 / id=21a5…``。
    **两份实现是这件事反复复发的原因**，所以现在两个入口都调
    ``services.receipt.receipt_line``，并且这条测试逐字比两边的回执 ——
    下次有人只改一边，这里会红。
    """

    TEXT = "周五前把合同发给张总"

    def _feishu(self, app, text):
        from freeagent.cli.app import CHANNEL_FEISHU, _ChannelCtx

        buf = io.StringIO()
        repl = Repl(app, out=buf, channel_ctx=_ChannelCtx(
            chat_id="oc_x", channel=CHANNEL_FEISHU))
        repl.handle(text)
        return buf.getvalue()

    def test_both_entries_say_the_same_sentence(self, tmp_path):
        clock = FrozenClock(datetime(2026, 9, 26, 14, 0))
        web = build_app(tmp_path / "web.db", clock=clock)
        feishu = build_app(tmp_path / "feishu.db", clock=clock)
        # 不建角色 —— 两边都应落回「未分类」，这才比的是同一件事。
        said_web = web.chat.respond(self.TEXT).text.strip()
        said_feishu = self._feishu(feishu, self.TEXT).strip()
        # 终端那一侧会先打「已建角色脉络」，比的是**回执那一句**。
        line = lambda s: next(  # noqa: E731 - 就一行
            bar for bar in s.splitlines() if bar.startswith("已记下"))
        assert line(said_web) == line(said_feishu), (said_web, said_feishu)

    def test_feishu_receipt_hides_internal_shape(self, app):
        out = self._feishu(app, self.TEXT)
        for word in ("形状", "状态 待办", "id=", "/contact", "2026-"):
            assert word not in out, f"推送通道不该露 {word!r}：{out!r}"
        assert "已记下：周五前把合同发给张总" in out

    def test_terminal_still_gets_the_detail_block(self, app):
        """终端要 id 去敲命令 —— 详细块是终端的能力，不是遗留。"""
        buf = io.StringIO()
        Repl(app, out=buf).handle(self.TEXT)
        out = buf.getvalue()
        assert "形状" in out and "id=" in out