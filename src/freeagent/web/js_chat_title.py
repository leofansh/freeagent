"""会话自动命名（V1.187，对标豆包 / WorkBuddy 的默认行为）。

为什么另立：``js_chat_sessions.py`` 已贴 250 行上限（本轮插入调用后到 252），
而「给会话起名字」与「画左栏 / 切会话」是两件事 —— 按 V1.161 / V1.162 / V1.175
同一拆法另立。左栏两行都写「未命名」时人根本分不出哪条是哪件事，豆包与
WorkBuddy 都是「第一句话就是标题」。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_TITLE"]

JS_CHAT_TITLE = r"""
// 会话自动命名（V1.187）：只在会话还没名字时动手。
// 名字从哪来：优先本会话里第一句人话（localStorage 的 history_）；派活那条路径
// 没有聊天消息（brief 不进 history_），就由调用方给一句兜。截 16 字、压成一行
// —— 左栏一行放得下。只认「空 / 新会话 / 未命名」三种占位名；人自己改过的名字
// 一个字都不碰（改名仍只走 session_rename 一个写入口）。
async function chatAutoTitle(rows, fallback) {
  let list = rows;
  if (!list) {
    try {
      const st = await api("/api/agent/state");
      const ss = st && st.sessions;
      if (!ss || !ss.available) return;
      list = ss.sessions || [];
    } catch (e) { return; }
  }
  const cur = (list || []).find((s) => s.id === chatSessionId);
  if (!cur) return;
  if (!/^(\s*|新会话|未命名)$/.test(String(cur.title || ""))) return;
  let text = "";
  const msgs = (typeof chatLoad === "function") ? (chatLoad() || []) : [];
  const first = msgs.find((m) => m.who === "me" && String(m.text || "").trim());
  if (first) text = String(first.text);
  else if (fallback) text = String(fallback);
  const title = text.replace(/\s+/g, " ").trim().slice(0, 16);
  if (!title) return;
  try { await post("/api/agent/session_rename", { id: chatSessionId, title: title }); }
  catch (e) { return; }  // 命名失败不影响会话本身，也不改界面上的占位名
  chatSessionsPaint();
}
"""
