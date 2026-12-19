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
    RESUME,
    UNREMIND,
    Mutation,
    apply_mutation,
    is_delete_request,
    pick_target,
    plan_mutation,
)
from freeagent.services.recurrence import RecurrenceRule
from freeagent.services.receipt import speak_day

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
        assert plan_mutation("这条先放放", TODAY).action == DROP
        assert plan_mutation("放一放", TODAY).action == DROP
        assert plan_mutation("不用做了", TODAY).action == DROP

    def test_delete_is_not_a_mutation(self):
        """「删掉」**不是** DROP（V1.340）。

        真机里「删掉这条事务」被安静执行成「先放下了：销售周报」——
        两个动作一个撤得回来、一个撤不回来，而回执读起来像做成了。
        删除由 :func:`is_delete_request` 单独认、单独拒。
        """
        assert plan_mutation("删掉这条事务", TODAY) is None
        assert plan_mutation("把这个删了", TODAY) is None
        assert is_delete_request("删掉这条事务")
        assert is_delete_request("帮我把所有事务清空")
        assert not is_delete_request("这条先放放")
        assert not is_delete_request("这条什么时候删？")  # 问句不算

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

    def test_named_subject_miss_does_not_backfill_deictic(self, two):
        """V1.528：点了名词但候选都不沾边，指代不许把上一屏那条塞回来。

        真机「对照表那个还没做完，接着做」：对照表已做完（不在 open），open
        里只剩等待件，上一屏正指着它。原先 deictic 兜底选中等待件，把它拽回
        手上、清掉等待上下文。名词落空，指代不补位 → 挑不到，交上层去已结束
        件里认 / 澄清。
        """
        _, report, call = two
        plan = plan_mutation("对照表那个还没做完，接着做", TODAY)
        assert plan is not None and plan.action == RESUME
        picked, _ = pick_target(
            plan, context_ids=[call.id], open_tasks=[report, call],
        )
        assert picked is None

    def test_bare_deictic_still_falls_back_to_last_screen(self, two):
        """没点名词时，纯指代「它」照旧指上一屏第一条（V1.528 不动这条）。"""
        _, report, call = two
        task, _ = pick_target(
            plan_mutation("这件我接着跟", TODAY),
            context_ids=[call.id, report.id],
            open_tasks=[report, call],
        )
        assert task.id == call.id


class TestApply:
    def test_done_sets_done_state(self, two):
        app, report, _ = two
        apply_mutation(app.tasks, report, plan_mutation("标完成", TODAY), app.lock)
        assert app.tasks.get(report.id).state is TaskState.DONE

    def test_drop_keeps_the_row(self, two):
        """放下撤得回来（还在「全部」里）；「删掉」不落到这条路上（见下一条）。"""
        app, report, _ = two
        apply_mutation(app.tasks, report, plan_mutation("这条先放放", TODAY), app.lock)
        after = app.tasks.get(report.id)
        assert after.state is TaskState.DROPPED
        assert any(t.id == report.id for t in app.tasks.list_all())

    def test_delete_request_never_reaches_the_writer(self, two):
        """「删掉」到不了 ``apply_mutation`` —— 它压根不是一个动作。"""
        assert plan_mutation("删掉这条事务", TODAY) is None

    def test_reschedule_moves_the_day(self, two):
        app, report, _ = two
        apply_mutation(
            app.tasks, report, plan_mutation("改到周四", TODAY), app.lock
        )
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 17)


@pytest.fixture
def mine(app):
    """一条排好的事：明天下午三点提醒（改期测试都用它）。"""
    role = app.roles.create("工作", note="")
    task = app.tasks.create("跟张总对预算", [role.id])
    app.tasks.schedule(task.id, date(2026, 12, 15))
    return app, app.tasks.get(task.id)


class TestSayingAllAreDone:
    """「都做完了」是一批，不是某一条（V1.411）。

    真机：库里有三件，「都做完了」只标了一件，回执写着「标完成了：「把
    材料发给财务」」—— 另外两件照旧挂着，而**他以为都清了**。
    """

    def test_两条都在上一屏才一起标(self, two):
        app, report, call = two
        reply = app.chat.respond(
            "都做完了", context_ids=[report.id, call.id]
        )
        assert app.tasks.get(report.id).state is TaskState.DONE
        assert app.tasks.get(call.id).state is TaskState.DONE
        assert "2 件都标完成" in reply.text, reply.text

    def test_上一屏不是全部就先问一句(self, two):
        app, report, call = two
        reply = app.chat.respond("都做完了", context_ids=[report.id])
        assert app.tasks.get(report.id).state is not TaskState.DONE
        assert app.tasks.get(call.id).state is not TaskState.DONE
        assert "是这些都算完" in reply.text, reply.text
        assert "都标完成" in reply.suggestions, reply.suggestions

    def test_只剩一条就直接标(self, two):
        app, report, call = two
        app.tasks.complete(call.id)
        app.chat.respond("都做完了", context_ids=[])
        assert app.tasks.get(report.id).state is TaskState.DONE


class TestPickingADroppedOneBackUp:
    """放下过的那件，说一句「接着跟」要真回来（V1.410）。

    回执从 V1.339 起一直写着「想捡回来说一句就行」—— 而这句话当时**做不到**：
    放下的件不在 ``list_open`` 里，挑不到；就算挑到，``set_kind`` 也只切
    kind 字段、不动 state。用户照它说的做，得到「没找到你说的那一条」。
    """

    def test_接着跟把放下的件捡回来(self, two):
        app, report, _ = two
        app.tasks.drop(report.id)
        reply = app.chat.respond("这件我接着跟", context_ids=[report.id])
        assert app.tasks.get(report.id).state is not TaskState.DROPPED
        assert "回到你手上" in reply.text, reply.text

    def test_指着一件放下的_不许改成屏上另一件(self, two):
        """上一屏指着的那件不在未结束里时，绝不能落到「唯一那条」（V1.410）。"""
        app, report, call = two
        app.tasks.drop(report.id)
        app.chat.respond("这条先放放", context_ids=[report.id])
        assert app.tasks.get(call.id).state is not TaskState.DROPPED

    def test_挑不到未结束的就去放下的里找(self, two):
        app, report, _ = two
        app.tasks.drop(report.id)
        plan = plan_mutation("接着跟", TODAY)
        assert plan is not None and plan.action == RESUME

    def test_点名放下的件_不串手上另一条(self, two):
        """V1.516：放下周报、手上还留着电话，点名「周报接着跟」只捡回周报。

        上一屏指着的是手上那条电话（context_ids=call）。原先先在 open
        列表挑，指代兜底把唯一的电话选中，回执却写成电话「回到手上」，
        周报没动。RESUME 必须先在 dropped 候选里按点名挑。
        """
        app, report, call = two
        app.tasks.drop(report.id)
        reply = app.chat.respond("周报那件接着跟", context_ids=[call.id])
        assert app.tasks.get(report.id).state is not TaskState.DROPPED
        assert app.tasks.get(call.id).state is TaskState.INBOX
        assert "周报" in reply.text, reply.text

    def test_捡回来的说法认成_resume(self, two):
        app, report, _ = two
        plan = plan_mutation("把周报捡回来", TODAY)
        assert plan is not None and plan.action == RESUME
        assert "周报" in plan.keywords

    def test_已在手上的提醒件_接着跟_不改_kind(self, two):
        """V1.516：提醒件已经在手上，再说「接着跟」不该被改成动作件。"""
        app, report, _ = two
        app.tasks.set_kind(report.id, "reminder")
        app.chat.respond("这件我接着跟", context_ids=[report.id])
        assert app.tasks.get(report.id).kind is TaskKind.REMINDER
        assert app.tasks.get(report.id).state is TaskState.INBOX


class TestResumeNameMissKeepsWaitingContext:
    """点名落空的捡回句，不许拽回不沾边的等待件（V1.528）。"""

    def test_waiting_task_keeps_context_when_name_misses(self, app):
        """对照表已做完；open 里只剩等待件，上一屏指着它。

        真机那句「对照表那个还没做完，接着做」原先被指代兜底锁到等待件，
        状态 BLOCKED→INBOX、waiting_on 被清空。修好后：等待件不动、上下文
        保留；回执认到已完成件，不把等待件说成「回到你手上」。
        """
        role = app.roles.create("工作", note="")
        done = app.tasks.create("年度供应商合同汇总成对照表", [role.id])
        app.tasks.complete(done.id)
        wait = app.tasks.create("等供应商回复年底优惠报价", [role.id])
        apply_mutation(
            app.tasks, wait,
            plan_mutation("等供应商回复年底优惠报价", TODAY), app.lock,
        )
        wait = app.tasks.get(wait.id)
        assert wait.state is TaskState.BLOCKED
        assert wait.waiting_on is not None

        reply = app.chat.respond(
            "对照表那个还没做完，接着做", context_ids=[wait.id]
        )
        after = app.tasks.get(wait.id)
        assert after.state is TaskState.BLOCKED, reply.text
        assert after.waiting_on is not None, reply.text
        assert app.tasks.get(done.id).state is TaskState.DONE
        assert "回到你手上" not in reply.text, reply.text


class TestTurningTheReminderOffIsNotDroppingIt:
    """「先不提醒了」是撤提醒，不是放下（V1.409）。

    真机第八批：「明天跟张总那个会先不提醒了」→ 回执「先放下了：跟张总
    对预算」。事一个字没变却被挪出了今天的清单 —— 秘书替他改了主意。
    """

    def test_it_only_cancels_the_reminder(self, mine):
        app, task = mine
        app.tasks.set_reminder_time(task.id, datetime(2026, 12, 15, 15, 0))
        plan = plan_mutation("明天跟张总那个会先不提醒了", TODAY)
        assert plan is not None and plan.action == UNREMIND
        apply_mutation(app.tasks, app.tasks.get(task.id), plan, app.lock)
        after = app.tasks.get(task.id)
        assert after.state is not TaskState.DROPPED, after.state
        assert after.reminder_time is None

    def test_the_reply_says_the_thing_stays(self, mine):
        app, task = mine
        app.tasks.set_reminder_time(task.id, datetime(2026, 12, 15, 15, 0))
        reply = app.chat.respond("这个先不提醒了", context_ids=[task.id])
        assert "提醒撤了" in reply.text, reply.text
        assert "放下" not in reply.text, reply.text
        assert app.tasks.get(task.id).state is not TaskState.DROPPED

    def test_cancelling_the_reminder_rule_too(self, mine):
        """带重复规则的那条：规则也得卸，否则明天照响。"""
        app, task = mine
        app.tasks.set_reminder_rule(
            task.id,
            RecurrenceRule(kind="daily", time="08:00:00", timezone="Asia/Shanghai"),
        )
        apply_mutation(
            app.tasks,
            app.tasks.get(task.id),
            plan_mutation("这条先不提醒了", TODAY),
            app.lock,
        )
        after = app.tasks.get(task.id)
        assert after.reminder_rule is None
        assert after.reminder_time is None


class TestRescheduleCarriesTheReminder:
    """改期把**提醒**一起搬过去（V1.353）。

    实测：一句「改到周五」之后，排期是 12 月 18 日，提醒还留在**明天
    15:00** —— 明天照样响、周五什么都不会响。回执写着「改到 12 月 18 日
    了」，用户就再不会回来核，这条事务等于废了。
    """

    def test_the_reminder_follows_the_day(self, mine):
        app, task = mine
        app.tasks.set_reminder_time(task.id, datetime(2026, 12, 15, 15, 0))
        saved = apply_mutation(
            app.tasks, app.tasks.get(task.id),
            plan_mutation("改到周五", TODAY), app.lock,
        )
        assert saved.scheduled_for == date(2026, 12, 18)
        assert saved.reminder_time == datetime(2026, 12, 18, 15, 0), (
            "日期跟着走，时刻不许动 —— 他改的是哪天办，不是几点"
        )

    def test_a_task_without_a_reminder_stays_without_one(self, mine):
        app, task = mine
        saved = apply_mutation(
            app.tasks, app.tasks.get(task.id),
            plan_mutation("改到周五", TODAY), app.lock,
        )
        assert saved.reminder_time is None


class TestARecurringReminderIsNotCarriedAlong:
    """重复提醒**不**跟着改期搬（V1.357）。

    一次性提醒跟着日子搬（V1.353），重复提醒由规则自己算下一次。
    要是这里也搬，就等于把「每天早上八点」改成「12 月 18 日早上八点」——
    天天响的提醒只剩一次，回执还写着改好了。

    这条守卫此前一直没有测试：一写测试就撞上 ``next_after`` 的
    naïve/aware 崩溃。后面查下去发现崩溃不是测试的问题，而是**产品 bug**
    （``SystemClock.now()`` 是 naïve，规则内部是 aware），所以真机上
    「每天八点提醒我」其实一直设不上。修好之后这条守卫才第一次测得动。
    """

    def _set_daily(self, app, task):
        rule = RecurrenceRule(kind="daily", time="08:00", timezone="Asia/Shanghai")
        return app.tasks.set_reminder_rule(task.id, rule)

    def test_a_daily_reminder_can_be_set_at_all(self, mine):
        """先钉住那个 bug 本身：设规则这条路不许抛。"""
        app, task = mine
        saved = self._set_daily(app, task)
        assert saved.reminder_time == datetime(2026, 12, 15, 8, 0), (
            "12-14 09:00 设「每天八点」→ 下一次应是明天八点，且是 naïve（库里的形状）"
        )
        assert saved.reminder_rule, "规则要真的写进去"

    def test_moving_the_day_leaves_the_rule_in_charge(self, mine):
        app, task = mine
        saved = self._set_daily(app, task)
        moved = apply_mutation(
            app.tasks, app.tasks.get(saved.id),
            plan_mutation("改到周五", TODAY), app.lock,
        )
        assert moved.scheduled_for == date(2026, 12, 18)
        assert moved.reminder_rule, "规则不许被搬动弄丢"
        assert moved.reminder_time == datetime(2026, 12, 15, 8, 0), (
            "重复提醒的下一次由规则算，改哪天办都不该把它改成「18 日八点」"
        )

class TestTheReplySaysBothDays:
    """回执要同时给「原来哪天」和「改到哪天」（V1.353）。"""

    def test_the_template_names_the_old_day_first(self, mine):
        app, task = mine
        reply = app.chat.respond("把它改到周五", context_ids=[task.id])
        assert "原来是明天" in reply.text, reply.text
        # V1.389 起两周内说人话（「周五」而不是「12 月 18 日」），
        # 所以这里问 speak_day 要那个词，而不是把月日写死。
        new_words = speak_day(date(2026, 12, 18), TODAY)
        assert new_words in reply.text, reply.text
        assert reply.text.index("明天") < reply.text.index(new_words), (
            "先说原来哪天 —— 读的人才能立刻判断这一挪对不对"
        )

    def test_landing_on_the_same_day_is_not_a_move(self, mine):
        """本来就排在周五：只说「还是那天」，不许编出一段「从…改到…」。"""
        app, task = mine
        app.tasks.schedule(task.id, date(2026, 12, 18))
        reply = app.chat.respond("把它改到周五", context_ids=[task.id])
        assert "原来" not in reply.text and "改到" not in reply.text, reply.text
        assert speak_day(date(2026, 12, 18), TODAY) in reply.text


class TestTheTitleStopsLying:
    """改期之后标题里那个「明天」不许留着（V1.354）。

    实测：「记一下：明天下午三点给张总回电话」→「改到周五」之后，标题仍是
    「明天下午三点给张总回电话」，在「全部」屏上和真的「12 月 18 日」并排
    出现 —— 一行字自己跟自己打架，用户不知道信哪个。
    """

    def test_the_leading_day_goes_when_the_day_moves(self, mine):
        app, task = mine
        app.tasks.set_title(task.id, "明天上午十点跟张总对预算")
        apply_mutation(
            app.tasks, app.tasks.get(task.id),
            plan_mutation("改到周五", TODAY), app.lock, TODAY,
        )
        assert app.tasks.get(task.id).title == "上午十点跟张总对预算"

    def test_a_title_that_still_tells_the_truth_is_left_alone(self, mine):
        app, task = mine
        app.tasks.set_title(task.id, "明天上午十点跟张总对预算")
        apply_mutation(
            app.tasks, app.tasks.get(task.id),
            plan_mutation("改到明天", TODAY), app.lock, TODAY,
        )
        assert app.tasks.get(task.id).title == "明天上午十点跟张总对预算"

    def test_a_title_that_is_only_a_day_is_not_emptied(self, mine):
        app, task = mine
        app.tasks.set_title(task.id, "明天")
        apply_mutation(
            app.tasks, app.tasks.get(task.id),
            plan_mutation("改到周五", TODAY), app.lock, TODAY,
        )
        assert app.tasks.get(task.id).title == "明天", "宁可留着，也不许变成空标题"

    def test_a_day_in_the_middle_of_a_title_is_not_touched(self):
        """句子中间那个「明天」可能是别人说的期限，删了会改意思。"""
        from freeagent.services.mutate import stale_day_in_title

        assert stale_day_in_title("跟张总确认明天的会议", date(2026, 12, 18), TODAY) is None

    def test_a_title_without_a_day_is_not_touched(self):
        from freeagent.services.mutate import stale_day_in_title

        assert stale_day_in_title("写销售周报", date(2026, 12, 18), TODAY) is None

    def test_an_empty_title_is_refused(self, mine):
        app, task = mine
        assert app.tasks.set_title(task.id, "   ").title == task.title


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


class TestDeleteIsRefusedNotRewritten:
    """「删掉 / 清空」：**说出来也不做**，而且不许被改写成别的东西（V1.340）。

    真机里这两句的遭遇是这轮最贵的两条：

    * 「删掉这条事务」→ 被 ``plan_mutation`` 认成放下，安静执行成
      「先放下了：销售周报」；
    * 「帮我把所有事务清空」→ 被只读视图接走，回了 9 条清单。

    两条都不是「做不到」，是**把他的话改成了我能做的事** —— 而删除
    撤不回来，不能这么改。
    """

    def test_it_refuses_and_changes_nothing(self, two):
        app, report, call = two
        before = {t.id: t.state for t in app.tasks.list_all()}
        reply = app.chat.respond("删掉这条事务", context_ids=[call.id])
        assert reply.kind.value == "cannot"
        assert "我不删" in reply.text
        assert {t.id: t.state for t in app.tasks.list_all()} == before

    def test_the_named_one_is_actually_named(self, two):
        """指得清是哪条时要写出来 —— 「删掉这条」和「删掉所有」的回答不一样。"""
        app, report, call = two
        reply = app.chat.respond("删掉这条事务", context_ids=[call.id])
        assert call.title in reply.text

    def test_clear_everything_is_not_a_list_query(self, two):
        """「全部清空」不许变成「全部 N 件」—— 那是在回答一个没人问的问题。"""
        app, report, _ = two
        reply = app.chat.respond("帮我把所有事务清空")
        assert "删除这件事我不做" in reply.text, reply.text
        assert "未结束" not in reply.text

    def test_it_points_at_web_and_at_drop(self, two):
        """拒绝必带下一步（SOUL S1）：给替代动作，也给真要删的去处。"""
        app, report, call = two
        reply = app.chat.respond("删掉这条事务", context_ids=[call.id])
        assert "Web" in reply.text
        assert any("放下" in s for s in reply.suggestions)

    def test_the_offered_drop_actually_works(self, two):
        """按钮给的是整句话，点下去要真能放下那一条。"""
        app, report, call = two
        asked = app.chat.respond("删掉这条事务", context_ids=[call.id])
        reply = app.chat.respond(asked.suggestions[0], context_ids=[call.id])
        assert "放下了" in reply.text
        assert app.tasks.get(call.id).state is TaskState.DROPPED
        assert app.tasks.get(report.id).state is not TaskState.DROPPED

    def test_deleting_is_not_asked_as_a_question(self, two):
        """「这条什么时候删？」是问，不是让我删 —— 也不该回「我不删」。"""
        app, report, _ = two
        reply = app.chat.respond("这条什么时候删？", context_ids=[report.id])
        assert "我不删" not in reply.text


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


class TestAPastDayIsNotWritten:
    """规则这条路也不许把排期写到过去（V1.355）。

    模型那条路有 ``_past_day_when()`` 兜着；这里是同一句话走到
    ``ChatService.mutate()`` 时的样子 —— 两个入口同一道闸。
    """

    def test_it_refuses_and_changes_nothing(self, two):
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        reply = app.chat.respond("把周报改到昨天")
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 15)
        assert reply.kind.value == "clarify"
        assert "提醒" in reply.text

    def test_it_points_at_the_way_out(self, two):
        app, report, _ = two
        app.tasks.schedule(report.id, date(2026, 12, 15))
        reply = app.chat.respond("把周报改到上周三")
        assert "把它标完成" in reply.suggestions
        assert app.tasks.get(report.id).scheduled_for == date(2026, 12, 15)


class TestTheDeadlineFollowsItsDay:
    """「那天前得完」是跟排期一起来的一对数（V1.408）。

    真机第八批：记「把报价单发给财务，周五前必须给到他」（排到那天 + 那天
    23:59 截止），再说「不是周五，是下周一」—— 回执写「改到下周一了」，可
    紧接着问「报价单那件什么时候交」，答的还是「后天截止」。**同一条事务，
    两个字段互相矛盾**，用户没法判断哪个是真的。
    """

    def test_a_paired_deadline_moves_with_the_day(self, app) -> None:
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("把报价单发给财务", [role])
        app.tasks.schedule(task.id, date(2026, 12, 16))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 16, 23, 59))
        app.chat.respond("把报价单发给财务改到下周一")
        after = app.tasks.get(task.id)
        assert after.scheduled_for == date(2026, 12, 21)
        assert after.due_time is not None
        assert after.due_time.date() == date(2026, 12, 21), after.due_time
        # 钟点不动：他改的是哪天，不是几点之前。
        assert (after.due_time.hour, after.due_time.minute) == (23, 59)

    def test_the_deadline_word_in_the_title_is_refreshed(self, app) -> None:
        """标题里那句「周五前」也要跟着走 —— 否则「什么时候交」念的是旧值。"""
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("把报价单发给财务，周五前必须给到", [role])
        app.tasks.schedule(task.id, date(2026, 12, 18))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 18, 23, 59))
        app.chat.respond("把报价单发给财务改到下周一")
        after = app.tasks.get(task.id)
        assert "周五" not in after.title, after.title
        assert "下周一前" in after.title, after.title
        assert after.due_time is not None and after.due_time.date() == date(2026, 12, 21)

    def test_a_separate_deadline_stays(self, app) -> None:
        """截止日与排期**不是同一天**时不许跟着走 —— 那是两件事。"""
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("把合同发给张总", [role])
        app.tasks.schedule(task.id, date(2026, 12, 16))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 19, 18, 0))
        app.chat.respond("把合同发给张总改到下周一")
        after = app.tasks.get(task.id)
        assert after.scheduled_for == date(2026, 12, 21)
        assert after.due_time is not None
        assert after.due_time.date() == date(2026, 12, 19), after.due_time


class TestOnlyTheClockWasMentioned:
    """只说了钟点，也能改（V1.391）。

    真机：「把设计那个改到十点半」原先答「本来就排在大后天，还是那天」——
    十点半被丢了，而用户以为改好了。指的那件本来就排着某一天，说的就是那天。
    """

    def test_the_clock_moves_and_the_day_stays(self, app) -> None:
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("跟设计对方案", [role])
        app.tasks.schedule(task.id, date(2026, 12, 19))
        reply = app.chat.respond("把跟设计对方案那件改到十点半")
        assert reply.kind.name == "RECORDED", reply.text
        after = app.tasks.get(task.id)
        assert after.scheduled_for == date(2026, 12, 19), after.scheduled_for
        assert after.due_time is not None and after.due_time.hour == 10
        assert after.due_time.minute == 30

    def test_an_existing_reminder_moves_instead(self, app) -> None:
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("跟设计对方案", [role])
        app.tasks.schedule(task.id, date(2026, 12, 19))
        app.tasks.set_reminder_time(
            task.id, datetime(2026, 12, 19, 9, 0)
        )
        app.chat.respond("把跟设计对方案那件改到十点半")
        after = app.tasks.get(task.id)
        assert after.reminder_time is not None
        assert (after.reminder_time.hour, after.reminder_time.minute) == (10, 30)


class TestRescheduleWithClockAndDay:
    """既改日子又明说钟点：日期跟走、新钟点落上（V1.522）。

    真机逮到：「改到下周一上午九点」只把钟点换成新点、提醒日期仍留旧日，
    配对截止日也没搬 —— 前端排期日期看着对，到点却不响在新日子。
    """

    def test_reminder_and_paired_deadline_follow_the_day_with_new_clock(self, app):
        role = app.roles.create("工作", note="").id
        task = app.tasks.create("整理客户回访清单", [role])
        app.tasks.schedule(task.id, date(2026, 12, 15))
        app.tasks.set_reminder_time(task.id, datetime(2026, 12, 15, 15, 0))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 15, 23, 59))

        plan = Mutation(RESCHEDULE, when=date(2026, 12, 21))
        saved = apply_mutation(
            app.tasks,
            app.tasks.get(task.id),
            plan,
            app.lock,
            today=TODAY,
            at_time=(9, 0),
        )
        assert saved.scheduled_for == date(2026, 12, 21)
        assert saved.reminder_time == datetime(2026, 12, 21, 9, 0), saved.reminder_time
        assert saved.due_time is not None
        assert saved.due_time.date() == date(2026, 12, 21)
        assert (saved.due_time.hour, saved.due_time.minute) == (23, 59)
