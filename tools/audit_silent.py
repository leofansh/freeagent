"""列出**静默吞错**的地方：``except`` 块里既没有日志、也没有 raise。

用法：``python tools/audit_silent.py``（默认只看 ``src/freeagent/services``）。

这不是 lint，是一份体检表：`except` 里直接 ``return 默认值`` 的地方，
错误就变成了一个看起来正常的结果 —— 本仓「问明天答今天」那一条就是这么
长出来的（`scope` 不认识就当成 `today`，回执读起来完全正常）。

判据用 ast，不用正则：正则分不清「块里有一行 log」和「块里有一行注释写了
log」。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "src" / "freeagent"

#: 记日志的调用名。``log.exception`` 也算。
_LOG_ATTRS = {"debug", "info", "warning", "error", "exception", "critical"}


def _speaks(body: list[ast.stmt]) -> bool:
    """这个 ``except`` 块**把话说出来了**吗？

    算说出来了的三种：
    * ``raise`` —— 交给上层；
    * 有 ``log.xxx(...)``；
    * 返回的是一个**造出来的答复**（``return ChatReply(...)`` / ``return "…"``）——
      那已经是在跟用户说话，不是静默。

    **不算**：``return None``、``continue``、``pass``、把默认值赋给变量然后
    一切照旧 —— 错误的痕迹到这里就断了，症状要等用户下次发现。
    """
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _LOG_ATTRS:
                return True
    for stmt in body:
        if isinstance(stmt, ast.Return) and stmt.value is not None:
            # ``return None`` 是静默；``return ChatReply(...)`` 不是。
            value = stmt.value
            if isinstance(value, ast.Constant) and value.value is None:
                continue
            return True
    return False


def _suppresses(node: ast.With) -> bool:
    """``with contextlib.suppress(...)`` / ``with suppress(...)`` 吗。"""
    for item in node.items:
        expr = item.context_expr
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            if expr.func.attr == "suppress":
                return True
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            if expr.func.id == "suppress":
                return True
    return False


def audit(path: Path) -> list[tuple[int, str, str]]:
    """返回 ``(行号, 形态, 块里做了什么)``。静默 = ``except`` 或 ``suppress``。"""
    # ``utf-8-sig``：本仓有几个文件带 BOM，用 ``utf-8`` 读进来第一个字符是
    # U+FEFF，``ast.parse`` 会报「invalid non-printable character」—— 那是
    # 体检工具自己坏了，不是被体检的代码坏了。
    source = path.read_text(encoding="utf-8-sig")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:      # 语法错了要报，不要跳过
        raise SystemExit(f"{path}: 语法错误，第 {exc.lineno} 行：{exc.msg}") from exc
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        # ``with contextlib.suppress(...)`` 吞得更彻底（连异常名字都不给），
        # 一并计入（V1.395）。
        if isinstance(node, ast.With) and _suppresses(node) and not _speaks(node.body):
            found.append((node.lineno, "contextlib.suppress", "吞掉"))
            continue
        if not isinstance(node, ast.ExceptHandler):
            continue
        if _speaks(node.body):
            continue
        kinds = []
        for stmt in node.body:
            if isinstance(stmt, ast.Return):
                kinds.append("return")
            elif isinstance(stmt, ast.Continue):
                kinds.append("continue")
            elif isinstance(stmt, ast.Pass):
                kinds.append("pass")
            elif isinstance(stmt, ast.Assign):
                kinds.append("赋值")
            else:
                kinds.append(type(stmt).__name__)
        what = node.type
        if isinstance(what, ast.Name):
            name = what.id
        elif isinstance(what, ast.Attribute):
            name = what.attr
        elif isinstance(what, ast.Tuple):
            name = "|".join(
                (e.id if isinstance(e, ast.Name) else getattr(e, "attr", "?"))
                for e in what.elts
            )
        else:
            name = "?"
        found.append((node.lineno, name, "/".join(kinds)))
    return found


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else ROOT
    files = sorted(target.rglob("*.py")) if target.is_dir() else [target]
    total = 0
    for path in files:
        hits = audit(path)
        if not hits:
            continue
        total += len(hits)
        print(f"\n{path.relative_to(ROOT.parent.parent)}")
        for line, name, kinds in hits:
            print(f"  {line:>5}  except {name:<18} → {kinds}")
    print(f"\n共 {total} 处。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
