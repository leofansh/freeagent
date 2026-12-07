"""空对话时摆什么（V1.192）。

为什么单独一个模块：这段逻辑只有两个分支，但注释与理由比代码长，塞进
``js_chat.py`` 会把那个文件顶破 250 行上限（``TestWebPackageStaysSmall``）。
搬出来也顺手把「空态到底是欢迎区还是占位」收在一处。

**两个分支的次序不能换**：

1. ``menu`` 已到手（正常那次）→ 摆欢迎区。这时人看到的是「你好，我是值守」
   和一排例子卡，可以直接点。
2. ``menu`` 还是空（页面刚打开，``/api/chat`` 未返回）→ 摆一行「正在读取…」。
   第一次 ``renderChatShell(null)`` 就发生在这一刻：原先什么都不摆，走查实测
   刷新后 2 秒内整片白，人以为页面挂了。占位会被下一次重渲染整块替换掉，
   所以它不需要自己消失（也不需要任何定时器）。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_EMPTY"]

JS_CHAT_EMPTY = r"""
function renderChatEmpty(log, menu) {
  if (!log) return;
  log.classList.add("is-empty");
  if (menu) { renderChatWelcome(menu); return; }
  log.appendChild(el("div", "chat-loading", "正在读取…"));
}
"""
