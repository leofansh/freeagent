"""测试用的文档样本 —— 由**真正的库自己生成**，不手搓 zip+XML。

## 为什么这条很重要

手搓样本只能验证「我按自己写的规格，读回自己写的那几个字节」。真实文件由
Word / Excel 写出来，形状比手抄的复杂得多（``[Content_Types].xml``、``_rels``、
``styles.xml``、共享字符串表……）。V1.225 的第一版解析器正是**靠手搓样本全绿、
在真实中文 PDF 上一个字都读不出来** —— 当时四个用例全过，因为样本和解析器
出自同一个人、同一个误解。

## 为什么 PDF 还是手搓

要测的真实路径是「Identity-H 字体 + ``/ToUnicode`` CMap」（Word / WPS 导出的
中文 PDF 全是这个形状）。造它需要 PDF 写出库，而 pypdf 的 writer 只会生成
简单字体 —— 那就自己拼，顺带把这段结构当成规格说明。手写 xref 也不是炫技：
样本本身必须合法，读出来的结果才说明问题，不能让库的容错替样本擦屁股。

没装 ``[docs]`` extra 时，这些 helper 会 skip 掉调用它的用例，**不假装绿**。
"""

from __future__ import annotations

import importlib
from io import BytesIO

import pytest


def _require(module_name: str):
    """拿一个 extra 里的模块；没装就跳过这条用例（附上怎么装）。"""
    try:
        return importlib.import_module(module_name)
    except ImportError:  # pragma: no cover - 取决于装没装 extra
        pytest.skip(f'没装 {module_name}（pip install ".[docs]"），跳过需要它的用例')


# --------------------------------------------------------------------------- #
# Word / Excel
# --------------------------------------------------------------------------- #
def docx_bytes(blocks) -> bytes:
    """``blocks`` 里字符串当段落、二维列表当表格 —— 顺序就是文档顺序。"""
    docx = _require("docx")
    document = docx.Document()
    for block in blocks:
        if isinstance(block, list):
            table = document.add_table(rows=len(block), cols=len(block[0]))
            for r, row in enumerate(block):
                for c, value in enumerate(row):
                    table.cell(r, c).text = value
        else:
            document.add_paragraph(block)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def xlsx_bytes(rows, *, title="Sheet1", formats=None) -> bytes:
    """``formats`` 是 ``{"A2": "0.00%"}`` —— 数字格式决定读出来是 7.5% 还是 0.075。"""
    openpyxl = _require("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    for ref, fmt in (formats or {}).items():
        sheet[ref].number_format = fmt
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def _assemble(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(index).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (b"trailer\n<< /Size " + str(len(objects) + 1).encode()
            + b" /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)


def _stream(payload: bytes) -> bytes:
    return b"<< /Length " + str(len(payload)).encode() + b" >>\nstream\n" + payload + b"endstream"


def cid_pdf(text: str) -> bytes:
    """造一份 Identity-H 中文 PDF：内容流里是 2 字节 CID，真值在 ``/ToUnicode``。

    这正是「扫内容流读不出中文」的原因：``<00010002>`` 不带 CMap 就是两个
    无意义的整数，只有 ``/ToUnicode`` 说得清它们对应哪两个汉字。
    """
    order = list(dict.fromkeys(text))
    cid = {ch: i + 1 for i, ch in enumerate(order)}
    hex_text = "".join(f"{cid[ch]:04X}" for ch in text)
    entries = "".join(f"<{cid[ch]:04X}> <{ord(ch):04X}>\n" for ch in order)
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{len(order)} beginbfchar\n{entries}endbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode()
    content = f"BT /F1 24 Tf 72 700 Td <{hex_text}> Tj ET\n".encode()
    return _assemble([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /SimSun /Encoding /Identity-H "
        b"/DescendantFonts [7 0 R] /ToUnicode 5 0 R >>",
        _stream(cmap),
        _stream(content),
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /SimSun "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/FontDescriptor 8 0 R /DW 1000 >>",
        b"<< /Type /FontDescriptor /FontName /SimSun /Flags 4 "
        b"/FontBBox [0 0 1000 1000] /ItalicAngle 0 /Ascent 880 /Descent -120 "
        b"/CapHeight 700 /StemV 80 >>",
    ])


def textless_pdf() -> bytes:
    """真 PDF、有页面、**没有文字层** —— 扫描件的最小替身（pypdf 自己写）。"""
    pypdf = _require("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def encrypted_pdf(password: str = "secret") -> bytes:
    """真加密的 PDF（pypdf 自己写，比手搓 ``/Encrypt`` 字典可靠）。"""
    pypdf = _require("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt(password)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()
