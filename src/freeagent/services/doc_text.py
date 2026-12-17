"""把用户发来的文件读成纯文字 —— 解析器在可选 extra 里（``pip install ".[docs]"``）。

## 为什么不再手写解析

V1.225 的第一版是零依赖手写的（``zipfile`` + ``ElementTree`` + ``zlib``）。
它在自造的玩具样本上能过，在**用户真实会发的文件**上不行，实测三处：

- **中文 PDF 一个字都读不出**。Word / WPS 导出的中文 PDF 用 Identity-H 字体，
  内容是 2 字节 CID，真值在 ``/ToUnicode`` 的 CMap 里 —— 没有 CMap，解出来的
  是 ``\\x00\\x01`` 这类字节，只能判成乱码。
- **xlsx 的日期读成序列号、百分比读成小数**（``45000`` / ``0.075``）。模型会
  照着 0.075 郑重总结出一份**看着对的错答案** —— 比读不出来恶劣得多。
- 于是第一版还得配一个 ``_looks_garbled()`` 去嗅自己造的垃圾。那个函数的
  存在本身就是自证：**不可靠的实现 + 探测器，不如换个实现**。

## 换成了什么，以及为什么这不算破坏「零依赖」

``pypdf`` / ``openpyxl`` / ``python-docx``。本包仍然 ``dependencies = []``，与
``[feishu]`` 同一个模式：核心零依赖，装了 extra 才启用对应能力。没装就
**如实说没装**，而不是假装读过。（``pypdf`` / ``openpyxl`` 是纯 Python；
``python-docx`` 依赖 ``lxml`` —— 主流平台都有现成 wheel，日常装不需要编译器。
这句如实写：把「无编译依赖」说得太满，换台机器装不上时没人知道该怀疑什么。）

## 一条硬纪律：读不出就说读不出

:attr:`DocText.reason` 非空即「我知道自己没读到」。上层必须把它原样告诉
用户 —— 让模型对着一份没读到内容的文件"总结"，它会编，而编出来的东西看着
完全正常（L1：没有症状的失败最贵）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from datetime import date, datetime, time
from pathlib import Path
import logging

log = logging.getLogger(__name__)

try:  # 可选 extra：pip install ".[docs]"
    import openpyxl
except ImportError as exc:  # pragma: no cover - 取决于装没装 extra
    log.warning("【doc_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
    openpyxl = None
try:
    import docx as _docx
except ImportError as exc:  # pragma: no cover
    log.warning("【doc_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
    _docx = None
try:
    from pypdf import PdfReader
except ImportError as exc:  # pragma: no cover
    log.warning("【doc_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
    PdfReader = None
try:
    from pptx import Presentation
except ImportError as exc:  # pragma: no cover
    log.warning("【doc_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
    Presentation = None

__all__ = ["DocText", "extract", "suffix_of", "install_hint", "SUPPORTED_SUFFIXES",
           "MAX_BYTES", "MAX_CHARS"]

#: 单个文件的大小上限。超过就**不读**（不是截断读）—— 半份内容做出的
#: 总结比「读不了」更危险，而用户对「我发了 80MB」有直觉。
MAX_BYTES = 20 * 1024 * 1024

#: 交给模型的字数上限。按中文算约 1.5 万 token，留在 64k 上下文里很安全。
MAX_CHARS = 20_000

#: 当纯文本读的扩展名。CSV 也一样 —— 逗号分隔的行本来就是给人看的形式。
TEXT_SUFFIXES = frozenset(
    {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml"}
)

#: 网页报告 / HTML 文档（V1.509）。用标准库 ``html.parser``，不需要 extra。
HTML_SUFFIXES = frozenset({".html", ".htm"})

#: 能读的扩展名。
SUPPORTED_SUFFIXES = (
    frozenset({".docx", ".xlsx", ".pptx", ".pdf"}) | HTML_SUFFIXES | TEXT_SUFFIXES
)

#: 老式二进制格式：**认得出、读不了、给下一步**。
#: 不列出来也能落到「读不了」那句，但那时候用户不知道该怎么办 ——
#: 「另存为 .docx」这句话只有认得出 .doc 才说得出来。
_LEGACY = {
    ".doc": "这是老式 Word（.doc，二进制格式），读不了。"
            "用 Word/WPS 另存为 .docx 再发，我就能读。",
    ".xls": "这是老式 Excel（.xls，二进制格式），读不了。"
            "另存为 .xlsx 再发，我就能读。",
    ".ppt": "这是老式 PowerPoint（.ppt，二进制格式），读不了。"
            "用 PowerPoint/WPS 另存为 .pptx 再发，我就能读。",
}

#: 装文档组件的命令。**写在一处**：这条话会进用户回复，两处写就会漂。
_INSTALL = 'pip install ".[docs]"'

#: 每种格式「现在到底能不能读」—— 由 import 成功与否决定，不靠猜。
_READY = {
    ".docx": lambda: _docx is not None,
    ".xlsx": lambda: openpyxl is not None,
    ".pptx": lambda: Presentation is not None,
    ".pdf": lambda: PdfReader is not None,
}


@dataclass(frozen=True, slots=True)
class DocText:
    """一次读取的结果。**成功与失败用同一个类型**，让调用方只能二选一地诚实。"""

    #: 识别出的格式（``"docx"`` / ``"xlsx"`` / ``"pdf"`` / ``"text"``；认不出为空串）
    kind: str = ""
    #: 抽出来的正文（已按 :data:`MAX_CHARS` 截断）
    text: str = ""
    #: 是否发生过截断。**必须说出去** —— 静默截断等于让用户以为看到了全文。
    truncated: bool = False
    #: 读不出来的人话原因（空串 = 读到了）
    reason: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.text.strip())

    @property
    def chars(self) -> int:
        return len(self.text)


def install_hint() -> str:
    """装文档组件的命令。给「读不出」的回复用，别让用户去翻文档找。"""
    return _INSTALL


def suffix_of(name: str) -> str:
    """从文件名取小写扩展名（含点）。**取不出就返回空串**，不猜。"""
    return Path(name).suffix.lower()


def extract(path: str | Path, *, max_chars: int = MAX_CHARS) -> DocText:
    """把文件读成文字。**从不抛异常** —— 读不了就返回带 ``reason`` 的结果。

    不抛的理由很实际：调用方是消息处理路径，一次读失败不该让「已收下这条
    文件」也发不出去。文件本身已经落盘了（调用方先下载再读），所以
    「读不了」永远不是「东西丢了」。
    """
    target = Path(path)
    suffix = target.suffix.lower()
    kind = suffix.lstrip(".")

    if suffix in _LEGACY:
        return DocText(kind=kind, reason=_LEGACY[suffix])
    if suffix not in SUPPORTED_SUFFIXES:
        return DocText(
            kind=kind,
            reason=f"这种文件（{suffix or '没有扩展名'}）我读不了："
                   "目前能读 Word(.docx) / Excel(.xlsx) / PowerPoint(.pptx) / "
                   "PDF / HTML / 纯文本。",
        )
    # **没装 extra 就说没装**。让它走到下面去「解析失败」，用户会以为文件
    # 有问题、反复重发 —— 而真正的原因是本机少一个包。
    if suffix in _READY and not _READY[suffix]():
        return DocText(
            kind=kind,
            reason=f"本机还没装文档组件（{_INSTALL}），所以读不了 {kind}。"
                   "装一次就够；原件已经收下了，装上之后重发就能读。",
        )

    try:
        size = target.stat().st_size
    except OSError as exc:
        return DocText(kind=kind, reason=f"读不到这个文件（{exc}）。")
    if size > MAX_BYTES:
        mb = size / (1024 * 1024)
        return DocText(
            kind=kind,
            reason=f"文件太大（{mb:.1f} MB，上限 {MAX_BYTES // (1024 * 1024)} MB），"
                   "我没读。要处理请先拆小一点再发。",
        )
    if size == 0:
        return DocText(kind=kind, reason="这个文件是空的（0 字节）。")

    try:
        if suffix == ".docx":
            text, why = _docx_text(target, max_chars)
        elif suffix == ".xlsx":
            text, why = _xlsx_text(target)
        elif suffix == ".pptx":
            text, why = _pptx_text(target, max_chars)
        elif suffix == ".pdf":
            text, why = _pdf_text(target, max_chars)
        elif suffix in HTML_SUFFIXES:
            text, why = _html_text(target)
        else:
            text, why = _plain_text(target)
    except Exception as exc:  # noqa: BLE001 - 三个库的异常种类太多，边界统一兜住
        # 不吞进日志就走：调用方拿到的 reason 会原样进回复，
        # 而「文件坏了」和「我们没实现」是两条完全不同的排查方向。
        return DocText(
            kind=kind,
            reason=f"这个 {kind} 打不开（{type(exc).__name__}: {str(exc)[:80]}）。"
                   "原件已经收下了 —— 多半是文件损坏，或者扩展名和实际格式"
                   "不一致（比如 .doc 改成了 .docx）。",
        )

    if why:
        return DocText(kind=kind, reason=why)
    kept, truncated = _clip(text, max_chars)
    if not kept.strip():
        return DocText(kind=kind, reason="这个文件里没找到文字（可能是空文档）。")
    return DocText(kind=kind, text=kept, truncated=truncated)


def _clip(text: str, limit: int) -> tuple[str, bool]:
    # 先按行收敛（把连续空行压成一个）：PDF 抽出来的空行能占一半体积，
    # 而它们对理解内容毫无贡献 —— 截断预算要花在字上。
    compact = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(compact) <= limit:
        return compact, False
    return compact[:limit], True


# --------------------------------------------------------------------------- #
# Word（.docx）
# --------------------------------------------------------------------------- #
def _docx_text(path: Path, max_chars: int) -> tuple[str, str]:
    document = _docx.Document(str(path))
    lines: list[str] = []
    budget = 0
    for item in _docx_blocks(document):
        if isinstance(item, _docx.table.Table):
            for row in item.rows:
                cells = [_flat(cell.text) for cell in row.cells]
                while cells and not cells[-1]:  # 掐掉行尾的空格
                    cells.pop()
                if any(cells):
                    line = "\t".join(cells)
                    lines.append(line)
                    budget += len(line)
        else:
            text = _flat(item.text)
            if text:
                lines.append(text)
                budget += len(text)
        if budget > max_chars:  # 长文档不必读完再截：读到够用就停
            break
    return "\n".join(lines), ""


def _docx_blocks(document):
    """按**文档顺序**吐段落和表格。

    ``document.paragraphs`` 只给段落、``document.tables`` 只给表格 —— 分开取
    会丢掉「表格插在第二段之后」这个顺序，读出来像流水账。python-docx 1.1
    起有 ``iter_inner_content()``；老版本退化成「段落在前、表格在后」，
    顺序不准但至少读得到。
    """
    if hasattr(document, "iter_inner_content"):
        return document.iter_inner_content()
    return [*document.paragraphs, *document.tables]  # pragma: no cover - 老版本兜底


def _flat(text: str) -> str:
    """单元格里的换行压成空格：一行表格必须在一行，否则行列对齐就散了。"""
    return " ".join((text or "").split())


# --------------------------------------------------------------------------- #
# Excel（.xlsx）
# --------------------------------------------------------------------------- #
def _xlsx_text(path: Path) -> tuple[str, str]:
    # data_only=True 取**缓存值**（用户在 Excel 里看到的数字），而不是公式文本。
    # 代价：从没被 Excel 打开保存过的文件，公式格没有缓存值 —— 那格就是空的，
    # 不编一个数字出来（§5.1 的原话）。
    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        parts: list[str] = []
        for sheet in book.worksheets:
            rows: list[str] = []
            for row in sheet.iter_rows():
                cells = [_xlsx_cell(cell) for cell in row]
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    rows.append("\t".join(cells))
            if rows:
                parts.append(f"# 工作表：{sheet.title}\n" + "\n".join(rows))
        return "\n\n".join(parts), ""
    finally:
        book.close()


def _xlsx_cell(cell) -> str:
    """一格一格转成人看的文字。**数字格式要还原** —— 这是 best practice 的一半。

    45000 是 2023-03-15，0.075 是 7.5%：交给模型之前就得是它该有的样子，
    否则模型会照着 0.075 算出一份看着对的错结论。
    """
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool):  # bool 是 int 的子类，必须排在前面
        return "TRUE" if value else "FALSE"
    fmt = _number_format(cell)
    if isinstance(value, (datetime, date)):
        if isinstance(value, datetime) and value.time() != time(0, 0):
            return value.strftime("%Y-%m-%d %H:%M")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (int, float)):
        if "%" in fmt:
            # ``.6g`` 同时办两件事：把 0.075 变成 7.5，并且抹掉浮点毛刺
            # （``0.075 * 100`` 是 7.500000000000001）；整数也要乘 ——
            # 一格 ``1`` 配 ``0%`` 格式就是 100%，按原值输出就错了。
            return f"{value * 100:.6g}%"
        # ``.10g`` 而不是 ``:g``：后者只有 6 位有效数字，会把 1234567.89
        # 变成 1.23457e+06 —— 金额上这是错数。
        return f"{value:.10g}"
    return _flat(str(value))


def _number_format(cell) -> str:
    # 只读模式下个别老版本没有 number_format；读不到就当没有格式，
    # 退化成原值 —— 比为了格式把整张表读挂了好。
    try:
        return cell.number_format or ""
    except Exception:  # noqa: BLE001
        return ""


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def _pdf_text(path: Path, max_chars: int) -> tuple[str, str]:
    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        # 「只限制打印」的空口令 PDF 很常见，先试这条便宜路；
        # 真要密码的就回原因 —— 猜密码不是这个模块的事。
        try:
            opened = bool(reader.decrypt(""))
        except Exception as exc:  # noqa: BLE001
            log.warning("【_pdf_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            opened = False
        if not opened:
            return "", "这个 PDF 加了密，读不出文字。去掉密码再发一次。"

    chunks: list[str] = []
    chars = 0
    for page in reader.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - 单页坏不该让整份读不出
            log.warning("【_pdf_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            continue
        if text.strip():
            chunks.append(text)
            chars += len(text)
        if chars > max_chars:
            # 读到够用就停：500 页的 PDF 没必要全解析完再截断。
            break
    text = "\n\n".join(chunks).strip()
    if not text:
        return "", ("这个 PDF 读不出文字 —— 多半是扫描件（图片型 PDF，里面没有"
                    "文字层）。要读它得先 OCR 转一遍。")
    return text, ""


# --------------------------------------------------------------------------- #
# PowerPoint（.pptx，V1.509）
# --------------------------------------------------------------------------- #
def _pptx_text(path: Path, max_chars: int) -> tuple[str, str]:
    """按幻灯片顺序读文字与表格。图片里的字读不出 —— 没找到文字就直说。"""
    presentation = Presentation(str(path))
    blocks: list[str] = []
    budget = 0
    for index, slide in enumerate(presentation.slides, 1):
        parts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [_flat(cell.text) for cell in row.cells]
                    while cells and not cells[-1]:
                        cells.pop()
                    if any(cells):
                        parts.append("\t".join(cells))
                continue
            if getattr(shape, "has_text_frame", False):
                text = _flat(shape.text)
                if text:
                    parts.append(text)
        if not parts:
            continue
        block = f"# 幻灯片 {index}\n" + "\n".join(parts)
        blocks.append(block)
        budget += len(block)
        if budget > max_chars:  # 读到够用就停
            break
    text = "\n\n".join(blocks)
    if not text.strip():
        return "", "这个 PPT 里没找到文字（可能全是图片）。"
    return text, ""


# --------------------------------------------------------------------------- #
# HTML（.html / .htm，V1.509）—— 标准库，零依赖
# --------------------------------------------------------------------------- #
class _HtmlText(HTMLParser):
    """把 HTML 拆成人看的行：跳过脚本/样式，块级元素换行、表格单元格用制表符。"""

    _SKIP = frozenset({"script", "style", "noscript"})
    _BLOCK = frozenset({
        "p", "div", "section", "article", "header", "footer", "li", "tr",
        "h1", "h2", "h3", "h4", "h5", "h6", "title", "blockquote", "pre",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._cell = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag in self._BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self._cell = True
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip:
            self._skip -= 1
            return
        if self._skip:
            return
        if tag in self._BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self._cell = False

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._cell:
            self.parts.append(_flat(data))
        else:
            self.parts.append(data)

    def text(self) -> str:
        lines: list[str] = []
        for line in "".join(self.parts).splitlines():
            # 只收拢空格、保留制表符：表格一行的列分隔就靠它。
            cleaned = re.sub(r"[ \u3000]+", " ", line).strip(" \u3000\r\t")
            if cleaned:
                lines.append(cleaned)
        return "\n".join(lines)


def _html_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            body = raw.decode(encoding)
            break
        except UnicodeDecodeError as exc:
            log.info("HTML 按 %s 解码失败，换下一种：%s", encoding, exc)
            continue
    else:  # pragma: no cover - 上面 utf-8 带 replace 总能返回
        body = raw.decode("utf-8", "replace")
    parser = _HtmlText()
    parser.feed(body)
    parser.close()
    return parser.text(), ""


# --------------------------------------------------------------------------- #
# 纯文本（含 CSV / Markdown）
# --------------------------------------------------------------------------- #
def _plain_text(path: Path) -> tuple[str, str]:
    """按「UTF-8 优先、GB18030 兜底」解码。

    GB18030 是故意的：这一层是中文个人助手，Windows 上导出的 CSV 十有八九
    是 GBK 系；而 GB18030 是它的超集，解不出来才退到「替换坏字节」——
    那一步会留下 ``�``，用户一眼能看出哪里坏了。
    """
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding), ""
        except UnicodeDecodeError as exc:
            log.warning("【_plain_text】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            continue
    return raw.decode("utf-8", "replace"), ""
