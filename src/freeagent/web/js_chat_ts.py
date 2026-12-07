"""消息时间戳（V1.190）。

两件事各只有一处可做，所以这一层只动两处：

1. **写入**：`addMsg` 里 `history_.push(...)` 之后立刻 `chatSave` —— 全仓只有这一条
   把「一条新消息」写进历史。覆盖同名 `addMsg`（`js_chat.py` 贴 250 行上限，
   加不了一行），在它返回后给**刚进历史的那一条**补 `ts` 并再存一次。
   为什么不改成覆盖 `chatSave`：切会话 / 迁移也会调 `chatSave`，那里的末尾是
   **旧消息**，补 `ts` 等于给它编一个「刚刚说的」时间 —— 撒谎。
2. **渲染**：统一 `chatTsPaint()`，按 `chatMsgRowIndex(row)` 取 `history_` 下标 ——
   与消息级操作（V1.177）用**同一份**下标映射。V1.188 踩过：DOM 行下标与
   `history_` 下标会错位一次，两份各算一遍迟早对不上。

老历史没有 `ts` 就不显示时间（不猜、不按顺序补）—— 可观察事实只给真有的。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_TS"]

JS_CHAT_TS = r"""// 同刻定序不靠猜：ts 由写入那一刻记下（addMsg 包装），回放只读不编。
var addMsgTsBase = addMsg;
addMsg = function (who, text, cls, items, store, meta) {
  const m = addMsgTsBase(who, text, cls, items, store, meta);
  if (store !== false) {
    const last = history_[history_.length - 1];
    // 只补「人话 / 答复」两条 —— chips 是建议行，不是谁说的话。
    if (last && !last.ts && (last.who === "me" || last.who === "bot")) {
      last.ts = new Date().toISOString();
      chatSave(history_);  // base 里已经存过一次（那次没有 ts），这里补存
    }
  }
  return m;
};

function chatTsLabel(ts) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return "";
  const p = (n) => (n < 10 ? "0" : "") + n;
  // 当天只写时分；跨天补上「月-日」，否则昨天 14:32 与今天 14:32 分不开。
  const hm = p(d.getHours()) + ":" + p(d.getMinutes());
  return d.toDateString() === new Date().toDateString()
    ? hm
    : (p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + hm);
}

function chatTsPaint() {
  const log = $("#chatlog");
  if (!log) return;
  Array.from(log.children).forEach((row) => {
    if (!row.classList || !row.classList.contains("msg")) return;  // chips 不挂时间
    if (row.querySelector(".msg-ts")) return;                      // 已经画过就不重复追加
    const idx = typeof chatMsgRowIndex === "function" ? chatMsgRowIndex(row) : -1;
    const item = idx >= 0 ? history_[idx] : null;
    const ts = item && item.ts;
    if (!ts) return;  // 老历史没记过时间：不显示，也不拿相邻条目的时间凑
    row.appendChild(el("div", "msg-ts", chatTsLabel(ts)));
  });
}
"""
