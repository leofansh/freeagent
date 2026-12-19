"""对话内搜索（V1.132）：Ctrl/Cmd+F 在对话里搜历史、逐条跳转。

为什么不依赖浏览器原生 Ctrl+F：浏览器只搜当前 DOM，而对话历史是滚动容器
里的动态内容，原生搜不出「第 3 / 12 条」；自己实现才能给计数和循环跳转。

为什么高亮前必须还原原文：反复搜索若不先撤掉上一次的 <mark>，会从 mark
里再套 mark，越搜越乱。原文存进 dataset.faOrig，还原时一份真源。

所有拼接走 textContent / createTextNode，不走 innerHTML（V1.117 的教训：
对话正文来自人和模型，进 innerHTML 就是注入面）。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_SEARCH"]

JS_CHAT_SEARCH = r"""// 对话内搜索（V1.132）：在 #chatlog 前插一条搜索框，逐条高亮命中。
// 对话工具（V1.149）也挂在这里：搜索 / 清空 / 多选删除同属「对这段对话做事」，
// 一起收进"…"。V1.178 起这颗「···」挂在页头槽位 #chat-tools-slot，不再悬浮
// 压住 .chat 右上角 —— 多选工具条一到顶部就会把它挤到边缘。
let faSearchHits = [];
let chatToolsBound = false;

// chatDelegate() 已搬到 ``js_chat_delegate.py``（V1.183）：确认卡要做成能放
// 勾选框的自建弹窗，本文件已经贴着 250 行上限，再长就装不下了。


function chatToolsMount() {
  // 挂在页头槽位（V1.178）：槽位在静态 nav 里，不随 #root 重绘；
  // 位置稳定，多选工具条 / 顶部横幅都不会再和「···」抢同一块地。
  const slot = $("#chat-tools-slot");
  if (!slot || $("#chat-tools")) return;
  const box = el("div", "chat-tools");
  box.id = "chat-tools";
  box.hidden = typeof view !== "undefined" && view !== "chat";
  const btn = el("button", "btn ghost", "···");
  btn.id = "chat-more-btn";
  btn.title = "对话工具：搜索 / 清空 / 多选";
  btn.setAttribute("aria-haspopup", "true");
  btn.setAttribute("aria-expanded", "false");
  const menu = el("div", "menu-pop chat-tool-menu");
  menu.id = "chat-tool-menu";
  menu.hidden = true;
  const add = (label, fn) => {
    const b = el("button", null, label);
    b.onclick = () => {
      menu.hidden = true; btn.setAttribute("aria-expanded", "false"); fn();
    };
    menu.appendChild(b);
    return b;
  };
  // 派活只有输入栏那一枚「派活」按钮（V1.180）：它先认项目 / 填目录，再把确认与
  // 派发交给同一份实现；这里不再摆一个更弱的旧入口，同一个动作不设两个门。
  // 工作区 / 产物默认收起（V1.159）：开合统一走 chatPanelToggle，
  // 菜单文案每次打开都按当前状态刷新，免得写着"打开"点了却关掉。
  const railItem = add("打开工作区", () => chatPanelToggle("rail"));
  const sideItem = add("打开产物", () => chatPanelToggle("side"));
  add("查找对话内容（Ctrl+F）", chatSearchOpen);
  // 开一条新线：旧会话一行不删。脏状态（旧指代悬空）下这是界面上的自救入口，
  // 不必再去翻会话列表或改库（V1.515）。
  add("新开一条会话", async () => {
    try {
      const res = await api("/api/sessions/new", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: "" }) });
      // 后端已把位置挪到新线；前端必须跟着换 key、清内存消息，
      // 否则 load("chat") 仍读旧会话的 localStorage，旧流水残留（V1.521）。
      const sid = res && res.conversation && res.conversation.id;
      if (sid) chatUseSession(sid);
      history_ = [];
      toast("已开新会话");
      await load("chat");
    } catch (e) {
      toast("开新会话失败：" + e.message);
    }
  });
  if (history_.length) {
    add("清空对话", clearHistory);
    add("多选删除", chatEnterPick);
  }
  btn.onclick = (e) => {
    e.stopPropagation();
    const rail = $("#chat-rail"), side = $("#chat-side");
    if (rail && railItem) railItem.textContent = rail.hidden ? "打开工作区" : "收起工作区";
    if (side && sideItem) sideItem.textContent = side.hidden ? "打开产物" : "收起产物";
    menu.hidden = !menu.hidden;
    btn.setAttribute("aria-expanded", String(!menu.hidden));
  };
  box.appendChild(btn); box.appendChild(menu);
  slot.appendChild(box);
  if (!chatToolsBound) {
    chatToolsBound = true;
    // 监听只绑一次，回调现查当前节点而不捕获挂载那次的 menu/btn ——
    // 挂点曾随 .chat 一起被 root.innerHTML="" 重建过（V1.160 的教训），
    // 捕获旧节点会让 Esc / 点外关闭永久失效。现在槽位在 nav 里不随重绘，
    // 但保留现查：挂点再变时监听不必跟着改。
    document.addEventListener("click", (e) => {
      const b = $("#chat-tools");
      if (b && !b.contains(e.target)) {
        const m = $("#chat-tool-menu"), mb = $("#chat-more-btn");
        if (m) m.hidden = true;
        if (mb) mb.setAttribute("aria-expanded", "false");
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        const m = $("#chat-tool-menu"), mb = $("#chat-more-btn");
        if (m) m.hidden = true;
        if (mb) mb.setAttribute("aria-expanded", "false");
      }
    });
  }
}

let faSearchIdx = -1;

function chatSearchOpen() {
  if ($("#fa-search")) { $("#fa-search-inp").focus(); return; }
  const log = $("#chatlog");
  if (!log || !log.parentNode) return;
  const bar = el("div", "fa-search");
  bar.id = "fa-search";
  const inp = el("input");
  inp.id = "fa-search-inp";
  inp.type = "search";
  inp.placeholder = "搜这段对话（Enter 下一条，Esc 关闭）";
  const cnt = el("span", "fa-search-cnt");
  cnt.id = "fa-search-cnt";
  const prev = el("button", "btn ghost", "上一条");
  const next = el("button", "btn ghost", "下一条");
  const close = el("button", "btn ghost", "关闭");
  prev.onclick = () => chatSearchStep(-1);
  next.onclick = () => chatSearchStep(1);
  close.onclick = chatSearchClose;
  inp.oninput = () => chatSearchRun(inp.value);
  inp.onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); chatSearchStep(e.shiftKey ? -1 : 1); }
    else if (e.key === "Escape") { e.preventDefault(); chatSearchClose(); }
  };
  bar.appendChild(inp); bar.appendChild(cnt); bar.appendChild(prev);
  bar.appendChild(next); bar.appendChild(close);
  log.parentNode.insertBefore(bar, log);
  inp.focus();
}

function chatSearchClear() {
  document.querySelectorAll(".msg .bubble").forEach((b) => {
    if (b.dataset.faOrig !== undefined) {
      b.textContent = b.dataset.faOrig;  // 还原原文，撤掉所有 <mark>
      delete b.dataset.faOrig;
    }
  });
  faSearchHits = [];
  faSearchIdx = -1;
}

function chatSearchRun(q) {
  chatSearchClear();  // 先还原上一次高亮，否则 <mark> 会嵌套
  const cnt = $("#fa-search-cnt");
  if (!q) { if (cnt) cnt.textContent = ""; return; }
  const needle = q.toLowerCase();
  document.querySelectorAll(".msg .bubble").forEach((b) => {
    const raw = b.textContent || "";
    const lower = raw.toLowerCase();
    if (lower.indexOf(needle) === -1) return;
    b.dataset.faOrig = raw;  // 原文存一份，关闭 / 下次搜索时还原
    let from = 0;
    let pos = lower.indexOf(needle, from);
    while (pos !== -1) {
      if (pos > from) b.appendChild(document.createTextNode(raw.slice(from, pos)));
      const m = el("mark", "fa-hit");
      m.textContent = raw.slice(pos, pos + q.length);  // 动态文本走 textContent
      b.appendChild(m);
      from = pos + q.length;
      pos = lower.indexOf(needle, from);
      faSearchHits.push({ bubble: b, mark: m });
    }
    if (from < raw.length) b.appendChild(document.createTextNode(raw.slice(from)));
  });
  if (cnt) cnt.textContent = faSearchHits.length
    ? "1 / " + faSearchHits.length : "没有命中";
  faSearchIdx = faSearchHits.length ? 0 : -1;
  chatSearchMark();
}

function chatSearchMark() {
  faSearchHits.forEach((h, i) => h.mark.classList.toggle("fa-hit-cur", i === faSearchIdx));
}

function chatSearchStep(dir) {
  if (!faSearchHits.length) return;
  faSearchIdx = (faSearchIdx + dir + faSearchHits.length) % faSearchHits.length;
  chatSearchMark();
  const h = faSearchHits[faSearchIdx];
  if (h && h.mark.scrollIntoView) h.mark.scrollIntoView({ block: "center", behavior: "smooth" });
  const cnt = $("#fa-search-cnt");
  if (cnt) cnt.textContent = (faSearchIdx + 1) + " / " + faSearchHits.length;
}

function chatSearchClose() {
  chatSearchClear();
  const bar = $("#fa-search");
  if (bar && bar.parentNode) bar.parentNode.removeChild(bar);
}

// Ctrl/Cmd+F 只在对话视图接管，别的视图让浏览器自己搜。
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "f") return;
  if (typeof view !== "undefined" && view !== "chat") return;
  e.preventDefault();
  chatSearchOpen();
});"""
