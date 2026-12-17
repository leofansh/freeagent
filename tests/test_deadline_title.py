"""「周五前把周报写完」不再落澄清、标题不留时间壳；「今天下午有什么」只答下午
（V1.488，第十三批探针）。

三处答错：
- 「周五前把周报写完」→ 澄清卡（周几+截止口不在时间标记表、8 个字不到长句线）
- 「明天下午三点前把周报写完」→ 标题「前把周报写完」（钟点条没挡「前」）
- 「今天下午有什么」→ 整天视图，把上午 10:00 的会也念出来
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.capture import _strip_when_prefix
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

WED = datetime(2026, 12, 16, 9, 0)


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(WED), energy_windows=EnergyWindows())
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算 周报")
    return app


class TestWeekdayDeadlineIsRecordable:
    def test_周五前把周报写完_直接记下(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("周五前把周报写完")
            assert reply.kind.value == "recorded", reply.text
            assert "周报" in reply.text, reply.text
            titles = [t.title for t in app.tasks.list_open()]
            assert any("周报" in t and "前" not in t for t in titles), titles
        finally:
            app.close()

    def test_明天下午三点前_标题不带前(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("明天下午三点前把周报写完")
            assert reply.kind.value == "recorded", reply.text
            tasks = [t for t in app.tasks.list_open() if "周报" in t.title]
            assert tasks and tasks[0].title == "把周报写完", tasks[0].title
            assert tasks[0].due_time is not None
            assert tasks[0].due_time.hour == 15, tasks[0].due_time
        finally:
            app.close()


class TestStripWhenPrefixDeadline:
    def test_周五前整段剥掉(self) -> None:
        assert _strip_when_prefix("周五前把合同发给张总") == "把合同发给张总"

    def test_钟点后的前也剥掉(self) -> None:
        assert _strip_when_prefix("明天下午三点前把周报写完") == "把周报写完"

    def test_之内照旧剥(self) -> None:
        assert _strip_when_prefix("今天之内把材料给财务") == "把材料给财务"


class TestVoicedReceiptSameDayOtherWord:
    """事实写「后天」、模型说「周三」—— 同一天，不该判成编了个日子（V1.488）。"""

    def test_同日的另一种说法放行(self) -> None:
        from datetime import date

        from freeagent.services.chat import _invents_a_day

        today = date(2026, 12, 14)  # 周一
        assert not _invents_a_day("记下了，周三前把周报发你。", "排到 后天", "", today=today)
        assert _invents_a_day("记下了，周四前把周报发你。", "排到 后天", "", today=today)


class TestTodayPartView:
    def test_今天下午有什么_只答下午(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("今天上午十点跟客户开会")
            app.chat.respond("今天下午三点跟财务对报价单")
            reply = app.chat.respond("今天下午有什么")
            assert reply.kind.value == "answer", reply.text
            assert "对报价单" in reply.text, reply.text
            assert "跟客户开会" not in reply.text, reply.text
        finally:
            app.close()

    def test_今天上午有什么_只答上午(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("今天上午十点跟客户开会")
            app.chat.respond("今天下午三点跟财务对报价单")
            reply = app.chat.respond("今天上午有什么")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "对报价单" not in reply.text, reply.text
        finally:
            app.close()

    def test_今天有什么_仍是整天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("今天上午十点跟客户开会")
            app.chat.respond("今天下午三点跟财务对报价单")
            reply = app.chat.respond("今天有什么")
            assert "跟客户开会" in reply.text and "对报价单" in reply.text, reply.text
        finally:
            app.close()