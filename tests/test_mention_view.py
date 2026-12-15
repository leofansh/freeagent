"""按人、按事问（V1.372）。

坏掉的形状（第二批口语体检，Web 真模型）：问「张总那边有什么要跟的」，
回的是**库里全部四条**，连「看日报」都在里面。答得不假，但没回答问题；
而且它被交到模型手里时更糟 —— 模型回「我没把握，你是要记一件事还是想
看点啥」，而库里明明白白有两条。

判据只有一条：句子里点了名（`X 那边…` / `X 的事…`），**且这个名在库里
真能对上**。对不上必须交回别处，不能答「X 那边没事了」。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock


def _app(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(datetime(2026, 12, 15, 9, 0)))
    role = app.roles.create("工作", note="")
    app.tasks.create("给张总打电话聊合同", [role.id], scheduled_for=date(2026, 12, 16))
    app.tasks.create("把报价单发给张总", [role.id], scheduled_for=date(2026, 12, 18))
    app.tasks.create("看日报", [role.id], scheduled_for=date(2026, 12, 15))
    return app


class TestItFiltersByIdentity:
    def test_a_person_narrows_the_list(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "a.db")
        try:
            reply = app.chat.respond("张总那边有什么要跟的")
            assert reply.kind is ChatReplyKind.ANSWER
            assert "张总" in reply.text
            assert "看日报" not in reply.text, "问张总，答里出现了不相关的一条"
            assert "2" in reply.text
        finally:
            app.close()

    def test_an_errand_narrows_it_too(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "b.db")
        try:
            reply = app.chat.respond("报价单的事到哪一步了")
            assert "报价单" in reply.text
            assert "看日报" not in reply.text
        finally:
            app.close()


class TestItDoesNotGuess:
    def test_an_unknown_name_is_not_answered_empty(self, tmp_path: Path) -> None:
        # 库里没有李总。答「李总那边没事了」比不答更坏 —— 用户会以为
        # 系统知道李总这个人。
        app = _app(tmp_path / "c.db")
        try:
            reply = app.chat.respond("李总那边呢")
            assert "李总那边还有 0 件" not in reply.text
            assert "没有" not in reply.text
        finally:
            app.close()

    def test_a_pronoun_is_not_a_name(self, tmp_path: Path) -> None:
        for pronoun in ("这个那边呢", "那个那边呢"):
            app = _app(tmp_path / (pronoun + ".db"))
            try:
                reply = app.chat.respond(pronoun)
                assert "那边还有" not in reply.text, reply.text
            finally:
                app.close()

    def test_a_role_still_wins(self, tmp_path: Path) -> None:
        # 说的是库里真有的脉络名时，那个才是他问的东西。
        app = _app(tmp_path / "d.db")
        try:
            reply = app.chat.respond("工作那边有什么")
            assert "工作" in reply.text
            assert "3" in reply.text
        finally:
            app.close()


class TestItStaysOutOfTheWay:
    def test_a_plain_list_is_untouched(self, tmp_path: Path) -> None:
        app = _app(tmp_path / "e.db")
        try:
            reply = app.chat.respond("有什么事务")
            assert "3" in reply.text
        finally:
            app.close()