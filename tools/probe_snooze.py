"""临时探针：延后这一次（V1.365）。

起法与其他探针一致（8790 + PYTHONPATH + 干净库）：

    python tools\\probe_snooze.py --port 8790

四句：建每天八点看日报 → 说十分钟后再叫我 → 看回执说清「下一次仍是…」
→ 问有什么提醒（确认没把明天覆盖掉）。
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
    "每天早上八点提醒我看日报",
    "十分钟后再提醒我看日报",
    "过一会儿再提醒我看日报",
    "有什么提醒",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    url = f"http://127.0.0.1:{args.port}/api/chat"
    last_items: list = []
    for text in SENTENCES:
        data = _post(url, {"text": text, "last_items": last_items}, token)
        last_items = data.get("last_items") or last_items
        print("=" * 66)
        print(f"问：{text}")
        print(f"  [{data.get('kind')} route={data.get('route')!r}]")
        for line in (data.get("text") or "").splitlines():
            print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())