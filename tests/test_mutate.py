"""改已有的一条：说完 / 放下 / 改期（V1.339）。

来由是用户的真机测试。他在飞书里说了三句普通的话 ——

* 「把它标完成」
* 「删掉这条事务」
* 「这条先放放」

三句都拿到同一段回话：

    我还没学会「改已有的一条」—— 现在只能新建事务。
    改排期用 /today-pin <id> <日期>，放弃用 /drop <id>，
    改形状用 /kind <id> <action|wait|reminder>。

三处都不对：库里**早就会**这三个动作（`complete` / `drop` / `schedule`），
只是没给语言留入口；那三行命令在飞书里读不懂（没有命令行）；而用户其实
已经说了改哪一条（「它」＝上一句那条）。

这里钉四件事：认得出、挑得准、改得对、说不像工具。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskKind, TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import (
    DONE,
    DROP,
    RESCHEDULE,
    apply_mutation,
    pick_target,
    plan_mutation,
)

TODAY = date(2026, 12, 14)


@pytest.fixture
def app(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 14, 9, 0))
    return build_app(tmp_path / "m.db", clock=clock)


@pytest.fixture
def two(app):
    """两条未结束：一条周报、一条回电话。"""
    role = app.roles.create("工作", note="")
    report = app.tasks.create("写销售周报", [role.id])
    call = app.tasks.create("给张总回电话", [role.id])
    return app, report, call


class TestPlan:
    """认封闭集：三种改动，认不出就交回上层。"""

    def test_done(self):
        assert plan_mutation("把它标完成", TODAY).action == DONE
        assert plan_mutation("这件事做完了", TODAY).action == DONE
        assert plan_mutation("搞定了", TODAY).action == DONE

    def test_drop(self):
        assert plan_mutation("删掉这条事务", TODAY).action == DROP
        assert plan_mutation("这条先放放", TODAY).action == DROP
        assert plan_mutation("不用做了", TODAY).action == DROP

    def test_reschedule_reads_the_date(self):
        plan = plan_mutation("把它改到周四", TODAY)
        assert plan.action == RESCHEDULE
        assert plan.when == date(2026, 12, 17)

    def test_reschedule_without_a_date_asks(self):
        plan = plan_mutation("把周报推迟", TODAY)
        assert plan.action == RESCHEDULE and plan.needs_when

    @pytest.mark.parametrize("text", [
        "这周完成了几件？",
        "周报进度怎么样",
        "我今天完成了什么",
    ])
    def test_questions_are_not_mutations(self, text):
        """疑问道闸：多认一个疑问只是少改一次，少认一个会**真的改掉一条**。"""
        assert plan_mutation(text, TODAY) is None

    def test_a_write_sentence_is_not_a_mutation(self):
        """「下周五前完成客户方案初稿」是**记事**，不是「把某件标完成」。"""
        assert plan_mutation("下周五前完成客户方案初稿", TODAY) is None


class TestPickTarget:
    def test_ordinal_points_at_that_row(self, two):
        _, report, call = two
        task, _ = pick_target(
            plan_mutation("第二个标完成", TODAY),
            context_ids=[report.id, call.id],
            open_tasks=[report, call],
        )
        assert task.id == call.id

    def test_deictic_is_the_first_of_the_last_screen(self, two):
        _, report, call = two
        task, _ = pick_target(
            plan_mutation("把它标完成", TODAY),
            context_ids=[call.id, report.id],
            open_tasks=[report, call],
        )
        assert task.id == call.id

    def test_title_words_find_one(self, two):
        _, report, call = two
        task, _ = pick_target(
            plan_mutation("把周报标完成", TODAY),
            context_ids=[],
            open_tasks=[report, call],
        )
        assert task.id == report.id

    def test_ambiguous_returns_candidates_not_a_guess(self, two):
        _, report, call = two
        same = two[0].tasks.create("周报改个版", [report.role_ids[0]])
        task, candidates = pick_target(
            plan_mutation("把周报标完成", TODAY),
            context_ids=[],
            open_tasks=[report, call, same],
        )
        assert task is None, "两条都像「周报」，不许挑一条改掉"
        assert len(candidates) == 2

    def test_bare_done_without_a_target_asks(self, two):
        """光一句「完成了」：可能在答我上一个问题，不猜。"""
        _, report, call = two
        task, _ = pick_target(
            plan_mutation("完成了", TODAY),
            context_ids=[report.id],
            open_tasks=[report, call],
        )
        assert task is None


class TestApply:
    def test_done_sets_done_state(self, two):
        app, report, _ = two
        apply_mutation(app.tasks, report, plan_mutation("标完成", TODAY), app.lock)
        assert app.tasks.get(report.id).state is TaskState.DONE

    def test_drop_keeps_the_row(self, two):
        """「删掉」落地成放下 —— 撤得回来；真删是不撤销的动作，不由一句话触发。"""
        app, report, _ = two
        apply_mutation(app.tasks, report, plan_mutation("删掉", TODAY), app.lock)
        after = app.tasks.get(report.id)
        assert after.state is TaskState.DROPPED
        assert any(t.id == report.id for t in app.tasks.list_all())

    def test_reschedule_moves_the_day(self, two):
        app, report, _ = two
        apply_mutation(
            app.tasks, report, plan_mutation("改到周四", TODAY), app.lock
        )
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 17)


class TestThroughTheChat:
    """三个入口走同一个 :meth:`ChatService.mutate`。"""

    def test_it_completes_the_referred_task(self, two):
        app, report, call = two
        reply = app.chat.respond("把它标完成", context_ids=[call.id])
        assert "标完成了" in reply.text and "给张总回电话" in reply.text
        assert app.tasks.get(call.id).state is TaskState.DONE
        assert app.tasks.get(report.id).state is not TaskState.DONE, "别的没被改"

    def test_it_says_where_a_dropped_one_goes(self, two):
        app, report, _ = two
        reply = app.chat.respond("这条先放放", context_ids=[report.id])
        assert "还在「全部」里" in reply.text, "要对用户说清它不是删了"

    def test_ambiguous_asks_and_changes_nothing(self, two):
        app, report, call = two
        app.tasks.create("周报改个版", [report.role_ids[0]])
        before = {t.id: t.state for t in app.tasks.list_all()}
        reply = app.chat.respond("把周报标完成")
        assert reply.kind.value == "clarify"
        assert "哪一条" in reply.text
        assert {t.id: t.state for t in app.tasks.list_all()} == before

    def test_the_choose_one_reply_still_resolves(self, two):
        """问过「哪一条」之后，点它给的那个按钮要落在那条上（第 2 条）。"""
        app, report, call = two
        app.tasks.create("周报改个版", [report.role_ids[0]])
        asked = app.chat.respond("把周报标完成")
        ids = [item.task_id for item in asked.items]
        assert len(ids) == 2, "澄清里要带上候选，否则下一句指不到"
        assert asked.suggestions, "要给出能点的整句话，不能只给序号"
        reply = app.chat.respond(asked.suggestions[1], context_ids=ids)
        assert reply.text.startswith("标完成了")
        assert app.tasks.get(ids[1]).state is TaskState.DONE

    def test_bare_ordinal_alone_changes_nothing(self, two):
        """只回一个「第2条」没有动词，别猜他要干什么。"""
        app, report, call = two
        before = {t.id: t.state for t in app.tasks.list_all()}
        app.chat.respond("第2条", context_ids=[report.id, call.id])
        assert {t.id: t.state for t in app.tasks.list_all()} == before


class TestFeishuDoesNotTeachCommands:
    """推送通道里那三行命令是读不懂的噪声（产品定义 2.7）。"""

    def _say(self, app, text, context_ids):
        from freeagent.cli.app import CHANNEL_FEISHU, _ChannelCtx

        import io

        buf = io.StringIO()
        repl = Repl(app, out=buf, channel_ctx=_ChannelCtx(
            chat_id="oc_x", channel=CHANNEL_FEISHU))
        repl._last_items = list(context_ids)
        repl.handle(text)
        return buf.getvalue()

    def test_done_on_feishu_has_no_command_spelling(self, two):
        app, report, call = two
        out = self._say(app, "把它标完成", [call.id])
        for word in ("/today-pin", "/drop", "/kind", "我还做不到"):
            assert word not in out, out
        assert "标完成了" in out

    def test_unrecognised_mutation_points_at_language_not_commands(self, app):
        """"认不出是哪一种改动"也要给出**能说的话**，不是命令。"""
        role = app.roles.create("工作", note="")
        app.tasks.create("写销售周报", [role.id])
        out = self._say(app, "把它改成等客户", [])
        for word in ("/today-pin", "/drop", "/kind"):
            assert word not in out, out