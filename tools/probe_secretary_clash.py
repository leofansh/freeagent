"""真机：同一个钟点上撞车了，说不说一句（V1.392）。

用法：``python tools/probe_secretary_clash.py --port 8790``（先起一个隔离
Web 实例，库里干净）。看两处：
1. 第二句记下时，有没有提「那个点你已经有…」；
2. 提得对不对（指的是**别的**那一件，不是自己这一件）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

LINES = (
    ("撞车", "明天上午十点跟张总对预算"),
    ("同刻再来一件", "明天上午十点跟李总碰一下"),
    ("不同刻", "明天下午三点把材料发给财务"),
)


def _token(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as resp:
        html = resp.read().decode("utf-8", "replace")
    found = re.search(r'__FREEAGENT_SESSION__="([^"]+)"', html)
    return found.group(1) if found else ""


def _post(url: str, payload: dict, token: str) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-FreeAgent-Session": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    base = f"http://127.0.0.1:{args.port}"
    for label, line in LINES:
        out = _post(f"{base}/api/chat", {"text": line}, token)
        print("=" * 66)
        print(f"[{label}] » {line}     (route={out.get('route') or '-'})")
        print(out.get("text", "").strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())