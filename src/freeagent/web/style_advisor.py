"""参谋面板样式（P2.1 / V1.258）。

为什么单开一份：``style.py`` 已顶到 250 行预算，参谋块是 today 视图顶部的
独立容器（头部 / 两组分组 / 周回顾计数），结构在通用卡片样式里没有对应物。
"""

from __future__ import annotations

__all__ = ["STYLE_ADVISOR_CSS"]

STYLE_ADVISOR_CSS = r"""
  .advisor {
    background: var(--card-2); border: 1px solid var(--line);
    border-radius: var(--radius); padding: 14px 16px; margin-bottom: 14px;
  }
  .advisor-head { font-weight: 600; font-size: 14px; margin-bottom: 4px; }
  .advisor-group {
    font-size: 12px; color: var(--ink-3); letter-spacing: .04em;
    margin: 10px 0 6px;
  }
  .advisor .card { background: var(--card); margin-bottom: 8px; }
  .advisor .card:last-child { margin-bottom: 0; }
  .advisor .meta { margin-top: 8px; }
"""
