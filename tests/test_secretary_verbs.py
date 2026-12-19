"""CEO 秘书那一批口语里的四处答错题（V1.434–V1.436）。

这一批全部来自**同一个真机探针**（`$env:TEMP\\seq2.py`，五段连续对话），
不是凭想象写的用例。四处各自的症状：

1. 「把评审提前到两点」——原来改到**今天**，回执还写「下周三 14:00 提醒你」，
   两句话各自都对、合起来是假的（日子挪了、提醒留在原地）。
2. 「下周三下午三点评审，提前半小时提醒我」——提醒落在 **15:00**，也就是
   会开始了才叫他；标题还成了「评审提前」。
3. 「周五前把预算表发财务」——排期也落在周五，秘书把活安排在自己的截止日，
   那这一天一到就已经晚了。
4. 「预算表发出去了」——库里多出一条「预算表已发出（在等对方回话）」，
   原任务照挂在清单上、明早九点照响：**已经做完的事又被催了一遍**。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.dialogue import TurnPlan
from freeagent.services.mutate import DONE, plan_mutation
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)  # 周三
NEXT_WEDNESDAY = date(2026, 12, 23)
FRIDAY = date(2026, 12, 18)


def _build(db: Path) -> App:
    app = build_app(
        db,
        clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 张总 合同 周报 评审")
    return app


class TestNoDayMeansClockOnly:
    """原话没点日子，模型说「今天」也不算（V1.434）。"""

    def test_提前到两点只挪钟点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周三下午三点项目评审")
            target = app.task_repo.list_open()[0].id
            # 模型把「提前」读成「挪到今天」—— 这里刻意让它这么说
            reply = app.chat._run_plan(
                TurnPlan(verb="reschedule", target=target, when=TODAY, confidence=0.9),
                "把评审提前到两点",
                (target,),
                "范里",
            )
            assert "今天" not in reply.text, reply.text
            assert "下周三" in reply.text, reply.text
            tasks = app.task_repo.list_open()
            assert len(tasks) == 1, tasks
            assert tasks[0].scheduled_for == NEXT_WEDNESDAY, tasks[0].scheduled_for
        finally:
            app.close()

    def test_点了日子照旧挪那天(self, tmp_path: Path) -> None:
        """控制组：原话说了日子就不许被这条守卫抢走。"""
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周三下午三点项目评审")
            target = app.task_repo.list_open()[0].id
            app.chat._run_plan(
                TurnPlan(verb="reschedule", target=target, when=FRIDAY, confidence=0.9),
                "把评审改到周五",
                (target,),
                "范里",
            )
            assert app.task_repo.list_open()[0].scheduled_for == FRIDAY
        finally:
            app.close()


class TestLeadTime:
    """「提前半小时提醒我」是提前量，不是「几点开会」（V1.435）。"""

    def test_提醒落在提前量上(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周三下午三点项目评审，提前半小时提醒我")
            task = app.task_repo.list_open()[0]
            assert task.reminder_time == datetime(2026, 12, 23, 14, 30), task.reminder_time
        finally:
            app.close()

    def test_标题里不留提前量(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周三下午三点项目评审，提前半小时提醒我")
            assert app.task_repo.list_open()[0].title == "项目评审"
        finally:
            app.close()

    def test_改期句里的提前不是提前量(self, tmp_path: Path) -> None:
        """「把评审提前到两点」没有时长单位，不许被当成提前量。"""
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("下周三下午三点项目评审")
            target = app.task_repo.list_open()[0].id
            app.chat._run_plan(
                TurnPlan(
                    verb="reschedule", target=target, when=None, confidence=0.9
                ),
                "把评审提前到两点",
                (target,),
                "范里",
            )
            task = app.task_repo.list_open()[0]
            # 这条事务的钟点是「截止」（模型判的是动作，不是提醒）：
            # 只挪钟点就把 15:00 改成 14:00，日子仍是下周三。
            assert task.scheduled_for == NEXT_WEDNESDAY, task.scheduled_for
            assert task.due_time == datetime(2026, 12, 23, 14, 0), task.due_time
        finally:
            app.close()


class TestFinishedIsFinished:
    """做完的事要关掉，不能记成第二条（V1.436）。"""

    def test_发出去了把原任务标完成(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("周五前把预算表发财务")
            # 模型把这句话判成「记一件新事」—— 这里刻意让它这么说
            reply = app.chat._run_plan(
                TurnPlan(verb="record", confidence=0.9), "预算表发出去了", (), "范里"
            )
            assert "标完成" in reply.text, reply.text
            assert app.task_repo.list_open() == [], app.task_repo.list_open()
        finally:
            app.close()

    def test_交代不许被当成报账(self, tmp_path: Path) -> None:
        """「把报价单发给财务」是交代，不是「已经发了」（V1.410 的老坑）。"""
        assert plan_mutation("把报价单发给财务", TODAY) is None
        assert plan_mutation("预算表发出去了", TODAY) is not None

    def test_查进展不许被当成报账(self) -> None:
        """「把报价单发给财务到哪一步了」是问，不是「已经发了」（V1.420）。"""
        assert plan_mutation("把报价单发给财务到哪一步了", TODAY) is None

    def test_挑不中就照旧记事(self, tmp_path: Path) -> None:
        """库里没有那条时，宁可记下来（回执会问归哪条脉络）。

        这条守的是**不许猜**：挑不中就去记事那条路，而不是随便找一条标完成。
        """
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("周五前把预算表发财务")
            reply = app.chat._run_plan(
                TurnPlan(verb="record", confidence=0.9), "合同签好了", (), "范里"
            )
            assert "已记下" in reply.text, reply.text
            assert "标完成" not in reply.text, reply.text
        finally:
            app.close()

    def test_完成族认得这些说法(self) -> None:
        for text in ("预算表发出去了", "合同签好了", "材料交上去了", "评审做完了",
                     "预算表已经发给财务了"):
            plan = plan_mutation(text, TODAY)
            assert plan is not None and plan.action == DONE, text

    def test_已完成件被捡回句认成已结束(self, tmp_path: Path) -> None:
        """V1.524：一条做完后说「这件还没做，捡回来」，不许落成第二条事务。

        规则路径在手上 / 放下里挑不到已完成件时，原先放行滑进记事，
        库里多出一条「会议纪要还没做，捡回来」。现在去已结束件里认一次，
        命中就回「已经做完了，要办重新交代」，不动库。
        """
        app = _build(tmp_path / "a.db")
        try:
            role = app.roles.find_by_name("工作")
            t = app.tasks.create("给客户发会议纪要", [role.id], intent="发会议纪要")
            app.tasks.complete(t.id)
            reply = app.chat.respond("会议纪要还没做，捡回来")
            assert "已经做完了" in reply.text, reply.text
            assert app.task_repo.list_open() == [], app.task_repo.list_open()
            assert len(app.tasks.list_all()) == 1, app.tasks.list_all()
        finally:
            app.close()

    def test_对不上已结束件就不猜(self, tmp_path: Path) -> None:
        """ended 件与句子不沾边时，不许把另一条已完成件当成它。"""
        app = _build(tmp_path / "a.db")
        try:
            role = app.roles.find_by_name("工作")
            t = app.tasks.create("周五前把预算表发财务", [role.id], intent="发预算表")
            app.tasks.complete(t.id)
            reply = app.chat.respond("会议纪要还没做，捡回来")
            assert "已经做完了" not in reply.text, reply.text
        finally:
            app.close()