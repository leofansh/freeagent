"""「先放下，等张总回话」是等候，不是放弃（V1.444）。

两个缺陷叠在同一个动作上：

① 「等 **张总** 回话」里人名卡在中间，`_WAIT_RE` 认不出，于是这句话落到
   「放下」上被判成 **drop** —— 老板说的是「先放着，等他回话」，回执（若
   认出目标）会写着「先放下了」，那条真事务被挪出清单；
② 就算走对了 WAIT，「挪进等候」这条路**不带跟进时刻**（V1.441 只修了
   记事那条），于是那条等候永远不再回来问，而回执还写着「这条我不再催你」。
   同一个动作两种结果，取决于它是记事还是改已有的一条。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.domain import TaskKind, TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import DROP, WAIT, plan_mutation
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 报价单 张总 合同")
    return app


def _one_task(app: App) -> str:
    created = app.chat.respond("明天上午十点跟张总过一下合同")
    assert created.task_id is not None, created.text
    return created.task_id


class TestWaitEntry:
    def test_先放下等回话是等候不是放弃(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            task_id = _one_task(app)
            app.chat.respond("这事先放下，等张总回话", context_ids=(task_id,))
            task = app.tasks.get(task_id)
            assert task.kind is TaskKind.WAIT
            assert task.state is TaskState.BLOCKED
            assert task.waiting_on is not None
            assert task.waiting_on.who_or_what == "张总"
        finally:
            app.close()

    def test_挪进等候也带跟进时刻(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            task_id = _one_task(app)
            app.chat.respond("这事先放下，等张总回话", context_ids=(task_id,))
            task = app.tasks.get(task_id)
            assert task.waiting_on.follow_up_at == datetime(2026, 12, 18, 9, 0)
        finally:
            app.close()

    def test_回执说哪天再问一句(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            task_id = _one_task(app)
            reply = app.chat.respond("这事先放下，等张总回话", context_ids=(task_id,))
            assert "我再问你一句" in reply.text, reply.text
            assert "12 月 18 日 09:00" in reply.text, reply.text
        finally:
            app.close()

    def test_带名字的等待被认出来(self) -> None:
        plan = plan_mutation("这事先放下，等张总回话", WED.date())
        assert plan is not None and plan.action == WAIT, plan
        assert plan.waiting == "张总", plan.waiting

    def test_不做了仍是放弃(self) -> None:
        # 反面：新补的等待判据不许把「放弃」抢走。
        plan = plan_mutation("这条不做了", WED.date())
        assert plan is not None and plan.action == DROP, plan

    def test_等一下不是等待(self) -> None:
        # 反面：单一个「等」字仍然太松。
        plan = plan_mutation("等一下我去开会", WED.date())
        assert plan is None or plan.action != WAIT, plan

    def test_库里有别的事也能记下新的等候(self, tmp_path: Path) -> None:
        # 判据不是「库是空的」，是「这句话挑不出可指的那一条」：清单里躺着
        # 另一件时交代一件新的等候事，此前落到「没找到你说的那一条」。
        app = _build(tmp_path / "d.db")
        try:
            first = _one_task(app)
            reply = app.chat.respond("把合同发给李总，等李总确认")
            assert reply.task_id is not None, reply.text
            assert reply.task_id != first
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()

    def test_能挑出那一条就不另记一条(self, tmp_path: Path) -> None:
        # 反面：挑得出目标时必须改那一条，不许在库里分成两行。
        app = _build(tmp_path / "e.db")
        try:
            task_id = _one_task(app)
            app.chat.respond("这事先放下，等张总回话", context_ids=(task_id,))
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()