# -*- coding: utf-8 -*-
"""薄循环控制器（V1.498）：最多几步、每步一个领域工具、每步结果可观察、失败如实报。

为什么是「薄」的：CEO 秘书的步子落点都在本仓的库（改期、设提醒……），
**循环的决策权必须留在持库的这一侧** —— 不交给底层 OpenCode 去转（它的
循环围着代码仓库转，看不见事务状态，出了意外我们也报不出来）。

形状只有三样：
* :class:`Tool` —— 有名字、能跑一步，返回 ``(成功吗, 一句人话, 载荷)``；
* :class:`AgentLoop` —— 按顺序跑，遇到失败**立刻停**、后面的步标成没跑，
  留下的 ``trace`` 就是执行轨迹（哪步成了、哪步败、为什么）；
* :class:`LoopOutcome` —— ``ok``（全部跑完）与 ``trace``。

不做的：不做自动重试、不做并行、不让模型自己发明工具 —— 步数有上限
（默认 4），多一步都不跑。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

_log = logging.getLogger(__name__)

#: 一句话里接两条命令的连接词（V1.499）。「并」「再」单独出现时要求紧跟
#: 一个动作词，否则「合并」「再见」这类词会被切坏。
_CLAUSE_SPLIT_RE = re.compile(
    r"\s*[；;]\s*|[，,]\s*(?:(?:然后|接着|同时|并且|另外|顺便)\s*|"
    r"(?:再|并)\s*(?=(?:把|将|帮|提醒我|记|看|查|告诉我|给我)))"
)

#: 一条子句看起来像在下一件命令（不是一句陈述的后半截）。宁可漏切，
#: 不把「记一下明天和张总开会，顺便问预算」这样的单句切坏。
_COMMAND_RE = re.compile(
    r"^\s*(?:再|然后|并|同时|顺便|另外)?\s*"
    r"(?:把|将|提醒我|记一下|记下|记个|看看|查查|告诉我|今天还剩|明天还剩|"
    r"这周还剩|还剩什么|有没有|给我)"
)
_ACTION_IN_RE = re.compile(r"改到|改在|挪到|推到|标完成|标为完成|放下|提醒我|记一下|看看|还剩|有没有")


def split_compound(text: str) -> list[str]:
    """把「把 A 标完成，然后把 B 改到周五」切成子句；不是复合句返回空列表。"""
    raw = (text or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in _CLAUSE_SPLIT_RE.split(raw) if p and p.strip()]
    if len(parts) < 2:
        return []
    return parts


def is_command_clause(clause: str) -> bool:
    return bool(_COMMAND_RE.match(clause) or _ACTION_IN_RE.search(clause))


@dataclass
class Tool:
    name: str
    run: Callable[[Any], tuple[bool, str, Any]]


@dataclass
class Step:
    tool: str
    ok: bool
    summary: str
    ran: bool = True


@dataclass
class LoopOutcome:
    ok: bool
    steps: list[Step] = field(default_factory=list)
    payload: Any = None

    @property
    def trace(self) -> list[str]:
        lines = []
        for s in self.steps:
            if not s.ran:
                lines.append(f"{s.tool}：没跑（上一步失败）")
            else:
                lines.append(f"{s.tool}：{'成了' if s.ok else '失败'} —— {s.summary}")
        return lines

    def failed_step(self) -> Step | None:
        for s in self.steps:
            if s.ran and not s.ok:
                return s
        return None


class AgentLoop:
    """按给定顺序跑至多 ``max_steps`` 步；某步失败即停。"""

    def __init__(self, tools: dict[str, Tool], max_steps: int = 4) -> None:
        self.tools = dict(tools)
        self.max_steps = max_steps

    def run(self, steps: list[tuple[str, Any]]) -> LoopOutcome:
        if len(steps) > self.max_steps:
            raise ValueError(f"步数超上限：{len(steps)} > {self.max_steps}")
        trace: list[Step] = []
        payload: Any = None
        ok = True
        for i, (name, arg) in enumerate(steps):
            tool = self.tools.get(name)
            if tool is None:
                # 没注册的工具不许悄悄跳过：标失败，后面的步不跑。
                trace.append(Step(name, False, "没有这个工具"))
                for rest_name, _ in steps[i + 1 :]:
                    trace.append(Step(rest_name, False, "", ran=False))
                return LoopOutcome(False, trace, payload)
            try:
                step_ok, summary, payload = tool.run(arg)
            except Exception as exc:  # noqa: BLE001 —— 失败要留下、要报，不吞
                _log.exception("循环里的工具 %s 抛了异常", name)
                step_ok, summary = False, f"出错：{type(exc).__name__}: {exc}"
            trace.append(Step(name, step_ok, summary))
            if not step_ok:
                ok = False
                for rest_name, _ in steps[i + 1 :]:
                    trace.append(Step(rest_name, False, "", ran=False))
                return LoopOutcome(False, trace, payload)
        return LoopOutcome(ok, trace, payload)