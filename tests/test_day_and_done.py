"""问哪天答哪天：空档与「这周做了什么」（V1.373）。

两处实测都是**问哪天答哪天**这条老规矩漏掉的问法：

* 「明天上午有空吗」被答成今天（它不是在问清单，是在问空档）；
* 「这周我做了什么」被答成「上周没有已结束的事务」—— 闭集里只有
  「上周做完的」这一格，模型只能选它，于是方向反了还不报错。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock
from freeagent.services.receipt import speak_day


def _app(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(datetime(2026, 12, 15, 9, 0)))
    role = app.roles.create("工作", note="")
    app.tasks.create(
        "给张总打电话聊合同", [role.id],
        scheduled_for=date(2026, 12, 16),
        reminder_time=datetime(2026, 12, 16, 15, 0),
    )
    app.tasks.create("把报价单发给张总", [role.id], scheduled_for=date(2026, 12, 18))
    app.tasks.create(
        "看日报", [role.id],
        scheduled_for=date(2026, 12, 15),
        reminder_time=datetime(2026, 12, 15, 10, 0),
    )
    return app


class TestTheFreeSlot:
    def test_a_free_morning_says_free(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天上午有空吗")
            assert reply.kind is ChatReplyKind.ANSWER
            assert "明天上午" in reply.text
            assert "空着" in reply.text
        finally:
            app.close()

    def test_an_occupied_afternoon_says_what(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "b.db")
        try:
            reply = app.chat.respond("明天下午有空吗")
            assert "明天下午" in reply.text
            assert "15:00" in reply.text
            assert "给张总打电话" in reply.text
        finally:
            app.close()

    def test_a_day_only_errand_is_named_as_such(self, tmp_path: Path) -> None:
        """只排了日子没给钟点的，不硬塞进上午或下午。"""
        app = _app(tmp_path / "c.db")
        try:
            reply = app.chat.respond("12 月 18 日上午有空吗")
            assert "报价单" in reply.text
            assert "没给钟点" in reply.text or "只排了日子" in reply.text
        finally:
            app.close()

    def test_another_day_is_not_answered_with_today(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "d.db")
        try:
            reply = app.chat.respond("后天有空吗")
            assert "今天" not in reply.text.split("空着")[0]
            # V1.389：两周之内说人话 —— 问「后天」就答「后天」，不必再让
            # 老板把「12 月 17 日」换算一遍（原先钉的是那个月日）。
            assert speak_day(date(2026, 12, 17), app.clock.today()) in reply.text
        finally:
            app.close()


class TestWhatIDid:
    def test_this_week_is_this_not_last(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "e.db")
        try:
            task = app.tasks.list_open()[0]
            app.tasks.complete(task.id)
            reply = app.chat.respond("这周我做了什么")
            assert "本周" in reply.text or "这周" in reply.text
            assert "上周" not in reply.text
            assert task.title in reply.text
        finally:
            app.close()

    def test_last_week_still_works(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "f.db")
        try:
            reply = app.chat.respond("上周我做了什么")
            assert "上周" in reply.text
        finally:
            app.close()

    def test_the_outlook_question_is_untouched(self, tmp_path: Path) -> None:
        """「这周我得盯哪几件」问的是还没做的，不许被当成回顾。"""
        app = _app(tmp_path / "g.db")
        try:
            reply = app.chat.respond("这周我得盯哪几件")
            assert "没有" not in reply.text or "排进来" in reply.text
            assert "报价单" in reply.text
        finally:
            app.close()


class TestDoneIsNotDropped:
    """「我做了什么」问的是做成的，放弃的那些不能算进去（V1.377）。

    探针实测：放下一条报价单之后再问「这周我做了什么」，回的是「这周只有
    一件，是…，这件已经放弃了」—— 把放弃说成了做过。这条错法比答不出坏：
    用户会以为那件事已经办完，从此不再管它。
    """

    def test_a_dropped_task_is_not_counted_as_done(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "h.db")
        try:
            task = app.tasks.list_open()[0]
            app.tasks.drop(task.id)
            reply = app.chat.respond("这周我做了什么")
            assert "完成 1 件" not in reply.text
            assert "放下 1 件" in reply.text
            assert "不算做完" in reply.text
        finally:
            app.close()

    def test_done_and_dropped_are_reported_apart(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "i.db")
        try:
            first, second = app.tasks.list_open()[:2]
            app.tasks.complete(first.id)
            app.tasks.drop(second.id)
            reply = app.chat.respond("这周我做了什么")
            assert "完成 1 件" in reply.text
            assert "放下 1 件" in reply.text
            assert first.title in reply.text
            assert second.title in reply.text
        finally:
            app.close()