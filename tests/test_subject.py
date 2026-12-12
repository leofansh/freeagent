"""对象作用域（V1.288）：换人换库，底盘不动。

这一层要守的只有一件事：**服务第二个人时，第一个人的画像进不来**。
所以断言分两段 —— 路径解析（老路径不许搬、非默认对象各一格）与端到端隔离
（两份库各记各的，互相看不见）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from freeagent import subject
from freeagent.app import build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows
from freeagent.storage.db import resolve_db_path


class TestNormalize:
    def test_blank_means_default(self) -> None:
        assert subject.normalize(None) == "default"
        assert subject.normalize("") == "default"
        assert subject.normalize("   ") == "default"

    def test_upper_case_is_folded(self) -> None:
        """``Boss`` 与 ``boss`` 必须是同一个对象。

        不折叠的后果不是「多一个对象」，而是**两份互不可见的画像**：
        用户以为是同一个人的记忆，实际各记各的，而这几乎无法自查。
        """
        assert subject.normalize("Boss") == "boss"
        assert subject.normalize(" boss ") == "boss"

    @pytest.mark.parametrize(
        "bad", ["..", "a/b", "a\\b", "c:", "-lead", "with space", "a" * 33, "对象"]
    )
    def test_rejects_path_shaped_names(self, bad: str) -> None:
        """名字会变成目录名，形状必须限死 —— 不满足就抛，不默默改写。"""
        with pytest.raises(ValueError):
            subject.normalize(bad)

    def test_current_reads_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STEWARD_SUBJECT", "ceo2")
        assert subject.current() == "ceo2"
        monkeypatch.delenv("STEWARD_SUBJECT")
        assert subject.current() == "default"


class TestPaths:
    def test_default_keeps_old_path(self, tmp_path: Path) -> None:
        """默认对象仍是 ``<home>/agent.db``。

        升级不许搬家：老用户的库、配置、密钥都在原地，行为一模一样。
        这条一红，等于每个老用户升级后都「数据没了」。
        """
        assert subject.db_path(tmp_path, "default") == tmp_path / "agent.db"

    def test_other_subject_gets_own_dir(self, tmp_path: Path) -> None:
        got = subject.db_path(tmp_path, "ceo2")
        assert got == tmp_path / "subjects" / "ceo2" / "agent.db"
        # 不许套在默认对象下面：那样两条数据线会互相踩
        assert "default" not in got.parts

    def test_archive_path_is_sanitized(self, tmp_path: Path) -> None:
        got = subject.archive_path(tmp_path, "ceo2", "20261212-101500")
        assert got == tmp_path / "archive" / "ceo2-20261212-101500.db"
        # 时间戳里混进路径分隔符不许逃出 archive/
        escaped = subject.archive_path(tmp_path, "ceo2", "../../etc/passwd")
        assert escaped.parent == tmp_path / "archive"
        assert "/" not in escaped.name

    def test_list_subjects_needs_a_real_db(self, tmp_path: Path) -> None:
        """空目录不算一个对象 —— 判据是「有库」，与 paths 沿不沿用旧目录同理。"""
        (tmp_path / "subjects" / "ghost").mkdir(parents=True)
        (tmp_path / "subjects" / "ceo2").mkdir(parents=True)
        sqlite3.connect(tmp_path / "subjects" / "ceo2" / "agent.db").close()
        (tmp_path / "subjects" / "junk name").mkdir(parents=True)

        assert subject.list_subjects(tmp_path) == ("ceo2",)
        sqlite3.connect(tmp_path / "agent.db").close()
        assert subject.list_subjects(tmp_path) == ("default", "ceo2")


class TestResolveDbPath:
    def test_uses_subject_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STEWARD_HOME", str(tmp_path))
        monkeypatch.setenv("STEWARD_SUBJECT", "ceo2")
        assert resolve_db_path() == tmp_path / "subjects" / "ceo2" / "agent.db"
        # 父目录当场建好（connect 之前不建就会报「unable to open database file」）
        assert (tmp_path / "subjects" / "ceo2").is_dir()

    def test_default_is_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STEWARD_HOME", str(tmp_path))
        assert resolve_db_path() == tmp_path / "agent.db"


class TestIsolation:
    """端到端：两个对象各一份库，记忆互不可见。"""

    def test_two_subjects_do_not_see_each_other(
        self, tmp_path: Path, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STEWARD_HOME", str(tmp_path))

        monkeypatch.setenv("STEWARD_SUBJECT", "boss-a")
        a = build_app(None, clock=clock, energy_windows=EnergyWindows())
        try:
            a.memory.add("老板 A 习惯早上七点看简报", kind="偏好")
            assert a.memory.list_all(), "A 的库应当记下了这条"
        finally:
            a.close()

        monkeypatch.setenv("STEWARD_SUBJECT", "boss-b")
        b = build_app(None, clock=clock, energy_windows=EnergyWindows())
        try:
            assert b.memory.list_all() == [], "B 不该看见 A 的偏好"
            assert b.memory.core_block(query="简报").selected == 0
        finally:
            b.close()

        # 两份库确实落在两个文件上（不是同一份库被过滤掉）
        assert (tmp_path / "subjects" / "boss-a" / "agent.db").exists()
        assert (tmp_path / "subjects" / "boss-b" / "agent.db").exists()

    def test_default_subject_still_sees_old_data(
        self, tmp_path: Path, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """老库（默认对象）不受影响：切到新对象不会顺手把它清掉。"""
        monkeypatch.setenv("STEWARD_HOME", str(tmp_path))
        old = build_app(None, clock=clock, energy_windows=EnergyWindows())
        try:
            old.memory.add("老对象的一条约定", kind="约定")
        finally:
            old.close()

        monkeypatch.setenv("STEWARD_SUBJECT", "boss-b")
        new = build_app(None, clock=clock, energy_windows=EnergyWindows())
        try:
            assert new.memory.list_all() == []
        finally:
            new.close()

        monkeypatch.delenv("STEWARD_SUBJECT")
        again = build_app(None, clock=clock, energy_windows=EnergyWindows())
        try:
            assert [e.content for e in again.memory.list_all()] == ["老对象的一条约定"]
        finally:
            again.close()