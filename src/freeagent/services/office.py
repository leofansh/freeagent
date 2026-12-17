"""办公文件：从一句话里认出本地文件路径、判断是读还是写（V1.509）。

**只认路径与意图，不碰文件内容** —— 读走 :mod:`doc_text`，写走对应的生成器。
这一层不调模型：哪些后缀能读、路径长什么样是确定性的事，交给模型判断会把
「C:\\合同.docx 帮我看看」误记成一条待办（模型面对文件路径常挑 record）。
"""

from __future__ import annotations

import os
import re

from . import doc_text

__all__ = [
    "FILE_SUFFIXES",
    "WRITE_WORDS",
    "READ_WORDS",
    "find_path",
    "is_read_question",
    "is_write_request",
    "inline_material",
    "looks_like_doc_export",
]

#: 一句话里可能提到的办公/文本文件。邮件(.eml)/日历(.ics) 也认，
#: 但它们的正文抽取在 :mod:`digest` 里，这里只负责认出路径。
FILE_SUFFIXES = tuple(sorted(
    set(doc_text.SUPPORTED_SUFFIXES) | {".eml", ".ics"}
))
_SUFFIX_ALT = "|".join(re.escape(s[1:]) for s in FILE_SUFFIXES)

#: 路径可以带引号、Windows 盘符、Unix 绝对路径或 ``~/``。
#: 文件名允许空格（``季度 报告.docx``）—— 非贪婪匹配到后缀再要求后面是
#: 分隔符/标点/句尾，避免把「C:\\a.docx 帮我总结」整段吞进路径。
_PATH_RE = re.compile(
    r"""["“”'「]?((?:[A-Za-z]:[\\/]|/|~/)[^"“”'「」<>|\r\n]+?\.(?:"""
    + _SUFFIX_ALT
    + r"""))(?=$|[\s，。,.；;！!？?、)）\]】"”’」])""",
    re.IGNORECASE,
)

#: 要「生成/转换/导出」的词。出现这些就不是「读文件回答问题」。
WRITE_WORDS = (
    "转成", "转为", "导出", "生成", "写成", "保存为", "另存为", "做成",
    "输出成", "整理成", "做一份", "写个", "写一份", "转格式", "转换成",
)

#: 要「读文件回答问题」的词。问句 / 疑问语气也算。
READ_WORDS = (
    "读", "看", "总结", "讲了", "什么", "要点", "提取", "分析", "摘要",
    "内容", "梳理", "概括", "说了", "写的", "列一下", "有哪些", "具体",
    "意思", "翻译", "对比", "区别", "风险", "问题",
)


def find_path(text: str) -> str:
    """从一句话里找出第一个像本地文件路径的片段；没有就返回空串。"""
    match = _PATH_RE.search(text or "")
    if not match:
        return ""
    raw = match.group(1).strip().strip("“”\"'「」")
    if raw.startswith("~/"):
        raw = os.path.expanduser("~") + raw[1:]
    return raw


def _remainder(text: str, path: str) -> str:
    """去掉路径之后剩下的话（用户到底要它做什么）。"""
    return (text or "").replace(path, " ").strip()


def is_write_request(text: str, path: str = "") -> bool:
    """这句话是不是要**生成/转换**一份文件。"""
    body = _remainder(text, path) if path else (text or "")
    return any(word in body for word in WRITE_WORDS)


def is_read_question(text: str, path: str = "") -> bool:
    """这句话是不是「读一下这个文件、回答我」。写请求返回 False。"""
    body = _remainder(text, path) if path else (text or "")
    if is_write_request(text, path):
        return False
    stripped = re.sub(r"[\s，。,.；;！!？?、:：]+", "", body)
    if not stripped:  # 只丢来一个路径：默认就是「读它」
        return True
    if any(word in body for word in READ_WORDS):
        return True
    return body.rstrip().endswith(("？", "?", "吗", "呢"))


_MATERIAL_RE = re.compile(r"内容\s*[:：]\s*(.+)\Z", re.DOTALL)
_DOC_FORMAT_RE = re.compile(
    r"(?i)(?:word|docx|excel|xlsx|ppt|pptx|pdf|html|htm|网页|文档|表格)"
)


def inline_material(text: str) -> str:
    """「内容：……」之后的那段直接当正文材料（没有就返回空串）。"""
    match = _MATERIAL_RE.search(text or "")
    return match.group(1).strip() if match else ""


def looks_like_doc_export(text: str) -> bool:
    """没有路径、但明显是要「写成某种文件」的一句话。"""
    body = text or ""
    return any(word in body for word in WRITE_WORDS) and bool(_DOC_FORMAT_RE.search(body))