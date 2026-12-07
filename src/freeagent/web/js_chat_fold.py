"""长答复折叠（V1.191）—— 超过约十行的答复先折起来，底部给「展开全文」。

为什么阈值按**像素高度**而不是字数：同一个字数在 691px 窄栏里是 12 行、在宽屏里是
6 行，按字数折会在宽屏上把明明看得完的答复折起来。

折叠态不落库、不记账：它只是「看着省力」，刷新后重新折起是正常的（豆包 / ChatGPT
同款行为）。所以这里只在渲染之后量一次高度，不给历史项加任何字段。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_FOLD"]

JS_CHAT_FOLD = r"""var CHAT_FOLD_MAX = 260;  // px：约十行。超过就先折起来

function chatFoldToggle(bubble, btn) {
  const folded = bubble.classList.toggle("is-folded");
  btn.textContent = folded ? "展开全文" : "收起";
}

function chatFoldPaint() {
  const log = $("#chatlog");
  if (!log) return;
  Array.from(log.querySelectorAll(".msg.bot .bubble")).forEach((b) => {
    if (b.dataset.fold) return;  // 量过就不再量（重建时 dataset 随 DOM 一起没了，正好重来）
    // 只折「答复」：自己说的话再长也是自己打的，不需要替他省屏幕。
    if (b.scrollHeight <= CHAT_FOLD_MAX) return;
    b.dataset.fold = "1";
    b.classList.add("is-folded");
    const more = el("button", "chat-fold", "展开全文");
    more.onclick = (e) => { e.stopPropagation(); chatFoldToggle(b, more); };
    if (b.parentNode) b.parentNode.appendChild(more);
  });
}
"""
