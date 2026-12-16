"""哪天不在：出差 / 请假是**日子的属性**，不是一条待办（V1.421）。

真机里「下周三我在上海出差」被记成一条叫「在上海出差」的事务。三层症状：
那天凭空多一件、「有空吗」答成「排着 1 件」、到了那天开始算逾期。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.away import parse_away, parse_away_clear, parse_away_span
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)  # 周三
NEXT_WED = date(2026, 12, 23)


def _build(db: Path) -> App:
    app = build_app(
        db, clock=FrozenClock(datetime(2026, 12, 16, 9, 0)),
        energy_windows=EnergyWindows(),
    )
    app.roles.create("工作", note="财务 材料 预算 张总 报价单")
    return app


class TestTheRecognizer:
    def test_说出差就是那天不在(self) -> None:
        assert parse_away("下周三我在上海出差", TODAY) == (NEXT_WED, "上海出差")

    def test_请假与外面也算(self) -> None:
        assert parse_away("后天我请假", TODAY) == (date(2026, 12, 18), "请假")
        assert parse_away("明天我不在公司", TODAY) == (
            date(2026, 12, 17), "不在公司",
        )

    def test_问句与排事都不算(self) -> None:
        assert parse_away("下周三你有空吗", TODAY) is None
        assert parse_away("明天上午安排一下跟张总见面", TODAY) is None

    def test_不带日子的不算(self) -> None:
        # 「我在出差」没有哪天，记成今天会是一次凭空的断言
        assert parse_away("我在出差", TODAY) is None

    def test_改口认得出(self) -> None:
        assert parse_away_clear("下周三不出差了", TODAY) == (NEXT_WED, "出差")
        # 「不出差」不是「出差」—— 反过来走就是又出一次差
        assert parse_away("下周三不出差了", TODAY) is None


class TestTheBroad:
    """整段（V1.426）：「下周我休假」是那一周都不在，不是一条待办。"""

    def test_下周整周(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("下周我休假")
            assert "7 天" in reply.text, reply.text
            assert "记下了" in reply.text, reply.text
            assert "日子还没排" not in reply.text, reply.text
        finally:
            app.close()

    def test_下个月整月(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("下个月我休假")
            assert "1 月 31 日" in reply.text, reply.text
            assert "31 天" in reply.text, reply.text
        finally:
            app.close()

    def test_下周三不算整段落(self) -> None:
        # 「下周三」是具体一天，不能被整段那条吃成一周
        from freeagent.services.away import parse_away_broad

        assert parse_away_broad("下周三我休假", TODAY) is None


class TestTheSpan:
    """一段日子（V1.424）：「下周三到周五」是三天，不是一天。"""

    def test_认得出两头同一周(self) -> None:
        span = parse_away_span("下周三到周五我在北京出差", TODAY)
        assert span is not None
        days, note = span
        assert days == [date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)]
        assert note == "北京出差", note

    def test_倒着的两头不认(self) -> None:
        assert parse_away_span("下周五到周三我在北京出差", TODAY) is None

    def test_太长的一段不认(self) -> None:
        # 「12月16日到3月1日」记成两个多月的不在，比不认更糟
        assert parse_away_span("12月16日到3月1日我在外面", TODAY) is None

    def test_问句不算(self) -> None:
        assert parse_away_span("下周三到周五有人在吗", TODAY) is None

    def test_记下这一段再说清那几天有事(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周四 10:00 跟张总过预算")
            reply = app.chat.respond("下周三到周五我在北京出差")
            assert "3 天" in reply.text, reply.text
            assert "跟张总过预算" in reply.text, reply.text
            reply = app.chat.respond("下周四有什么安排")
            assert "北京出差" in reply.text, reply.text
        finally:
            app.close()

    def test_晨报那天也要说出差(self, tmp_path: Path) -> None:
        # V1.425：晨报每天都在，出差那天最该说的那句反而从不出现
        from freeagent.services.hints import brief_line

        app = _build(tmp_path / "f.db")
        try:
            assert brief_line(app) == ""
            app.chat.respond("今天我在上海出差")
            line = brief_line(app)
            assert "上海出差" in line, line
        finally:
            app.close()

    def test_一段日子只说一遍下周(self, tmp_path: Path) -> None:
        # V1.424：两头各说一遍会成「下周三到下周五」，那是两星期
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("下周三到周五我在北京出差")
            assert "下周三到周五" in reply.text, reply.text
            assert "到下周五" not in reply.text, reply.text
        finally:
            app.close()

    def test_一段也能改口(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周三到周五我在北京出差")
            reply = app.chat.respond("下周三到周五不出差了")
            assert "不算你不在" in reply.text, reply.text
            reply = app.chat.respond("下周四有什么安排")
            assert "北京出差" not in reply.text, reply.text
        finally:
            app.close()


class TestTheReply:
    def test_不记成待办(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            reply = app.chat.respond("下周三我在上海出差")
            assert reply.kind.value == "recorded", reply.text
            assert "上海出差" in reply.text
            assert app.tasks.list_all() == []
            assert app.away.on(NEXT_WED) is not None
        finally:
            app.close()

    def test_空着改成说你在哪(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("下周三我在上海出差")
            reply = app.chat.respond("下周三我有空吗")
            assert "上海出差" in reply.text, reply.text
            assert "空着" not in reply.text, reply.text
        finally:
            app.close()

    def test_记事回执要提一句那天你不在(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("下周三我在上海出差")
            reply = app.chat.respond("下周三10:00跟张总对预算")
            assert "上海出差" in reply.text, reply.text
            # 事情照记 —— 不因为那天不在就不记事
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_改口之后那天照常排事(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("下周三我在上海出差")
            gone = app.chat.respond("下周三不出差了")
            assert gone.kind.value == "recorded", gone.text
            assert app.away.on(NEXT_WED) is None
            again = app.chat.respond("下周三我有空吗")
            assert "空着" in again.text, again.text
        finally:
            app.close()

    def test_今天屏也要先说今天在不在(self, tmp_path: Path) -> None:
        # V1.422：每天第一句最该说的是「你今天不在城里」
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("今天我在上海出差")
            reply = app.chat.respond("今天该做什么")
            assert "上海出差" in reply.text, reply.text
        finally:
            app.close()

    def test_那天已经排了事要说出来(self, tmp_path: Path) -> None:
        # V1.423：「下周三我在上海出差」时，下周三已经排着的事不能被吞掉
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周三 10:00 跟张总过预算")
            reply = app.chat.respond("下周三我在上海出差")
            assert "上海出差" in reply.text, reply.text
            assert "张总" in reply.text, reply.text
            assert "挪" in reply.text, reply.text
        finally:
            app.close()

    def test_那天没排事就不多嘴(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "f.db")
        try:
            reply = app.chat.respond("下周三我在上海出差")
            assert "挪" not in reply.text, reply.text
        finally:
            app.close()

    def test_下周清单也要说哪几天不在(self, tmp_path: Path) -> None:
        # V1.422 真机逮到：「不在的日子」被措辞层读成「定了一件事：下周三去
        # 上海出差」—— 半个月的总结反了。断言不写「定了一件事」，也断言事实里
        # 有「不在的日子」这一格。
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周三我在上海出差")
            reply = app.chat.respond("下周有什么安排")
            assert "上海出差" in reply.text, reply.text
            assert "定了一件事" not in reply.text, reply.text
            labels = [label for label, _value in reply.facts]
            assert "不在的日子" in labels, labels
        finally:
            app.close()

    def test_出差那天说没有排事也要说清在出差(self, tmp_path: Path) -> None:
        # V1.422：屏上「没有排进来的事务」是实话，但那天他在外地
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周三我在上海出差")
            reply = app.chat.respond("12月23号有什么安排")
            assert "上海出差" in reply.text, reply.text
            assert "没有排进来的事务" in reply.text, reply.text
        finally:
            app.close()

    def test_一周空档要说清哪几天不在(self, tmp_path: Path) -> None:
        # V1.422：「天天都空着」留着；但出差那几天不排事，必须说出来
        app = _build(tmp_path / "f.db")
        try:
            app.chat.respond("下周三我在上海出差")
            reply = app.chat.respond("下周哪天能空出来")
            assert "上海出差" in reply.text, reply.text
        finally:
            app.close()

    def test_同一天说两遍只留最后一句(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "e.db")
        try:
            app.chat.respond("下周三我在上海出差")
            app.chat.respond("下周三我在北京出差")
            hit = app.away.on(NEXT_WED)
            assert hit is not None and "北京" in hit.note, hit
        finally:
            app.close()