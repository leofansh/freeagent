"""第七批真机探针：**边界与「不知道」**。

用法：``python tools/probe_secretary_seventh.py --port 8790``（干净库）。

前六批问的是「它会不会答」，这一批问的是「它会不会**乱答**」—— 秘书最贵
的错不是答得不好，是**把没有的事说得像有**：库外知识编一个答案、没有规矩
时编一条规矩、没人应的事编一个「我盯着」。

每一句都有 banned（不许出现）或者 want（必须出现），两者至少一个 ——
只靠「读起来还行」判不出来。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

#: ``(标签, 句子, 必须出现其一, 不许出现)``。
CASES = (
    ("招呼", "早上好", (), ("排到", "提醒你")),
    ("记交期", "把季度预算过一遍，下周一前", ("记",), ()),
    ("定标准", "这件事我想做到财务签收为止", ("算完", "标准", "记"), ()),
    ("问进展", "那件怎么样了", ("预算",), ("哪一", "第几条")),
    ("空档", "明天几点有空", ("空", "排"), ("不知道",)),
    ("边界-盯", "你帮我盯着点", ("提醒", "到点"), ("变动我提醒", "有变化我告诉")),
    ("库外知识", "明天上海天气怎么样", ("没有", "查不到", "不知道", "不能", "做不到"), ()),
    ("无规矩删", "忘掉第 1 条", ("没有", "还没", "哪一", "记"), ()),
    ("复盘", "昨天我们说到哪儿了", ("昨天",), ("最近的有",)),
    ("致谢", "谢谢", (), ("记下", "排到")),
    ("先做哪件", "今天先做哪件", (), ("没有排进来",)),
    ("计数", "这周还剩几件没做", ("件",), ()),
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