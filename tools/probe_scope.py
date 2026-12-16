"""探针：问"还剩几件"这一族（第五批 · 范围问句）。

上一刀（V1.385）修的是「否认动词被当成命令」：`剩下几件没做` 原先进
`query_shaped` 就判成"叫我干活"，最后落到「我没把握」。修法是剥掉否认
片段再判。**这刀只在单元层验过，真模型上没跑过** —— 模型的意图路由是
另一道门，两个门都过了才算真修好。

这批问句专门压"范围"：同一个库，问总量 / 问今天 / 问某一天 / 问还有没有
漏的。答案必须对得上范围，而**范围错了读起来最通顺**，所以逐句人工看。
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


#: 三件**都不在**今天：明天、后天、下周一。今天故意留空 —— 这样任何一句
#: 问到「今天」的答案都会明显不同，范围错了一眼就看得出来。
PREPARE = (
    "明天上午十点跟张总碰头，聊合同和报价",
    "后天下午三点把报价单发给财务",
    "下周一上午九点过一遍明年预算",
)

CASES = (
    # 这一句是上一刀的正主：修前答「我没把握」
    "剩下几件没做",
    "现在还剩几件要我自己动",
    # 反面：这句是含糊指令，不该被当成查询端出一屏清单
    "还没做的先别管",
    # 同族的新说法，看会不会漏
    "还有几个没弄完",
    "手头攒了几件",
    # 范围对照：问今天必须答今天空着
    "今天还有什么事",
    # 问某一件事而不是全部
    "张总那边有什么要跟的",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    token = _token(args.port)
    base = f"http://127.0.0.1:{args.port}"

    print("=" * 60)
    print("准备：记三件（都不在今天）")
    for line in PREPARE:
        out = _post(f"{base}/api/chat", {"text": line}, token)
        print(f"  » {line}\n    {out.get('text', '').strip()[:160]}")

    for case in CASES:
        out = _post(f"{base}/api/chat", {"text": case}, token)
        print("=" * 60)
        print(f"» {case}")
        print(out.get("text", "").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())