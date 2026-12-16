"""不许静默吞错（V1.394 立规矩，V1.395 收到零）+ 不许遮蔽异常变量（V1.395）。

用户的原话是「不要任何静默处理，有问题就报错」「不需要任何静默处理，那样
出错也不知道为什么」。这条规矩没法靠口号执行 —— 它要一把尺子和一条不回退
的门槛：

* **尺子一**：`tools/audit_silent.py`（ast，不看注释、不看正则）。``except``
  块里既没有 ``raise``、也没有 ``log.xxx(...)``、也没有**造出一个答复返回**
  —— 就算静默。``contextlib.suppress(...)`` 也算（它是一个不会说话的 try）。
* **尺子二**：`tools/audit_handler_shadow.py`。Python 3 在 ``except X as exc``
  结束时隐式 ``del exc``；外层 handler 里再嵌一个同名 handler，外层后面那句
  ``exc.code`` 就抛 ``NameError`` —— 而 traceback 首行显示的是最初那个错，
  真正的原因（我们自己的兜底写崩了）藏在 ``__context__`` 里。这类 bug 由
  「批量给 except 补日志」引入过 5 次，所以要有尺子。

**门槛是零，不是基线**：V1.394 曾留 195 处「传输层不影响那句话」的豁免，
用户第二次重申后被否 —— 「会影响谁」不是我们单方面能判的。基线文件留着，
只作为「这一版是多少」的记录，值必须是 0。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "docs" / "audits" / "silent-errors" / "baseline.json"
SRC = ROOT / "src" / "freeagent"


def _counts() -> dict[str, int]:
    sys.path.insert(0, str(ROOT / "tools"))
    from audit_silent import audit  # noqa: PLC0415 —— 工具模块在 tools/ 下

    counts: dict[str, int] = {}
    for path in sorted(SRC.rglob("*.py")):
        hits = audit(path)
        if hits:
            counts[path.relative_to(SRC).as_posix()] = len(hits)
    return counts


def _shadows() -> list[str]:
    sys.path.insert(0, str(ROOT / "tools"))
    import ast as _ast

    from audit_handler_shadow import scan  # noqa: PLC0415

    found: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8-sig")
        if "except" not in text:
            continue
        found += scan(_ast.parse(text), path.relative_to(SRC).as_posix())
    return found


class TestNothingIsSilent:
    def test_no_except_block_swallows_quietly(self) -> None:
        """全库零处 —— 含传输层。留一处，那一处的错就没人知道。"""
        counts = _counts()
        assert not counts, (
            "这些文件里还有静默的 except（要么 raise，要么 log.xxx，要么把那句话说出去）："
            + repr(counts)
        )

    def test_the_baseline_file_says_zero(self) -> None:
        """基线是「我们接受多少处」的书面承诺，现在必须是 0。"""
        data = json.loads(BASELINE.read_text(encoding="utf-8"))
        assert data["total"] == 0, (
            f"baseline 记的是 {data['total']} 处，规矩是 0 —— 清完了就把基线改成 0，"
            " 不要让它继续替旧账背书"
        )
        assert not data["files"], "基线里还剩具体文件，说明当时没清完"


class TestNoShadowedHandler:
    def test_no_handler_dels_the_outer_exception(self) -> None:
        problems = _shadows()
        assert not problems, "外层 except 的变量被内层同名 handler 提前 del 了：\n" + "\n".join(problems)