"""首屏灵感卡样式（V1.194；V1.197 改两行卡面 + 一行依据）。

为什么单开一份：``style_chat.py`` 加进这组规则就顶破 250 行（V1.161 /
V1.162 / V1.181 都是同一个理由拆出来的）。它们属于**只在这一类元素上出现**
的样式：首屏第二组「让它做」的卡，别处不共用。

拼装位置：``STYLE_CHAT_CSS`` 之后、``STYLE_CHAT_PLAIN_CSS`` 之前 ——
覆盖层永远最后（后声明者胜）。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_START_CSS"]

STYLE_CHAT_START_CSS = r"""  /* 灵感卡：一行「符号 + 标题」，一行交付说明（V1.197）。
     单列而不是网格：交付说明是一整句，铺成两列每句会被折成三四行，首屏
     立刻变成一墙字。说明限一行（`-webkit-line-clamp`）同理：卡片只回答
     「这是件什么活」，说明书全文在填进输入框之后。
     这里不画描边是**新元素的默认**，不是又一次加法 —— V1.192 去的是旧元素
     上的线，新做的卡按同一层级直接长成无框白卡。 */
  .cw-list { display: grid; gap: 8px; }
  .cw-note {
    margin: 0 0 8px; font-size: 11px; line-height: 1.5; color: var(--ink-3);
  }
  .cw-task {
    padding: 11px 13px; cursor: pointer; border: 0; text-align: left;
    background: var(--card); color: var(--ink);
    border-radius: var(--radius); font: inherit;
  }
  .cw-task:hover { background: var(--accent-soft); }
  .cw-task-top { display: flex; align-items: center; gap: 6px; }
  /* 符号不参与行高：它是锚点，不是字；按字号撑高会把标题往下推。 */
  .cw-task-e { font-size: 15px; line-height: 1; }
  .cw-task-t { font-size: 13px; font-weight: 600; }
  .cw-task-s {
    margin-top: 3px; font-size: 12px; line-height: 1.5; color: var(--ink-3);
    display: -webkit-box; -webkit-line-clamp: 1; -webkit-box-orient: vertical;
    overflow: hidden;
  }
"""
