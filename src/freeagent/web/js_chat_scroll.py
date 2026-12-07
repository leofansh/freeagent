"""对话的滚动跟随与「回到最新」浮标（V1.189）。

为什么另立：``chatScroll`` 定义在 :mod:`js_chat`（贴 250 行上限），本版要**接管
它的行为**（从「永远滚到底」改成「黏在底部才跟随」）。同名函数声明在它之后
拼装即覆盖，比往 :mod:`js_chat` 里塞逻辑安全 —— 那边再加一行就红。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_SCROLL"]

JS_CHAT_SCROLL = r"""// V1.189：滚到底这件事要分两种人 —— 正在看最新的人、往上翻旧消息的人。
// 修前 chatScroll 无条件 scrollTop = scrollHeight：往上翻看历史时来一条答复就把
// 人拽回底部（豆包 / ChatGPT 都不这么干）。这里接管同名函数：黏在底部才跟随，
// 否则只在输入栏上方挂一枚「↓ 回到最新」浮标，人来点才回去。
let chatStick = true;   // 是否跟随到底
let chatPending = 0;    // 没看见的新内容条数（浮标上的计数）
let chatSeenH = 0;      // 上次见到的 scrollHeight，用来认出「涨了 = 有新内容」
let chatLogRef = null;  // 认住当前那个 #chatlog：整块重建就复位黏性

function chatAtBottom(log) {
  // 阈值 80px：留一行半的余量，手抖滚一下不至于把跟随关掉。
  return log.scrollHeight - log.scrollTop - log.clientHeight < 80;
}

function chatBellMount() {
  const wrap = document.querySelector(".chat");
  if (!wrap) return null;
  let b = document.getElementById("chat-bell");
  if (b) return b;
  b = el("button", "chat-bell", "↓ 回到最新");
  b.id = "chat-bell";
  b.hidden = true;
  b.onclick = () => { chatStick = true; chatPending = 0; chatScroll(); };
  wrap.appendChild(b);
  return b;
}

function chatBellPaint() {
  const log = $("#chatlog");
  const b = chatBellMount();
  if (!b) return;
  const show = !!log && !(chatStick && chatAtBottom(log));
  b.hidden = !show;
  if (!show) return;
  b.textContent = chatPending > 0 ? "↓ " + chatPending + " 条新内容" : "↓ 回到最新";
  // 浮标贴输入栏上沿：输入框会随行高长到 140px（ta.oninput），写死 bottom 会在
  // 两行以上时压住输入框，所以每次画的时候现算高度。
  const bar = document.querySelector(".chat .chatbar");
  b.style.bottom = ((bar ? bar.offsetHeight : 90) + 14) + "px";
}

function chatScroll() {
  const log = $("#chatlog");
  if (!log) return;
  if (log !== chatLogRef) { chatLogRef = log; chatStick = true; chatPending = 0; chatSeenH = 0; }
  const grew = log.scrollHeight !== chatSeenH;
  chatSeenH = log.scrollHeight;
  if (chatStick) {
    log.scrollTop = log.scrollHeight;
    chatPending = 0;
  } else if (grew) {
    chatPending += 1;  // addMsg / addChips 各调一次，一条算一次
  }
  // 时间戳跟着「有新行」这一处刷（V1.190）：addMsg / addChips 之后都会走到这里，
  // 回放也是——比再挂一个 MutationObserver 省，也不会漏掉任何渲染时机。
  if (typeof chatTsPaint === "function") chatTsPaint();
  // 长答复折叠同理（V1.191）：先在 DOM 里排好版才量得到 scrollHeight。
  if (typeof chatFoldPaint === "function") chatFoldPaint();
  // 草稿填回也挂这儿（V1.191）：切视图回来 / 切会话都会整块重画，输入框里的字被
  // 清掉；重画之后补一次，人不用重打。
  if (typeof chatDraftRestore === "function") chatDraftRestore();
  chatBellPaint();
}

// scroll 不冒泡，只能捕获阶段听；#chatlog 每次 renderChatShell 都重建，
// 所以绑在 document 上 —— 不必跟着重建重绑，也不会留下指向上一个容器的监听。
document.addEventListener("scroll", (e) => {
  const log = document.getElementById("chatlog");
  if (!log || e.target !== log) return;
  chatStick = chatAtBottom(log);
  if (chatStick) chatPending = 0;
  chatBellPaint();
}, true);
"""
