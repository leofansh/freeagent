# -*- coding: utf-8 -*-
"""「你帮我盯着点」不许变成空头支票（V1.396 真机）。

探针里模型答的是「好，我盯着。明天三件都压在一天……有变动我提醒您」。
听起来像秘书，实际上本仓**没有后台巡检、没有变更订阅** —— 那句承诺永远不会
兑现，而用户不会回来核对，他会一直等。

这一屏只说两件真事：到点提醒（`reminders`）、每天早上一句（V1.334 的
`upfront`）。承诺清单里**不许出现「有变动我提醒你」**，那是另一种编造。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

NOW = datetime(2026, 12, 15, 16, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


class TestItDoesNotPromiseToWatch:
    def test_it_says_what_it_can_really_do(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        _role(app)
        text = app.chat.respond("你帮我盯着点").text

        assert "到点提醒" in text
        assert "每天早上一句" in text
        assert "有变动我提醒您" not in text and "有变动我提醒你" not in text
        assert "盯不到" in text, "边界要说出来，否则用户以为在盯着"

    def test_it_points_at_the_one_thing_due_today(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        task = app.tasks.create("写销售周报", [_role(app)])
        app.tasks.schedule(task.id, date(2026, 12, 15))
        app.tasks.set_due_time(task.id, datetime(2026, 12, 15, 17, 0))

        text = app.chat.respond("帮我盯着点这件事").text

        assert "写销售周报" in text and "17:00" in text

    def test_asking_about_watching_is_not_a_request_to_watch(self, tmp_path: Path) -> None:
        """「这周我得盯哪几件」是问清单 —— 被这条抢走就答非所问。"""
        app = _build(tmp_path / "c.db")
        _role(app)
        text = app.chat.respond("这周我得盯哪几件").text
        assert "盯不到" not in text