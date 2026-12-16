"""「上次跟张总说的那件事是什么」要翻自己的流水，不能反问、也不能编（V1.449）。

真机：这句落到澄清卡（「我没把握 —— 你是要记一件事，还是想看点什么？」）。
而原话就在 ``conversation_turns`` 里 —— 让她猜，她会给一句像那么回事的话，
那是本仓最不能出的错。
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
    app.roles.create("工作", note="客户 张总 合同")
    return app


class TestSaidBefore:
    def test_翻得到原话(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.conversations.exchange("web", "k1", "先跟张总过一下合同，别急着报价", "记下了")
            reply = app.chat.respond("上次跟张总说的那件事是什么")
            assert "别急着报价" in reply.text, reply.text
            assert "我没把握" not in reply.text, reply.text
        finally:
            app.close()

    def test_没说过就说没找到不编(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            reply = app.chat.respond("上回跟李总聊的啥")
            assert "没找到" in reply.text, reply.text
            assert "李总" in reply.text, reply.text
        finally:
            app.close()

    def test_跨会话也翻得到(self, tmp_path: Path) -> None:
        # 「上次说的话」不限于当前这条线：换个话题再问，仍是同一件事。
        app = _build(tmp_path / "c.db")
        try:
            app.conversations.exchange("feishu", "oc_other", "跟张总的合同周五前要签", "好")
            reply = app.chat.respond("那天跟张总说什么了")
            assert "周五前要签" in reply.text, reply.text
        finally:
            app.close()

    def test_交代状态不被吞成查询(self, tmp_path: Path) -> None:
        # 反面：这是「我办完了」，不是「我说了什么」—— 不许被翻原话那条闸接走。
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总过一下合同")
            app.conversations.exchange("web", "k1", "跟张总过一下合同", "记下了")
            reply = app.chat.respond("上次说的那件事我办完了")
            assert "原话" not in reply.text, reply.text
        finally:
            app.close()

    def test_太久的不算(self, tmp_path: Path) -> None:
        # 窗口是 45 天：更早的原话不做「上次」答，更不能假装没有。
        app = _build(tmp_path / "e.db")
        try:
            app.conversations.exchange("web", "k1", "跟张总说的旧事", "好")
            with app.conn:
                app.conn.execute(
                    "UPDATE conversation_turns SET created_at = ? WHERE text LIKE ?",
                    ("2026-09-01T09:00:00", "%旧事%"),
                )
            reply = app.chat.respond("上次跟张总说的那件事是什么")
            assert "没找到" in reply.text, reply.text
        finally:
            app.close()