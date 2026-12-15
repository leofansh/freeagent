"""「张总那边我等他回复」—— 把一条挪进「等别人」（V1.381）。

真机原话（2026-12-15，Web 探针第三批，库里两条：明天跟张总碰头、明天跟
财务对账）::

    我：张总那边我等他回复
    她：张总那边还有 1 件：
        · 明天　明天上午十点跟张总碰头聊合同和报价

这句里有人名，于是被「按人问」那道闸抢去念清单。可老板不是在问，他是在
**交代状态**：这件事推不动了，球在对方手里。秘书该做的是把那条挪进
「等别人」，并且说清「我不催你了」。

判据收得窄：等回复 / 等答复 / 在等 / 等他回 / 等审批 这些「等 + 具体等法」
的说法才认；单一个「等」字（「等一下」「等等我」）不是状态声明。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from freeagent.app import build_app
from freeagent.domain import TaskKind, TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.mutate import (
    DONE,
    RESUME,
    WAIT,
    apply_mutation,
    plan_mutation,
)

TODAY = date(2026, 12, 15)


@pytest.fixture
def app(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 15, 9, 0))
    return build_app(tmp_path / "w.db", clock=clock)


@pytest.fixture
def meeting(app):
    role = app.roles.create("工作", note="")
    task = app.tasks.create("明天上午十点跟张总碰头聊合同和报价", [role.id])
    return app, task


class TestPlan:
    def test_waiting_is_its_own_action(self) -> None:
        plan = plan_mutation("张总那边我等他回复", TODAY)
        assert plan is not None and plan.action == WAIT

    def test_who_is_taken_from_the_sentence(self) -> None:
        assert plan_mutation("张总那边我等他回复", TODAY).waiting == "张总"
        assert plan_mutation("我在等财务回话", TODAY).waiting == "财务"

    def test_a_pronoun_never_becomes_the_name(self) -> None:
        # 抽不出具体的人就写「对方」—— 屏上写「在等他」等于没说
        assert plan_mutation("等他回复", TODAY).waiting == "对方"

    def test_idle_chatter_is_not_waiting(self) -> None:
        for text in ("等一下", "等等我", "等我一下", "这个先放放"):
            plan = plan_mutation(text, TODAY)
            assert plan is None or plan.action != WAIT


class TestApply:
    def test_the_task_moves_into_waiting(self, meeting) -> None:
        app, task = meeting
        plan = plan_mutation("张总那边我等他回复", TODAY)
        saved = apply_mutation(app.tasks, task, plan, app.lock)
        assert saved.kind is TaskKind.WAIT
        assert saved.waiting_on is not None
        assert saved.waiting_on.who_or_what == "张总"

    def test_a_question_never_moves_a_row(self, meeting) -> None:
        app, task = meeting
        # 带疑问词的一律不是改动
        assert plan_mutation("我在等张总回复吗", TODAY) is None


class TestResume:
    """等候只能进不能出的话，那条事会永远挂在「等别人」里（V1.382）。

    真机原话（2026-12-15，Web 探针第四批）::

        我：张总回话了，那件我接着跟
        她：标完成了：「明天上午十点跟张总碰头聊合同」。

    那件事一个字都没办，只是球回来了 —— 标成完成之后第二天不会再提醒，
    用户以为已经办妥。这是「把没做的事说成做完了」，比答不上来坏得多。
    """

    def test_reply_from_the_other_side_is_a_resume(self) -> None:
        plan = plan_mutation("张总回话了，那件我接着跟", TODAY)
        assert plan is not None and plan.action == RESUME
        assert plan.waiting == "张总"

    def test_it_is_never_taken_as_done(self) -> None:
        assert plan_mutation("张总回话了，那件我接着跟", TODAY).action != DONE

    def test_bare_agreement_is_not_a_resume(self) -> None:
        # 光一句「他同意了」可能是在记一件新事，不该去改库
        assert plan_mutation("他同意了", TODAY) is None

    def test_apply_sends_it_back_to_my_hands(self, meeting) -> None:
        app, task = meeting
        applied = apply_mutation(
            app.tasks, task, plan_mutation("张总那边我等他回复", TODAY), app.lock
        )
        assert applied.kind is TaskKind.WAIT

        back = apply_mutation(
            app.tasks, applied, plan_mutation("张总回话了，那件我接着跟", TODAY), app.lock
        )
        assert back.kind is TaskKind.ACTION
        assert back.state is TaskState.INBOX
        assert back.waiting_on is None