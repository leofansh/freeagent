# -*- coding: utf-8 -*-
"""主动上门降频（V1.508）：连续没听到回音就少说几句，回一句就恢复每天。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.domain.enums import RecordType
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.services.upfront import UPFRONT_KEY_PREFIX, upfront_line


def _claim(app, day: date) -> None:
    ts = datetime.combine(day, time(9, 0))
    assert app.daily_digests.claim(f"{UPFRONT_KEY_PREFIX}{day.isoformat()}", ts)


@pytest.fixture()
def env(tmp_path: Path):
    clock = FrozenClock(datetime(2026, 12, 1, 9, 0))
    app = build_app(tmp_path / "agent.db", clock=clock, energy_windows=EnergyWindows())
    role = app.roles.create("工作")
    task = app.tasks.create("兑现：周五前给报价", [role.id])
    app.promise.promise(
        "周五前给报价",
        contact_name="张总",
        promised_for=datetime(2026, 11, 29, 9, 0),
        task_id=task.id,
    )
    yield app, task, clock
    app.close()


class TestCadence:
    def test_三次没回音后隔三天说一次并明说原因(self, env):
        app, _, clock = env
        for d in (date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)):
            _claim(app, d)
        clock.set(datetime(2026, 12, 5, 9, 0))
        assert upfront_line(app) == "", "刚说过一天，先别说"
        clock.set(datetime(2026, 12, 6, 9, 0))
        assert upfront_line(app) == "", "隔一天仍不到三天"
        clock.set(datetime(2026, 12, 7, 9, 0))
        line = upfront_line(app)
        assert "件在拖" in line
        assert "隔 3 天说一次" in line
        assert "回我一句就恢复每天" in line
        # 占坑落在 12-07：当天第二次不再说
        assert upfront_line(app) == ""

    def test_没到三次照旧每天说(self, env):
        app, _, clock = env
        for d in (date(2026, 12, 2), date(2026, 12, 3)):
            _claim(app, d)
        clock.set(datetime(2026, 12, 4, 9, 0))
        line = upfront_line(app)
        assert "件在拖" in line
        assert "隔" not in line

    def test_今天搭过话就当场恢复每天(self, env):
        app, _, clock = env
        for d in (date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)):
            _claim(app, d)
        clock.set(datetime(2026, 12, 5, 9, 0))
        app.conversations.exchange("web", "chat:demo", "在吗", "在的")
        line = upfront_line(app)
        assert "件在拖" in line
        assert "隔" not in line, "回了话就不该附降频说明"

    def test_动过事务也算回音(self, env):
        app, _, clock = env
        for d in (date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)):
            _claim(app, d)
        clock.set(datetime(2026, 12, 5, 9, 0))
        # 当天记一件新事（会落 task_records，非系统类型）
        role = app.roles.create("临时")
        app.tasks.create("回张总电话", [role.id])
        assert "隔 3 天说一次" not in upfront_line(app)

    def test_系统提醒记录不算回音(self, env):
        app, task, clock = env
        d = date(2026, 12, 4)
        _claim(app, d)
        app.record_repo.append(
            task.id, RecordType.REMINDER_FIRED, "tok", datetime(2026, 12, 4, 9, 0)
        )
        for extra in (date(2026, 12, 2), date(2026, 12, 3)):
            _claim(app, extra)
        clock.set(datetime(2026, 12, 5, 9, 0))
        clock.set(datetime(2026, 12, 7, 9, 0))
        assert "隔 3 天说一次" in upfront_line(app)

    def test_连续七次改每周说一次(self, env):
        app, _, clock = env
        start = date(2026, 12, 2)
        for i in range(7):
            _claim(app, start + timedelta(days=i))
        last = start + timedelta(days=6)  # 12-08
        clock.set(datetime(last.year, last.month, last.day + 1, 9, 0))
        assert upfront_line(app) == ""
        clock.set(datetime(last.year, last.month, last.day + 7, 9, 0))
        line = upfront_line(app)
        assert "隔 7 天说一次" in line

    def test_读不到历史就不降频(self, env):
        app, _, clock = env
        for d in (date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)):
            _claim(app, d)
        clock.set(datetime(2026, 12, 5, 9, 0))

        class _NoLister:
            def __init__(self, inner):
                self._inner = inner

            def claim(self, day, ts):
                return self._inner.claim(day, ts)

        app.daily_digests = _NoLister(app.daily_digests)  # type: ignore[assignment]
        line = upfront_line(app)
        assert "件在拖" in line
        assert "隔" not in line