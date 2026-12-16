"""指代落空、库里只剩一条：那就是它（V1.393）。

第五批真机探针里，库中**仅有一条**未结束的事务时：

    » 那件事做完了
    您说的是哪一件？我这边只看到「每周一早上九点提醒开周会」这一条，是它吗？

它甚至在同一句里点出了那一条 —— 说明答案它已经有了，只是不肯用。
上一屏空（换通道 / 刚重启 / 这句本身没带屏）不是「不知道」，而是
「没有别的候选」：唯一的一条就是「那件事」。

两条以上时仍然要问：那时猜错就是把别人的事改了。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(datetime(2026, 12, 16, 9, 0)))


class TestOnlyOneLeft:
    def test_it_does_not_ask_when_there_is_only_one(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("那件事做完了")
            assert "哪一件" not in reply.text and "哪一条" not in reply.text, reply.text
            assert not app.tasks.list_open()
        finally:
            app.close()

    def test_two_without_a_screen_still_ask(self) -> None:
        """两条、且上一屏是空的 → 仍然要问。

        这一条不再是「猜不到」，而是**真的有两个候选**：猜错就是把别人的
        事标成做完了（那是可回滚的，但用户会以为已经做完）。
        """
        from freeagent.services.mutate import Mutation, plan_mutation, pick_target

        plan = plan_mutation("那件事做完了", datetime(2026, 12, 16).date())
        assert plan is not None and plan.deictic
        one = _Fake("a" * 32, "跟张总对预算")
        two = _Fake("b" * 32, "把材料发给财务")
        picked, candidates = pick_target(
            plan, context_ids=(), open_tasks=[one, two]
        )
        assert picked is None
        assert len(candidates) == 2

    def test_two_real_tasks_still_ask(self, tmp_path: Path) -> None:
        """两条真实事务 → 仍然要问，且一条都不许动。"""
        app = _build(tmp_path / "c.db")
        try:
            app.roles.create("工作", note="预算 张总")
            app.chat.respond("明天上午十点跟张总对预算")
            app.chat.respond("后天下午三点跟张总碰头")
            reply = app.chat.respond("那件事做完了")
            assert "哪一条" in reply.text or "哪一件" in reply.text, reply.text
            assert len(app.tasks.list_open()) == 2
        finally:
            app.close()


class _Fake:
    """只给 ``pick_target`` 要用的两样（id / title）。"""

    def __init__(self, task_id: str, title: str) -> None:
        self.id = task_id
        self.title = title