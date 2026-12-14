"""看一句到底走了哪条路（临时诊断脚本，不进 §12.2）。

    python tools\\debug_one.py "记一下：周三前把 Q4 复盘发给我"

带 ``--log`` 会把 ``freeagent.services.chat`` 的 debug 打出来 —— 用来回答
「这句话为什么退回了模板」，比盯着 probe 的输出猜快得多。
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="+")
    ap.add_argument("--log", action="store_true")
    ap.add_argument("--keep", action="store_true", help="不删临时状态目录")
    args = ap.parse_args()

    from probe_dialogue import _copy_model_config  # noqa: PLC0415

    home = Path(tempfile.mkdtemp(prefix="fa_one_"))
    os.environ["STEWARD_HOME"] = str(home)
    copied = _copy_model_config(home)

    if args.log:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s %(message)s")

    from freeagent.app import build_app  # noqa: PLC0415

    app = build_app()
    try:
        print(f"模型配置：{copied}")
        # 两条 id 流，与 Web/飞书那两个入口**同一种维护方式**（V1.351）：
        # ``on_screen`` 每轮重设，``named`` 只有真有 id 时才换 —— 空屏不清话。
        # 这里少维护一份，跑出来的对话就比真机更笨，白抓一场假 bug。
        on_screen: list[str] = []
        named: list[str] = []
        for sentence in args.text:
            reply = app.chat.respond(
                sentence, context_ids=on_screen, named_ids=named
            )
            on_screen = [item.task_id for item in reply.items]
            if on_screen:
                named = list(on_screen)
            print(f"问：{sentence}")
            print(f"[kind={reply.kind} n_items={len(reply.items)}]")
            print(reply.text)
            print(f"facts={reply.facts!r}")
            print(f"建议={reply.suggestions!r}")
            print(f"屏={on_screen} 话={named}")
            print("-" * 66)
    finally:
        app.close()
        if not args.keep:
            shutil.rmtree(home, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())