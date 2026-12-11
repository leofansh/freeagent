"""Web「综合参谋」视图端点测试（P2.1 / V1.258）。

``GET /api/advisor`` 是跨今日 / 等候承诺逾期 / 本周回顾的只读聚合投影。
本测试盯住：端点存在、分组齐全、每条可回指事务、空库给空骨架不硬凑、
本周计数与 week 视图同口径。
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from freeagent.app import build_app  # noqa: E402
from freeagent.domain import TaskKind, WaitingKind, WaitingOn  # noqa: E402
from freeagent.services.advisor import (  # noqa: E402
    SRC_PROMISE_OVERDUE,
    SRC_TODAY,
    SRC_UNSCHEDULED,
    SRC_WAIT_OVERDUE,
)
from freeagent.services.clock import FrozenClock  # noqa: E402
from freeagent.services.sorting import EnergyWindows  # noqa: E402
from freeagent.web.server import create_server  # noqa: E402
from test_web import get  # noqa: E402

NOW = datetime(2026, 10, 21, 15, 0)  # 周三


@pytest.fixture
def served(tmp_path):
    frozen = FrozenClock(NOW)
    application = build_app(
        tmp_path / "agent.db", clock=frozen, energy_windows=EnergyWindows()
    )
    role = application.roles.create("工作")
    server = create_server(application, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}", application, role
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        application.close()


def _waiting(app, role, *, follow_up_at, title="等张总回合同"):
    return app.tasks.create(
        title, [role.id], kind=TaskKind.WAIT,
        waiting_on=WaitingOn(
            kind=WaitingKind.PERSON, who_or_what="张总",
            since=NOW - timedelta(days=3), follow_up_at=follow_up_at,
        ),
    )


def _promised(app, role, *, promised_for, title="给张总报价单"):
    task = app.tasks.create(title, [role.id])
    app.promise.promise(
        "周三前给张总报价单", contact_name="张总",
        promised_for=promised_for, task_id=task.id,
    )
    return task


class TestAdvisorEndpoint:
    def test_empty_returns_empty_skeleton(self, served):
        addr, _app, _role = served
        status, body, _headers = get(addr, "/api/advisor")
        assert status == 200
        assert body["kind"] == "advisor"
        assert body["empty"] is True
        assert body["top"] == []
        assert body["watch"] == []
        assert body["week"] is None

    def test_top_groups_promise_wait_today(self, served):
        addr, app, role = served
        _promised(app, role, promised_for=NOW - timedelta(days=2))
        _waiting(app, role, follow_up_at=NOW - timedelta(days=1))
        app.tasks.create("今天要交的方案", [role.id], scheduled_for=NOW.date())

        status, body, _headers = get(addr, "/api/advisor")
        assert status == 200
        sources = {i["source"] for i in body["top"]}
        assert sources >= {SRC_PROMISE_OVERDUE, SRC_WAIT_OVERDUE, SRC_TODAY}
        # 承诺逾期（我欠对方）排在最前。
        assert body["top"][0]["source"] == SRC_PROMISE_OVERDUE
        for item in body["top"]:
            assert item["task_id"]
            assert item["id8"] == item["task_id"][:8]
            assert item["title"]
            assert item["fact"]

    def test_watch_holds_unscheduled(self, served):
        addr, app, role = served
        dangling = app.tasks.create("记了但没排期的事", [role.id])

        status, body, _headers = get(addr, "/api/advisor")
        assert status == 200
        watch_ids = [i["task_id"] for i in body["watch"] if i["source"] == SRC_UNSCHEDULED]
        assert watch_ids == [dangling.id]
        assert all(i["task_id"] != dangling.id for i in body["top"])

    def test_week_counts_match_view(self, served):
        addr, app, role = served
        done = app.tasks.create("本周做完的", [role.id], scheduled_for=NOW.date())
        app.tasks.complete(done.id)
        app.tasks.create("下周要做的", [role.id])

        status, body, _headers = get(addr, "/api/advisor")
        assert status == 200
        week = app.week.view()
        assert body["week"]["closed"] == len(week.closed)
        assert body["week"]["next"] == len(week.next_week)
        assert body["week"]["waiting"] == len(week.waiting)
