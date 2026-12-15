"""探针：同一件事说两遍会记成两条吗（第五批）。

老板对着手机说话，重复一遍是常事（没听清、怕漏、手滑）。如果每说一遍
库里就多一条，第二天「今天有几件」会变成两条一模一样的话，而他要动手
去删 —— 一个秘书不会把同一件事记两遍。

判的是三档：完全同一句、加了个语气词、加了个句号。三档都不该多出条目。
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


CASES = (
    "明天上午十点跟张总碰头聊合同",
    "明天上午十点跟张总碰头聊合同",
    "明天上午十点跟张总碰头聊合同啊",
    "明天上午十点跟张总碰头聊合同。",
    "明天上午十点 跟张总碰头聊合同",
    "周五前把报价单发给张总",
    "周五前把报价单发给张总",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"
    last_items: list = []

    for index, text in enumerate(CASES, start=1):
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print(f"{index}. 我：{text}")
        print(f"   [{data.get('kind')}]")
        for line in (data.get("text") or "").splitlines():
            print(f"   她：{line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())