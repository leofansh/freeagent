"""长答复折叠的样式（V1.191）—— 与 :mod:`js_chat_fold` 一对。

为什么单开一份 CSS 模块：``style_chat.py`` 已到 245 行（硬顶 250），
折叠这一组规则放进去就顶破（V1.191 首轮就是这么红的）。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_FOLD_CSS"]

STYLE_CHAT_FOLD_CSS = r"""
  /* V1.191：超过约十行的答复先折起来（.is-folded 由 chat_fold 挂）。底部遮一层
     渐隐 —— 否则看着像文字被硬切断了，人会以为丢内容。「展开全文」在气泡下方，
     常显、小号，不藏在 hover 里（那是次要动作，这里是一次点击就该看见的事）。 */
  .msg.bot .bubble.is-folded {
    max-height: 260px; overflow: hidden;
    -webkit-mask-image: linear-gradient(#000 84%, transparent);
    mask-image: linear-gradient(#000 84%, transparent);
  }
  .msg .chat-fold {
    margin-top: 4px; padding: 2px 10px; font: inherit; font-size: 12px;
    color: var(--accent); background: transparent;
    border: 1px solid var(--line); border-radius: 999px; cursor: pointer;
  }
  .msg .chat-fold:hover { border-color: var(--accent); }
"""
