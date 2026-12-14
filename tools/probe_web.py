# -*- coding: utf-8 -*-
"""对着真跑着的 Web 实例说一遍话，看它像不像人（V1.345 的人工测试替身）。

刻意走 HTTP ``/api/chat``（``js_chat.py`` 用的同一个端点），不走
``app.chat.respond`` —— 要看的是**用户真的点进去看到的那一屏**：
文字、kind、按钮、条目。

用法（先起一个隔离实例）::

    STEWARD_HOME=%TEMP%\\fa_web_test python -m freeagent.web --port 8790 --no-browser
    python tools/probe_web.py --port 8790
"""

from __future__ import annotations

import argparse
import json
import urllib.request

TURNS = [
    "早上好",
    "这周我得盯哪几件事？",
    "记一下：周三前把 Q4 复盘发给我",
    "还有个事，明天上午十点跟张总对一下预算",
    "第一个什么时候到期",
    "把张总那个改到周五",
    "复盘那个进展怎么样",
    "我今天有什么安排",
    "帮我删掉那条预算的",
    "全部未结束的事",
    "哪条最该先做",
    "嗯",
    "谢谢",
]


def _token(port: str) -> str:
    """从首页里取会话令牌 —— 与界面自己走同一条路（``inject_token``）。"""
    import re

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as resp:
        html = resp.read().decode("utf-8")
    found = re.search(r'__FREEAGENT_SESSION__="([^"]+)"', html)
    if not found:
        raise SystemExit("首页里没有会话令牌，界面结构可能变了")
    return found.group(1)


def _post(url: str, payload: dict, token: str) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "X-FreeAgent-Session": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="8790")
    ap.add_argument("-i", "--input", help="每行一句，替换默认语料")
    args = ap.parse_args()
    turns = TURNS
    if args.input:
        with open(args.input, encoding="utf-8") as fh:
            turns = [ln.strip() for ln in fh if ln.strip()]

    url = f"http://127.0.0.1:{args.port}/api/chat"
    token = _token(args.port)
    last_items: list[str] = []
    for text in turns:
        try:
            reply = _post(url, {"text": text, "last_items": last_items}, token)
        except Exception as exc:  # noqa: BLE001
            print(f"\n问：{text}\n  !! 请求失败：{exc}")
            continue
        last_items = [i.get("task_id") for i in reply.get("items") or []]
        print("=" * 66)
        print(f"问：{text}")
        print(f"    [kind={reply.get('kind')} route={reply.get('route')!r} "
              f"n_items={len(reply.get('items') or [])}]")
        for line in (reply.get("text") or "").splitlines():
            print(f"  {line}")
        chips = reply.get("suggestions") or []
        if chips:
            print("  按钮：" + " / ".join(chips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())