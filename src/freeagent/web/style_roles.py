"""角色（脉络）管理页样式（V1.198）。

为什么单开一份：``style.py`` 正好 250 行（``TestWebPackageStaysSmall`` 守着），
角色页的图标锚点与内联编辑区是这一面独有的结构，不混进通用样式。
"""

from __future__ import annotations

__all__ = ["STYLE_ROLES_CSS"]

STYLE_ROLES_CSS = r"""
  .role-icon { font-size: 16px; line-height: 1; }
  .role-edit {
    margin-top: 10px; padding-top: 10px;
    border-top: 1px solid var(--line);
    display: flex; flex-direction: column; gap: 9px;
  }
  .role-edit select { flex: 1 1 200px; min-width: 0; }
  /* 详情页脉络归属切换（V1.199）：标签按钮一行排开，选中态复用 .btn */
  .task-roles {
    margin-top: 9px; display: flex; flex-wrap: wrap;
    align-items: center; gap: 6px;
  }
  .task-roles .lbl { color: var(--muted, #666); font-size: 12px; }
"""
