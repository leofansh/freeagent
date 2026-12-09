"""读文件正文（V1.225 建，V1.226 换成真解析器）。

## 样本怎么来，为什么这么来

- **docx / xlsx 用库自己写**（`_docsamples`）。python-docx / openpyxl 生成的就是
  真实文件，比手搓 zip+XML 可靠得多 —— 手搓样本只能验证「我按自己写的规格，
  读回自己写的那几个字节」，验证不了「用户的文件读得对不对」。V1.225 第一版
  正是这么翻车的：玩具样本全绿，真实中文 PDF 一个字都读不出。
- **PDF 手搓**（`_docsamples.cid_pdf`）。要测的是 Identity-H 字体 +
  `/ToUnicode` CMap 这条真实路径，而造它的工具恰好是第四个库。理由见那边。

装没装 ``[docs]`` extra 决定解析类用例跑不跑；没装就 skip，**不假装绿**。
「没装 extra 时说没说人话」那两条始终跑，因为它们恰恰是没装时的行为。
"""

from _docsamples import (
    _require,
    cid_pdf,
    encrypted_pdf,
    docx_bytes,
    textless_pdf,
    xlsx_bytes,
)
from freeagent.services import doc_text
from freeagent.services.doc_text import extract


def _write(tmp_path, name: str, payload: bytes):
    path = tmp_path / name
    path.write_bytes(payload)
    return path


def _make_docx(tmp_path, name, blocks):
    return _write(tmp_path, name, docx_bytes(blocks))


def _make_xlsx(tmp_path, name, rows, **kwargs):
    return _write(tmp_path, name, xlsx_bytes(rows, **kwargs))


# --------------------------------------------------------------------------- #
# Word
# --------------------------------------------------------------------------- #
class TestDocx:
    def test_paragraphs_in_document_order(self, tmp_path):
        """段落 → 表格 → 段落，读出来必须还是这个顺序。

        ``document.paragraphs`` 和 ``document.tables`` 分开取会丢掉顺序，
        读出来像流水账 —— 所以走 ``iter_inner_content()``。
        """
        path = _make_docx(tmp_path, "a.docx", [
            "季度汇报",
            [["项目", "进度"], ["A", "80%"]],
            "表格之后的一段。",
        ])
        got = extract(path)
        assert got.ok, got.reason
        assert got.kind == "docx"
        assert got.text.split("\n") == [
            "季度汇报", "项目\t进度", "A\t80%", "表格之后的一段。",
        ], got.text

    def test_cell_newlines_stay_on_one_line(self, tmp_path):
        """单元格里的换行压成空格：一行表格必须在一行，否则行列对齐就散了。"""
        path = _make_docx(tmp_path, "b.docx", [[["第一行\n第二行", "x"]]])
        got = extract(path)
        assert got.text == "第一行 第二行\tx", got.text

    def test_broken_file_is_a_reason_not_a_crash(self, tmp_path):
        """扩展名是 .docx 但内容不是 —— 提示要指向「格式不一致」，别让用户猜。"""
        # 这条自己拼字节、不走 ``docx_bytes``，所以得自己去要课代表：
        # 没装 python-docx 时 ``extract`` 只会回「还没装组件」，
        # 那时断言「打不开」是在考缺依赖，不是考解析器。
        _require("docx")
        path = _write(tmp_path, "c.docx", b"PK\x03\x04not really a zip")
        got = extract(path)
        assert not got.ok
        assert "打不开" in got.reason, got.reason
        assert "收下" in got.reason, "原件没丢这件事要说出来"


# --------------------------------------------------------------------------- #
# Excel
# --------------------------------------------------------------------------- #
class TestXlsx:
    def test_sheet_name_and_grid(self, tmp_path):
        path = _make_xlsx(tmp_path, "a.xlsx", [["月份", "金额"], ["一月", 1234.5]],
                          title="销售")
        got = extract(path)
        assert got.ok, got.reason
        assert got.kind == "xlsx"
        assert "# 工作表：销售" in got.text
        assert "月份\t金额" in got.text
        assert "一月\t1234.5" in got.text

    def test_date_is_a_date_not_a_serial(self, tmp_path):
        """V1.225 的实锤缺陷：日期读成 45000。用户看到的是 2023-03-15。"""
        import datetime

        path = _make_xlsx(tmp_path, "b.xlsx",
                          [["签约日"], [datetime.datetime(2023, 3, 15)]],
                          formats={"A2": "yyyy-mm-dd"})
        got = extract(path)
        assert got.ok, got.reason
        assert "2023-03-15" in got.text, got.text
        assert "45000" not in got.text

    def test_percent_is_a_percentage_not_a_fraction(self, tmp_path):
        """同一个缺陷的另一半：0.075 交给模型，它会照着算出一份错的结论。"""
        path = _make_xlsx(tmp_path, "c.xlsx", [["折扣率"], [0.075]],
                          formats={"A2": "0.00%"})
        got = extract(path)
        assert got.ok, got.reason
        assert "7.5%" in got.text, got.text

    def test_full_percent_is_a_hundred(self, tmp_path):
        """一格 ``1`` 配 ``0%`` 格式就是 100%。按原值输出成 ``1`` 会说反话。"""
        path = _make_xlsx(tmp_path, "c2.xlsx", [["完成率"], [1]],
                          formats={"A2": "0%"})
        got = extract(path)
        assert "100%" in got.text, got.text

    def test_big_numbers_keep_their_digits(self, tmp_path):
        """``:g`` 只有 6 位有效数字，会把 1234567.89 变成 1.23457e+06 —— 金额上
        这是错数。用 ``.10g`` 的这条用例钉住它。"""
        path = _make_xlsx(tmp_path, "d.xlsx", [["金额"], [1234567.89]])
        got = extract(path)
        assert "1234567.89" in got.text, got.text

    def test_uncached_formula_stays_empty(self, tmp_path):
        """从没被 Excel 打开保存过的公式格没有缓存值 —— **不许编一个数字**。

        ``data_only=True`` 读的是缓存值；写出去还没被 Excel 打开过的文件里，
        公式格缓存为空。此时宁可那一格空着，也不能把 ``=A2*2`` 当数字算出来。
        """
        path = _make_xlsx(tmp_path, "e.xlsx", [["a", 1], ["b", "=A2*2"]])
        got = extract(path)
        assert got.ok, got.reason
        lines = got.text.split("\n")
        assert lines[1] == "a\t1", got.text
        assert lines[2] == "b", f"公式格该是空的（既不留公式文本，也不造数）：{got.text!r}"

    def test_empty_rows_are_skipped(self, tmp_path):
        path = _make_xlsx(tmp_path, "f.xlsx", [["only"], [None, None]])
        got = extract(path)
        assert got.text.count("\n") == 1, got.text


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
class TestPdf:
    def test_chinese_with_identity_h_and_tounicode(self, tmp_path):
        """**这条是整个 V1.226 的理由**：手写解析在这里一个字都读不出。"""
        # 样本是手搓的（不受 extra 影响），但读它要靠 pypdf —— 缺库时
        # ``extract`` 只会回「还没装组件」，那不是在考这条路径。
        _require("pypdf")
        path = _write(tmp_path, "a.pdf", cid_pdf("季度汇报"))
        got = extract(path)
        assert got.ok, got.reason
        assert got.kind == "pdf"
        assert got.text == "季度汇报", got.text

    def test_no_text_layer_is_said_out_loud(self, tmp_path):
        """有页面、没有文字层 —— 扫描件就该被认成扫描件，不吐一堆空白。"""
        got = extract(_write(tmp_path, "b.pdf", textless_pdf()))
        assert not got.ok
        assert "扫描件" in got.reason, got.reason

    def test_encrypted_pdf_is_refused(self, tmp_path):
        """真加密的 PDF 由 pypdf 自己写，比手搓 /Encrypt 字典可靠。"""
        got = extract(_write(tmp_path, "c.pdf", encrypted_pdf("secret")))
        assert not got.ok
        assert "密码" in got.reason, got.reason

    def test_not_a_pdf_at_all(self, tmp_path):
        _require("pypdf")
        path = _write(tmp_path, "d.pdf", b"just some bytes")
        got = extract(path)
        assert not got.ok
        assert "打不开" in got.reason or "%PDF" in got.reason, got.reason


# --------------------------------------------------------------------------- #
# 装没装 extra —— 这一组**不 skip**，它测的就是没装时的行为
# --------------------------------------------------------------------------- #
class TestWithoutExtra:
    def test_missing_parser_is_said_out_loud(self, tmp_path, monkeypatch):
        """没装 extra 时说「没装」，而不是「这个文件读不出」。

        两者排查方向相反：前者该去 pip install，后者该怀疑文件。搞混了用户
        会反复重发同一个文件。
        """
        monkeypatch.setitem(doc_text._READY, ".pdf", lambda: False)
        got = extract(_write(tmp_path, "a.pdf", b"%PDF-1.7\n"))
        assert not got.ok
        assert "pip install" in got.reason, got.reason
        assert "收下" in got.reason, "原件没丢、装上重发就行 —— 这句要给"

    def test_install_hint_matches_the_extra_name(self):
        """命令写在一处。这个名字一变（pyproject 里改了 extra 名），这条就红。"""
        assert doc_text.install_hint() == 'pip install ".[docs]"'


# --------------------------------------------------------------------------- #
# 纯文本与「读不了」的几种（不需要 extra）
# --------------------------------------------------------------------------- #
class TestPlainAndRefusals:
    def test_utf8_text(self, tmp_path):
        got = extract(_write(tmp_path, "a.md", "# 标题\n正文".encode("utf-8")))
        assert got.ok and "正文" in got.text

    def test_gbk_csv(self, tmp_path):
        got = extract(_write(tmp_path, "b.csv", "月份,金额\n一月,100\n".encode("gb18030")))
        assert got.ok and "一月,100" in got.text

    def test_legacy_doc_says_how_to_fix_it(self, tmp_path):
        got = extract(_write(tmp_path, "c.doc", b"\xd0\xcf\x11\xe0junk"))
        assert not got.ok
        assert ".docx" in got.reason, "认得出老格式就要给出下一步"

    def test_unknown_suffix(self, tmp_path):
        got = extract(_write(tmp_path, "d.zip", b"PK\x03\x04"))
        assert not got.ok and ".zip" in got.reason

    def test_empty_file(self, tmp_path):
        got = extract(_write(tmp_path, "e.txt", b""))
        assert not got.ok and "空" in got.reason

    def test_oversize_is_refused_not_half_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(doc_text, "MAX_BYTES", 10)
        got = extract(_write(tmp_path, "f.txt", b"x" * 11))
        assert not got.ok and "太大" in got.reason

    def test_truncation_is_declared(self, tmp_path):
        got = extract(_write(tmp_path, "g.txt", ("一" * 100).encode("utf-8")),
                      max_chars=10)
        assert got.truncated is True
        assert got.text == "一" * 10


def test_extract_never_raises_on_a_directory(tmp_path):
    """兜底那条不能只写在注释里：传进来一个目录也不能抛。"""
    got = extract(tmp_path)
    assert isinstance(got, doc_text.DocText)
