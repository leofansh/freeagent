"""把 src/ 里所有静默 ``except`` 补成「有痕迹」（V1.395）。

用户的规矩：**不需要任何静默处理，那样出错也不知道为什么**。上一版留了
195 处「传输层所以留着」——那条界限是我的判决，不是他的要求，撤掉。

做法（按行插，不用 ``ast.unparse`` —— 那会把整个文件重排，diff 不可审）：

1. 每个静默 handler 的 body 第一行之前插一行 ``log.warning(...)``；
2. handler 没有 ``as exc`` 就补上（日志里要能打出异常类型与消息）；
3. 模块没有 ``log`` 就补 ``import logging`` 与 ``log = logging.getLogger(__name__)``。

消息里带**函数名**：光有「出错了」三个字，等于换一种方式的静默。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "src" / "freeagent"
_LOG_ATTRS = {"debug", "info", "warning", "error", "exception", "critical"}


def _speaks(body: list[ast.stmt]) -> bool:
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _LOG_ATTRS:
                return True
    for stmt in body:
        if isinstance(stmt, ast.Return) and stmt.value is not None:
            value = stmt.value
            if isinstance(value, ast.Constant) and value.value is None:
                continue
            return True
    return False


def _func_names(tree: ast.AST) -> dict[int, str]:
    """``节点 id → 最近的函数名``（日志里要说得清是哪一段出的事）。"""
    names: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                names.setdefault(id(child), node.name)
    return names


def main(argv: list[str]) -> int:
    dry = "--write" not in argv
    touched = 0
    total = 0
    for path in sorted(ROOT.rglob("*.py")):
        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig")
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            print(f"!! {path}: 语法错误 {exc}")
            return 1
        names = _func_names(tree)
        handlers = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ExceptHandler) and not _speaks(node.body)
        ]
        if not handlers:
            continue
        lines = text.splitlines(keepends=True)
        inserts: list[tuple[int, str]] = []      # (在第几行之前插入, 内容)
        patches: list[tuple[int, str, str]] = []  # (行号, 旧, 新) —— 补 as exc
        for node in handlers:
            first = node.body[0]
            indent = " " * first.col_offset
            where = names.get(id(node), path.stem)
            if node.name:
                exc_expr = node.name
            else:
                exc_expr = "exc"
                old = lines[node.lineno - 1].rstrip("\n")
                # 行尾可能带 ``# noqa`` / 注释：只在**冒号**处补 ``as exc``。
                head, sep, tail = old.partition(":")
                if not sep or "#" not in tail and tail.strip():
                    print(f"!! {path}:{node.lineno} 长这样，不敢改：{old}")
                    return 1
                patches.append((node.lineno - 1, old, head + " as exc:" + tail))
            inserts.append(
                (
                    node.body[0].lineno - 1,
                    f'{indent}log.warning("【{where}】出错了（%s）：%s", '
                    f"type({exc_expr}).__name__, {exc_expr}, exc_info=True)\n",
                )
            )
        for line_no, old, new in patches:
            lines[line_no] = new + "\n"
        for line_no, content in sorted(inserts, reverse=True):
            lines.insert(line_no, content)
        text = "".join(lines)
        if "log = logging.getLogger" not in text:
            text = _add_logger(text, path)
            if text is None:
                return 1
        if not dry:
            path.write_bytes(text.encode("utf-8") + (b"\xef\xbb\xbf" if bom else b""))
        touched += 1
        total += len(handlers)
        print(f"{path.relative_to(ROOT)}: {len(handlers)} 处")
    print(f"\n{'（dry-run，未写盘）' if dry else ''} 文件 {touched}，处 {total}")
    return 0


def _add_logger(text: str, path: Path) -> str | None:
    """补 ``import logging`` + ``log = ...``。插在最后一条 import 之后。"""
    tree = ast.parse(text)
    last = 0
    has_logging = False
    for node in tree.body:
        if isinstance(node, ast.Import):
            last = max(last, node.end_lineno or node.lineno)
            if any(alias.name == "logging" for alias in node.names):
                has_logging = True
        elif isinstance(node, ast.ImportFrom):
            last = max(last, node.end_lineno or node.lineno)
            if node.module == "__future__":
                continue
    lines = text.splitlines(keepends=True)
    if last == 0:
        print(f"!! {path}: 没有 import 行，不知道往哪儿插")
        return None
    payload = ""
    if not has_logging:
        payload += "import logging\n"
    payload += "\nlog = logging.getLogger(__name__)\n"
    lines.insert(last, payload)
    return "".join(lines)


if __name__ == "__main__":
    sys.exit(main(sys.argv))