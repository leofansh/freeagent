"""探针：一段真实工作日（第三批口语体检）。

前两批测的是寒暄与"会被追问的那些事"，这一批测**一天的流动**：先记两件
（有钟点、有对象），然后当场改期、说错再改、让整天空出来、问还剩多少
时间、问最急、让准备东西（她做不到）、让从头说一条事。

判的还是同一件事：她听懂了吗、答的是这个意思吗、做不到的有没有说清。
跑完人工看一遍，哪句不像秘书就是下一刀。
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
    "明天上午十点跟张总碰头，聊合同和报价",
    "明天下午两点跟财务对一下账",
)

CASES = (
    "明天十点我有别的安排，把张总那个挪到下午四点",
    "刚才那条说错了，是上午十一点",
    "我下周三要去深圳，那天全天别排事",
    "这周还剩几天能安排事",
    "张总那边我等他回复",
    "这两天哪件最急",
    "帮我把明天要带的东西准备好",
    "合同这件事从头说一下",
    "周三那个会取消",
    "那就先这样，明天九点提醒我开始",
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