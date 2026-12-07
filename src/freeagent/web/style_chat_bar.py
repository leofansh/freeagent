"""输入栏那一行的样式（V1.187）：发送箭头 / 派活 / 工具行 / 选择器。

为什么另立：``style_chat.py`` 已贴 250 行上限（本轮加「工具行不许被压扁」与
「箭头改描边」后到 260），而这一组规则只服务输入栏那一行，与首屏欢迎区、
三栏外壳无关 —— 按 V1.161 / V1.162 / V1.175 同一拆法另立，拼装在
``STYLE_CHAT_CSS`` 之后（同属对话页）。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_BAR_CSS"]

STYLE_CHAT_BAR_CSS = r"""
  /* 右端发送箭头（V1.150）：左 + 右 ↑，与 OpenCode 的输入栏同款骨架。
     V1.187：改成描边（不再是实心主色）—— 输入栏有两个绿色实心按钮（派活 / ↑）
     时，人分不清哪个是「主」。豆包 / WorkBuddy 的输入栏都只有一个实心动作，这里
     把实心留给「派活」，↑ 退成描边但仍是同一位置的固定动作。 */
  .chatbar .send-arrow {
    width: 38px; height: 38px; padding: 0; border-radius: 10px;
    font-size: 18px; line-height: 1;
    background: var(--card); color: var(--accent); border: 1px solid var(--accent);
  }
  /* 派活靠右、不竖排：窄栏里它曾经被压成 30px 宽、两个字竖着溢出输入框底边。 */
  #chat-ctrl-dispatch { margin-left: auto; white-space: nowrap; height: 32px; }
  /* V1.153：输入框与 + / ↑ 做成一体容器，工具在下方那一行（OpenCode 同款）。 */
  .chatbar {
    display: flex; flex-direction: column; gap: 6px; align-items: stretch;
    border: 1px solid var(--line); border-radius: 14px;
    background: var(--card); padding: 10px 12px;
  }
  .chatbar:focus-within { border-color: var(--accent); }
  .chatbar textarea {
    border: none; background: transparent; padding: 0 2px;
    min-height: 40px; max-height: 140px;
  }
  .chatbar textarea:focus { outline: none; }
  .chatbar-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; row-gap: 6px; }
  /* V1.187：工具行里的每个控件都不许被压扁 —— 窄屏（691px 实测）曾经把
     发送箭头压成 11px 并挤出视口（right=696 > 676），鼠标/触屏根本点不到它，
     只剩回车能发。要么换行、要么保持原宽，绝不压缩。 */
  .chatbar-tools > * { flex: 0 0 auto; }
  .chatbar-tools #visionbar { margin-right: auto; }
  .chat-ctrl {
    max-width: 150px; padding: 6px 8px; font: inherit; font-size: 12px;
    color: var(--ink-2); background: var(--card-2);
    border: 1px solid var(--line); border-radius: 8px; cursor: pointer;
  }
"""
