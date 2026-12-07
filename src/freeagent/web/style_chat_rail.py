"""对话左栏（两级会话列表）专属样式（V1.181）。

为什么另立：``style_chat.py`` 贴住 250 行上限，会话栏的两级分组 / 悬停
操作这一组规则独立成块；拼装时接在 ``STYLE_CHAT_CSS`` 之后。颜色只复用
已定义的 CSS 变量，不单通道传信息（12.7.2）。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_RAIL_CSS"]

STYLE_CHAT_RAIL_CSS = r"""
  /* 两级会话栏：项目是分组头，会话缩进排其下。
     项目行去掉卡片底与边框，只留加粗字重；会话行才是可点的条目。 */
  .chat-rail-group { margin-top: 6px; }
  .chat-rail-group .chat-rail-item.is-project {
    background: transparent; border-color: transparent;
    padding: 5px 9px; font-weight: 600; color: var(--ink);
  }
  .chat-rail-group .chat-rail-item.is-project:hover {
    background: var(--card-2); border-color: var(--line);
  }
  .chat-rail-item.is-session {
    display: flex; align-items: center; gap: 8px;
    margin-left: 12px; padding: 7px 9px;
  }
  .chat-rail-item.is-session.is-current {
    background: var(--accent-soft); border-color: var(--accent);
  }
  .chat-rail-sess-main {
    flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px;
  }
  .chat-rail-sess-title {
    font-size: 13px; color: var(--ink); overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap;
  }
  .chat-rail-sess-date { font-size: 11.5px; color: var(--ink-3); }
  /* 行尾操作：平时收起，悬停到会话行才露出（同 .msg-acts 的习惯）。
     透明占位不挡点击；按钮本身无边框、弱化字色。 */
  .chat-rail-sess-acts {
    flex: none; display: flex; gap: 2px; opacity: 0; pointer-events: none;
  }
  .chat-rail-item.is-session:hover .chat-rail-sess-acts,
  .chat-rail-sess-acts:focus-within { opacity: 1; pointer-events: auto; }
  .chat-rail-sess-act {
    width: 22px; height: 22px; padding: 0; font: inherit; font-size: 12px;
    line-height: 1; color: var(--ink-2); background: transparent;
    border: 1px solid transparent; border-radius: 6px; cursor: pointer;
  }
  .chat-rail-sess-act:hover { color: var(--accent); border-color: var(--line); background: var(--card); }
"""
