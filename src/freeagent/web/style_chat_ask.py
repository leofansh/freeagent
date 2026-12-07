"""对话页等待条的样式（V1.184）。

与 ``style_chat.py`` 分开是因为那个文件贴着 250 行上限；而这一组规则属于
「等待条」这一块，独立成文比挤进对话通用规则里更好找。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_ASK_CSS"]

STYLE_CHAT_ASK_CSS = r"""
/* 等待条（V1.184）：位于对话流与输入框之间 —— 人刚发完一句话，眼睛就在这一带。
   它不参与对话历史（不进 #chatlog），刷新后由 /api/agent/state 现读现画。 */
.chat-ask { margin: 0 14px 10px; }
.chat-ask-card {
  background: var(--card); border: 1px solid var(--line);
  border-left: 3px solid var(--accent); border-radius: 10px;
  padding: 10px 14px; box-shadow: 0 2px 10px rgba(0, 0, 0, .06);
}
.chat-ask-head { display: flex; align-items: center; gap: 8px; }
.chat-ask-tag {
  flex: none; font-size: 12px; line-height: 1.6; color: #fff;
  background: var(--accent); border-radius: 999px; padding: 0 8px;
}
.chat-ask-title { font-size: 14px; color: var(--ink); word-break: break-all; }
.chat-ask-detail {
  margin-top: 8px; font-size: 12px; line-height: 1.6; color: var(--ink-2);
  white-space: pre-wrap; word-break: break-all;
  font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
  max-height: 180px; overflow: auto;
}
.chat-ask-acts { display: flex; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.chat-ask-input { flex: 1; min-width: 160px; }
.chat-ask-note { margin-top: 8px; font-size: 12px; line-height: 1.5; color: var(--ink-3); }
.chat-ask-run { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
"""
