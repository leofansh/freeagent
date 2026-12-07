"""对话右栏的步骤清单样式（V1.185 从工作台搬来）。

## 为什么另立一个文件

``style_chat.py`` 已贴 250 行体积上限，而这一组规则（步骤行 / 折叠 / 展开）
在工作台上线后一直没有归属，删工作台时不能顺手删掉 —— 右栏现在要用它。

## 为什么「当前步」高亮、已执行弱化

一轮三四十步里，人真正要看的是「现在卡在哪一步」。全部同色等于让人
自己数序号；把已执行的压到 --ink-3、当前步用正文色，眼睛先落在正在走的那行。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_STEPS_CSS"]

STYLE_CHAT_STEPS_CSS = """
/* 步骤清单（V1.185）：一行一步，状态分色。 */
.chat-steps { display: flex; flex-direction: column; gap: 2px; margin-top: 6px; }
.chat-step {
  display: flex; gap: 6px; align-items: baseline;
  font-size: 11.5px; color: var(--ink-3); padding: 1px 0;
}
.chat-step.is-current { color: var(--ink); font-weight: 600; }
.chat-step.is-failed { color: var(--warn); }
.chat-step.is-hidden { display: none; }
.chat-steps.is-open .chat-step.is-hidden { display: flex; }
.chat-step-idx { min-width: 18px; color: var(--ink-3); font-size: 11px; }
.chat-step-name { flex: 0 0 auto; }
.chat-step-target {
  flex: 1; min-width: 0; color: var(--ink-3);
  font-family: var(--mono, monospace); font-size: 11px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.chat-step-status { flex: 0 0 auto; font-size: 11px; }
.chat-step-more { align-self: flex-start; margin-top: 6px; }
/* 答复下的复制 / 导出（V1.185 从工作台搬来）。 */
.chat-side-acts { display: flex; gap: 6px; margin-top: 6px; }
"""
