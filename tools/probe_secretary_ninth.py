"""第九批真机探针：**多件事、多件一起动、以及收工**。

用法：``python tools/probe_secretary_ninth.py --port 8790``（干净库）。

第八批问的是「改口与取消」，这一批问的是**量**：手上有三五件事的时候，
秘书还认不认得出「第一件」「第 2 件」「都」这些说法，以及收工那一句
（「今天就这样」）会不会被当成又记了一条。判据都落在**账本念出来的样子**
上，不看回执怎么夸自己。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

#: ``(标签, 句子, 必须出现其一, 不许出现)``。
CASES = (
    ("记-1", "明天上午十点跟张总对预算", ("记",), ()),
    ("记-2", "后天下午三点把材料发给财务，周五前必须给到", ("记",), ()),
    ("记-3", "下周一上午把季度复盘写完", ("记",), ()),
    # 三件都在册上：这一句只该动第一条，其余不许动。
    ("标第1件", "把第1条标完成", ("标完成", "完成"), ("哪一",)),
    ("核对-1", "手上还剩几件", ("两", "2"), ()),
    # 序号 + 动作：模型这条路也得认得出「第 2 件」。
    # 改到「周四」而今天是周三，说「明天」也是对的（V1.412 复跑确认）。
    ("改第2件", "第2件改到周四", ("周四", "明天"), ("哪一", "没找到")),
    ("核对-2", "这周还剩几件没做", (), ()),
    # 「都做完了」：上一屏不是全部时，必须先问一句再动库。
    ("都做完", "都做完了", ("件", "哪", "标完成", "确认"), ()),
    ("核对-3", "手上还剩几件", (), ()),
    # 收工语不是记事：不许凭空长出一条叫「今天就这样」的事务。
    ("收工", "今天就这样，我先走了", (), ("记下了", "排到")),
    ("核对-4", "手上还剩几件", (), ()),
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