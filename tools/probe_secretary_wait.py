"""探针：等候的闭环（第四批）。

「我在等他」是 V1.381 新加的动作。一个动作只有走完闭环才算真的能用：
把一条挪进等候 → 问「我在等什么」看得到 → 对方回话后能退回自己 →
问「还有几件要跟」不重复算。任何一步断了，用户都会觉得「记了也没用」。
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.request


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


PREPARE = (
    "明天上午十点跟张总碰头聊合同",
    "周五前把报价单发给张总",
    "今天下午四点自己把预算表过一遍",
)

CASES = (
    "张总那边我等他回复",
    "把第1条改成在等张总",
    "我在等什么",
    "我在等张总什么",
    "张总回话了，那件我接着跟",
    "现在还剩几件要我自己动",
    "还有几件在等别人",
    "等太久的有没有",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"
    last_items: list = []

    print("— 准备 —")
    for text in PREPARE:
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print(f"  我：{text}")
        print(f"  她：[{data.get('kind')}] {(data.get('text') or '').splitlines()[0]}")

    for index, text in enumerate(CASES, start=1):
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print("=" * 66)
        print(f"{index}. 我：{text}")
        print(f"   [{data.get('kind')}]")
        for line in (data.get("text") or "").splitlines():
            print(f"   她：{line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())