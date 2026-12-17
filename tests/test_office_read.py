# -*- coding: utf-8 -*-
"""办公文件读取（V1.509）：HTML / PPTX 读成文字 + 对话里带路径按文件回答。"""

from __future__ import annotations

from datetime import datetime

from freeagent.app import build_app
from freeagent.services import doc_text, office
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock


HTML = """<!doctype html>
<html><head><title>季度经营会</title>
<style>body { color: red; }</style></head>
<body>
<h1>第三季度回顾</h1>
<p>收入 &amp; 成本都在预期内。</p>
<table><tr><td>区域</td><td>金额</td></tr>
<tr><td>华东</td><td>1200</td></tr></table>
<script>alert("不要读我")</script>
</body></html>
"""


class _ReaderLLM:
    def __init__(self, answer="根据文件：收入与成本都在预期内。", exc=None):
        self.answer = answer
        self.exc = exc
        self.calls: list[dict] = []

    def read_document(self, *, name: str, text: str, instruction: str):
        self.calls.append({"name": name, "text": text, "instruction": instruction})
        if self.exc is not None:
            raise self.exc
        return self.answer


def _app(tmp_path, llm=None):
    app = build_app(tmp_path / "d.db", clock=FrozenClock(datetime(2026, 12, 18, 9, 0)))
    app.chat._llm = llm
    return app


class TestHtmlRead:
    def test_html_text_blocks_and_entities(self, tmp_path):
        path = tmp_path / "report.html"
        path.write_text(HTML, encoding="utf-8")
        got = doc_text.extract(path)
        assert got.ok, got.reason
        assert got.kind == "html"
        lines = got.text.split("\n")
        assert "季度经营会" in lines
        assert "第三季度回顾" in lines
        assert "收入 & 成本都在预期内。" in lines
        assert "区域\t金额" in lines
        assert "华东\t1200" in lines
        assert "不要读我" not in got.text
        assert "color: red" not in got.text

    def test_htm_suffix_is_supported(self, tmp_path):
        path = tmp_path / "a.htm"
        path.write_text("<p>只有一段</p>", encoding="utf-8")
        got = doc_text.extract(path)
        assert got.ok and got.text == "只有一段"


class TestPptx:
    def test_missing_component_is_honest(self, tmp_path, monkeypatch):
        """没装 python-pptx 就说没装 + 安装命令，不假装读过。"""
        monkeypatch.setattr(doc_text, "Presentation", None)
        path = tmp_path / "deck.pptx"
        path.write_bytes(b"PK\x03\x04 not empty")
        got = doc_text.extract(path)
        assert not got.ok
        assert "还没装文档组件" in got.reason
        assert "pip install" in got.reason

    def test_pptx_text_and_tables(self, tmp_path):
        pytest = __import__("pytest")
        pytest.importorskip("pptx")
        from pptx import Presentation

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = "年度规划"
        box = slide.shapes.add_textbox(0, 0, 100, 50)
        box.text_frame.text = "先把华东区做透"
        slide2 = prs.slides.add_slide(prs.slide_layouts[5])
        slide2.shapes.title.text = "预算"
        table = slide2.shapes.add_table(2, 2, 0, 0, 100, 50).table
        table.cell(0, 0).text = "项目"
        table.cell(0, 1).text = "金额"
        table.cell(1, 0).text = "市场"
        table.cell(1, 1).text = "300"
        path = tmp_path / "plan.pptx"
        prs.save(str(path))

        got = doc_text.extract(path)
        assert got.ok, got.reason
        assert got.kind == "pptx"
        assert "# 幻灯片 1" in got.text and "年度规划" in got.text
        assert "先把华东区做透" in got.text
        assert "# 幻灯片 2" in got.text and "项目\t金额" in got.text
        assert "市场\t300" in got.text

    def test_legacy_ppt_gives_next_step(self, tmp_path):
        got = doc_text.extract(tmp_path / "old.ppt")
        assert not got.ok
        assert "另存为 .pptx" in got.reason


class TestOfficeIntent:
    def test_find_path_variants(self):
        assert office.find_path(r"帮我看看 D:\公文\合同.docx 有什么风险") == r"D:\公文\合同.docx"
        assert office.find_path(r'读一下 "D:\My Docs\季度 报告.xlsx"') == r"D:\My Docs\季度 报告.xlsx"
        assert office.find_path("总结 /tmp/a/b.html 的内容") == "/tmp/a/b.html"
        assert office.find_path(r"把 D:\a.docx 转成 PDF") == r"D:\a.docx"
        assert office.find_path("今天该做什么") == ""

    def test_read_vs_write(self):
        path = r"D:\a.docx"
        assert office.is_read_question(r"帮我总结一下 D:\a.docx", path)
        assert office.is_read_question(path, path), "只丢来一个路径就是让读"
        assert office.is_read_question(r"D:\a.docx 这份合同有风险吗", path)
        assert not office.is_read_question(r"把 D:\a.docx 转成 PDF", path)
        assert not office.is_read_question(r"把 D:\a.docx 记成待办", path)


class TestChatFileRead:
    def test_chat_answers_from_local_html(self, tmp_path):
        path = tmp_path / "report.html"
        path.write_text(HTML, encoding="utf-8")
        llm = _ReaderLLM()
        app = _app(tmp_path, llm)
        reply = app.chat.respond(f"帮我总结一下 {path}")
        assert reply.kind is ChatReplyKind.ANSWER
        assert reply.route == "file"
        assert "收入与成本都在预期内" in reply.text
        assert len(llm.calls) == 1
        call = llm.calls[0]
        assert call["name"] == "report.html"
        assert "第三季度回顾" in call["text"]
        assert str(path) not in call["instruction"]

    def test_missing_file_is_cannot_not_task(self, tmp_path):
        llm = _ReaderLLM()
        app = _app(tmp_path, llm)
        missing = tmp_path / "不存在.docx"
        reply = app.chat.respond(f"看看 {missing}")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "没读成" in reply.text
        assert llm.calls == []

    def test_no_model_is_cannot_and_says_chars(self, tmp_path):
        path = tmp_path / "a.html"
        path.write_text(HTML, encoding="utf-8")
        app = _app(tmp_path, object())
        reply = app.chat.respond(f"总结一下 {path}")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "没有可用的模型" in reply.text
        assert "字" in reply.text

    def test_model_exception_is_reported(self, tmp_path):
        path = tmp_path / "a.html"
        path.write_text(HTML, encoding="utf-8")
        app = _app(tmp_path, _ReaderLLM(exc=RuntimeError("boom")))
        reply = app.chat.respond(f"总结一下 {path}")
        assert reply.kind is ChatReplyKind.CANNOT
        assert "没有可用的模型" in reply.text