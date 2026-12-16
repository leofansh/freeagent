# -*- coding: utf-8 -*-
"""``self._roles.xxx`` 必须是 ``RoleService`` 真有的方法（V1.398）。

起因是真机日志：每一轮都有一条

    AttributeError: 'RoleService' object has no attribute 'list_all'

外面有一圈 ``except`` 把它接住并打了 log —— 所以「不静默」这一关是过的。
可代价是**功能一直在坏而没人看见**：模型侧从此一个角色名都拿不到，用户问
「工作这条线上有什么」时它只能靠猜，两边都不报错。

一条静态测试比一条行为测试更合适：这类错不是逻辑错，是名字错，而名字错
会在任何一句对话里重复发生。``ast`` 扫一遍就能把整类钉住，不必为每个
方法写一条用例。
"""

from __future__ import annotations

import ast
from pathlib import Path

from freeagent.services.roles import RoleService

CHAT = Path(__file__).resolve().parents[1] / "src" / "freeagent" / "services" / "chat.py"


def _attributes_on(tree: ast.AST, owner: str) -> set[str]:
    used: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        target = node.value
        if isinstance(target, ast.Attribute) and target.attr == owner:
            used.add(node.attr)
    return used


def test_chat_calls_only_real_role_service_methods() -> None:
    tree = ast.parse(CHAT.read_text(encoding="utf-8"))
    used = _attributes_on(tree, "_roles")
    assert used, "扫描没找到任何 self._roles.* —— 规则变了，这条测试要跟着改"
    missing = sorted(name for name in used if not hasattr(RoleService, name))
    assert not missing, (
        f"ChatService 调了 RoleService 没有的方法：{missing}。"
        "这种错会被 except 接住、只进日志，功能静默坏掉。"
    )