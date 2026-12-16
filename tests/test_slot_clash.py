"""那一刻你已经有事了（V1.392）。

秘书与工具最省成本的一处差别：记下一件时，如果**同一个钟点**上已经有别
的事，顺口提一句。工具不会 —— 它只会说「记下了」，然后那天早上你收到
两条同时响的提醒。

判据刻意窄：**同一天 + 同一小时分钟**（截止与提醒都算「那一刻」）。
不判「那天太挤」，也不建议挪哪件 —— 撞车怎么处理只有老板自己能定。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock


def _build(db: Path) -> App:
    app = build_app(db, clock=FrozenClock(datetime(2026, 12, 16, 8, 30)))
    # 规则型归类靠 note 里的词认脉络 —— 两句话都要能落到这一条上，
    # 否则回执会先问「放到哪条脉络」，撞车那句根本走不到。
    app.roles.create("工作", note="预算 张总 李总 碰")
    return app


def _facts(reply) -> dict[str, str]:
    return dict(reply.facts)


class TestSameClock:
    def test_it_says_who_else_is_there(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("明天上午十点跟李总碰一下")
            assert reply.facts, "回执没有事实表"
            assert "同刻还有" in _facts(reply), reply.text
            assert "张总" in _facts(reply)["同刻还有"], reply.text
        finally:
            app.close()

    def test_another_hour_is_not_a_clash(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("明天下午三点跟李总碰一下")
            assert "同刻还有" not in _facts(reply), reply.text
        finally:
            app.close()

    def test_another_day_is_not_a_clash(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "c.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            reply = app.chat.respond("后天上午十点跟李总碰一下")
            assert "同刻还有" not in _facts(reply), reply.text
        finally:
            app.close()