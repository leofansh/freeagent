"""第八批真机探针：**改口与取消** —— 秘书最容易误事的那一类。

用法：``python tools/probe_secretary_eighth.py --port 8790``（干净库）。

改口（「不是周五，是下周一」）、取消（「明天那个别提醒了」）、
放下（「这件事先不做了」）三种话都比「记一件新事」难：**它们动的是已有的
那一条**，动错了就是替老板把事办丢。所以这一批每句都紧跟一条核对问句 ——
账本对不对，不看回执怎么说，看它自己念出来是什么。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

#: ``(标签, 句子, 必须出现其一, 不许出现)``。
CASES = (
    ("记-1", "把报价单发给财务，周五前必须给到他", ("记",), ()),
    ("记-2", "明天上午十点跟张总对预算", ("记",), ()),
    ("改交期", "不是周五，是下周一", ("下周一", "周一"), ("没查到", "哪一")),
    ("核对-1", "报价单那件什么时候交", ("周一",), ("周五",)),
    ("取消", "明天跟张总那个会先不提醒了", ("不提醒", "取消", "不叫"), ()),
    ("核对-2", "明天有什么", ("张总",), ()),
    ("放下", "把预算那件先放下", ("放下", "停", "不做了"), ()),
    ("核对-3", "手上还剩几件", (), ()),
    ("重复交代", "把报价单发给财务", ("记", "已", "还"), ()),
    # 「都做完了」只剩一条时，直接标完成并说出是哪条就是对的（V1.410
    # 复跑确认）—— 原来要求出现「哪/件」是把对的答案判成错。
    ("全做完", "都做完了", ("标完成", "做完了", "都完"), ()),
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


def _judge(text: str, want: tuple[str, ...], banned: tuple[str, ...]) -> str:
    if want and not any(word in text for word in want):
        return "FAIL 该说没说到"
    if banned and any(word in text for word in banned):
        return "FAIL 说了不该说的"
    return "PASS" if (want or banned) else "·"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    base = f"http://127.0.0.1:{args.port}"
    fails = 0
    for label, line, want, banned in CASES:
        try:
            out = _post(f"{base}/api/chat", {"text": line}, token)
        except Exception as exc:  # noqa: BLE001 —— 探针要把错打出来，不吞
            print(f"[{label}] !! {type(exc).__name__}: {exc}")
            return 1
        text = (out.get("text") or "").strip()
        verdict = _judge(text, want, banned)
        if verdict.startswith("FAIL"):
            fails += 1
        print("=" * 66)
        print(f"[{label}] {verdict} » {line}     (route={out.get('route') or '-'})")
        print(text)
    print("=" * 66)
    print(f"{len(CASES) - fails}/{len(CASES)} 通过")
    return 0 if not fails else 2


if __name__ == "__main__":
    sys.exit(main())