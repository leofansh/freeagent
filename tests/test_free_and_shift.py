"""相对量改期与「哪天空」的口径（V1.437 / V1.438）。

两条都来自真机探针：

- V1.437「把这个会推迟半小时」此前不动 —— 原话没点日子，规则层给
  `when=None`，而「推迟半小时」不是钟点、`_clock_in_text` 也读不出东西，
  于是回一句「改到哪天？」。可他说的是**量**，不是**日子**。
- V1.438「这周哪天空」在同一屏上说了两句相反的话 ——「这周剩下天天都
  空着，哪天都行」＋「不在的日子：明天『要去杭州出差』」。出差那天确实
  没有排事，但往那儿排就是白排，所以他问的是**能排事的那些天**。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

# 2026-12-16 是周三；12-17 周四、12-18 周五。
WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(
        db, clock=FrozenClock(WED), energy_windows=EnergyWindows()
    )
    app.roles.create("工作", note="财务 材料 预算 张总 合同 周报 评审 会议")
    return app


def _when(task) -> datetime:
    """这条的「几点」：记成待办的落在 due，记成提醒的落在 reminder。"""
    return task.due_time or task.reminder_time


class TestRelativeShift:
    def test_推迟半小时只挪钟点(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("明天上午十点跟张总开会")
            reply = app.chat.respond("把这个会推迟半小时")
            assert "10:30" in reply.text, reply.text
            task = app.tasks.list_open()[0]
            assert _when(task).strftime("%H:%M") == "10:30"
            # 日子不许动（V1.434 的同一条纪律）
            assert _when(task).date().isoformat() == "2026-12-17"
        finally:
            app.close()

    def test_提前一小时算得出(self, tmp_path: Path) -> None:
        # 规则层不认「提前」（`_RESCHEDULE_RE` 只有推迟/延后/挪到…）：
        # 「提前半小时提醒我」里的提前是**提前量**，把它也算成改期会让
        # 记事那句变成「改已有的一条」。所以「提前」这条路由模型判，
        # 这里钉住的是算得出的那一层：15:00 提前一小时 = 14:00。
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("后天下午三点项目评审")
            task = app.tasks.list_open()[0]
            assert _when(task).strftime("%H:%M") == "15:00"
            assert app.chat._relative_clock("评审提前一小时", task) == (14, 0)
            assert app.chat._relative_clock("评审往后挪半小时", task) == (15, 30)
        finally:
            app.close()

    def test_两个方向都有就不猜(self, tmp_path: Path) -> None:
        # 「提前」和「推迟」同时在句子里 = 不是一句能算清的话，宁可不动
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总开会")
            task = app.tasks.list_open()[0]
            assert (
                app.chat._relative_clock("这个会本来推迟现在改成提前半小时", task)
                is None
            )
        finally:
            app.close()

    def test_说不上量的不硬算(self, tmp_path: Path) -> None:
        # 「把会挪一挪」= 没给量，`_relative_clock` 必须返回 None
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总开会")
            chat = app.chat
            task = app.tasks.list_open()[0]
            assert chat._relative_clock("把这个会挪一挪", task) is None
            assert chat._relative_clock("把这个会推迟半小时", task) == (10, 30)
        finally:
            app.close()

    def test_挪过零点不落库(self, tmp_path: Path) -> None:
        # 00:30 往前挪一小时 = 前一天，那是「改日子」不是「挪钟点」
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("明天上午十点跟张总开会")
            task = app.tasks.list_open()[0]
            app.tasks.set_reminder_time(task.id, datetime(2026, 12, 17, 0, 30))
            task = app.tasks.get(task.id)
            assert app.chat._relative_clock("提前一小时", task) is None
        finally:
            app.close()


class TestFreeWeekWithAway:
    def test_出差那天不算空(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("明天我要去杭州出差")
            reply = app.chat.respond("这周哪天空")
            assert "天天都空着" not in reply.text, reply.text
            assert "杭州出差" in reply.text, reply.text
            # 今天（周三）、后天（周五）之外还有周六周日，但那不在「这周剩下」里
            assert "今天" in reply.text, reply.text
        finally:
            app.close()

    def test_没有出差时照旧说天天都空(self, tmp_path: Path) -> None:
        # 反面：加了闸之后别把普通情况也说成「空着的是 A、B、C」
        app = _build(tmp_path / "g.db")
        try:
            reply = app.chat.respond("这周哪天空")
            assert "天天都空着" in reply.text, reply.text
        finally:
            app.close()

    def test_全周都不在时不说空着(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "h.db")
        try:
            app.chat.respond("今天到周日我都在北京出差")
            reply = app.chat.respond("这周哪天空")
            assert "没有能排事的日子" in reply.text, reply.text
            assert "空着的是" not in reply.text, reply.text
        finally:
            app.close()