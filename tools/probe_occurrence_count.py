"""临时探针：「这周做了几次」得数得出来（V1.364）。

起法与其他探针一致（8790 + PYTHONPATH + 干净库）：

    python tools\\probe_occurrence_count.py --port 8790

四句：建一条每天八点的 → 标完成 → 问这周几次 → 问总几次。
第 3 句必须说「做了 1 次（周二）」，第 4 句必须把那条列出来。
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
    "把看日报标完成",
    "这周我看日报做了几次？",
    "这周做了几次？",
    "这个月还剩几天？",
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