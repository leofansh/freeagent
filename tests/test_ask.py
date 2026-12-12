"""``/ask`` 的守卫（设计文档 11.10.6 / 11.10.4）。

## 三条不能违反

1. **执行器要权限时绝不自动放行** —— 只读配置下不该出现这种请求；
   出现了就是「配置没生效」，而自动放行会把那道防线整个绕过去，
   症状还只是「看起来能用」。
2. **文本** ``delta`` 累加、``updated`` 覆盖（11.8.1 实测：298/414 条是
   delta，混淆会让同一段文字重复 19 次）。
3. **超预算不静默截断** —— 必须说清「用尽预算、停在哪」。
"""

from __future__ import annotations

import contextlib

import pytest

from freeagent.services.ask import ask_executor


class _FakeServer:
    """按脚本产出事件的假执行器。

    刻意**不**起真进程：这里要断言的是「本模块怎么解读事件」，
    真起一个 opencode 会把单测变成集成测试（设计文档 11.8.1 同一个取舍）。
    """

    def __init__(self, script, *, record=None):
        self._script = script
        self.aborted: list[str] = []
        self.prompts: list[tuple[str, str]] = []
        self._record = record if record is not None else {}

    # -- OpenCodeServer 用到的那几个方法-- #
    def create_session(self) -> str:
        return "ses_fake"

    def call(self, path, method="GET", body=None, *, timeout=30.0):
        """收尾的改动账会问一次 ``/api/session/{sid}/message``（12.10.13）。

        这个假服务里没有工具调用，所以回一页空的 = 「零改动」。
        """
        return 200, b'{"data": []}'

    def prompt_async(self, session_id, question, model=None) -> None:
        self.prompts.append((session_id, question))

    def events(self):
        yield from self._script

    def abort(self, session_id) -> None:
        self.aborted.append(session_id)


def _factory(server):
    @contextlib.contextmanager
    def _make(project, command, *, permission_config=None):
        server._record["permission_config"] = permission_config
        server._record["project"] = project
        yield server

    return _make


def _ask(script, *, server=None, **kw):
    srv = server if server is not None else _FakeServer(script)
    out = ask_executor(
        "这个项目是干什么的？", project=".", make_server=_factory(srv), **kw
    )
    return out, srv


def _delta(text):
    return ("message.part.delta", {"messageID": "m1", "partID": "p1",
                                  "field": "text", "delta": text})


def _updated(text):
    return ("message.part.updated", {"messageID": "m1",
                                     "part": {"type": "text", "text": text}})


def _tool():
    return ("tool", {"callID": "c1"})


IDLE = ("session.idle", {"sessionID": "ses_fake"})


# --------------------------------------------------------------------------- #
# 文本怎么攒
# --------------------------------------------------------------------------- #

class TestTextAccumulation:
    def test_deltas_are_accumulated(self):
        """delta 是**增量片段** —— 必须累加。"""
        out, _ = _ask([_delta("这个"), _delta("项目"), _delta("是自用工具"), IDLE])
        assert out.ok is True
        assert out.text == "这个项目是自用工具"

    def test_updated_overwrites_instead_of_accumulating(self):
        """⚠️ updated 是**整块全文** —— 拿它累加会把同一段话重复 N 次。

        实测过：一轮 19 条 updated 累加，正文就重复 19 遍。
        """
        out, _ = _ask([
            _delta("答"),
            _updated("完整答案"),
            _updated("完整答案"),
            IDLE,
        ])
        assert out.text == "完整答案", f"updated 被当增量累加了：{out.text!r}"

    def test_empty_answer_is_not_an_error(self):
        """什么都没说 ≠ 失败 —— 它可能只是想了一会儿就放弃了。"""
        out, _ = _ask([IDLE])
        assert out.ok is True
        assert out.text == ""


# --------------------------------------------------------------------------- #
# ⚠️ 最要紧的一条
# --------------------------------------------------------------------------- #

class TestPermissionRequestIsNeverAutoAllowed:
    def test_aborts_and_refuses(self):
        """只读配置下出现授权请求 ⇒ **中止 + 如实报错**。

        自动放行会把「只读」这道防线整个绕过去，而症状只是「能用」。
        """
        script = [
            _delta("让我看看"),
            ("permission.asked", {"id": "per_1", "permission": "edit",
                                   "patterns": ["a.py"]}),
        ]
        out, srv = _ask(script)
        assert out.ok is False
        assert srv.aborted == ["ses_fake"], "中止了却没有记录 —— 会话还挂着"

    def test_the_reason_says_it_is_not_the_users_fault(self):
        """理由必须指向「配置没生效」，而不是让用户以为该放宽权限。"""
        out, _ = _ask([("permission.asked", {"id": "per_1",
                                             "permission": "edit"})])
        assert "只读配置没生效" in out.reason
        assert "别急着放宽" in out.reason

    def test_partial_answer_is_kept(self):
        """已经拿到的半截**要留着** —— 丢掉等于让用户重跑一次。"""
        out, _ = _ask([_delta("我先读了 README"),
                        ("permission.asked", {"id": "p", "permission": "bash"})])
        assert out.partial == "我先读了 README"

    def test_read_only_config_is_actually_passed_in(self):
        """⚠️ 传给服务的必须是**只读**那份，而不只是「恰好没触发权限」。

        前者防住「配置没生效」，后者防不住 —— 一个「什么都没发生」
        的假阳性会让这条测试永远绿着，而真机上第一次改文件就出事。
        """
        srv = _FakeServer([IDLE])
        _ask([IDLE], server=srv)
        cfg = srv._record["permission_config"]
        assert cfg is not None, "没传权限配置 —— 落回 opencode 默认（大多 allow）"
        rules = cfg["permission"]
        assert rules["edit"] == "deny"
        assert rules["bash"] == "deny"


# --------------------------------------------------------------------------- #
# 轮次预算（11.10.4）
# --------------------------------------------------------------------------- #

class TestBudget:
    def test_counts_tool_events_not_rounds(self):
        """⚠️ 预算数的是**工具调用**，不是「跑了几轮」。

        第一版把计数点放在 ``session.idle`` 上，于是预算实际变成了
        「最多跑几轮」—— 而那与 11.10.4 写的「工具调用次数」不是一回事。
        """
        out, _ = _ask([_tool(), _tool(), IDLE], max_tool_calls=20)
        assert out.tool_calls == 2, f"数成了 {out.tool_calls}"

    def test_exceeding_the_budget_stops_and_says_so(self):
        out, srv = _ask([_tool(), _tool(), _tool()], max_tool_calls=2)
        assert out.ok is False
        assert "用尽预算" in out.reason
        assert "没有**接着跑" in out.reason
        assert srv.aborted == ["ses_fake"]

    def test_zero_disables_the_budget(self):
        """逃生舱：``max_tool_calls=0`` 表示不设上限。必须有它，
        否则一个确实需要很多步的提问没有任何合法的走法。"""
        out, _ = _ask([_tool(), _tool(), _tool(), IDLE], max_tool_calls=0)
        assert out.ok is True
        assert out.tool_calls == 3

    def test_budget_stops_reporting_what_it_had(self):
        """半截正文要留着并说清「它还没答完」。"""
        out, _ = _ask([_delta("读到第 3 个文件"),
                        _tool(), _tool(), _tool()], max_tool_calls=2)
        assert out.partial == "读到第 3 个文件"


class TestTimeout:
    def test_expired_clock_stops_and_says_so(self):
        """超时必须**停下并说清**，而不是继续等。

        第一次循环检查就已过期：``deadline`` 用掉第 1 个 tick，
        循环里第 2 个 tick 就是判定。
        """
        ticks = iter([0.0, 99.0])

        def _now():
            return next(ticks)

        out, srv = _ask([_tool(), IDLE], max_seconds=10, now=_now)
        assert out.ok is False
        assert "时长上限" in out.reason
        assert srv.aborted == ["ses_fake"]

    def test_server_failure_is_reported_not_raised(self):
        """起服务失败不该掀翻终端。"""

        @contextlib.contextmanager
        def _boom(*_a, **_kw):
            raise RuntimeError("端口被占")
            yield  # pragma: no cover

        out = ask_executor("问题", project=".", make_server=_boom)
        assert out.ok is False
        assert "起执行器失败" in out.reason


class TestStreamEndedWithoutFinishing:
    """⚠️ **回归**：输出流结束而没等到 ``session.idle`` ≠ 「答完了」。

    服务崩了 / 连接断了 / 流被截断，都会让事件循环**自然结束**。
    原先那条路径直接落到 ``ok=True``，于是用户问了一句、拿到半截甚至全空的
    答复、屏幕上还写着「成功」—— 静默劣化（对照 12.1.2「禁止静默劣化」）。
    """

    def test_it_is_reported_as_a_failure(self):
        out, _ = _ask([_delta("读到第 3 个文件")])       # 没有 session.idle
        assert out.ok is False
        assert "没答完" in out.reason

    def test_the_partial_text_is_kept(self):
        """半截**要留着** —— 用户宁可看到「没答完 + 已拿到的部分」，
        也不要一个看起来正常的空答案。"""
        out, _ = _ask([_delta("读到第 3 个文件")])
        assert out.partial == "读到第 3 个文件"

    def test_an_empty_stream_is_not_success(self):
        """一个事件都没有 ⇒ 绝不能报「成功」且正文为空。"""
        out, _ = _ask([])
        assert out.ok is False
        assert out.text == ""


class TestNothingIsPersisted:
    def test_empty_question_is_refused_without_starting_anything(self):
        out = ask_executor("   ", project=".", make_server=_factory(_FakeServer([])))
        assert out.ok is False
        assert out.reason == "没问什么。"


class TestSessionError:
    def test_session_error_is_reported(self):
        out, _ = _ask([_delta("半句"), ("session.error", {"error": "boom"})])
        assert out.ok is False
        assert out.partial == "半句"


# --------------------------------------------------------------------------- #
# core 记忆注入（V1.97，设计文档 3.7.6 注入点①）
# --------------------------------------------------------------------------- #

class TestMemoryContext:
    """``/ask`` 把用户记下的 core 记忆带给执行器。

    纪律继承自 ``core_block``，本模块只负责拼：

    - 块拼在问题**前面**，块自带的「可能过期」定性不许被本模块去掉；
    - **空块不注入** —— 不能给问题前面留一对孤零零的换行，那会让
      「没带记忆」看起来像出了错；
    - 11.13.3「brief 必须单行」是委派简报的约束，**不适用**于普通 prompt。
    """

    def test_context_is_prepended_to_the_question(self):
        block = "以下是关于这个人的偏好、习惯、约定和目标（可能过期，与当前状态冲突时以当前为准）：\n- [约定] 回复先给结论"
        out, srv = _ask([IDLE], context=block)
        assert out.ok is True
        _, sent = srv.prompts[0]
        assert sent.startswith(block), "记忆块没拼在前面，或定性被改了"
        assert sent.endswith("这个项目是干什么的？"), "问题没跟在块后面"
        assert f"{block}\n\n这个项目是干什么的？" == sent

    def test_empty_context_sends_the_question_unchanged(self):
        """一条都没记 ⇒ 问题原样发出。留一对换行会让「没带」像出错。"""
        out, srv = _ask([IDLE], context="")
        _, sent = srv.prompts[0]
        assert sent == "这个项目是干什么的？"

    def test_whitespace_only_context_is_treated_as_empty(self):
        out, srv = _ask([IDLE], context="  \n\t ")
        _, sent = srv.prompts[0]
        assert sent == "这个项目是干什么的？"

    def test_context_does_not_change_the_answer_path(self):
        """带记忆只是多拼一段 —— 答复怎么攒、预算怎么数，全不变。"""
        out, _ = _ask([_delta("答"), IDLE], context="- [偏好] 简洁")
        assert out.ok is True
        assert out.text == "答"

# --------------------------------------------------------------------------- #
# 知识边界分档（V1.104 / 11.10.9）
# --------------------------------------------------------------------------- #

def _read(path):
    """带路径的读文件事件（V1 形状：``part.state.input.filePath``）。"""
    return ("tool", {"tool": "read", "state": {"input": {"filePath": path}}})


def _bash(cmd):
    return ("tool", {"tool": "bash", "state": {"input": {"command": cmd}}})


class TestEvidenceCollection:
    """``tool_calls`` 是**计数**（预算用），``evidence`` 是**凭据**（边界用）。

    两者刻意分开：预算不该因为认不出形状而少算一次调用（那会放开轮次
    上限），边界也不该因为认不出形状而假装它查过。
    """

    def test_read_event_yields_evidence(self):
        out, _ = _ask([_read("README.md"), _delta("答"), IDLE])
        assert len(out.evidence) == 1
        assert out.evidence[0].tool == "read"
        assert out.evidence[0].target == "README.md"

    def test_unrecognizable_tool_still_counts_for_budget(self):
        """``_tool()`` 没有工具名 —— 认不出，但**必须**计进轮次预算。"""
        out, _ = _ask([_tool(), _delta("答"), IDLE])
        assert out.tool_calls == 1
        assert out.evidence == ()

    def test_v2_shape_is_recognized(self):
        """V2 的 ``data.input`` 折成 ``state.input`` 后同样要认得。"""
        from freeagent.services.tool_evidence import tool_evidence

        ev = tool_evidence("tool", {"tool": "read",
                                    "state": {"input": {"path": "a.py"}}})
        assert ev is not None and ev.target == "a.py"

    def test_failed_ask_still_carries_evidence(self):
        """半截答复照样有凭据问题 —— 读没读过与答没答完是两件事。

        **三次都在**（预算 2 却记了 3 条）：第三次调用真的发生了 ——
        事件已经到了，这一轮才判超预算。凭据记的是「发生过什么」，
        不该因为「它超了」把已经发生的那一次抹掉。
        """
        out, _ = _ask([_read("README.md"), _read("a.py"), _read("b.py")],
                      max_tool_calls=2)
        assert out.ok is False
        assert len(out.evidence) == 3
        assert out.tool_calls == 3


class TestKnowledgeBoundary:
    """三档只看「查没查」，不看模型口吻（逐句归因做不到，不做）。"""

    def test_no_tool_calls_is_guessed(self):
        out, _ = _ask([_delta("答"), IDLE])
        from freeagent.services.ask import knowledge_boundary

        b = knowledge_boundary(out.evidence, ".")
        assert (b.grade, b.label) == ("guessed", "猜想")
        assert "一次工具都没调用" in b.basis

    def test_existing_file_is_verified(self):
        out, _ = _ask([_read("README.md"), _delta("答"), IDLE])
        from freeagent.services.ask import knowledge_boundary

        b = knowledge_boundary(out.evidence, ".")
        assert (b.grade, b.label) == ("verified", "确定")
        assert b.checked == ("README.md",)
        assert "可自己复核" in b.basis

    def test_missing_file_is_inferred(self):
        out, _ = _ask([_read("definitely/not/here.py"), _delta("答"), IDLE])
        from freeagent.services.ask import knowledge_boundary

        b = knowledge_boundary(out.evidence, ".")
        assert b.grade == "inferred"
        assert "没有一个目标落在" in b.basis

    def test_glob_pattern_is_not_treated_as_missing(self):
        """通配模式拿去 exists() 永远为假 —— 不能因此判成「凭据落空」。"""
        from freeagent.services.ask import knowledge_boundary
        from freeagent.services.tool_evidence import ToolEvidence

        b = knowledge_boundary((ToolEvidence("glob", "**/*.py"),), ".")
        assert b.grade == "inferred"
        assert "通配模式" in b.basis

    def test_bash_command_is_never_a_path(self):
        """``bash`` 的 target 是命令。拿命令去 exists() 必然假，
        于是「跑过命令」会被误判成「凭据落空」—— 所以它根本不算文件类。"""
        from freeagent.services.ask import knowledge_boundary
        from freeagent.services.tool_evidence import ToolEvidence

        b = knowledge_boundary((ToolEvidence("bash", "README.md"),), ".")
        assert b.grade == "inferred"

    def test_one_existing_target_is_enough(self):
        from freeagent.services.ask import knowledge_boundary
        from freeagent.services.tool_evidence import ToolEvidence

        b = knowledge_boundary(
            (ToolEvidence("read", "no.py"), ToolEvidence("read", "README.md")),
            ".",
        )
        assert b.grade == "verified"

    def test_relative_targets_resolve_against_project(self, tmp_path):
        from freeagent.services.ask import knowledge_boundary
        from freeagent.services.tool_evidence import ToolEvidence

        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "a.py").write_text("x", encoding="utf-8")
        b = knowledge_boundary((ToolEvidence("read", "src/a.py"),), tmp_path)
        assert b.grade == "verified"

    def test_checked_list_is_bounded(self):
        from freeagent.services.ask import knowledge_boundary
        from freeagent.services.tool_evidence import ToolEvidence

        ev = tuple(ToolEvidence("read", f"src/freeagent/{n}")
                   for n in (
                       "app.py", "config.py", "__init__.py",
                   ))
        b = knowledge_boundary(ev, ".")
        assert b.grade == "verified"
        assert len(b.checked) <= 5
