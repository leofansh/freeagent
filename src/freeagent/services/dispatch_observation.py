"""派活观察导出 —— 把「这门活派得怎么样」变成可回读的事实（P0.5）。

## 为什么先有这一层，才有 ``learning_items``

``docs/学习模型设计.md`` 把「派活策略」排在学习对象第一位，理由是它**自带真值**：
派出去的那一轮成没成、撞没撞上限、跑过命令没有，都是可核的事实。
但「自带真值」不等于「已经落成了可判分的记录」—— ``workbench_turns`` 里存的
是一轮的过程，而 P1 的 ``learning_items.evidence`` 需要**一条能回指的观察**。

所以这一层只做一件事：**把一轮落库的事实摊平成一行 JSON**，不改 schema、
不下判断、不打分。它的产物是 P1 的燃料，不是结论。

## 为什么不打分（这是本模块最要紧的一条）

「这条派得好」需要三样东西才能判：任务目标对不对、结果对不对、代价值不值。
前两样不在库里（``text`` 是引擎自己说的话，不能当验收），第三样只有代价、
没有价值。在这种缺口下打分，打出来的只会是**模型对自己那次派活的印象** ——
那正是 §0 说的「自偏好」：同一个模型既产出又裁判。

所以这里只报三个可观察的量：**跑了几次命令**（``command_calls``）、
**动过几个文件**（``files_touched``）、**撞没撞上限**（``hit_*_cap``）。
「跑过命令」不等于「验证有效」，本模块不替人把这句话说完。

## 「次数」与「不同目标数」必须分开（走查踩到的）

真机老轮次实测：``steps`` 里 6 条 ``shell``，``target`` **全是空串**（V2 早期
事件只报工具名、不带参数）。第一版只有一个 ``commands_run``，它按去重的
``target`` 数 —— 于是同一轮在 ``tools`` 里明明有 6 次 ``shell``，观察却报
「0 条命令」。

所以拆成两格：``command_calls`` 按步骤计数（**空 target 也算跑过一次**）、
``unique_command_targets`` 只数带来非空 target 的不同目标。前者回答「有没有验证过」，
后者回答「跑的是不是同一件事」—— 混成一个字段，必然在某一侧撒谎。
``files_touched`` 同理保留去重语义（不同文件数），另加 ``edit_calls`` 次数。

## 缺的就写缺，不写成 0

``bash_failed``（几条命令非 0 退出）**在库里没有**：它只在收尾那一刻由
``engine_ledger`` 从执行器读，读完全进了文案，没有落列。于是这里恒为
``None`` 并带 ``bash_failed_reason``。

把它填 0 会让下游以为「都成功了」—— 而 0 与「不知道」的下一步完全相反
（前者可以看结果，后者得先去补一份账）。同 ``engine_ledger`` 的
``unreadable`` 不许落成 ``none``。
"""

from __future__ import annotations

import json
import pprint
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..paths import state_file
from .agent_turn import (
    DEFAULT_MAX_SECONDS,
    DEFAULT_MAX_TOOL_CALLS,
    EDIT_TOOLS,
    SHELL_TOOLS,
)

__all__ = [
    "EVAL_EXPECT_KEYS",
    "OBSERVATION_FILE",
    "collect",
    "eval_case",
    "export",
    "export_eval",
    "observe",
    "observation_path",
    "render_eval_module",
]

#: 默认落盘文件名。放状态目录而不是项目目录 —— 它是运行时数据，不是交付物。
OBSERVATION_FILE = "dispatch-observations.json"

#: 生成模块里的期望值只取这些键。
#:
#: **为什么是这几格**：它们全是「对同一份 steps 的读法」，与模型的措辞无关。
#: 把 ``text`` / ``brief_len`` 之类放进来，就等于拿模型自己的话当验收 ——
#: 换个模型就红，改对了也红，那种红没人会去看。
EVAL_EXPECT_KEYS: tuple[str, ...] = (
    "status", "ok", "reason", "tool_calls",
    "step_count", "command_calls", "unique_command_targets",
    "edit_calls", "files_touched", "hit_tool_cap", "hit_time_cap",
)


#: 工具名集合**必须**引用 ``agent_turn`` 的那两份，不另抄一份。
#:
#: 走查时踩到的：第一版在这里抄了 ``{write, edit, ...}`` 与 ``{bash, shell}``，
#: 比 ``agent_turn`` 那份窄（漏了 ``pwsh`` / ``powershell`` / ``cmd`` /
#: ``multiedit``）。于是同一轮在进度卡上「跑了 5 条命令」、在观察里「跑了 2 条」
#: —— 而 ``steps`` 本来就是 ``agent_turn`` 用它的常量认出来的，这里另立一份
#: 等于给同一个事实开第二个写入口（L3），两份迟早有一份过期。
_WRITE_TOOLS = EDIT_TOOLS
_SHELL_TOOLS = SHELL_TOOLS


def observation_path() -> Path:
    """默认落盘位置。``STEWARD_HOME`` 生效时跟着走，与库同目录。"""
    return state_file(None, OBSERVATION_FILE)


def _load_list(raw: Any) -> list[Any]:
    """把 ``*_json`` 列读成 list。**读不出来就回空**，不抛。

    这些列是本仓自己写的，正常不会坏；但一条坏行不该让整次导出失败 ——
    导出是给人看事实的，不是校验数据的。坏行会在 ``step_count=0`` 上显形。
    """
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _step_names(steps: Sequence[Any]) -> list[str]:
    out: list[str] = []
    for step in steps:
        if isinstance(step, dict):
            name = step.get("name")
            if isinstance(name, str) and name.strip():
                out.append(name.strip().lower())
    return out


def _targets(steps: Sequence[Any], names: frozenset[str]) -> set[str]:
    """``names`` 里那些步骤的 ``target`` 去重集合。

    去重按原文：同一个文件改三次只该算一个（同 ``TurnView.touched_files``）。
    空 target 不计 —— 认不出目标时会计成一个「空文件」，那是编出来的一个。
    """
    out: set[str] = set()
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = step.get("name")
        if not isinstance(name, str) or name.strip().lower() not in names:
            continue
        target = step.get("target")
        if isinstance(target, str) and target.strip():
            out.add(target.strip())
    return out


def _calls(steps: Sequence[Any], names: frozenset[str]) -> int:
    """``names`` 里那些步骤**出现几次**。与 :func:`_targets` 的差别是空 target 也算。

    这个区别不是细节：真机老轮次的 ``target`` 可能整体为空，用去重目标数回答
    「跑过命令没有」会答成 0，而 ``tools`` 里明明有六次 ``shell``。
    """
    total = 0
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = step.get("name")
        if isinstance(name, str) and name.strip().lower() in names:
            total += 1
    return total


def observe(
    row: dict[str, Any],
    *,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> dict[str, Any]:
    """一轮落库的行 → 一条观察。**纯函数，只读，不判分。**

    参数里的两个上限必须由调用方与执行器用的是同一份常量：``agent_turn``
    把「撞上限」判成失败，这里若拿另一套数字算 ``hit_*_cap``，两处会对同一轮
    说两种话（L3 一个事实一个写入口）。
    """
    steps = _load_list(row.get("steps_json"))
    tools = _load_list(row.get("tools_json"))
    tool_calls_raw = row.get("tool_calls")
    tool_calls = int(tool_calls_raw) if isinstance(tool_calls_raw, (int, float)) else 0
    elapsed_raw = row.get("elapsed")
    elapsed = float(elapsed_raw) if isinstance(elapsed_raw, (int, float)) else 0.0

    names = _step_names(steps)
    files = _targets(steps, _WRITE_TOOLS)
    commands = _targets(steps, _SHELL_TOOLS)
    brief = row.get("brief") if isinstance(row.get("brief"), str) else ""
    text = row.get("text") if isinstance(row.get("text"), str) else ""
    turn_id = row.get("id") if isinstance(row.get("id"), str) else ""

    return {
        # -- 回指（P1 的 ``learning_items.evidence`` 就指这一格） ---------- #
        "evidence": f"workbench_turns:{turn_id}",
        "turn_id": turn_id,
        "session_id": row.get("session_id") or "",
        # -- 派活的输入（P1 判「这类活该不该这么派」的第一手材料） -------- #
        "brief": brief,
        "brief_len": len(brief),
        "directory": row.get("directory") or "",
        "model": row.get("model") or "",
        "agent": row.get("agent") or "",
        "mode": row.get("mode") or "",
        # -- 结局（都是落库的事实，不是本模块的判定） --------------------- #
        "status": row.get("status") or "",
        "ok": bool(row.get("ok")),
        "reason": row.get("reason") or "",
        "started_at": row.get("started_at") or "",
        "finished_at": row.get("finished_at") or "",
        "elapsed_s": round(elapsed, 3),
        "tool_calls": tool_calls,
        # 撞上限在 ``agent_turn`` 里已被判成 failed 并写了 reason；这两个布尔
        # 只是把「为什么失败」摊成可筛的一列，**不重复判定**，也不改 status。
        "hit_tool_cap": tool_calls >= max_tool_calls,
        "hit_time_cap": elapsed >= max_seconds,
        # -- 干活的实际形状（从步骤清单现算，不新读、不加列） ------------- #
        "step_count": len(steps),
        "tools": [t for t in tools if isinstance(t, str)],
        "tool_sequence": names,
        # 「次数」与「不同目标数」分开：空 target 时前者仍能回答「有没有验证过」。
        "command_calls": _calls(steps, _SHELL_TOOLS),
        "unique_command_targets": len(commands),
        "edit_calls": _calls(steps, _WRITE_TOOLS),
        "files_touched": len(files),
        # 退出码不在轮次表里：只有收尾那一刻能读 ``engine_ledger``，读完进了文案。
        # 恒 ``None`` + 原因，绝不填 0（0 会被下游读成「全部成功」）。
        "bash_failed": None,
        "bash_failed_reason": "轮次表不存命令退出码；只在收尾那一刻由 engine_ledger 读过",
        "text_chars": len(text),
    }


def collect(
    turns: Iterable[dict[str, Any]],
    *,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> list[dict[str, Any]]:
    """多行 → 多条观察。**顺序照传进来的顺序**（仓储给的是新的在前）。"""
    return [
        observe(row, max_tool_calls=max_tool_calls, max_seconds=max_seconds)
        for row in turns
        if isinstance(row, dict)
    ]


def export(
    app: Any,
    path: str | Path | None = None,
    *,
    limit: int = 200,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> dict[str, Any]:
    """从 ``app.turn_repo`` 取最近若干轮、导出成一份 JSON，返回一份**回执**。

    回执里带 ``path`` 与 ``count``：调用方要能说出「写了几条、写到哪」——
    只说「导出了」而给不出落点，等于让人自己去猜文件在哪。
    """
    repo = getattr(app, "turn_repo", None)
    if repo is None:
        # fail-closed：没仓储就说没有，不写一个空文件冒充「导完了」。
        return {"ok": False, "reason": "这个进程没有挂工作台轮次仓储", "count": 0}
    rows = repo.recent(limit=max(1, int(limit)))
    items = collect(rows, max_tool_calls=max_tool_calls, max_seconds=max_seconds)
    target = Path(path) if path is not None else observation_path()
    payload = {
        "kind": "dispatch_observations",
        "version": 1,
        "count": len(items),
        "note": "只记录事实，不打分；bash_failed 恒为 null 并带原因；"
                "command_calls 含 target 为空的调用，unique_command_targets 只数非空目标",
        "items": items,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"ok": True, "path": str(target), "count": len(items)}


def eval_case(
    row: dict[str, Any],
    *,
    only_failures: bool = True,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> dict[str, Any] | None:
    """一轮落库的行 → 一条可执行的回归用例；``only_failures`` 时成功轮返回 None。

    默认只要失败轮次：这套东西的燃料是「出了什么事」。成功的轮次没有可钉的
    形状缺口，全导进来只会让人在几百条绿断言里找那几条红 —— 那几条才是
    当初真正花过钱的。

    ``only_failures=False``（V1.211 的 ``/feedback eval --all``）是另一回事：
    那时要的**不是缺口，而是覆盖面** —— 成功轮的读法同样会随实现漂移，而
    「这次改完，所有轮次的读法都没变」只有把成功的也钉住才答得出来。
    代价照实说：用例条数会翻几倍，其中绝大多数是绿的。
    """
    obs = observe(row, max_tool_calls=max_tool_calls, max_seconds=max_seconds)
    if only_failures and obs["ok"]:
        return None
    raw_elapsed = row.get("elapsed")
    keep = {
        "id": obs["turn_id"],
        "session_id": obs["session_id"],
        "brief": obs["brief"],
        "directory": obs["directory"],
        "model": obs["model"],
        "agent": obs["agent"],
        "mode": obs["mode"],
        "status": obs["status"],
        "ok": obs["ok"],
        "reason": obs["reason"],
        "started_at": obs["started_at"],
        "finished_at": obs["finished_at"],
        "elapsed": raw_elapsed if isinstance(raw_elapsed, (int, float)) else 0.0,
        "tool_calls": obs["tool_calls"],
        # **不带正文**：它只影响 ``text_chars``，而 ``text_chars`` 不在期望里
        # （那句话是模型说的，不是可复现的事实）。带上它会让生成的文件大一倍。
        "steps_json": _load_list(row.get("steps_json")),
        "tools_json": _load_list(row.get("tools_json")),
    }
    return {
        "turn_id": obs["turn_id"],
        "brief": obs["brief"],
        "reason": obs["reason"],
        # **当时用的两个上限要一起存下来**（V1.212）：``hit_tool_cap`` /
        # ``hit_time_cap`` 是拿这两个数比出来的。生成时若只存结论、运行时却用
        # 当时的全局默认值，那么「有人把上限从 40 调到 60」会让**所有历史用例
        # 一起红** —— 那是合法变更，不是读法漂移，却被报成漂移。红得不对的红，
        # 几次之后就没人数了。
        "limits": {"tool_calls": int(max_tool_calls),
                   "seconds": float(max_seconds)},
        "row": keep,
        "expect": {key: obs[key] for key in EVAL_EXPECT_KEYS},
    }


def render_eval_module(
    cases: Sequence[dict[str, Any]], *, source: str = ""
) -> str:
    """把用例渲染成一个能被 pytest 收集的模块源文本。

    **为什么钉「同一份 steps 的读法」而不是「重跑一遍派活」**：重跑要花模型
    的钱、结果也不可复现（同样的 brief 两次结果不同），那样的测试只有两条路
    —— skip 或者写极松的断言，两条都是假绿。这里钉的是**本仓纯函数对生产
    trace 的解释**：一旦有人改了 ``observe`` 的读法（V1.202 抄了一份窄口径
    工具名、同一轮在进度卡上说 5 条命令、在观察里说 2 条，就是那一次），
    它会当场红。

    代价写在模块 docstring 里：它证明的是「读法没漂」，不证明「这类活现在
    派得更好」。后者要真跑，属于 M3 边界任务集，不在这里。

    **写法用 ``pprint.pformat`` 而不是 ``json.dumps``**：生成的是 Python 源码，
    而 JSON 的 ``true/false/null`` 在 Python 里是 ``NameError`` —— 这一条是
    测试当场撞出来的（``exec`` 到第 34 行就炸），不是推的。
    """
    body = pprint.pformat(list(cases), width=100, sort_dicts=False)
    origin = source or "未记来源"
    return f'''"""派活轮次的回归钉 —— **自动生成，正文别手改**。

来源：{origin}
每次 ``/feedback eval`` 整份覆盖一次；期望值全部来自那一轮真实落库的形状。

钉的是**本仓纯函数对生产 trace 的读法**（同一份 steps_json → 同样的计数与
判定），**不是模型能力**。红了先问两句：这一轮的形状是不是真的该换一种读法？
如果换得对，重跑 ``/feedback eval`` 让期望跟着走 —— 但要在复盘里写下为什么换。

用例 id 前缀：``F-`` 失败轮（当初真出过事），``O-`` 成功轮（覆盖面，只证明
读法没漂，不证明它当初做对了）。
"""

from __future__ import annotations

import json

import pytest

from freeagent.services.dispatch_observation import observe

#: 每条 = 一轮真实落库的派活（行照原样，只去掉了正文）。
CASES = {body}


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=[("F-" if not c["expect"]["ok"] else "O-") + c["turn_id"][:8]
         for c in CASES],
)
def test_trace_still_reads_the_same_way(case):
    row = dict(case["row"])
    row["steps_json"] = json.dumps(row["steps_json"], ensure_ascii=False)
    row["tools_json"] = json.dumps(row["tools_json"], ensure_ascii=False)
    # 上限用**当时那两个**，不用今天的默认值：调阈值是合法变更，不该报成读法漂移。
    obs = observe(
        row,
        max_tool_calls=case["limits"]["tool_calls"],
        max_seconds=case["limits"]["seconds"],
    )
    mismatch = {{
        key: (want, obs.get(key))
        for key, want in case["expect"].items()
        if obs.get(key) != want
    }}
    assert not mismatch, f"这轮的读法与当时不一致（期望, 现在）：{{mismatch}}"
'''


def export_eval(
    app: Any,
    path: str | Path | None = None,
    *,
    include_ok: bool = False,
    limit: int = 200,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> dict[str, Any]:
    """派活轮次 → 一份可跑的 pytest 模块，返回回执。

    ``include_ok``（V1.211，CLI 的 ``/feedback eval --all``）：默认只收失败
    轮次；给 ``True`` 时成功轮也钉进来。**这不是「更严格」，是换个问题** ——
    默认那份回答「出过的事还会不会再出」，``--all`` 那份回答「这次改完，
    所有轮次的读法都没变」，后者条数翻几倍、绝大多数是绿的。

    **一条用例都没有时 fail-closed**：不写空文件。空参数化在 pytest 里是
    直接报错（``empty parameter set``），写出来只会让人以为「导出坏了」。
    回执里带 ``count``（看过的轮次）、``kept``（成为用例的条数）、
    ``failed``（其中失败轮的条数）—— 调用方得能说出「看了几轮、留了几条」。
    """
    repo = getattr(app, "turn_repo", None)
    if repo is None:
        return {"ok": False, "reason": "这个进程没有挂工作台轮次仓储",
                "count": 0, "kept": 0, "failed": 0}
    rows = repo.recent(limit=max(1, int(limit)))
    cases = [
        case
        for case in (
            eval_case(row, only_failures=not include_ok,
                      max_tool_calls=max_tool_calls,
                      max_seconds=max_seconds)
            for row in rows if isinstance(row, dict)
        )
        if case is not None
    ]
    if not cases:
        why = ("最近 {} 轮里没有失败记录".format(len(rows)) if not include_ok
               else "最近这些轮次里一条都读不出来")
        return {"ok": False, "reason": f"{why}，不生成空模块",
                "count": len(rows), "kept": 0, "failed": 0}
    failed = sum(1 for case in cases if not case["expect"]["ok"])
    target = Path(path) if path is not None else state_file(
        None,
        "evals/dispatch-failed.py" if not include_ok
        else "evals/dispatch-all.py",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_eval_module(
            cases,
            source=(f"/feedback eval{' --all' if include_ok else ''} · "
                    f"看了 {len(rows)} 轮，留下 {len(cases)} 条"
                    f"（失败 {failed}）"),
        ),
        encoding="utf-8",
    )
    return {"ok": True, "path": str(target), "count": len(rows),
            "kept": len(cases), "failed": failed}
