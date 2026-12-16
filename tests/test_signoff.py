"""收工语该拿到「今天成了什么 + 明天先动哪件」（V1.414）。

真机里「今天就这样，我先走了」被答成「手上没有未结束的」—— 那是在数还剩
几件。老板关电脑那一分钟只想听两句：今天成了哪几件、明天第一件是什么。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows


def _build(db: Path, when: datetime) -> App:
    app = build_app(db, clock=FrozenClock(when), energy_windows=EnergyWindows())
    app.roles.create("工作", note="财务 材料")
    return app


def _task(app: App, title: str, *, schedule: date | None = None, reminder=None):
    role = app.roles.list_roles()[0].id
    task = app.tasks.create(title, [role])
    if schedule is not None:
        app.tasks.schedule(task.id, schedule)
    if reminder is not None:
        app.tasks.set_reminder_time(task.id, reminder)
    return task


class TestTheButtonIsThere:
    """收工回执问「要不要今晚先排一下」，就得给一枚能点的那句话（V1.419）。"""

    def test_手上有今天没弄完的就给都挪到明天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "btn.db", datetime(2026, 12, 16, 18, 0))
        try:
            _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            reply = app.chat.signoff("今天就这样，我先走了")
            assert reply is not None
            assert reply.suggestions and reply.suggestions[0] == "都挪到明天", (
                reply.suggestions
            )
        finally:
            app.close()

    def test_手上是空的不给这枚按钮(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "btn2.db", datetime(2026, 12, 16, 18, 0))
        try:
            reply = app.chat.signoff("今天就这样")
            assert reply is not None
            assert "都挪到明天" not in (reply.suggestions or ()), reply.suggestions
        finally:
            app.close()


class TestTheSignOff:
    def test_说清今天成了哪几件和明天第一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db", datetime(2026, 12, 16, 18, 0))
        try:
            done = _task(app, "把报价单发给财务", schedule=date(2026, 12, 16))
            app.tasks.complete(done.id)
            _task(
                app,
                "跟张总对预算",
                schedule=date(2026, 12, 17),
                reminder=datetime(2026, 12, 17, 10, 0),
            )

            text = app.chat.respond("今天就这样，我先走了").text

            assert "把报价单发给财务" in text, text
            assert "跟张总对预算" in text, text
            assert "明天" in text, text
        finally:
            app.close()

    def test_今天一件没成也照实说(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db", datetime(2026, 12, 16, 18, 0))
        try:
            _task(app, "跟张总对预算", schedule=date(2026, 12, 17))
            text = app.chat.respond("收工了").text
            assert "没标完成" in text, text
        finally:
            app.close()

    def test_手上一件都没有时不硬凑(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db", datetime(2026, 12, 16, 18, 0))
        try:
            text = app.chat.respond("今天就这样").text
            assert "手上" not in text or "空的" in text, text
            assert "明天" in text, text
        finally:
            app.close()

    def test_问句不当收工(self, tmp_path: Path) -> None:
        """「现在能收工吗」是在问还剩什么，不是收工。"""
        app = _build(tmp_path / "d.db", datetime(2026, 12, 16, 18, 0))
        try:
            text = app.chat.respond("现在能收工吗").text
            assert "今天成了" not in text, text
        finally:
            app.close()