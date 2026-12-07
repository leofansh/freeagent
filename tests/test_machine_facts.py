"""它从你的电脑看到的事实（V1.196）的守卫。

## 守的是一句话：**可核，缺就是缺**

* 范围清单先给：``roots`` 必须有，界面上排在事实前面（否则就是隐私黑箱）；
* 最近改动：只数窗口内的文件、不进依赖与缓存目录；**扫到上限就说「下限」**；
  目录不在 ⇒ ``files=None``，**不写 0**；
* 日备份：连续天数**以今天为终点**（今天没备就是 0，不虚报过去的连胜）；
* 库文件：只看大小与 mtime，不看内容；
* 前端：范围行在页顶、事实块在页尾，``machine`` 缺席时写「读不到」而不是一排 0。
"""

from __future__ import annotations

import datetime as dt
import os
import types

import pytest

from freeagent.services import harness, machine


class _Projects:
    def __init__(self, rows=(), explode=False):
        self._rows = list(rows)
        self._explode = explode

    def list_all(self):
        if self._explode:
            raise RuntimeError("档案表损坏")
        return self._rows


def _workspace(directory: str, name: str = "某个工作区") -> dict:
    return {"id": "p1", "name": name, "directory": directory, "note": ""}


def _app(tmp_path, *, projects=(), explode_projects=False):
    """够 ``machine.collect`` 与 ``harness.view`` 用的最小装配。

    库路径不在这里给：由 ``db_path`` 夹具 monkeypatch 掉 ``db_path_of``。
    """
    return types.SimpleNamespace(
        config=types.SimpleNamespace(home=str(tmp_path), has_credentials=False),
        llm_name="RuleBasedProvider",
        conn=object(),
        project_repo=_Projects(projects, explode_projects),
        memory=types.SimpleNamespace(
            list_all=lambda limit=0, scope=None: []),
        task_repo=types.SimpleNamespace(list_all=lambda: []),
        promise=types.SimpleNamespace(open_count=lambda: 0),
        pending=types.SimpleNamespace(count=lambda: 0),
    )


def _touch(path, *, age_days: float = 0.0, content: str = "x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    when = dt.datetime.now().timestamp() - age_days * 86400
    os.utime(path, (when, when))
    return path


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    """库路径由夹具直接指定：``db_path_of`` 要连真库，这里不需要。"""
    path = tmp_path / "agent.db"
    path.write_text("", encoding="utf-8")
    monkeypatch.setattr(machine, "db_path_of", lambda conn: path)
    return path


class TestRoots:
    def test_workspaces_and_state_dir_both_listed(self, tmp_path, db_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        app = _app(tmp_path, projects=[_workspace(str(ws))])
        view = machine.collect(app)
        kinds = [(r.path, r.kind) for r in view.roots]
        assert (str(ws), "工作区") in kinds
        assert (str(tmp_path), "数据目录") in kinds

    def test_same_directory_appears_once(self, tmp_path, db_path):
        app = _app(tmp_path, projects=[_workspace(str(tmp_path)),
                                       _workspace(str(tmp_path), "重名")])
        view = machine.collect(app)
        assert len([r for r in view.roots if r.path == str(tmp_path)]) == 1

    def test_gone_directory_is_a_fact_not_absence(self, tmp_path, db_path):
        app = _app(tmp_path, projects=[_workspace(str(tmp_path / "搬走了"))])
        roots = machine.collect(app).roots
        assert roots[0].exists is False, "路径不在也是一条事实，不许悄悄丢掉"

    def test_project_repo_failure_is_reported(self, tmp_path, db_path):
        notes: list[str] = []
        machine.collect(_app(tmp_path, explode_projects=True), notes)
        assert any("工作区目录读不出来" in n for n in notes)


class TestRecentChanges:
    def test_counts_only_files_inside_the_window(self, tmp_path, db_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        _touch(ws / "新.py", age_days=1)
        _touch(ws / "旧.py", age_days=30)
        app = _app(tmp_path, projects=[_workspace(str(ws))])
        fact = machine.collect(app).recent[0]
        assert fact.files == 1
        assert fact.truncated is False

    def test_skips_dependency_and_cache_dirs(self, tmp_path, db_path):
        ws = tmp_path / "ws"
        _touch(ws / "__pycache__" / "a.pyc", age_days=0)
        _touch(ws / ".git" / "HEAD", age_days=0)
        _touch(ws / "src" / "a.py", age_days=0)
        app = _app(tmp_path, projects=[_workspace(str(ws))])
        assert machine.collect(app).recent[0].files == 1, (
            "依赖与缓存里数出来的东西说的是「装了什么」，不是「你在改什么」")

    def test_entry_cap_reports_a_floor(self, tmp_path, db_path, monkeypatch):
        ws = tmp_path / "ws"
        for i in range(5):
            _touch(ws / f"f{i}.py")
        monkeypatch.setattr(machine, "SCAN_MAX_ENTRIES", 3)
        fact = machine.collect(_app(tmp_path, projects=[_workspace(str(ws))])).recent[0]
        assert fact.truncated is True
        assert "条目到 3 就停" in fact.note, "note 说清是哪个上限停下的，不然像「扫了上万才停」"

    def test_depth_cap_reports_a_floor(self, tmp_path, db_path):
        ws = tmp_path / "ws"
        # ws(0) → a(1) → b(2) → c(3) → d(4) → e(5) → 文件：第 5 层再往下就不进了。
        _touch(ws / "a" / "b" / "c" / "d" / "e" / "更深" / "深.py")
        fact = machine.collect(_app(tmp_path, projects=[_workspace(str(ws))])).recent[0]
        assert fact.truncated is True, "层数没进去的部分不许当成「没有」"
        assert "层" in fact.note

    def test_missing_directory_is_none_not_zero(self, tmp_path, db_path):
        fact = machine.collect(
            _app(tmp_path, projects=[_workspace(str(tmp_path / "没了"))])).recent[0]
        assert fact.files is None
        assert "目录不在" in fact.note

    def test_zero_is_a_trustworthy_zero(self, tmp_path, db_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        _touch(ws / "旧.py", age_days=40)
        fact = machine.collect(_app(tmp_path, projects=[_workspace(str(ws))])).recent[0]
        assert fact.files == 0, "这周真没动过就是 0 —— 它与「读不到」不是一回事"


class TestBackups:
    def _make(self, db_path, days_ago: int, *, base: dt.date | None = None) -> None:
        day = (base or dt.date.today()) - dt.timedelta(days=days_ago)
        name = f"{db_path.name}.{machine.DAILY_TAG}-{day.strftime('%Y%m%d')}-090000"
        (db_path.parent / name).write_text("x", encoding="utf-8")

    def test_streak_ends_at_today(self, tmp_path, db_path):
        for i in range(3):
            self._make(db_path, i)
        fact = machine.collect(_app(tmp_path)).backups
        assert fact.streak == 3
        assert fact.covered_today is True
        assert fact.count == 3

    def test_today_is_injectable(self, tmp_path, db_path):
        """时间必须可注入：跨零点跑测试不该随机红（本仓纪律）。"""
        base = dt.date(2026, 11, 30)
        for i in range(2):
            self._make(db_path, i, base=base)
        fact = machine.collect(_app(tmp_path), today=base).backups
        assert fact.streak == 2 and fact.covered_today is True
        later = machine.collect(_app(tmp_path), today=dt.date(2026, 12, 1)).backups
        assert later.streak == 0 and later.covered_today is False

    def test_missing_today_is_zero_not_a_past_streak(self, tmp_path, db_path):
        for i in (1, 2, 3):
            self._make(db_path, i)
        fact = machine.collect(_app(tmp_path)).backups
        assert fact.streak == 0, "今天没备就别报一段过去的连胜 —— 那是虚报"
        assert fact.covered_today is False
        assert "今天还没有日备份" in fact.note

    def test_no_backup_at_all_says_why(self, tmp_path, db_path):
        fact = machine.collect(_app(tmp_path)).backups
        assert fact.count == 0
        assert "一份日备份都没有" in fact.note

    def test_factory_backups_are_not_counted_as_daily(self, tmp_path, db_path):
        name = f"{db_path.name}.bak-factory-20260101-090000"
        (db_path.parent / name).write_text("x", encoding="utf-8")
        assert machine.collect(_app(tmp_path)).backups.count == 0


class TestDbAndShape:
    def test_db_reports_size_and_mtime(self, tmp_path, db_path):
        db_path.write_text("123456", encoding="utf-8")
        fact = machine.collect(_app(tmp_path)).db
        assert fact.size == 6
        assert fact.updated_at
        assert fact.note == ""

    def test_wal_counts_as_the_same_database(self, tmp_path, db_path):
        """WAL 模式下最新提交在 ``-wal`` 里，``.db`` 本体 mtime 可以几周不动。

        真机 8770 上踩过：只看 ``.db`` 把「库上次改于 11-04」报出来，而它天天在用。
        读错文件就是一条假事实 —— 这一条钉住「把 -wal / -shm 算进来」。
        """
        db_path.write_text("123456", encoding="utf-8")
        wal = db_path.with_name(db_path.name + "-wal")
        wal.write_text("abc", encoding="utf-8")
        fact = machine.collect(_app(tmp_path)).db
        assert fact.size == 9, "库大小要把 -wal 算进来（它是同一份库的一部分）"
        assert "wal" in fact.note

    def test_harness_payload_carries_machine(self, tmp_path, db_path):
        app = _app(tmp_path, projects=[_workspace(str(tmp_path))])
        view = harness.view(app)
        assert isinstance(view.machine, dict)
        assert view.machine["roots"], "范围清单不能空 —— 它就是这一节的边界说明"

    def test_harness_survives_whole_block_failure(self, tmp_path, monkeypatch):
        def boom(*_a, **_k):
            raise RuntimeError("这块整个炸了")

        monkeypatch.setattr(machine, "collect", boom)
        view = harness.view(_app(tmp_path))
        assert view.machine == {}
        assert any("电脑事实读不出来" in n for n in view.notes)


class TestFrontEnd:
    def test_scope_line_is_rendered_before_the_facts(self):
        from freeagent.web.js_harness import JS_HARNESS

        body = JS_HARNESS
        assert body.index("machineScopeLine(d.machine)") < body.index(
            "machineSection(d.machine)"), "范围清单在页顶、事实块在页尾 —— 顺序反了就是黑箱"
        assert "只这几个，不扫别的盘" in body

    def test_missing_block_is_unreadable_not_zero(self):
        from freeagent.web.js_harness import JS_HARNESS

        assert "这一块读不到" in JS_HARNESS
        assert "truncated" in JS_HARNESS, "扫到上限时数字只是下限，界面上要说出来"
