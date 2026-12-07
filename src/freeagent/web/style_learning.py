"""「它学会了什么」页样式（V1.204）。

为什么单开一份：``style.py`` 与 ``style_chat*.py`` 都各有行数预算，学习卡的
结构（标题行 / 元信息行 / 三按钮）在别处没有，混进通用样式只会让下一刀更难改。
"""

from __future__ import annotations

__all__ = ["STYLE_LEARNING_CSS"]

STYLE_LEARNING_CSS = r"""
  /* 一条单元一张无框白卡：与对话页的答复卡同一手感（V1.192 去描边那条）。 */
  .learn { padding: 12px 2px; border-bottom: 1px solid var(--line); }
  .learn:last-of-type { border-bottom: 0; }
  /* 到期的左侧留一道细强调，扫读时一眼能分出「该动手的那几行」。 */
  .learn-due { border-left: 3px solid var(--accent, #2f6f4f); padding-left: 10px; }
  .learn-top { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
  .learn-kind {
    flex: 0 0 auto; font-size: 11px; padding: 1px 6px; border-radius: 3px;
    background: var(--chip-bg, #eef1ef); color: var(--muted, #5c6660);
  }
  .learn-subj { font-size: 14px; line-height: 1.5; }
  .learn-meta {
    margin-top: 4px; font-size: 12px; color: var(--muted, #5c6660);
    overflow-wrap: anywhere;
  }
  .learn-acts { margin-top: 8px; display: flex; gap: 8px; flex-wrap: wrap; }
  .learn-btn { padding: 4px 12px; font-size: 12px; }
  .learn-btn:disabled { opacity: 0.45; cursor: not-allowed; }

  /* 抽认卡（M1-b / V1.205）：对话流里的一张卡，不是一条消息 —— 无头像、无气泡，
     一道细上边框隔开。答案默认收起，这是这张卡唯一的机制。 */
  .probe {
    margin: 14px 0; padding: 12px 14px;
    border: 1px solid var(--line); border-radius: 8px;
    background: var(--card-bg, #fff);
  }
  .probe-h { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
  .probe-tag { font-size: 12px; color: var(--muted, #5c6660); }
  .probe-kind {
    font-size: 11px; padding: 1px 6px; border-radius: 3px;
    background: var(--chip-bg, #eef1ef); color: var(--muted, #5c6660);
  }
  .probe-hint { font-size: 13px; color: var(--muted, #5c6660); }
  .probe-text { font-size: 14px; line-height: 1.6; margin-top: 4px; overflow-wrap: anywhere; }
  .probe-a { margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--line); }
  .probe-src { margin-top: 4px; font-size: 12px; color: var(--muted, #5c6660); }
  .probe-acts { margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap; }
  .probe-btn { padding: 4px 12px; font-size: 12px; }
  .probe-done { margin-top: 8px; font-size: 12px; color: var(--muted, #5c6660); }
"""
