"""「帮我看看今天」「这周五是几号」「哪些事没有截止时间」「周五前要交的」
「周末有什么安排」（V1.484–V1.487）。

第十二批探针从真机句子捞出来的五处答错：
- 「帮我看看今天」→「放到哪条脉络？」（看撞动词表，query_shaped 判 False）
- 「这周五是几号 / 下周三是几号」→ 周视图清点
- 「哪些事没有截止时间」→ 澄清卡
- 「周五前有什么要交的」→ 把周六那件也念进来
- 「周末有什么安排 / 下周末呢」→ 今天视图 / 整周视图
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
    app.roles.create("工作", note="客户 张总 财务 合同 报价单 项目 预算 周报")
    app.chat.respond("今天上午十点跟客户开会")
    app.chat.respond("明天上午十点跟张总过一下合同")
    app.chat.respond("等下周一给财务发预算表")
    app.chat.respond("周六下午三点陪客户吃饭")
    return app


class TestLookAtToday:
    def test_帮我看看今天(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("帮我看看今天")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "脉络" not in reply.text, reply.text
        finally:
            app.close()


class TestWeekdayDate:
    def test_这周五是几号(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("这周五是几号")
            assert reply.kind.value == "answer", reply.text
            assert "12 月 18 日" in reply.text, reply.text
            assert "有 4 件" not in reply.text, reply.text
        finally:
            app.close()

    def test_下周三是几号(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            reply = app.chat.respond("下周三是几号")
            assert reply.kind.value == "answer", reply.text
            assert "12 月 23 日" in reply.text, reply.text
        finally:
            app.close()


class TestNoDeadline:
    def test_哪些事没有截止时间(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            reply = app.chat.respond("哪些事没有截止时间")
            assert reply.kind.value == "answer", reply.text
            assert "等下周一给财务发预算表" in reply.text, reply.text
        finally:
            app.close()


class TestDueBefore:
    def test_周五前要交的不含周六那件(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            reply = app.chat.respond("周五前有什么要交的")
            assert reply.kind.value == "answer", reply.text
            assert "跟客户开会" in reply.text, reply.text
            assert "跟张总过一下合同" in reply.text, reply.text
            assert "陪客户吃饭" not in reply.text, reply.text
        finally:
            app.close()


class TestWeekendView:
    def test_周末有什么安排(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("周末有什么安排")
            assert reply.kind.value == "answer", reply.text
            assert "这个周末" in reply.text, reply.text
            assert "陪客户吃饭" in reply.text, reply.text
        finally:
            app.close()

    def test_下周末呢(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "g.db")
        try:
            reply = app.chat.respond("下周末呢")
            assert reply.kind.value == "answer", reply.text
            assert "下周末" in reply.text, reply.text
            assert "陪客户吃饭" not in reply.text, reply.text
        finally:
            app.close()