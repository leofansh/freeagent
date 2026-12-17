"""办公文件写出（V1.510）：Markdown 内容 → HTML / Word / Excel。

**模型只负责「写什么」，文件由这里确定性生成**。HTML 只用标准库；Word / Excel
走可选 extra（``python-docx`` / ``openpyxl``），没装就如实说没装 + 安装命令，
不静默降级。生成后会重新打开校验一次；失败如实报错，不假装写成了。
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from . import doc_text

__all__ = [
    "WRITABLE_SUFFIXES",
    "write_file",
    "render_html",
    "parse_blocks",
    "write_html",
    "write_docx",
    "write_xlsx",
]

WRITABLE_SUFFIXES = frozenset({".html", ".htm", ".docx", ".xlsx"})

_INSTALL = doc_text.install_hint()

_ORDERED_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def parse_blocks(markdown: str) -> list[tuple[str, object]]:
    """把模型写的 Markdown 拆成块：heading / paragraph / bullet / ordered / table。"""
    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    blocks: list[tuple[str, object]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            rows = [_cells(stripped)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            blocks.append(("table", rows))
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            blocks.append(("heading", (len(heading.group(1)), heading.group(2).strip())))
            i += 1
            continue
        bullet = _BULLET_RE.match(line)
        if bullet:
            blocks.append(("bullet", bullet.group(1).strip()))
            i += 1
            continue
        ordered = _ORDERED_RE.match(line)
        if ordered:
            blocks.append(("ordered", ordered.group(1).strip()))
            i += 1
            continue
        blocks.append(("paragraph", stripped))
        i += 1
    return blocks


def _inline_html(text: str) -> str:
    escaped = html.escape(text)
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)


def _plain(text: str) -> str:
    return text.replace("**", "").strip()


def render_html(title: str, markdown: str) -> str:
    """生成单文件、内联样式、可打印的 HTML 报告（标准库，零依赖）。"""
    parts: list[str] = []
    open_list: str | None = None
    for kind, value in parse_blocks(markdown):
        if open_list is not None and kind != open_list:
            parts.append(f"</{open_list}>")
            open_list = None
        if kind == "heading":
            level, text = value
            parts.append(f"<h{level}>{_inline_html(text)}</h{level}>")
        elif kind in ("bullet", "ordered"):
            tag = "ul" if kind == "bullet" else "ol"
            if open_list != tag:
                if open_list is not None:
                    parts.append(f"</{open_list}>")
                parts.append(f"<{tag}>")
                open_list = tag
            parts.append(f"<li>{_inline_html(value)}</li>")
        elif kind == "table":
            rows = value
            parts.append("<table>")
            if rows:
                parts.append("<thead><tr>" + "".join(
                    f"<th>{_inline_html(c)}</th>" for c in rows[0]) + "</tr></thead>")
            parts.append("<tbody>")
            for row in rows[1:]:
                parts.append("<tr>" + "".join(
                    f"<td>{_inline_html(c)}</td>" for c in row) + "</tr>")
            parts.append("</tbody></table>")
        else:
            parts.append(f"<p>{_inline_html(str(value))}</p>")
    if open_list is not None:
        parts.append(f"</{open_list}>")
    body = "\n".join(parts) or "<p></p>"
    safe_title = html.escape(title or "报告")
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{safe_title}</title>\n"
        "<style>\n"
        "body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
        "max-width:860px;margin:40px auto;padding:0 24px;color:#1f2328;line-height:1.7;}\n"
        "h1,h2,h3{line-height:1.3;margin:1.4em 0 .6em;}\n"
        "table{border-collapse:collapse;width:100%;margin:1em 0;}\n"
        "th,td{border:1px solid #d0d7de;padding:8px 10px;text-align:left;}\n"
        "th{background:#f3f5f7;}\n"
        "ul,ol{padding-left:1.6em;}\n"
        "@media print{body{margin:0;max-width:none;}}\n"
        "</style>\n</head>\n<body>\n"
        f"{body}\n</body>\n</html>\n"
    )


def _prepare(path: str | Path) -> Path:
    target = Path(path)
    if target.suffix.lower() not in WRITABLE_SUFFIXES:
        raise ValueError(
            f"写不出这种文件（{target.suffix or '没有扩展名'}）："
            "目前能写 Word(.docx) / Excel(.xlsx) / HTML(.html)。"
        )
    if target.exists():
        raise ValueError(f"目标文件已存在，我不覆盖它：{target}。换一个文件名再试。")
    parent = target.parent
    if not parent.exists():
        raise ValueError(f"目标目录不存在：{parent}。先建好目录，或换一个路径。")
    return target


def _write_text(target: Path, text: str) -> None:
    with target.open("x", encoding="utf-8") as handle:
        handle.write(text)


def write_html(path: str | Path, title: str, markdown: str) -> str:
    target = _prepare(path)
    _write_text(target, render_html(title, markdown))
    content = target.read_text(encoding="utf-8")
    if "<body>" not in content or len(content) < 40:
        target.unlink(missing_ok=True)
        raise RuntimeError("HTML 写出来了但校验没通过（没有正文）。")
    return f"HTML 报告（{target.stat().st_size} 字节）"


def write_docx(path: str | Path, title: str, markdown: str) -> str:
    target = _prepare(path)
    if doc_text._docx is None:
        raise ValueError(
            f"本机还没装文档组件（{_INSTALL}），写不了 Word。"
            "装一次就够，装完再让我写。"
        )
    docx = doc_text._docx
    document = docx.Document()
    if title:
        document.add_heading(title, level=0)
    for kind, value in parse_blocks(markdown):
        if kind == "heading":
            level, text = value
            document.add_heading(_plain(text), level=min(level, 3))
        elif kind == "bullet":
            document.add_paragraph(_plain(value), style="List Bullet")
        elif kind == "ordered":
            document.add_paragraph(_plain(value), style="List Number")
        elif kind == "table":
            rows = value
            cols = max((len(r) for r in rows), default=0)
            if cols:
                table = document.add_table(rows=len(rows), cols=cols)
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, cell in enumerate(row):
                        table.cell(r, c).text = _plain(cell)
        else:
            document.add_paragraph(_plain(str(value)))
    try:
        document.save(str(target))
    except Exception:
        target.unlink(missing_ok=True)
        raise
    reopened = docx.Document(str(target))
    paragraphs = len(reopened.paragraphs)
    tables = len(reopened.tables)
    if paragraphs == 0 and tables == 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("Word 写出来了但重新打开是空的。")
    return f"Word 文档（{paragraphs} 段、{tables} 张表）"


def _xlsx_value(cell: str):
    """纯数字写成数值（Excel 里能直接求和），其余保持文字。"""
    text = _plain(cell)
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def write_xlsx(path: str | Path, title: str, markdown: str) -> str:
    target = _prepare(path)
    openpyxl = doc_text.openpyxl
    if openpyxl is None:
        raise ValueError(
            f"本机还没装文档组件（{_INSTALL}），写不了 Excel。"
            "装一次就够，装完再让我写。"
        )
    tables = [value for kind, value in parse_blocks(markdown) if kind == "table"]
    if not tables:
        # 没写 Markdown 表格也认：逐行「逗号/制表符分隔」的纯文本可当一张表。
        rows: list[list[str]] = []
        for line in markdown.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("-"):
                continue
            cells = [c.strip() for c in re.split(r"\t|,|，", stripped)]
            if len(cells) < 2:
                rows = []
                break
            rows.append(cells)
        if len(rows) >= 2:
            tables = [rows]
    if not tables:
        raise ValueError(
            "Excel 需要表格内容，但这份内容里没有 Markdown 表格"
            "（表头 | 列1 | 列2 | 加一行 --- 分隔），也不是逐行逗号/制表符分隔的数据。"
        )
    book = openpyxl.Workbook()
    book.remove(book.active)
    for index, rows in enumerate(tables, 1):
        name = (title or "表格")[:28] + (f"_{index}" if len(tables) > 1 else "")
        sheet = book.create_sheet(title=name[:31])
        for row in rows:
            sheet.append([_xlsx_value(cell) for cell in row])
        for cell in sheet[1]:
            cell.font = openpyxl.styles.Font(bold=True)
        # 列宽按内容粗估，打开时不至于全被截断
        for col in sheet.columns:
            width = max((len(str(c.value or "")) for c in col), default=8)
            sheet.column_dimensions[col[0].column_letter].width = min(max(width * 2 + 2, 10), 60)
    try:
        book.save(str(target))
    except Exception:
        target.unlink(missing_ok=True)
        raise
    reopened = openpyxl.load_workbook(str(target), read_only=True)
    try:
        rows = sum(sheet.max_row for sheet in reopened.worksheets)
        sheets = len(reopened.worksheets)
    finally:
        reopened.close()
    if rows == 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("Excel 写出来了但重新打开是空的。")
    return f"Excel 表格（{sheets} 张表、{rows} 行）"


def write_file(path: str | Path, title: str, markdown: str) -> str:
    """按后缀写文件并返回一句人话结果；失败一律抛异常（带人话原因）。"""
    suffix = Path(path).suffix.lower()
    if suffix in (".html", ".htm"):
        return write_html(path, title, markdown)
    if suffix == ".docx":
        return write_docx(path, title, markdown)
    if suffix == ".xlsx":
        return write_xlsx(path, title, markdown)
    raise ValueError(
        f"写不出这种文件（{suffix or '没有扩展名'}）："
        "目前能写 Word(.docx) / Excel(.xlsx) / HTML(.html)。"
    )