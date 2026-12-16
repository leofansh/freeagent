"""第五批真机探针：还没被覆盖过的几个动作面。

用法：``python tools/probe_secretary_fifth.py --port 8790``（干净库）。

这一批问的是**能力面**，不是措辞：
半天视图 / 未完成计数 / 按人跟进 / 改日子（不是改钟点）/ 先做哪件 /
说错要纠正 / 周期带起始 / 与库无关的问题 / 昨天的交代 / 无指代先做完。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

CASES = (
    ("开场", "早"),
    ("半天视图", "明天上午有什么"),
    ("未完成", "这周还剩几件没做"),
    ("按人跟进", "张总那边还等着什么"),
    ("改日子", "把周五那个会改到周四"),
    ("先做哪件", "今天先做哪件"),
    ("说错纠正", "刚才那条不算，改成明天"),
    ("周期带起始", "以后每周一早上九点提醒我开周会"),
    ("库外问题", "这个月还有几天"),
    ("昨天", "昨天我交代了什么"),
    ("无指代做完", "那件事做完了"),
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
    for label, line in CASES:
        try:
            out = _post(f"{base}/api/chat", {"text": line}, token)
        except Exception as exc:  # noqa: BLE001 —— 探针要把错打出来，不吞
            print(f"[{label}] !! {type(exc).__name__}: {exc}")
            return 1
        print("=" * 66)
        print(f"[{label}] » {line}     (route={out.get('route') or '-'})")
        print(out.get("text", "").strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())