# -*- coding: utf-8 -*-
"""``/help`` 的两种渲染必须同源（V1.206）。

这组测试守的不是「卡片长什么样」，而是**两件事**：

1. CLI 的 ``_HELP`` 与飞书卡片来自**同一份** :data:`HELP_SECTIONS`
   —— 命令表只许有一份（设计文档 12.1.1）。改了一边没改另一边，
   在旧做法下不会报错，只会让另一个人读到假话。
2. 卡片正文用 ``plain_text`` —— 命令里有 ``<id>`` / ``<角色>`` /
   ``--dry-run`` / ``a|b``，``lark_md`` 会吞掉它们。**印错一个字等于
   教错一遍**，所以这条要反向钉住（改成 markdown 就该红）。
"""

from __future__ import annotations

from freeagent.help_text import (
    HELP_EPILOGUE,
    HELP_SECTIONS,
    HELP_TITLE,
    render_help,
)


def test_cli_help_is_rendered_from_the_same_sections():
    """CLI 的 ``_HELP`` 必须就是 ``render_help()``，不是另抄一份。"""
    from freeagent.cli.app import _HELP

    assert _HELP == render_help()


def test_rendered_text_keeps_every_section_and_line():
    text = render_help()
    assert text.startswith(HELP_TITLE)
    for sec in HELP_SECTIONS:
        assert sec.heading in text
        for line in sec.lines:
            assert line in text
    for line in HELP_EPILOGUE:
        assert line in text


def test_no_markdown_bold_survives_into_plain_text():
    """``**`` 会原样印在纯文本气泡里（V1.91 清过 6 处，这里守第 7 处）。"""
    assert "**" not in render_help()


class TestHelpCard:
    def _card(self):
        from freeagent.feishu.sender import help_card

        return help_card(chat_id="oc_test")

    def _blocks(self):
        """卡片里的纯文本块，按出现顺序 —— 每组一块。"""
        return [e for e in self._card()["elements"]
                if e.get("tag") == "div" and e["text"]["tag"] == "plain_text"]

    def test_one_block_per_section(self):
        assert len(self._blocks()) == len(HELP_SECTIONS)

    def test_no_collapsible_panel(self):
        """反向钉子：客户端不到 V7.9 会把折叠面板渲染成「请升级」占位图，
        而 API 仍回 code=0 —— 只有真机看得见。别再改回去，除非先真机验过。"""
        assert all(e.get("tag") != "collapsible_panel"
                   for e in self._card()["elements"])

    def test_every_section_has_a_heading(self):
        headings = [e["text"]["content"] for e in self._card()["elements"]
                    if e.get("tag") == "div" and e["text"]["tag"] == "lark_md"
                    and e["text"]["content"].startswith("**")]
        assert len(headings) == len(HELP_SECTIONS)
        for head, sec in zip(headings, HELP_SECTIONS):
            assert sec.title in head

    def test_block_body_is_the_same_text_as_the_cli(self):
        """同源：正文块逐字等于该组在 CLI 里的行。"""
        for block, sec in zip(self._blocks(), HELP_SECTIONS):
            assert block["text"]["content"] == "\n".join(sec.lines)

    def test_content_is_plain_text_not_markdown(self):
        """反向钉子：``<id>`` 这类尖括号在 markdown 里会被吃掉。"""
        blocks = self._blocks()
        assert len(blocks) == len(HELP_SECTIONS)
        assert all(b["text"]["tag"] == "plain_text" for b in blocks)

    def test_quick_buttons_are_readonly_views(self):
        """按钮走 ``run_view``（只读），且带 chat —— 少一个就点不动。"""
        from freeagent.feishu.sender import HELP_QUICK_VIEWS, VIEW_CHOICE_ACTION

        actions = self._card()["elements"][-1]
        assert actions["tag"] == "action"
        assert len(actions["actions"]) == len(HELP_QUICK_VIEWS)
        for btn, (_label, cmd) in zip(actions["actions"], HELP_QUICK_VIEWS):
            assert btn["value"]["action"] == VIEW_CHOICE_ACTION
            assert btn["value"]["view"] == cmd
            assert btn["value"]["chat"] == "oc_test"

    def test_card_is_shared_for_patch(self):
        """``update_multi`` 不能省（省略 = 独享卡 = 只有签发方可见）。"""
        assert self._card()["config"]["update_multi"] is True


class TestWantsHelpCard:
    def test_only_bare_help(self):
        from freeagent.feishu.bridge import _wants_help_card

        assert _wants_help_card("/help")
        assert _wants_help_card("  /HELP  ")
        assert not _wants_help_card("/help me")
        assert not _wants_help_card("今天要做什么")
        assert not _wants_help_card("")
