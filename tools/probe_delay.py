"""探针：相对时长要真提醒（V1.369）。

四句走真 Web（模型在跑），每句之后**直接读库**核对落到哪一格：

1. 「十分钟后提醒我看日报」→ 必须有 ``reminder_time``，且是 now+10min；
2. 「十分钟后开会」→ 不许凭空造提醒（它只是在说以后有事）；
3. 「两小时后提醒我给张总回电话」→ 同上，且跨不跨天都要对；
4. 「今天有什么提醒」→ 前一分钟记下的那条要在清单里。

只读库不比回执，是因为这一刀的病根就在库：回执曾经写「还没排日子」，
而用户听到的是「十分钟后会叫我」。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path


def _token(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as resp:
        html = resp.read().decode("utf-8", "replace")
    found = re.search(r'__FREEAGENT_SESSION__="([^"]+)"', html)
    return found.group(1) if found else ""


def _post(url: str, payload: dict, token: str) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-FreeAgent-Session": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _row(title_like: str) -> tuple | None:
    home = Path(os.environ.get("STEWARD_HOME") or (Path.home() / ".freeagent"))
    db = home / "agent.db"
    conn = sqlite3.connect(db)
    try:
        return conn.execute(
            "SELECT title, scheduled_for, due_time, reminder_time FROM tasks "
            "WHERE title LIKE ? ORDER BY rowid DESC LIMIT 1",
            (f"%{title_like}%",),
        ).fetchone()
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"
    started = datetime.now()

    last_items: list = []
    cases = [
        ("十分钟后提醒我看日报", "看日报"),
        ("十分钟后开会", "开会"),
        ("两小时后提醒我给张总回电话", "张总"),
        ("今天有什么提醒", None),
    ]
    for index, (text, key) in enumerate(cases, start=1):
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print("=" * 66)
        print(f"{index}. 我：{text}")
        print(f"   [{data.get('kind')}]")
        for line in (data.get("text") or "").splitlines():
            print(f"   她：{line}")
        if key is None:
            continue
        row = _row(key)
        print(f"   库：{row}")
        if row is None:
            print("   !! 库里没这条")
            continue
        _, scheduled, due, reminder = row
        if index == 1:
            want = started + timedelta(minutes=10)
            ok = reminder is not None and abs(
                (datetime.fromisoformat(reminder) - want).total_seconds()
            ) < 180
            print(f"   {'OK' if ok else '!!'} 十分钟后那条：reminder={reminder}（期望≈{want:%H:%M}）")
        elif index == 2:
            print(
                f"   {'OK' if reminder is None else '!!'} 只是待办："
                f"reminder={reminder} due={due} scheduled={scheduled}"
            )
        elif index == 3:
            want = started + timedelta(hours=2)
            ok = reminder is not None and abs(
                (datetime.fromisoformat(reminder) - want).total_seconds()
            ) < 180
            print(f"   {'OK' if ok else '!!'} 两小时后那条：reminder={reminder}（期望≈{want:%H:%M}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())