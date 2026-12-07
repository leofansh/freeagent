"""``/api/oc/*`` 端点 —— 尤其**伪造载荷**与**清单**这两条。

## 为什么这些断言重要

委派总览页的四个下拉框，其值最终决定「让 opencode 去哪个目录、用哪个模型」。
而那个值的来源是**浏览器** —— 浏览器载荷用户可以随便改（改 JS、重发请求）。

所以两条硬要求：

1. 值必须**对着真实选项校验** —— 不校验就等于任何本地页面都能让机器人
   把活派到任意目录，那正好绕过项目白名单这唯一一道准入闸门。
2. 清单里**只能放现在真能用的模型** —— 否则用户会勾上一个 401 的模型，
   然后在「为什么它跑不起来」上排查半天。
"""

from __future__ import annotations

import json

import pytest

from freeagent.domain import FreeAgentError
from freeagent.services import oc_discovery as discovery
from freeagent.services import oc_selection as sel
from freeagent.web import endpoints_oc_selection as ep
from freeagent.web import endpoints_oc_selection_write as ep_write

#: 端点**曾经**是一个文件，2026-10 按「读 / 写」拆开；V1.186 委派总览页删除后
#: 第三块（建委派事务的 ``endpoints_oc_dispatch``）也随之删掉。下面几条测试是
#: **扫源码**的，所以它们必须跟着扫现在还在的全部模块 —— 只扫其中一个等于
#: 「断言自己没持有的状态」，搬走的那半边从此没人管。
_EP_MODULES = ("endpoints_oc_selection", "endpoints_oc_selection_write")

#: 同理，JS 曾经拆成「四段下拉」与「两张动作卡」两块；V1.186 之后四段下拉只剩
#: 对话页输入栏，清单改成设置页的 ``js_settings_curated`` 一块。
_JS_MODULES = ("js_settings_curated",)


def _ep_source(name: str) -> str:
    return (__import__("pathlib").Path("src/freeagent/web") / f"{name}.py") \
        .read_text(encoding="utf-8")


def _js_body(name: str) -> str:
    """某个 JS 块里**真正上屏 / 真正执行**的那段字符串（剥掉 Python 那层壳）。"""
    raw = (__import__("pathlib").Path("src/freeagent/web") / f"{name}.py") \
        .read_text(encoding="utf-8")
    const = "JS_" + name.replace("js_", "").upper()
    return raw.split(f'{const} = r"""')[1]


PROJECT_ROWS = [{"worktree": "D:/p/freeagent", "name": "FreeAgent"},
                {"worktree": "D:/p/openmos", "name": "OpenMOS"}]

AGENT_ROWS = [
    {"name": "Sisyphus - ultraworker", "mode": "primary",
     "model": {"providerID": "opencode", "modelID": "big-pickle"}},
    {"name": "summary", "mode": "primary", "model": None},
]

#: **执行世界**（隔离实例）那份清单 —— 照实测的形状写死（2026-10-09）：
#: 只有内置的几个，且 ``build`` / ``plan`` 在这里是 ``primary``（而在带配置的
#: 非隔离实例里它们被降成了 subagent，这正是下拉里一度没有可用选项的原因）。
EXEC_ROWS = [
    {"name": "build", "mode": "primary", "model": None},
    {"name": "plan", "mode": "primary", "model": None},
    {"name": "compaction", "mode": "primary", "model": None},
    {"name": "summary", "mode": "primary", "model": None},
    {"name": "title", "mode": "primary", "model": None},
    {"name": "explore", "mode": "subagent",
     "model": {"providerID": "opencode", "modelID": "big-pickle"}},
]

PROVIDERS = {
    "connected": ["opencode"],
    "all": [{"id": "opencode", "name": "OpenCode Zen", "models": {
        "big-pickle": {"name": "Big Pickle", "variants": {},
                       "cost": {"input": 0, "output": 0}},
        "fledge-alpha-free": {"name": "Fledge Alpha Free",
                              "variants": {"high": {}, "low": {}},
                              "cost": {"input": 0, "output": 0}}}}],
}


class _FakeClient:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def list_projects(self):
        return list(PROJECT_ROWS)

    def list_agents(self):
        return list(AGENT_ROWS)

    def list_models(self):
        return json.loads(json.dumps(PROVIDERS))


@pytest.fixture
def wired(tmp_path, monkeypatch):
    """端点 + 假 OpenCode + 隔离的 home。"""
    monkeypatch.setattr(discovery, "_SNAPSHOT", None)
    monkeypatch.setattr(discovery, "_discovery_client", lambda: _FakeClient())
    # 「执行世界」那份**固定**：测试不该真起一个隔离 opencode（慢，且结果
    # 取决于本机装没装）。要测真实例另有 tests/manual 里的冒烟脚本。
    monkeypatch.setattr(discovery, "exec_world_agents",
                        lambda project="": list(EXEC_ROWS))
    #三个模块各自 import 了一份 ``state_home_for``，所以要逐个打 ——
    # 漏掉哪一个，那个模块就会去读真实的 home。
    for name in _EP_MODULES:
        monkeypatch.setattr(f"freeagent.web.{name}.state_home_for",
                            lambda app: tmp_path)
    return tmp_path


class _App:
    """端点只用到 ``state_home_for(app)``，所以这里什么都能不实现。"""


# ── GET /api/oc/options ──────────────────────────────────────────────── #

def test_options_returns_all_four_stages(wired):
    got = ep.oc_options(_App())
    for key in ("project", "agent", "model", "variant"):
        assert key in got, f"缺 {key}"
        assert "options" in got[key] and "note" in got[key]
    assert [o["value"] for o in got["project"]["options"]] == [
        "D:/p/freeagent", "D:/p/openmos"]


def test_options_filters_internal_agents(wired):
    """``summary`` 这类内部件不出现在下拉里 —— 与飞书那份必须一致。

    下拉现在以**执行世界**为准出选项（见 ``_merged_agent_options``）：
    先是真跑得起来的 ``build`` / ``plan``，再附上界面清单里多出来的云端
    模式（标为不可用）。所以是这三段，而不是只剩 Sisyphus。
    """
    values = [o["value"] for o in ep.oc_options(_App())["agent"]["options"]]
    assert "summary" not in values, "内部件不该出现在下拉里"
    assert "compaction" not in values and "title" not in values
    assert values == ["build", "plan", "Sisyphus - ultraworker"]


def test_options_reports_selection_and_curation(wired):
    sel.save_selection(sel.Selection(model="opencode/big-pickle"), wired)
    sel.save_curated_models(["opencode/big-pickle"], wired)
    got = ep.oc_options(_App())
    assert got["selection"]["model"] == "opencode/big-pickle"
    assert got["curated"]["configured"] is True
    assert got["curated"]["models"] == ["opencode/big-pickle"]
    # 「全部可用」也要给：界面要列**没勾**的那些让人勾
    assert len(got["curated"]["available"]) == 2


def test_unconfigured_curation_is_flagged_false(wired):
    """空清单 = **未挑过**，界面该说「全部可用」而不是「一个都没配」。"""
    got = ep.oc_options(_App())
    assert got["curated"]["configured"] is False
    assert len(got["model"]["options"]) == 2, "没挑过 = 给全部"


def test_option_shape_is_exactly_three_fields(wired):
    """只给三个字段 —— Option 将来加字段不该自动变成对外契约。"""
    opt = ep.oc_options(_App())["model"]["options"][0]
    assert set(opt) == {"value", "label", "hint"}


def test_discovery_failure_is_reported_not_hidden(wired, monkeypatch):
    """OpenCode 起不来时要**说清**，不能给一张空页让人以为没模型。"""
    monkeypatch.setattr(discovery, "_SNAPSHOT", None)
    monkeypatch.setattr(
        discovery, "_discovery_client",
        lambda: (_ for _ in ()).throw(RuntimeError("起不来")))
    got = ep.oc_options(_App())
    assert got["discovery_ok"] is False
    assert got["model"]["options"] == []
    assert "查不到" in got["model"]["note"]


# ── POST /api/oc/selection ───────────────────────────────────────────── #

def test_selection_save_roundtrip(wired):
    ep_write.oc_selection_save(_App(), {"selection": {
        "project": "D:/p/freeagent", "agent": "Sisyphus - ultraworker",
        "model": "opencode/fledge-alpha-free", "variant": "high"}})
    got = sel.load_selection(wired)
    assert got.project == "D:/p/freeagent"
    assert got.variant == "high"


def test_forged_project_is_rejected(wired):
    """**这条是闸门**：不校验就等于任何本地页面都能派到任意目录。"""
    with pytest.raises(FreeAgentError) as exc:
        ep_write.oc_selection_save(_App(), {"selection": {
            "project": "C:/Windows/System32"}})
    assert "不可选" in str(exc.value)
    assert sel.load_selection(wired).is_empty()


def test_forged_model_is_rejected(wired):
    with pytest.raises(FreeAgentError):
        ep_write.oc_selection_save(_App(), {"selection": {
            "model": "opencode/never-existed"}})


def test_empty_value_is_legal(wired):
    """清空下拉框 = 「用默认」，**不是**非法输入。

    ``variant`` 的空串还有另一层意思：「用模型基线」。若这里报错，
    用户就永远无法回到「不指定」。
    """
    ep_write.oc_selection_save(_App(), {"selection": {"model": "opencode/big-pickle"}})
    ep_write.oc_selection_save(_App(), {"selection": {"model": ""}})
    assert sel.load_selection(wired).model == ""


def test_unknown_stage_is_rejected(wired):
    with pytest.raises(FreeAgentError) as exc:
        ep_write.oc_selection_save(_App(), {"selection": {"__class__": "x"}})
    assert "不认识的段" in str(exc.value)


def test_changing_model_clears_variant(wired):
    """Big Pickle 没有档 —— 留着旧的 high 会让用户以为「选了却没生效」。"""
    ep_write.oc_selection_save(_App(), {"selection": {
        "model": "opencode/fledge-alpha-free", "variant": "high"}})
    ep_write.oc_selection_save(_App(), {"selection": {"model": "opencode/big-pickle"}})
    assert sel.load_selection(wired).variant == ""


# ── POST /api/oc/curation ───────────────────────────────────────────── #

def test_curation_add_and_remove(wired):
    ep_write.oc_curation_save(_App(), {"action": "add", "model": "opencode/big-pickle"})
    assert sel.load_curated_models(wired) == ["opencode/big-pickle"]
    ep_write.oc_curation_save(_App(), {"action": "add",
                                 "model": "opencode/fledge-alpha-free"})
    ep_write.oc_curation_save(_App(), {"action": "remove",
                                 "model": "opencode/big-pickle"})
    assert sel.load_curated_models(wired) == ["opencode/fledge-alpha-free"]


def test_curation_rejects_unavailable_model(wired):
    """清单里**只能有现在真能用的**。

    否则用户会勾上一个没凭据的模型，然后在「为什么它跑不起来」上
    排查半天 —— 而真实原因是它压根不在 connected 里。
    """
    with pytest.raises(FreeAgentError) as exc:
        ep_write.oc_curation_save(_App(), {"action": "add",
                                     "model": "opencode/某付费模型"})
    assert "不可用" in str(exc.value)
    assert sel.load_curated_models(wired) == []


def test_curation_rejects_bad_action(wired):
    for bad in ("toggle", "", None, "ADD"):
        with pytest.raises(FreeAgentError):
            ep_write.oc_curation_save(_App(), {"action": bad,
                                         "model": "opencode/big-pickle"})


def test_no_endpoint_accepts_credentials(wired):
    """**不提供「连接提供商」** —— 这是刻意的缺席，不是漏做。

    ``/config/providers`` 实测返回明文 API Key，而 Web 无鉴权（只靠回环）。
    让凭据流经这里等于把密钥摊在页面上。所以配凭据留在 OpenCode 里做，
    FreeAgent 只管「日常用哪些模型」。
    """
    source = "".join(_ep_source(n) for n in _EP_MODULES)
    assert "/config/providers" not in source.replace(
        "``/config/providers``", ""), "别去读那个会泄露明文 key 的端点"
    assert "api_key" not in source and "API_KEY" not in source




class TestAgentOptionsAreJudgedInTheExecutionWorld:
    """工作模式那一段必须按**执行世界**判，不能按界面那份清单判。

    实测踩的坑（2026-10-09）：界面读的是非隔离实例（有登录态，看得见云端
    模式），派发出去用的是隔离实例（只有内置的 ``build`` / ``plan``）。
    用界面那份判「有没有这个模式」，结论永远是「选什么都行」—— 用户照着
    下拉选了 ``Atlas - Plan Executor`` / ``Sisyphus - ultraworker``，派发
    必然报「工作模式已失效」，连踩两次。

    配套的一个错误：下拉原来要求 ``model`` 非空，而内置模式的 model 就是
    null，于是**唯一能跑的那几个根本不在下拉里**。所以这里同时钉住
    「内置模式要出现」。
    """

    @staticmethod
    def _client(agents):
        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def list_projects(self):
                return list(PROJECT_ROWS)

            def list_agents(self):
                return agents

            def list_models(self):
                return json.loads(json.dumps(PROVIDERS))

        return _Client()

    def test_builtin_appears_and_cloud_is_marked_unusable(self, wired, monkeypatch):
        monkeypatch.setattr(discovery, "_SNAPSHOT", None)
        monkeypatch.setattr(discovery, "_discovery_client", lambda: self._client([
            {"name": "build", "mode": "primary", "model": None},
            {"name": "Sisyphus - ultraworker", "mode": "primary",
             "model": {"providerID": "opencode", "modelID": "big-pickle"}},
        ]))
        monkeypatch.setattr(
            discovery, "exec_world_agents",
            lambda project="": [{"name": "build", "mode": "primary",
                                 "model": None}])

        stage = ep.oc_options(_App())["agent"]
        opts = {o["value"]: o for o in stage["options"]}

        assert "build" in opts, "内置模式必须在下拉里（不能因 model 为空被挡）"
        assert opts["build"]["executable"] is True
        assert opts["Sisyphus - ultraworker"]["executable"] is False
        assert stage["exec_world_ok"] is True

    def test_unreachable_exec_world_degrades_instead_of_killing_options(
            self, wired, monkeypatch):
        """查不到执行世界就**不标**、不禁选 —— 一次抖动不能废掉全部选项。"""
        monkeypatch.setattr(discovery, "exec_world_agents",
                            lambda project="": None)

        stage = ep.oc_options(_App())["agent"]
        assert stage["exec_world_ok"] is False
        assert stage["options"], "降级时选项仍在"
        assert all(o["executable"] is None for o in stage["options"])

    def test_builtin_is_offered_even_when_discovery_calls_it_subagent(
            self, wired, monkeypatch):
        """**最要紧的一条**：同一个模式在两个世界里 ``mode`` 可以不一样。

        实测（2026-10-09）：``build`` / ``plan`` 在隔离实例里是 ``primary``，
        在带配置的非隔离实例里却是 ``subagent`` —— 那份配置把它们降级了。
        而 :func:`list_agent_options` 只收 primary，于是**只看界面那份的话，
        唯一能派发的两个会被过滤掉**，下拉里一个能跑的都没有，只剩云端模式。
        """
        monkeypatch.setattr(discovery, "_SNAPSHOT", None)
        monkeypatch.setattr(discovery, "_discovery_client",
                            lambda: self._client([
                                {"name": "build", "mode": "subagent",
                                 "model": None},
                                {"name": "plan", "mode": "subagent",
                                 "model": None},
                                {"name": "Sisyphus - ultraworker",
                                 "mode": "primary",
                                 "model": {"providerID": "opencode",
                                           "modelID": "big-pickle"}},
                            ]))
        monkeypatch.setattr(discovery, "exec_world_agents",
                            lambda project="": [
                                {"name": "build", "mode": "primary",
                                 "model": None},
                                {"name": "plan", "mode": "primary",
                                 "model": None}])

        opts = {o["value"]: o
                for o in ep.oc_options(_App())["agent"]["options"]}
        assert opts["build"]["executable"] is True
        assert opts["plan"]["executable"] is True
        assert opts["Sisyphus - ultraworker"]["executable"] is False
