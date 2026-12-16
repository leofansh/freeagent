"""查「except 同名变量被内层 del 掉」这一类 bug。

Python 3 在 ``except X as exc:`` 结束时执行隐式 ``del exc``。若同一个函数里
外层 handler 绑了 ``exc``、里面又嵌了一个也绑 ``exc`` 的 handler，那么内层结束
时那个名字就没了 —— 外层 handler 后续再写 ``exc.code`` 会抛 ``NameError``，
而原始异常还会挂在 ``__context__`` 上，日志里看到的是「最初那个错」，
真正的原因（我们自己在自己的兜底里写崩了）看不见。

用法：``python tools/audit_handler_shadow.py [--write]``，默认只报告。
"""
from __future__ import annotations

import argparse
import ast
import logging
import pathlib

log = logging.getLogger("audit_handler_shadow")

ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / "freeagent"


def _loads(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)
        for n in ast.walk(node)
    )


def _nested_binders(node: ast.AST) -> list[ast.ExceptHandler]:
    """``node`` 里嵌着的 handler（不含 node 自己，不进函数体）。"""
    found: list[ast.ExceptHandler] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(cur, ast.ExceptHandler):
            found.append(cur)
        stack.extend(ast.iter_child_nodes(cur))
    return found


def scan(tree: ast.AST, path: str) -> list[str]:
    problems: list[str] = []
    for handler in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]:
        name = handler.name
        if not name:
            continue
        inner = [h for h in _nested_binders(handler) if h.name == name]
        if not inner:
            continue
        # 内层 handler 之后，外层 handler 自己还有语句用这个名字吗
        first_inner_line = min(h.lineno for h in inner)
        for stmt in handler.body:
            if stmt.lineno <= first_inner_line:
                continue
            if _loads(stmt, name):
                problems.append(
                    f"{path}:{stmt.lineno}: 「except ... as {name}」被内层同名 handler "
                    f"（第 {first_inner_line} 行起）提前 del，这里读 {name} 会 NameError"
                )
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="预留：本工具只报告，不改文件")
    ap.parse_args()
    total = 0
    for file in sorted(ROOT.rglob("*.py")):
        src = file.read_text(encoding="utf-8-sig")
        if "except" not in src:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            log.error("%s 语法错：%s", file, exc)
            raise SystemExit(1) from exc
        rel = file.relative_to(ROOT.parent.parent).as_posix()
        for line in scan(tree, rel):
            print(line)
            total += 1
    print(f"共 {total} 处。")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raise SystemExit(main())