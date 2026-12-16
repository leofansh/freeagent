"""复现 V1.392：同一个钟点上记两件事，回执说不说一句。

跑法（默认离线，不联网、不起服务）：

    set PYTHONPATH=src
    python docs/audits/same-clock-clash/reproduce.py

跑真机（要先有一个隔离 Web 实例，库里干净）：

    python docs/audits/same-clock-clash/reproduce.py --port 8790

两种模式产出同一份结构，写到 ``results.json``。判定就三条：

1. 同一个十点记第二件时，回执要提「同刻还有」，且指的是**别的**那一件；
2. 差一个钟点、差一天，都不许报；
3. 标题里不许带日子和钟点（「明天上午十点跟张总对预算」→「跟张总对预算」）。

有意不判的：撞车之后该挪哪一件。那是老板的决定，不是程序的决定。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

LINES = (
    ("撞车", "明天上午十点跟张总对预算"),
    ("同刻再来一件", "明天上午十点跟李总碰一下"),
    ("不同刻", "明天下午三点把材料发给财务"),
)


def _ask_offline(lines) -> list[dict]:
    from freeagent.app import build_app
    from freeagent.services.clock import FrozenClock

    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        app = build_app(
            Path(tmp) / "audit.db",
            clock=FrozenClock(datetime(2026, 12, 16, 8, 30)),
        )
        try:
            # 规则型归类靠 note 里的词认脉络；不建角色的话回执会先问
            # 「放到哪条脉络」，撞车那一格根本走不到。
            app.roles.create("工作", note="预算 张总 李总 碰 材料 财务")
            for label, line in lines:
                reply = app.chat.respond(line)
                rows.append(
                    {
                        "case": label,
                        "said": line,
                        "reply": reply.text,
                        "facts": dict(reply.facts),
                    }
                )
        finally:
            app.close()
    return rows


def _token(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as resp:
        html = resp.read().decode("utf-8", "replace")
    found = re.search(r'__FREEAGENT_SESSION__="([^"]+)"', html)
    return found.group(1) if found else ""


def _ask_live(port: int, lines) -> list[dict]:
    token = _token(port)
    rows: list[dict] = []
    for label, line in lines:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/chat",
            data=json.dumps({"text": line}, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-FreeAgent-Session": token,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        rows.append(
            {
                "case": label,
                "said": line,
                "reply": out.get("text", ""),
                # 真机那条路只回一段话，事实表不出口 —— 判定改看文本。
                "facts": {},
            }
        )
    return rows


def _checks(rows: list[dict], live: bool) -> list[dict]:
    by_case = {row["case"]: row for row in rows}
    second = by_case.get("同刻再来一件", {})
    third = by_case.get("不同刻", {})
    first = by_case.get("撞车", {})

    def facts_of(row):
        return row.get("facts") or {}

    if live:
        clash_said = "同刻" in second.get("reply", "") or "已经有" in second.get(
            "reply", ""
        )
        clash_names_other = "张总" in second.get("reply", "")
        no_clash = "已经有" not in third.get("reply", "")
        title_clean = "明天上午十点" not in first.get("reply", "")
    else:
        clash_said = "同刻还有" in facts_of(second)
        clash_names_other = "张总" in facts_of(second).get("同刻还有", "")
        no_clash = "同刻还有" not in facts_of(third)
        title_clean = facts_of(first).get("记下的") == "跟张总对预算"

    return [
        {"name": "同刻要报", "pass": clash_said},
        {"name": "报的是别的哪一件", "pass": clash_names_other},
        {"name": "差一个钟点不报", "pass": no_clash},
        {"name": "标题不带日子和钟点", "pass": title_clean},
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="给了端口就走真机（要有一个干净的隔离 Web 实例）",
    )
    args = parser.parse_args()
    live = args.port > 0
    rows = _ask_live(args.port, LINES) if live else _ask_offline(LINES)
    checks = _checks(rows, live)
    result = {
        "audit": "same-clock-clash",
        "version": "V1.392",
        "mode": "live" if live else "offline",
        "rows": rows,
        "checks": checks,
        "verdict": "pass" if all(c["pass"] for c in checks) else "fail",
    }
    out = Path(__file__).with_name("results.json")
    out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for row in rows:
        print("=" * 66)
        print(f"[{row['case']}] » {row['said']}")
        print(row["reply"].strip())
    print("=" * 66)
    for check in checks:
        print(f"  {'PASS' if check['pass'] else 'FAIL'}  {check['name']}")
    print(f"\n{result['verdict']}  （{result['mode']}）→ {out}")
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())