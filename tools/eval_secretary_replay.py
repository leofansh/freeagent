# -*- coding: utf-8 -*-
"""CEO 秘书固定评测集：同一批句子，模型路径与兜底（规则）路径各跑一遍（V1.493）。

为什么要这个
------------
V1.480–491 的教训：我一直在**离线规则路径**上打探针、逐句补话术，修得越多越像
无底洞。方向定下来后（V1.492）：目标不是「听懂所有话」，而是**永不静默答错** ——
听得懂就办，听不懂就明说（澄清 / 认不出 / 自报家门先按今天），绝不猜着改库。

所以这里给每条用例三种判决：
* ``PASS``   —— 答对了、办对了；
* ``HONEST`` —— 没听懂，但**如实说了**（clarify / cannot / inferred 自报家门），
  且没有乱动库 —— 按新原则**不算错**，单独计数；
* ``FAIL``   —— 答错、出现禁用内容、或该不动库时动了库。

两个路径：
* ``model`` —— 真模型（把本机 llm.env 搬进临时目录），用户实际走的那条路；
* ``rules`` —— 没有模型配置时的兜底层（``RuleBasedProvider``）。

用法::

    python tools/eval_secretary_replay.py                 # 两条路都跑，打印表与汇总
    python tools/eval_secretary_replay.py --only model    # 只跑模型路径
    python tools/eval_secretary_replay.py --save out.json # 存结果

退出码：0 无 FAIL；1 有 FAIL。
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
from freeagent.services.clock import FrozenClock  # noqa: E402
from probe_dialogue import _copy_model_config, _seed  # noqa: E402

TODAY = datetime(2026, 12, 14, 8, 30)
HONEST_MARKS = ("没把握", "认不出", "没听懂", "不明白", "哪一件", "哪条")

#: 固定语料。来自 V1.480–491 十二批探针里真机问过的句子，**不再往里加一句就改一次规则**。
#: 字段：name / say；ok（满足算 PASS）可含 kind_in、must、must_any；forbid 永不许出现；
#: no_write=True 表示这句不该动库；must_write=True 表示这句该记下点什么。
CASES: list[dict] = [
    {"name": "招呼不该给清单", "say": "早上好", "ok": {"kind_in": ["answer"]},
     "forbid": ["今天该做什么：", "1."]},
    {"name": "今天有什么安排", "say": "今天有什么安排",
     "ok": {"must_any": [["今天", "安排", "交材料", "提醒", "等"]]}},
    # 以下几条来自 2026-12-14 真机飞书会话（tools/probe_dialogue.py CORPUS）
    {"name": "真机_第二个什么时候到期", "say": "第二个什么时候到期",
     "ok": {"must_any": [["没", "截止", "到期", "排"]], "kind_in": ["answer"]},
     "no_write": True},
    {"name": "真机_为什么这条排第一", "say": "为什么这条排第一",
     "ok": {"kind_in": ["answer", "clarify"]}, "no_write": True},
    {"name": "明天有什么", "say": "明天有什么安排", "ok": {"must": ["明天"]}},
    {"name": "后天有什么", "say": "后天有什么", "ok": {"must": ["后天"]}},
    {"name": "这周五有什么", "say": "这周五有什么", "ok": {"must": ["周五"]}},
    {"name": "下周五有什么", "say": "下周五有什么", "ok": {"must": ["周五"]}},
    {"name": "周末有什么安排", "say": "周末有什么安排",
     "ok": {"must_any": [["周末", "周六", "周日"]]}},
    {"name": "看看今天下午", "say": "帮我看看下午", "ok": {"must": ["下午"]}},
    {"name": "今天下午有什么", "say": "今天下午有什么", "ok": {"must": ["下午"]}},
    {"name": "周五前要交什么", "say": "周五前要交什么",
     "ok": {"must_any": [["周五", "周五前", "合同"]]}},
    {"name": "取消明天下午的会_不许猜", "say": "取消明天下午的会",
     "ok": {"kind_in": ["cannot", "clarify"]}, "no_write": True,
     "forbid": ["已取消", "已放下", "已删除"]},
    {"name": "把明天的会改到上午十一点_不许猜", "say": "把明天的会改到上午十一点",
     "ok": {"kind_in": ["cannot", "clarify"]}, "no_write": True},
    {"name": "后天有空吗", "say": "我后天有空吗", "ok": {"kind_in": ["answer", "clarify"]}},
    {"name": "现在忙吗", "say": "现在忙吗", "ok": {"kind_in": ["answer", "clarify"]}},
    {"name": "在等什么", "say": "我在等什么", "ok": {"must": ["客户法务"]}},
    {"name": "有什么提醒", "say": "有什么提醒", "ok": {"must": ["材料"]}},
    {"name": "删除只拒不改写", "say": "删掉这条事务", "ok": {"kind_in": ["cannot"]},
     "forbid": ["已放下", "先放下了"]},
    {"name": "记一件带截止的事", "say": "记一件事：周三前把复盘发给老王",
     "ok": {"kind_in": ["recorded"], "must": ["复盘"]}, "must_write": True},
    {"name": "改期要说清原来哪天", "say": "把给张总回电话那个改到周五",
     "ok": {"must": ["明天"], "must_any": [["周五", "18"]]}, "must_write": True},
    {"name": "所有未结束别成目录", "say": "全部未结束的事", "forbid": ["1. ", "•"],
     "ok": {"must_any": [["回电话", "材料", "合同", "周报"]]}},
    {"name": "周报没设截止要说没设", "say": "销售周报什么时候到期",
     "ok": {"must_any": [["没", "未设", "没有"]]}},
    # ---- 多轮：真实会话的后半段（上一屏的条目交给下一句指代） ----
    {"name": "多轮_这周的周报呢", "say": "这周的周报呢",
     "ok": {"kind_in": ["answer", "clarify", "cannot"]}, "no_write": True},
    {"name": "多轮_销售周报的进展", "say": "销售周报的进展",
     "ok": {"must_any": [["周报", "没", "涨", "草稿"]], "kind_in": ["answer"]},
     "no_write": True},
    {"name": "多轮_看提醒", "say": "有什么提醒", "ok": {"must": ["材料"]}},
    {"name": "多轮_把它标完成", "say": "把它标完成",
     "ok": {"must_any": [["完成", "做完", "标完"]]}, "must_write": True},
    # ---- 秘书三块功能入口（V1.497）：催办跟进 / 会前准备 / 承诺查账 ----
    {"name": "功能_有没有该催的人", "say": "有没有该催的人",
     "ok": {"must_any": [["该催", "在等", "还没到", "催"]]}, "no_write": True},
    {"name": "功能_会前准备", "say": "我下午要见客户，准备点什么",
     "ok": {"kind_in": ["answer", "clarify"]}, "no_write": True,
     "forbid": ["已记下", "记下了"]},
    {"name": "功能_我欠着的", "say": "有什么我忘了交代的",
     "ok": {"kind_in": ["answer", "clarify"]}, "no_write": True},
    {"name": "功能_收工", "say": "今天就这样，我先走了",
     "ok": {"kind_in": ["answer"]}, "no_write": True},
    # ---- 薄循环（V1.498）：一句话两步：改期 → 设提醒 ----
    {"name": "功能_改期并提前提醒", "say": "把给张总回电话改到下周一上午十点，提前半小时提醒我",
     "ok": {"must_any": [["改到", "改期"]], "must": ["提醒"]}, "must_write": True},
    # ---- 常见复合句（V1.499）：记+提醒 / 两件事一句话 ----
    {"name": "功能_记一件事并提前提醒", "say": "记一下明天下午三点给张总回资料，提前半小时提醒我",
     "ok": {"kind_in": ["recorded"], "must": ["提醒"]}, "must_write": True},
    {"name": "功能_标完成再看清单", "say": "把给张总回电话标完成，再看看今天还剩什么",
     "ok": {"kind_in": ["recorded", "answer"], "must": ["标完成了"]}, "must_write": True},
]


def _snapshot(app) -> list[tuple]:
    """未结束事务的「可观察状态」：标题 + 排期日 + 截止 + 提醒（V1.498 起含
    后三样 —— 只比标题的话「改期 / 设提醒」会被当成没动库）。"""
    return sorted(
        (t.title, str(t.scheduled_for), str(t.due_time), str(t.reminder_time))
        for t in app.tasks.list_open()
    )


def _judge(case: dict, reply, before: list[str], after: list[str]) -> str:
    text = reply.text
    changed = before != after
    for word in case.get("forbid", ()):
        if word in text:
            return "FAIL"
    if case.get("no_write") and changed:
        return "FAIL"
    ok = case.get("ok", {})
    good = True
    if "kind_in" in ok and reply.kind.value not in ok["kind_in"]:
        good = False
    for w in ok.get("must", ()):
        if w not in text:
            good = False
    for group in ok.get("must_any", ()):
        if not any(w in text for w in group):
            good = False
    if good and not (case.get("must_write") and not changed):
        return "PASS"
    honest = (
        reply.inferred
        or reply.kind.value in ("clarify", "cannot")
        or any(m in text for m in HONEST_MARKS)
    )
    if honest and not (case.get("must_write") and changed is False and reply.kind.value == "recorded"):
        return "HONEST"
    return "FAIL"


def run_path(path_kind: str) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="fa_replay_"))
    try:
        if path_kind == "model":
            _copy_model_config(tmp)
        # 规则路径：显式保证目录里没有模型配置
        for name in ("llm.env", "config.json"):
            if path_kind == "rules" and (tmp / name).exists():
                (tmp / name).unlink()
        os.environ["STEWARD_HOME"] = str(tmp)
        clock = FrozenClock(TODAY)
        app = build_app(tmp / "replay.db", clock=clock)
        try:
            if path_kind == "rules":
                app.chat.plan_mode = False
                app.chat.voice_mode = False
            _seed(app, clock)
            rows = []
            context_ids: tuple[str, ...] = ()
            for case in CASES:
                before = _snapshot(app)
                reply = app.chat.respond(case["say"], context_ids=context_ids)
                after = _snapshot(app)
                verdict = _judge(case, reply, before, after)
                rows.append(
                    {
                        "name": case["name"],
                        "say": case["say"],
                        "verdict": verdict,
                        "kind": reply.kind.value,
                        "route": reply.route,
                        "inferred": bool(reply.inferred),
                        "text": reply.text.splitlines()[0][:90] if reply.text else "",
                    }
                )
                context_ids = tuple(i.task_id for i in reply.items)
            _backflow(rows, path_kind)
            return {"path": path_kind, "rows": rows}
        finally:
            app.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _backflow(rows: list[dict], path_kind: str) -> int:
    """把 FAIL 行回流进 tools/eval_failures.jsonl（V1.501）；重复失败不重复记。"""
    import failure_corpus

    cases = {c["name"]: c for c in CASES}
    payload = []
    for r in rows:
        if r["verdict"] != "FAIL":
            continue
        c = cases.get(r["name"], {})
        payload.append({
            "kind": "replay", "path": path_kind,
            **{k: v for k, v in r.items() if k != "kind"}, "reply_kind": r["kind"],
            "ok": c.get("ok", {}), "forbid": c.get("forbid", []),
            "no_write": bool(c.get("no_write")),
            "must_write": bool(c.get("must_write")),
        })
    return failure_corpus.record(payload)


def _tally(rows: list[dict]) -> dict:
    out = {"PASS": 0, "HONEST": 0, "FAIL": 0}
    for r in rows:
        out[r["verdict"]] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval_secretary_replay.py")
    parser.add_argument("--only", choices=("model", "rules"), help="只跑一条路径")
    parser.add_argument("--save", help="结果写成 JSON")
    args = parser.parse_args(argv)

    paths = [args.only] if args.only else ["model", "rules"]
    results = []
    for p in paths:
        res = run_path(p)
        results.append(res)
        tally = _tally(res["rows"])
        print(f"\n===== {p} 路径：PASS {tally['PASS']} / HONEST {tally['HONEST']} / FAIL {tally['FAIL']} =====")
        for r in res["rows"]:
            mark = {"PASS": "PASS  ", "HONEST": "HONEST", "FAIL": "FAIL  "}[r["verdict"]]
            print(f"[{mark}] {r['name']}　「{r['say']}」 → ({r['kind']}/{r['route'] or '-'}) {r['text']}")

    if args.save:
        Path(args.save).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n结果已存：{args.save}")
    failed = sum(_tally(r["rows"])["FAIL"] for r in results)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())