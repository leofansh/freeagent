"""探针：第四批 · 提醒类与相对说法（V1.391 起）。

前一批（``probe_secretary_chat.py``）压的是「这段对话像不像秘书」。这一批
换一组更细的石头：

* 提醒句进标题时会不会把「提醒我」念进去；
* 「三天后」「后天」这类相对日子算得对不对；
* 一句里没有指代时（「这事先放一放」）该问清楚，不该自己挑一条；
* 周期任务做完要留痕（问「这周做了几次」答得出）。

机器只把答什么、走哪条路摆出来；像不像秘书仍然要人读。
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
    ("开场", "早"),
    # 标题里那句「提醒我」不该跟着进来
    ("一次性提醒", "明天九点提醒我开始写季度总结"),
    ("看清单", "明天有什么"),
    # 相对日子
    ("三天后", "三天后跟设计对一下方案"),
    ("看清单", "这周有什么"),
    # 周期
    ("周期提醒", "每天早上八点提醒我看日报"),
    ("周期痕迹", "这周做了几次日报"),
    # 没有指代就想动手：该问一句是哪条
    ("无指代", "这事先放一放"),
    # 相对改钟点
    ("改钟点", "把设计那个改到十点半"),
    ("等候", "谁在等我"),
    ("收尾", "今天还差什么"),
    ("闲聊", "谢谢"),
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    base = f"http://127.0.0.1:{args.port}"

    for label, line in CASES:
        out = _post(f"{base}/api/chat", {"text": line}, token)
        route = out.get("route") or "-"
        print("=" * 66)
        print(f"[{label}] » {line}     (route={route})")
        print(out.get("text", "").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())