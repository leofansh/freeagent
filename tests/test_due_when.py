"""「这件事什么时候到期」「张总那件什么时候到期」（V1.454）。

真机里这两句都答「我没把握你是想记一件事，还是……」—— 截止日期就在库里那
一格，模型看不见，问一句比答一句贵。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单")
    return app


class TestDueWhen:
    def test_指上一屏那条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            one = app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("周五前把报价单发给财务")
            assert one.task_id is not None
            reply = app.chat.respond("这件事什么时候到期", context_ids=(one.task_id,))
            assert reply.kind.value == "answer", reply.text
            assert "合同" in reply.text
            assert "10:00" in reply.text
        finally:
            app.close()

    def test_按人名认那一件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("周五前把报价单发给财务")
            reply = app.chat.respond("张总那件什么时候到期")
            assert reply.kind.value == "answer", reply.text
            assert "合同" in reply.text
            assert "报价单" not in reply.text
        finally:
            app.close()

    def test_说不出哪件就问一句(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.chat.respond("周五前把报价单发给财务")
            reply = app.chat.respond("几号截止")
            assert reply.kind.value == "answer", reply.text
            assert "哪一件" in reply.text
        finally:
            app.close()

    def test_不落库(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            before = len(app.tasks.list_open())
            app.chat.respond("这件事什么时候到期")
            app.chat.respond("几号截止")
            assert len(app.tasks.list_open()) == before
        finally:
            app.close()


class TestDueWhenByCoreWord:
    """V1.474：带壳的标题只说了芯（「周报什么时候交」），也要认得出那一件。"""

    def test_带壳标题说芯也认(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("这周五前把跟张总的合同条款逐条过完")
            app.chat.respond("明天下午三点跟财务对报价单")
            reply = app.chat.respond("合同什么时候交")
            assert reply.kind.value == "answer", reply.text
            assert "合同" in reply.text
            assert "哪一件" not in reply.text, reply.text
            assert "报价单" not in reply.text
        finally:
            app.close()

    def test_对上两字的不止一条仍问(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("这周五前把跟张总的合同条款逐条过完")
            app.chat.respond("明天下午三点跟财务对合同报价")
            reply = app.chat.respond("合同什么时候交")
            assert "哪一件" in reply.text, reply.text
        finally:
            app.close()


class TestNamedBeatsContext:
    """V1.493：句子里点了名的先说话，别拿上一屏那条答（评测抓到的静默答错）。"""

    def test_刚改期过别条_再问周报到期别答成上一条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "g.db")
        try:
            call = app.chat.respond("明天下午三点给张总回电话")
            work = app.roles.create("周报组")
            app.tasks.create("销售周报", [work.id])
            reply = app.chat.respond(
                "销售周报什么时候到期",
                context_ids=(call.task_id,) if call.task_id else (),
            )
            assert reply.kind.value == "answer", reply.text
            assert "销售周报" in reply.text, reply.text
            assert "回电话" not in reply.text, reply.text
        finally:
            app.close()