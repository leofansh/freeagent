# -*- coding: utf-8 -*-
"""「做到什么程度算完」是一件事，不是一次确认（V1.402）。

真机原话：说完「把报价单发给财务，周五前」再补一句
「这件事我想做到财务签收为止」，回答是
「您是想把它改成「等财务签收」的状态，还是先记下「签收后确认」这一步？」
—— 既没落库，也没回答。而这句话恰恰是秘书最该记住的那一类：它决定了
之后每一次「到哪一步了」里那句「算完的标准」。

四条钉子：
* 它排在模型之前（模型只会记成一条叫「做到财务签收为止」的待办）；
* 标准取**原话**，只切引导语与收尾词；
* 旧标准要一起说出来（改了哪个定义，用户得知道）；
* 认不出是哪一条就不猜（交给下游反问）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(datetime(2026, 12, 18, 9, 0)))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


class TestSettingTheStandard:

    def test_the_sentence_lands(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])

            reply = app.chat.respond(f"把报价单发给财务这件事我想做到财务签收为止")

            got = app.restore.open_task(task.id).effective_definition_of_done
            assert got == "财务签收", got
            assert "财务签收" in reply.text, reply.text
        finally:
            app.close()

    def test_it_does_not_make_a_new_task(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.tasks.create("把报价单发给财务", [_role(app)])

            app.chat.respond("把报价单发给财务我想做到财务签收为止")

            assert len(app.tasks.list_all()) == 1, [
                t.title for t in app.tasks.list_all()
            ]
        finally:
            app.close()

    def test_the_old_standard_is_named(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])
            app.tasks.set_definition_of_done(task.id, "发出去就行")

            reply = app.chat.respond("把报价单发给财务我想做到财务签收为止")

            assert "原来是「发出去就行」" in reply.text, reply.text
        finally:
            app.close()

    def test_a_question_is_not_a_standard(self, tmp_path: Path) -> None:
        """「做到什么程度算完？」是问，不是定。"""
        app = _build(tmp_path / "d.db")
        try:
            task = app.tasks.create("把报价单发给财务", [_role(app)])

            app.chat.respond("把报价单发给财务做到什么程度为止？")

            assert app.restore.open_task(task.id).effective_definition_of_done in (
                None,
                "",
            )
        finally:
            app.close()

    def test_no_target_no_guess(self, tmp_path: Path) -> None:
        """认不出是哪一条就不动库（交给下游反问）。"""
        app = _build(tmp_path / "e.db")
        try:
            first = app.tasks.create("把报价单发给财务", [_role(app)])
            second = app.tasks.create("跟张总对预算", [_role(app)])

            app.chat.respond("这件事我想做到客户签字为止")

            for task in (first, second):
                assert app.restore.open_task(task.id).effective_definition_of_done in (
                    None,
                    "",
                )
        finally:
            app.close()