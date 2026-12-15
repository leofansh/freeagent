"""临时探针：Web 上「每天 / 每周X 提醒我」落没落成重复提醒（V1.358）。

起法（隔离实例，必须带 PYTHONPATH 指向 src）：

    $env:STEWARD_HOME="$env:TEMP\\fa_web_test"
    $env:PYTHONPATH="D:\\PycharmProjects\\freeagent\\src"
    python -m freeagent.web --port 8790 --no-browser
    python tools\\probe_recurring.py --port 8790

与 ``probe_past_day.py`` 同一套握手，只是句子换成重复提醒这一组。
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
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


SENTENCES = (
    "每天早上八点提醒我看日报",
    "每天提醒我喝水",
    "每周三下午三点提醒我跟产品对需求",
    "每天几点提醒我",
    "我每天都在写周报",
    "全部未结束的事",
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
        facts = data.get("facts") or []
        if facts:
            print(f"  facts={facts}")
        tips = data.get("suggestions") or []
        if tips:
            print("  按钮：" + " / ".join(tips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())