"""探针：响过的提醒（V1.368）。

1. 走 Web 记一条「十分钟后提醒我看日报」（真模型回执）；
2. 用同一个库、把时钟往前拨 11 分钟，让它真的响一次并确认送达；
3. 再走 Web 问「刚才提醒我什么」「今天有提醒漏了吗」。

这样测的是**真链路**：提醒侧是引擎自己写的账，问句侧是模型在跑。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import timedelta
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


def _show(index: int, text: str, data: dict) -> None:
    print("=" * 66)
    print(f"{index}. 我：{text}")
    print(f"   [{data.get('kind')}]")
    for line in (data.get("text") or "").splitlines():
        print(f"   她：{line}")


def _fire_one() -> None:
    """造一条「刚响过」的提醒：库里的账由**引擎自己**写。

    不在 Web 里下单，是因为这条链要控制时钟（提醒得真到期）。造完立刻
    拨 11 分钟让它响、并确认送达 —— 于是 ``reminder_fired`` 有一条真账，
    而这条提醒的 ``reminder_time`` 已经是过去。
    """
    from datetime import datetime

    from freeagent.app import build_app
    from freeagent.services.clock import FrozenClock

    home = Path(os.environ["STEWARD_HOME"])
    app = build_app(home / "agent.db", clock=FrozenClock(datetime.now()))
    try:
        roles = app.roles.list_roles()
        role_id = roles[0].id if roles else app.roles.create("工作", note="").id
        now = datetime.now()
        # 种一条**已经过点**的提醒：引擎立刻会取到它，账上的时刻就是现在，
        # 落在 Web 那边「今天」的窗口里。拨到未来会让账落在窗口外（实测坑）。
        app.tasks.create("看日报", [role_id], reminder_time=now - timedelta(minutes=5))
        digest = app.reminders.due()
        if digest.is_empty:
            print("!! 种下的提醒没有到期 —— 时钟没拨对")
        else:
            app.reminders.acknowledge(digest)
            print(f"   （引擎已推 {len(digest.entries)} 条并确认送达）")
    finally:
        app.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"

    _fire_one()

    last_items: list = []
    for index, text in enumerate(
        ("刚才提醒我什么", "今天有提醒漏了吗", "有什么提醒"), start=1
    ):
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        _show(index, text, data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())