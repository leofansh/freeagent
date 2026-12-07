"""这个工作区有什么（V1.142）+ 安静模式与后台运行那句的接线守卫。

## 后端守什么

``/api/agent/files`` 是本仓**第一个把文件名清单摆到界面上**的端点 ——
比目录选择器又往前走了一步。所以断言集中在「越界不可能」与「不读内容」：

1. 根只能来自工作区档案或偏好目录，**传绝对路径一律拒绝**；
2. ``../`` 解出根外路径也拒绝（fail-closed，不退回空列表）；
3. 条目形状里没有内容字段 —— 只有名字、是不是目录、大小；
4. 「读不出来」与「真的空」分开说（``state`` 字段）。

## 前端守什么

右栏拆了上下两块（``#wb-side-turn`` / ``#wb-files``），安静模式靠
``.wb-view.is-zen`` 收外壳。两者都是纯前端，跑不起真浏览器时用源码钉形状：
清空目标必须换成上块（否则每轮把文件清单也抹掉）、zen 必须有可见出口
（Esc + 窄条上的按钮），不能只剩一条「按了就没」的路。
"""

from __future__ import annotations

import types

import pytest

from freeagent.domain import FreeAgentError
from freeagent.web import endpoints_agent_files


class _Repo:
    def __init__(self, rows):
        self._rows = rows

    def list_all(self):
        return list(self._rows)


def _app(tmp_path, rows=()):
    """假 app：只要 ``config.home``（偏好落点）与 ``project_repo``。"""
    return types.SimpleNamespace(
        config=types.SimpleNamespace(home=str(tmp_path)),
        project_repo=_Repo(rows),
    )


def _workspace(tmp_path, name="ws", *, rows_extra=()):
    (tmp_path / name).mkdir(parents=True, exist_ok=True)
    rows = ({"id": name, "name": name, "directory": str(tmp_path / name)},) + tuple(rows_extra)
    return _app(tmp_path, rows)


class TestRoot:
    def test_no_workspace_is_a_state_not_an_empty_list(self, tmp_path):
        out = endpoints_agent_files.agent_files(_app(tmp_path), {})
        assert out["state"] == "no_dir"
        assert "还没选工作区" in out["reason"]
        assert "entries" not in out, "没选工作区时给一个空列表等于说「这里什么都没有」"

    def test_unknown_project_id_is_reported(self, tmp_path):
        app = _app(tmp_path, rows=[{"id": "p1", "name": "一号", "directory": "/nowhere"}])
        with pytest.raises(FreeAgentError, match="没有这个工作区"):
            endpoints_agent_files.agent_files(app, {"project": ["p2"]})

    def test_project_without_directory_says_so(self, tmp_path):
        app = _app(tmp_path, rows=[{"id": "p1", "name": "一号", "directory": ""}])
        with pytest.raises(FreeAgentError, match="没有记目录"):
            endpoints_agent_files.agent_files(app, {"project": ["p1"]})

    def test_falls_back_to_the_selected_directory(self, tmp_path):
        (tmp_path / "solo").mkdir()
        app = _app(tmp_path)
        (tmp_path / "workbench.json").write_text(
            '{"directory": "%s"}' % (tmp_path / "solo").as_posix(), encoding="utf-8")
        out = endpoints_agent_files.agent_files(app, {})
        assert out["state"] == "ok"
        assert out["entries"] == []


class TestBoundary:
    def test_absolute_path_is_refused(self, tmp_path):
        app = _workspace(tmp_path)
        with pytest.raises(FreeAgentError, match="只收工作区内的相对路径"):
            endpoints_agent_files.agent_files(
                app, {"project": ["ws"], "path": [str(tmp_path)]})

    def test_parent_escape_is_refused(self, tmp_path):
        app = _workspace(tmp_path)
        with pytest.raises(FreeAgentError, match="不在工作区目录内"):
            endpoints_agent_files.agent_files(
                app, {"project": ["ws"], "path": ["../"]})

    def test_missing_subdirectory_is_a_state_not_a_crash(self, tmp_path):
        app = _workspace(tmp_path)
        out = endpoints_agent_files.agent_files(
            app, {"project": ["ws"], "path": ["gone"]})
        assert out["state"] == "gone"
        assert "读不到" in out["reason"]


class TestListing:
    def test_directories_first_then_files(self, tmp_path):
        root = tmp_path / "ws"
        root.mkdir()
        (root / "b.txt").write_text("x", encoding="utf-8")
        (root / "sub").mkdir()
        (root / "a.txt").write_text("yy", encoding="utf-8")
        out = endpoints_agent_files.agent_files(_workspace(tmp_path), {"project": ["ws"]})
        names = [e["name"] for e in out["entries"]]
        assert names[0] == "sub", "目录排前面 —— 优先要能往下走"
        assert set(names) == {"a.txt", "b.txt", "sub"}

    def test_entry_shape_has_no_content_field(self, tmp_path):
        root = tmp_path / "ws"
        root.mkdir()
        (root / "a.txt").write_text("hello", encoding="utf-8")
        out = endpoints_agent_files.agent_files(_workspace(tmp_path), {"project": ["ws"]})
        one = out["entries"][0]
        assert set(one) == {"name", "dir", "size", "rel", "abs"}
        assert one["size"] == 5, "只 stat 大小，不读内容"
        assert one["dir"] is False

    def test_subdirectory_reports_rel_and_parent(self, tmp_path):
        root = tmp_path / "ws"
        (root / "a" / "b").mkdir(parents=True)
        out = endpoints_agent_files.agent_files(
            _workspace(tmp_path), {"project": ["ws"], "path": ["a/b"]})
        assert out["path"] == "a/b"
        assert out["parent"] == "a"

    def test_root_has_empty_parent(self, tmp_path):
        root = tmp_path / "ws"
        root.mkdir()
        out = endpoints_agent_files.agent_files(_workspace(tmp_path), {"project": ["ws"]})
        assert out["path"] == ""
        assert out["parent"] == ""

    def test_limit_is_reported_as_truncated(self, tmp_path):
        root = tmp_path / "ws"
        root.mkdir()
        for i in range(endpoints_agent_files._MAX_FILES + 5):
            (root / f"f{i:03d}.txt").write_text("", encoding="utf-8")
        out = endpoints_agent_files.agent_files(_workspace(tmp_path), {"project": ["ws"]})
        assert len(out["entries"]) == endpoints_agent_files._MAX_FILES
        assert out["truncated"] is True
        assert out["total"] == endpoints_agent_files._MAX_FILES + 5, (
            "总数目要如实给 —— 只说「前 300 项」而不说一共多少，人会以为就这么点"
        )


class TestFrontEndWiring:
    """工作区文件清单的界面接线（V1.185 从工作台右栏搬进对话页）。

    端点 ``/api/agent/files`` 与服务层一字未动，只是画它的地方变成了
    ``js_chat_files``。这里钉住三件事：它进了拼装、右栏真的 await 它、
    两种「不是空」的状态仍分得开（no_dir / gone）。
    """

    def test_page_mounts_the_files_block_in_chat_side(self):
        from freeagent.web.page import INDEX_HTML

        assert "function chatSideFilesPaint" in INDEX_HTML, "装配里没挂，右栏就少一块"
        assert "await chatSideFilesPaint(box)" in INDEX_HTML, "右栏必须真的调它"
        assert "/api/agent/files" in INDEX_HTML
        # 工作台已整页删除（V1.185）：它的右栏装配不许回来。
        assert "wbSideMount(side)" not in INDEX_HTML
        assert "wbZenBoot()" not in INDEX_HTML

    def test_no_dir_and_gone_are_states_not_empty_lists(self):
        from freeagent.web.js_chat_files import JS_CHAT_FILES

        assert 'data.state === "no_dir"' in JS_CHAT_FILES
        assert 'data.state === "gone"' in JS_CHAT_FILES
        assert "esc(data.reason" in JS_CHAT_FILES, "读不到要把原因说出来"

    def test_only_one_level_and_truncation_is_reported(self):
        from freeagent.web.js_chat_files import JS_CHAT_FILES

        # 只列一层、不读内容（端点契约），前端也不自己拼下钻路径。
        assert '"/api/agent/files?path="' in JS_CHAT_FILES
        assert "data.truncated" in JS_CHAT_FILES
        assert "data.total" in JS_CHAT_FILES, "被截断时至少要说这一层有多少"