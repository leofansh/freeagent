"""第六批真机探针：**带数据**走一遍能力面。

用法：``python tools/probe_secretary_sixth.py --port 8790``（干净库）。

第五批那一轮是在空库上问的，于是「按人跟进」「改日子」「先做哪件」都只
得到一句「手上是空的」—— 那不算验过，只算没崩。这一批先把几件事记进去，
再问同一批问题：**有数据时的答法才是要评估的东西**。

每一句既有 expected 的关键词（必须出现），也有 banned（不许出现）。
两个都判，才叫评估；只看「答得像不像人话」是看不出静默答错的。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

#: ``(标签, 句子, 必须出现其一, 不许出现)``，空元组 = 这一句不判。
CASES = (
    ("记忆-1", "明天上午十点跟张总对预算", ("记下", "记上", "已经记"), ()),
    ("记忆-2", "后天下午三点把材料发给财务", (), ()),
    ("记忆-3", "周五上午九点项目评审会", (), ()),
    ("按人跟进", "张总那边还等着什么", ("张总", "预算"), ()),
    ("改日子", "把周五那个会改到周四", ("周四", "评审"), ("没查到", "查不到")),
    ("先做哪件", "今天先做哪件", (), ("没有排进来",)),
    ("明天视图", "明天上午有什么", ("张总", "预算"), ("今天没有",)),
    ("昨天回顾", "昨天我交代了什么", ("昨天",), ("还没结束的",)),
    ("未完成计数", "这周还剩几件没做", (), ()),
    ("刚才回顾", "刚才我交代了什么", ("交代", "记下"), ()),
    ("多候选做完", "那件事做完了", ("哪一", "第几条", "哪一个"), ()),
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