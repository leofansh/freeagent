"""对话消息的逐个操作（豆包式：复制 / 编辑 / 删除）。

## 为什么另立一个模块

``js_chat.py`` 正好贴着 250 行守卫，塞不进 paint 钩子；而这三个操作是
独立功能域，靠**事件委托**就能覆盖所有渲染时机（首屏回放 / sendChat
新增 / 切会话重建），不必改那个文件。它们也只动界面与 localStorage，
不碰引擎会话、不碰 .git 快照 —— 契约 11.12.8 把「撤销代码」归引擎，
这里做的是「删掉界面上这几句话」，两件事不能混。

## 为什么删除 / 编辑必须复用 js_chat_select 的 chatPickDelete

history_ 是唯一真源，截断它的代码只应有一份（lens L3）。多选删除已经
实现了「filter 只删勾的那条」与「slice 删这条及之后」两条路径，还顺手
重建指代基线（lastItemIds）。这里若自己写一遍 history_ 截断，两份迟早
漂移，人的一句「第二个」就会指向已经被删掉的那批。

## 下标映射（lens L4：可观察事实不从形状推断）

``#chatlog`` 的子节点不全是 history 项：规则层横幅 ``.chat-status`` 是
``prepend`` 进去的提示条，欢迎区也不是历史。故先 filter 只留
``.msg`` / ``.chips``，再取 indexOf，绝不拿 DOM 的裸 childIndex 当下标。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_MSG_ACTIONS"]

JS_CHAT_MSG_ACTIONS = r"""
// 顶层监听一次即可（与 js_chat_search 的 Ctrl+F 监听同一形态）。closest
// 在按钮 / 文本所在的元素上都能命中所属 .msg，故 hover 到工具条自身也不会
// 重复挂载。
document.addEventListener("mouseover", (e) => {
  const row = e.target.closest ? e.target.closest("#chatlog > .msg") : null;
  if (row && !row.querySelector(".msg-acts")) chatMsgAttach(row);
});

function chatMsgRowIndex(row) {
  const log = $("#chatlog");
  if (!log) return -1;
  const rows = [...log.children].filter(
    (c) => c.classList.contains("msg") || c.classList.contains("chips")
  );
  return rows.indexOf(row);
}

function chatMsgAttach(row) {
  // 多选模式下勾选才是唯一交互，这组按钮会让「删所选」的锚点变乱。
  if (typeof chatPickMode !== "undefined" && chatPickMode) return;
  const idx = chatMsgRowIndex(row);
  if (idx < 0 || !history_[idx]) return;
  const acts = el("div", "msg-acts");

  const copy = el("button", "msg-act", "⧉");
  copy.title = "复制这条消息";
  copy.onclick = async (e) => {
    e.stopPropagation();
    const bubble = row.querySelector(".bubble");
    const text = bubble ? bubble.textContent : "";
    if (!text) { toast("这条消息没有可复制的文字"); return; }
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制这条消息");
    } catch (err) {
      // 非安全上下文 / 没给剪贴板权限时 API 会抛，降级到老接口；
      // 两条路都不通就如实说失败，不装作复制成功（fail-closed）。
      try {
        const ta = el("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand("copy");
        ta.remove();
        if (!ok) throw new Error("execCommand returned false");
        toast("已复制这条消息");
      } catch (err2) {
        toast("复制没成功：浏览器没给剪贴板权限");
      }
    }
  };
  acts.appendChild(copy);

  // 编辑只对「我说的」有意义：bot 的答复改了也不会重问，摆出来是误导。
  if (history_[idx].who === "me") {
    const edit = el("button", "msg-act", "✎");
    edit.title = "编辑这条消息（会删掉它和它之后的所有消息）";
    edit.onclick = async (e) => {
      e.stopPropagation();
      const bubble = row.querySelector(".bubble");
      const text = bubble ? bubble.textContent : "";
      const n = history_.length - idx;
      if (!confirm("编辑这条会删掉它和之后的 " + n +
                   " 条消息，并把原文填回输入框。继续？")) return;
      await chatPickDelete(idx);
      // load("chat") 已 resolve，#chatinput 必是新渲染的那一个；直接
      // 回填，不用 setTimeout 猜 api 延迟，也不用 observer 兜时机。
      const ta = $("#chatinput");
      if (ta) {
        ta.value = text;
        ta.focus();
        ta.dispatchEvent(new Event("input"));
      }
    };
    acts.appendChild(edit);
  }

  // 重新生成只对**最后一条答复**有意义（豆包 / ChatGPT 同款）：改中间的答复等于
  // 重放一段早已过去的对话，还得把它之后的全部消息一起删掉。所以只给最后一条
  // bot 挂这枚 ↻，并且必须走 chatPickDelete 的 slice 路径截断（不自己动 history_）。
  // 「最后一条」不能按 history_ 的长度判：答复后面常跟着一行 chips（建议行），
  // 那才是 history_ 的最后一项 —— 用长度判会让 ↻ 永远不出现。
  let lastBot = -1;
  history_.forEach((m, i) => { if (m.who === "bot") lastBot = i; });
  if (history_[idx].who === "bot" && idx === lastBot) {
    const regen = el("button", "msg-act", "↻");
    regen.title = "重新生成这条答复（把你上一句话重新发一次）";
    regen.onclick = async (e) => {
      e.stopPropagation();
      // 往上找最近的一条「我说的」：chips（建议行）也在 history_ 里，
      // 直接取 idx - 1 会拿到一条建议行，重发的就是别的东西。
      // 起点用 lastBot 而不是 idx：按钮挂在 DOM 行上，而截断吃的是 history_
      // 的下标 —— 两者只有在「每次都按 history_ 顺序整块渲染」时才一致，
      // 真机实测不一致过一次（截到了上上句）。从 lastBot 往上找，语义自洽。
      let u = lastBot - 1;
      while (u >= 0 && history_[u].who !== "me") u--;
      if (u < 0) { toast("这条答复前面没有你说的话，重不了"); return; }
      const text = history_[u].text;
      // 先截断再重发：顺序反了会把旧答复留在屏幕上，跟新答复并排。
      await chatPickDelete(u);
      const ta = $("#chatinput");
      if (!ta) return;
      ta.value = text;
      ta.dispatchEvent(new Event("input"));
      sendChat();
    };
    acts.appendChild(regen);
  }

  const del = el("button", "msg-act", "✕");
  del.title = "删除这条消息";
  del.onclick = (e) => {
    e.stopPropagation();
    if (!confirm("删除这条消息？删了找不回来。")) return;
    chatPicked.clear();
    chatPicked.add(idx);
    chatPickDelete(null);
  };
  acts.appendChild(del);

  row.appendChild(acts);
}
"""
