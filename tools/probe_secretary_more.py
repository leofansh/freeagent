"""探针：秘书高频追问（第二批口语体检）。

第一批（``probe_secretary_talk.py``）测的是**寒暄与回执**，这一批测
**会被追问的那些事**：按人问、按周问、按项目问、问空档、问漏了什么。

每一条都是老板在电梯里会问的一句话。判的不是「有没有这个功能」，
而是「她听懂了吗、答的是这个意思吗」。跑完人工看一遍：哪句答得不像
秘书，就是下一刀。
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
    "明天下午三点给张总打电话，聊合同的事",
    "周五前把报价单发给张总",
    "今天上午十点看日报",
    "记一件事：下周约李总吃饭",
)

CASES = (
    "张总那边有什么要跟的",
    "下周有什么安排",
    "今天还剩几件",
    "有什么漏了的吗",
    "我该先做哪件",
    "总结一下这周",
    "李总那边呢",
    "合同的事到哪一步了",
    "明天上午有空吗",
    "刚才说的那个会改到四点",
    "报价单那件不做了",
    "这周我做了什么",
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