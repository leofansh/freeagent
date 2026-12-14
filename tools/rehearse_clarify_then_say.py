"""一次性真机演练：点「记一件事」之后那句还想不想再问一遍。

不入库、不进测试；只用来判断 2.5 那条缺口（「二次歧义只靠再问一次兜」）
在 V1.332 之后还成不成立 —— 上下文已经带上了上一轮的「好。把这件事说一句」。
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from freeagent.app import build_app  # noqa: E402
from freeagent.config import Config  # noqa: E402
from freeagent.services.llm import build_provider  # noqa: E402

llm = build_provider(Config())

tmp = pathlib.Path(tempfile.mkdtemp(prefix="rehearse-"))
app = build_app(tmp / "agent.db", llm=llm)
try:
    for line in (
        "嗯，那个报价的事儿",
        "记一件事",
        "周五前给张总报价",
        "那个东西",
        "记一件事",
        "把上季度客户名单整理一版",
    ):
        reply = app.chat.respond(line)
        kind = getattr(reply.kind, "value", reply.kind)
        print(f"  说：{line}\n  回（{kind}）：{reply.text}\n  条目：{len(reply.items)}\n")
finally:
    app.close()