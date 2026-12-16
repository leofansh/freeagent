"""第十批真机探针：半天粒度、回来语、收工语（V1.415–V1.417）。

跑法（先清库重启 8790）::

    python tools/probe_secretary_tenth.py --port 8790

为什么另起一批：这三条都是「一句话里没有精确钟点」的场合 —— 上午/下午、
我刚回来、今天就这样。它们此前都被交给模型自由发挥，答案看着像话但没有
可核对的事实，所以要用真机把它们钉住。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

CASES: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    # (标签, 原话, 必须说到, 不许说到)
    ("半天-1", "明天上午把材料给财务", ("记下", "12:00"), ()),
    ("半天-2", "明天下午把报价单给财务", ("记下", "18:00"), ()),
    ("半天-3", "明天下午三点跟张总对预算", ("15:00",), ("12:00", "18:00")),
    ("回来-1", "我回来了", ("下一件",), ()),
    ("回来-2", "刚回来", (), ("没找到",)),
    ("回来-3", "我到了公司就把材料发给你", ("记下",), ()),
    ("收工-1", "今天就这样，我先走了", ("明天",), ()),
    ("收工-2", "现在能收工吗", (), ("明天先动",)),
    ("问句-1", "我回来了吗", (), ()),
)


def _ask(port: int, text: str) -> dict:
    """与 askmulti.py 同一套口子：首页里带的会话令牌 + ``X-FreeAgent-Session``。"""
    import re

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30) as resp:  # noqa: S310
        html = resp.read().decode("utf-8", "replace")
    match = re.search(r'__FREEAGENT_SESSION__="([^"]+)"', html)
    token = match.group(1) if match else ""
    body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/chat",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-FreeAgent-Session": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args(argv)
    passed = 0
    for label, text, must, must_not in CASES:
        try:
            got = _ask(args.port, text)
        except Exception as exc:  # noqa: BLE001
            print(f"[{label}] FAIL 请求失败 » {text}\n  {exc}")
            print("=" * 66)
            continue
        spoken = (got.get("text") or "").replace("\n", " ")
        route = got.get("route", "-")
        missing = [w for w in must if w not in spoken]
        forbidden = [w for w in must_not if w in spoken]
        if missing or forbidden:
            reason = []
            if missing:
                reason.append("该说没说到 " + "/".join(missing))
            if forbidden:
                reason.append("不该说却说了 " + "/".join(forbidden))
            print(f"[{label}] FAIL {'；'.join(reason)} » {text}     (route={route})")
            print(spoken)
        else:
            passed += 1
            print(f"[{label}] PASS » {text}     (route={route})")
            print(spoken)
        print("=" * 66)
    print(f"{passed}/{len(CASES)} 通过")
    return 0 if passed == len(CASES) else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))