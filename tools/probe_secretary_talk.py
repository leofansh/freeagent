"""多轮口语体检（V1.367）：不看功能有没有，看回执像不像个人在答。

十二句都是老板会说的话：省略主语、跳着说、先说事再补时间、含糊其辞。
跑法同其他探针（8790 隔离实例 + 干净库 + PYTHONPATH）。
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


SENTENCES = (
    "早",
    "今天都有啥",
    "那个供应商的合同还得再核一下",
    "明天上午十点跟张总碰个头，聊预算",
    "这事有点拖，帮我盯着",
    "预算那事后天得给个数",
    "上午那会儿我不是说要看日报吗，改成九点",
    "算了，周报这周先不写了",
    "我下周哪天能空出来",
    "刚说的那个合同，进展怎么样",
    "行，先这样",
    "谢谢",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"
    last_items: list = []
    for index, text in enumerate(SENTENCES, 1):
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print("=" * 70)
        print(f"{index:>2}. 我：{text}")
        print(f"    [{data.get('kind')}]")
        for line in (data.get("text") or "").splitlines():
            print(f"    她：{line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())