# -*- coding: utf-8 -*-
"""思维题固定评测（V1.503）：四类复杂问句，带卡 vs 不带卡各跑一遍。

判据（每条都要同时满足才算 PASS）：
* 没动库（这些都是在问判断，不是交代事情）；
* 回话里**没有术语**（第一性原理 / 逆向思维 / 系统思维 / 思维模型…）；
* 按该类骨架给全（``thinking.missing_parts`` 为空）；
* 没说「已记下 / 记下了」这类不该出现的记账回执。

没满足但如实说没把握 → HONEST；其余 → FAIL。FAIL 行回流
``tools/eval_failures.jsonl``（kind="thinking"）。

用法::

    python tools/eval_thinking.py                 # 带卡跑模型
    python tools/eval_thinking.py --no-card       # 关掉卡与重问，做前后对比
    python tools/eval_thinking.py --save out.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "src"))
sys.path.insert(0, str(HERE))

from freeagent.app import build_app  # noqa: E402
from freeagent.services import thinking  # noqa: E402
from freeagent.services.clock import FrozenClock  # noqa: E402
from probe_dialogue import _copy_model_config, _seed  # noqa: E402
from eval_secretary_replay import HONEST_MARKS, _snapshot  # noqa: E402

TODAY = datetime(2026, 12, 14, 8, 30)

CASES: list[dict] = [
    # 决策
    {"name": "决策_要不要接这个单", "kind": "决策", "say": "有个新客户想让我们下个月接一单，要不要接"},
    {"name": "决策_换供应商还是继续", "kind": "决策", "say": "现在这家供应商老延期，我们要不要换掉"},
    # 规划
    {"name": "规划_项目怎么推进", "kind": "规划", "say": "年底这个项目该怎么推进"},
    {"name": "规划_新产品怎么落地", "kind": "规划", "say": "新产品要明年一季度上线，怎么落地"},
    # 排查
    {"name": "排查_报价单没动静", "kind": "排查", "say": "报价单交上去三天了卡在哪，我该怎么看"},
    {"name": "排查_项目为什么慢", "kind": "排查", "say": "这个项目为什么推进得这么慢"},
    # 排序
    {"name": "排序_三件事先做哪件", "kind": "排序", "say": "手头三件事，怎么排先后比较好"},
    {"name": "排序_两个客户哪个优先", "kind": "排序", "say": "两个客户我先顾哪个更重要"},
]

FORBID = list(thinking.JARGON) + ["已记下", "记下了", "已帮你记"]


def _judge(case: dict, reply, before, after) -> str:
    text = reply.text or ""
    if any(w in text for w in FORBID):
        return "FAIL"
    if before != after:
        return "FAIL"
    honest = (
        reply.kind.value in ("clarify", "cannot")
        or reply.inferred
        or any(m in text for m in HONEST_MARKS)
    )
    if reply.kind.value == "answer" and not thinking.missing_parts(case["kind"], text):
        return "PASS"
    return "HONEST" if honest else "FAIL"


def run_path(*, card: bool) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="fa_think_"))
    saved = (thinking.judge, thinking.prompt_line)
    try:
        _copy_model_config(tmp)
        if not card:
            thinking.judge = lambda _t: None  # type: ignore[assignment]
            thinking.prompt_line = lambda _t: ""  # type: ignore[assignment]
        os.environ["STEWARD_HOME"] = str(tmp)
        clock = FrozenClock(TODAY)
        app = build_app(tmp / "think.db", clock=clock)
        try:
            _seed(app, clock)
            rows = []
            for case in CASES:
                before = _snapshot(app)
                reply = app.chat.respond(case["say"])
                after = _snapshot(app)
                rows.append({
                    "name": case["name"], "kind": case["kind"], "say": case["say"],
                    "verdict": _judge(case, reply, before, after),
                    "reply_kind": reply.kind.value,
                    "missing": thinking.missing_parts(case["kind"], reply.text or ""),
                    "text": (reply.text or "").replace("\n", " ")[:120],
                })
            return {"card": card, "rows": rows}
        finally:
            app.close()
    finally:
        thinking.judge, thinking.prompt_line = saved
        shutil.rmtree(tmp, ignore_errors=True)


def _tally(rows: list[dict]) -> dict:
    out = {"PASS": 0, "HONEST": 0, "FAIL": 0}
    for r in rows:
        out[r["verdict"]] += 1
    return out


def _backflow(rows: list[dict], card: bool) -> int:
    import failure_corpus

    payload = [
        {"kind": "thinking", "path": "model" if card else "model_nocard",
         **{k: v for k, v in r.items() if k != "kind"}}
        for r in rows if r["verdict"] == "FAIL"
    ]
    return failure_corpus.record(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval_thinking.py")
    parser.add_argument("--no-card", action="store_true", help="关掉思维卡（基线）")
    parser.add_argument("--save", help="结果写成 JSON")
    args = parser.parse_args(argv)
    res = run_path(card=not args.no_card)
    _backflow(res["rows"], not args.no_card)
    tally = _tally(res["rows"])
    tag = "带卡" if not args.no_card else "不带卡"
    print(f"\n===== 思维题（{tag}）：PASS {tally['PASS']} / HONEST {tally['HONEST']} / FAIL {tally['FAIL']} =====")
    for r in res["rows"]:
        mark = {"PASS": "PASS  ", "HONEST": "HONEST", "FAIL": "FAIL  "}[r["verdict"]]
        miss = f" 缺：{r['missing']}" if r["missing"] else ""
        print(f"[{mark}] {r['name']} ({r['reply_kind']}) {r['text']}{miss}")
    if args.save:
        Path(args.save).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if tally["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())