"""等候不是记进库就完事：它得有个「过多久问一句」（V1.441）。

真机：他说「把报价单发给财务了，等他们回话」。库里多了一条等候，回执也
说记下了 —— 然后这条**再也没出现过**：该看、催办、今日提示三处的判据都是
``waiting_on.follow_up_at`` 已过，而这句话落库时那一格是空的，只有他自己
想起、并且手敲一次 ``/followup`` 才会回来。秘书不会这样：他说「我在等你」
的时候，默认两天后会问一句 —— 而且要说出来。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskKind
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path, now: datetime = WED, *, roles: bool = True) -> App:
    app = build_app(db, clock=FrozenClock(now), energy_windows=EnergyWindows())
    if roles:
        app.roles.create("工作", note="财务 报价单")
    return app


class TestWaitGetsAFollowUp:
    def test_等候落库就带跟进时刻(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("把报价单发给财务了，等他们回话")
            task = app.tasks.list_all()[0]
            assert task.kind is TaskKind.WAIT
            assert task.waiting_on is not None
            assert task.waiting_on.follow_up_at == datetime(2026, 12, 18, 9, 0)
        finally:
            app.close()

    def test_回执把跟进时刻说出来(self, tmp_path: Path) -> None:
        # 替他定了默认值却不告诉他，就是「静默处理」。
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("把报价单发给财务了，等他们回话")
            assert "后天 09:00" in reply.text, reply.text
            assert "我问你一句" in reply.text, reply.text
            # 等候不是「没排期」：这两句放在一起互相打脸。
            assert "今天不用惦记它" not in reply.text, reply.text
        finally:
            app.close()

    def test_到了那天就进该看(self, tmp_path: Path) -> None:
        # 光有那一格不够 —— 真到期了要真出现，否则这条规则等于没写。
        db = tmp_path / "c.db"
        app = _build(db)
        try:
            app.chat.respond("把报价单发给财务了，等他们回话")
            assert app.advisor.report() is None or not [
                it for it in app.advisor.report().top if it.source == "wait_overdue"
            ]
        finally:
            app.close()
        later = _build(db, datetime(2026, 12, 18, 10, 0), roles=False)
        try:
            report = later.advisor.report()
            assert report is not None
            sources = {it.source for it in report.top}
            assert "wait_overdue" in sources, report
        finally:
            later.close()

    def test_终端那条回执也说跟进时刻(self, tmp_path: Path) -> None:
        # 三个入口同一份落库（capture_task），回执却各说各的 —— 终端那份
        # 不念出来，就变成「有模型时会说、没有时不说」。
        app = _build(tmp_path / "d.db")
        try:
            buf = io.StringIO()
            repl = Repl(app, out=buf)
            repl.handle("把报价单发给财务了，等他们回话")
            out = buf.getvalue()
            assert "在等" in out, out
            assert "我问你一句" in out, out
            task = app.tasks.list_all()[0]
            assert task.waiting_on is not None
            assert task.waiting_on.follow_up_at is not None
        finally:
            app.close()


class TestWaitInAnEmptyList:
    def test_空库里的等回话是新事不是找不到(self, tmp_path: Path) -> None:
        # 此前这句得到的是「没找到你说的那一条 —— 现在没有未结束的事」：
        # 他刚交代完一件事，回答却是「没有事」。
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("把报价单发给财务了，等他们回话")
            assert "没找到" not in reply.text, reply.text
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_空库里的标完成仍说没找到(self, tmp_path: Path) -> None:
        # 反面：那是对**已有工作**的声称，不能凭空落一条已完成的事。
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("把报价单标完成")
            assert "没找到" in reply.text, reply.text
            assert app.tasks.list_all() == []
        finally:
            app.close()