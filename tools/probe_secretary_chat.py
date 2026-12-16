"""探针：一整段对话（第六批 · 像不像秘书）。

前几批探针都是"一问一答"地压某一条规则（范围 / 指代 / 等候）。这一批不
同：它是一段**连续的**对话，中间带着闲聊、含糊指令、事后改口。看的是四件
事 —— 接不接得住上文、听不懂时说不说自己没听懂、没事干时会不会硬凑一屏、
说话像不像同一个人。

评判标准只有一条：**读起来像不像一个秘书在跟老板说话**。所以每句都要人看，
机器只能帮我把答什么、走哪条路摆出来。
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


#: 一段真会发生的对话，顺序不能换 —— 指代与语境全靠前几句。
CASES = (
    ("开场", "早"),
    ("空库问今天", "今天有什么要弄的"),
    ("记第一件", "明天上午十点跟张总碰头，聊合同和报价"),
    ("记第二件", "后天下午三点把报价单发给财务"),
    ("记第三件", "下周一上午九点过一遍明年预算"),
    # 今天刻意是空的：这三件一件都不在今天
    ("问今天（应为空）", "今天有什么安排"),
    # 指代：上一屏的第二条是谁？答错会立刻看得出来
    ("按序号改", "第二件事改到下午四点"),
    ("按人指代", "张总那个先放放"),
    ("汇总问", "这周我忙不忙"),
    # 不是任务的一句话：硬凑一屏清单就是没听懂人话
    ("情绪", "今天好累"),
    # 含糊指令：应该问清楚，而不是自己编一件记下来
    ("含糊", "你帮我盯着点"),
    ("空档", "明天几点有空"),
    ("反问上文", "刚才我说了几件事"),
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