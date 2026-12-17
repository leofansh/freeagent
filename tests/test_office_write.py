# -*- coding: utf-8 -*-
"""写办公文件（V1.510）：HTML / Word / Excel 生成 + 对话触发 + 不覆盖/如实报错。"""

from __future__ import annotations

from datetime import datetime

import pytest

from freeagent.app import build_app
from freeagent.services import doc_text, office_write
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock

MD = """# 季度汇报

## 进展
- 华东区完成 **80%**
- 客户 A 已签约

| 项目 | 金额 |
| --- | --- |
| 华东 | 1200 |
| 华南 | 800 |

结尾一段。
"""


class _DraftLLM:
    def __init__(self, answer=MD, exc=None):
        self.answer = answer
        self.exc = exc
        self.calls: list[dict] = []

    def draft_document(self, *, instruction: str, material: str = "", fmt: str = "docx"):
        self.calls.append({"instruction": instruction, "material": material, "fmt": fmt})
        if self.exc is not None:
            raise self.exc
        return self.answer


def _app(tmp_path, llm=None):
    app = build_app(tmp_path / "d.db", clock=FrozenClock(datetime(2026, 12, 18, 9, 0)))
    app.chat._llm = llm
    return app


class TestHtmlWrite:
    def test_render_html_escapes_content(self):
        out = office_write.render_html("标题<b>", "正文 <script>alert(1)</script>")
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
        assert "<script>alert(1)" not in out
        assert "标题&lt;b&gt;" in out
        assert "@media print" in out

    def test_render_blocks(self):
        out = office_write.render_html("报告", MD)
        assert "<h1>季度汇报</h1>" in out
        assert "<h2>进展</h2>" in out
        assert "<li>华东区完成 <strong>80%</strong></li>" in out
        assert "<th>项目</th><th>金额</th>" in out
        assert "<td>华东</td><td>1200</td>" in out
        assert "<p>结尾一段。</p>" in out


class TestDocxWrite:
    def test_write_and_reopen(self, tmp_path):
        pytest.importorskip("docx")
        path = tmp_path / "汇报.docx"
        desc = office_write.write_docx(path, "季度汇报", MD)
        assert path.exists() and "Word" in desc
        import docx

        doc = docx.Document(str(path))
        texts = [p.text for p in doc.paragraphs]
        assert "季度汇报" in texts
        assert "进展" in texts
        assert "华东区完成 80%" in texts
        assert len(doc.tables) == 1
        assert doc.tables[0].cell(1, 0).text == "华东"

    def test_missing_component_is_honest(self, tmp_path, monkeypatch):
        monkeypatch.setattr(doc_text, "_docx", None)
        with pytest.raises(ValueError, match="还没装文档组件"):
            office_write.write_docx(tmp_path / "a.docx", "标题", MD)
        assert not (tmp_path / "a.docx").exists()


class TestXlsxWrite:
    def test_table_and_reopen(self, tmp_path):
        pytest.importorskip("openpyxl")
        path = tmp_path / "汇报.xlsx"
        desc = office_write.write_xlsx(path, "季度汇报", MD)
        assert path.exists() and "Excel" in desc
        import openpyxl

        book = openpyxl.load_workbook(str(path))
        sheet = book.active
        assert sheet["A1"].value == "项目"
        assert sheet["A2"].value == "华东"
        assert sheet["B3"].value == 800
        assert sheet["A1"].font.bold

    def test_csv_lines_fallback(self, tmp_path):
        pytest.importorskip("openpyxl")
        path = tmp_path / "名单.xlsx"
        office_write.write_xlsx(path, "名单", "姓名,金额\n张三,100\n李四,200")
        import openpyxl

        book = openpyxl.load_workbook(str(path))
        assert book.active["A1"].value == "姓名"
        assert book.active["B2"].value == 100

    def test_no_table_no_data_raises(self, tmp_path):
        pytest.importorskip("openpyxl")
        with pytest.raises(ValueError, match="需要表格内容"):
            office_write.write_xlsx(tmp_path / "a.xlsx", "标题", "只有一段话\n第二段话")


class TestSafety:
    def test_never_overwrite_existing(self, tmp_path):
        path = tmp_path / "已有.html"
        path.write_text("原文件", encoding="utf-8")
        with pytest.raises(ValueError, match="已存在"):
            office_write.write_html(path, "标题", "正文")
        assert path.read_text(encoding="utf-8") == "原文件"

    def test_missing_parent_is_reported(self, tmp_path):
        with pytest.raises(ValueError, match="目录不存在"):
            office_write.write_html(tmp_path / "没有的目录" / "a.html", "标题", "正文")

    def test_unsupported_suffix(self, tmp_path):
        with pytest.raises(ValueError, match="写不出"):
            office_write.write_file(tmp_path / "a.pdf", "标题", "正文")


class TestChatWrite:
    def test_inline_material_to_html(self, tmp_path):
        path = tmp_path / "周报.html"
        app = _app(tmp_path, _DraftLLM())
        reply = app.chat.respond(f"把下面内容整理成 HTML 保存到 {path} 内容：# 本周\n- 完成 A")
        assert reply.kind is ChatReplyKind.ANSWER, reply.text
        assert reply.route == "file-write"
        body = path.read_text(encoding="utf-8")
        assert "<h1>本周</h1>" in body and "<li>完成 A</li>" in body

    def test_inline_csv_to_xlsx(self, tmp_path):
        pytest.importorskip("openpyxl")
        path = tmp_path / "名单.xlsx"
        app = _app(tmp_path, _DraftLLM())
        reply = app.chat.respond(f"生成 Excel 保存到 {path} 内容：姓名,金额\n张三,100\n李四,200")
        assert reply.kind is ChatReplyKind.ANSWER, reply.text
        import openpyxl

        book = openpyxl.load_workbook(str(path))
        assert book.active["B3"].value == 200

    def test_today_to_docx_without_model(self, tmp_path):
        pytest.importorskip("docx")
        path = tmp_path / "今天.docx"
        app = _app(tmp_path, None)
        reply = app.chat.respond(f"把今天的事整理成 Word 保存到 {path}")
        assert reply.kind is ChatReplyKind.ANSWER, reply.text
        import docx

        doc = docx.Document(str(path))
        joined = "\n".join(p.text for p in doc.paragraphs)
        assert "今天的事务" in joined
        assert "今天没有排进来的事务" in joined

    def test_model_drafts_when_no_material(self, tmp_path):
        pytest.importorskip("docx")
        path = tmp_path / "纪要.docx"
        llm = _DraftLLM()
        app = _app(tmp_path, llm)
        reply = app.chat.respond(f"帮我写一份项目启动会纪要，保存到 {path}")
        assert reply.kind is ChatReplyKind.ANSWER, reply.text
        assert len(llm.calls) == 1
        assert llm.calls[0]["fmt"] == ".docx"
        assert path.exists()

    def test_no_model_is_honest(self, tmp_path):
        path = tmp_path / "纪要.docx"
        app = _app(tmp_path, object())
        reply = app.chat.respond(f"帮我写一份项目启动会纪要，保存到 {path}")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "没有" in reply.text or "没接上" in reply.text
        assert not path.exists()

    def test_model_failure_is_honest(self, tmp_path):
        path = tmp_path / "纪要.docx"
        app = _app(tmp_path, _DraftLLM(exc=RuntimeError("boom")))
        reply = app.chat.respond(f"帮我写一份项目启动会纪要，保存到 {path}")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "没写出来" in reply.text
        assert not path.exists()

    def test_no_path_asks_for_path(self, tmp_path):
        app = _app(tmp_path, _DraftLLM())
        reply = app.chat.respond("把今天的事整理成 Word 文档")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "保存路径" in reply.text

    def test_existing_target_refuses(self, tmp_path):
        path = tmp_path / "已有.html"
        path.write_text("原文件", encoding="utf-8")
        app = _app(tmp_path, _DraftLLM())
        reply = app.chat.respond(f"把内容导出成 HTML 保存到 {path} 内容：你好")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "不覆盖" in reply.text
        assert path.read_text(encoding="utf-8") == "原文件"

    def test_pdf_not_promised(self, tmp_path):
        path = tmp_path / "a.pdf"
        app = _app(tmp_path, _DraftLLM())
        reply = app.chat.respond(f"把内容导出成 PDF 保存到 {path} 内容：你好")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "写不出" in reply.text and "HTML" in reply.text
        assert not path.exists()