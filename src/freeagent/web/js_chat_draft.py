"""输入框草稿保留（V1.191）。

为什么另立：`buildBar` / `sendChat` 都在 :mod:`js_chat`（贴 250 行上限），本可以
「包一层同名函数」，但**走查实测这条路不通**：`#chatinput` 是 markup 里就有的静态
元素、`buildBar` 并不是每次重画都再跑一遍，包它等于什么都没挂上（第一次走查输入
框上 `oninput` 仍是 null、localStorage 里一条草稿都没有）。

改用**事件委托**（`document` 捕获阶段）：不管输入栏被重建多少次、由谁建，敲键都
会冒到 document —— 同一份实现，不依赖任何内部函数的调用时机。

四处钩子各管一件事：
- ``input`` → 存（防抖 250ms，大段粘贴不卡）；
- ``focusin`` → 需要时填回（点进输入框就看到没发出去的话）；
- ``keydown`` 回车 / ``click`` 发送键 → 真发之前清（**只在有内容时清**：空回车
  啥也没发，不该顺手抹掉草稿）；
- ``chatScroll`` 渲染钩子 → 重画（切视图回来、切会话）之后也填回一次。

草稿按**会话**分 key（复用 :mod:`js_chat_store` 的 ``chatKey()``）——切会话不该
把 A 会话里打了一半的话带进 B 会话，那等于对着错的人说错的事。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_DRAFT"]

JS_CHAT_DRAFT = r"""// 存草稿用 chatKey() 而不是固定 key：一处状态一个真源，草稿跟着它那段对话走。
function chatDraftKey() { return chatKey() + ".draft"; }

var chatDraftTimer = null;
function chatDraftSave() {
  const ta = $("#chatinput");
  if (!ta) return;
  clearTimeout(chatDraftTimer);
  // 防抖 250ms：每次敲键都写 localStorage 会让大段粘贴变卡。
  chatDraftTimer = setTimeout(() => {
    try {
      if (!ta.value) localStorage.removeItem(chatDraftKey());
      else localStorage.setItem(chatDraftKey(), ta.value);
    } catch (e) { /* 隐私模式写不了就算了，不影响打字 */ }
  }, 250);
}

function chatDraftClear() {
  clearTimeout(chatDraftTimer);
  chatDraftTimer = null;
  try { localStorage.removeItem(chatDraftKey()); } catch (e) {}
}

function chatDraftRestore() {
  const ta = $("#chatinput");
  if (!ta || ta.value) return;  // 已经有人打了字就别覆盖
  let saved = "";
  try { saved = localStorage.getItem(chatDraftKey()) || ""; } catch (e) { saved = ""; }
  if (!saved) return;
  ta.value = saved;
  ta.dispatchEvent(new Event("input", {bubbles: true}));  // 让输入框按行高自己长高
}

function chatDraftHasText() {
  const ta = $("#chatinput");
  return !!(ta && ta.value.trim());
}

document.addEventListener("input", (e) => {
  if (e.target && e.target.id === "chatinput") chatDraftSave();
}, true);

document.addEventListener("focusin", (e) => {
  if (e.target && e.target.id === "chatinput") chatDraftRestore();
}, true);

document.addEventListener("keydown", (e) => {
  // Shift+回车是换行（buildBar 自己处理），只有裸回车才是发送。
  if (e.key === "Enter" && !e.shiftKey && e.target && e.target.id === "chatinput"
      && chatDraftHasText()) chatDraftClear();
}, true);

document.addEventListener("click", (e) => {
  const send = e.target && e.target.closest ? e.target.closest("#chatsend") : null;
  if (send && chatDraftHasText()) chatDraftClear();
}, true);

// 脚本已解析完时 markup 就在了，先填一次；之后靠 chatScroll 钩子与 focusin 兜。
setTimeout(chatDraftRestore, 0);
"""
