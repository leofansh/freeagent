"""对话页项目面板（V1.165；V1.167 简化入口）：选项目 + 选本地文件夹建档。

目录浏览复用 `/api/agent/dirs` 与同一写入口 `project_save`，不是第二真源（12.1.1）。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_PROJECTS"]

JS_CHAT_PROJECTS = r"""// 对话页项目面板（V1.165；V1.167 简化入口）：列项目 + 选本地文件夹建档。
// 与工作台共用同一组端点（projects / project_save / project_select / dirs），
// 只在这里另画视图层，写入口仍只有一个。

let chatProjItems = [];  // 项目清单
let chatProjId = "";     // 当前选中
let chatProjBtn = null;  // 触发按钮
let chatProjBound = false;

function chatProjButtonPaint() {
  if (!chatProjBtn) return;
  const cur = chatProjItems.find((p) => p.id === chatProjId) || null;
  chatProjBtn.textContent = cur ? (cur.name || cur.directory || "未命名") : "选项目";
  chatProjBtn.title = cur ? (cur.directory || "") : "选择或新建项目";
}

function chatProjToggle(force) {
  const p = $("#chat-proj-panel");
  if (!p) return;
  const show = force != null ? force : p.hidden;
  p.hidden = !show;
  if (show) chatProjRender();
}

// 点外面/Esc 关闭只绑一次；回调里现查节点（root.innerHTML 重建会让旧捕获失效，V1.160）。
function chatProjBindClose() {
  if (chatProjBound) return;
  chatProjBound = true;
  document.addEventListener("click", (e) => {
    const p = $("#chat-proj-panel"), wrap = $(".chat-proj-wrap");
    if (p && !p.hidden && wrap && !wrap.contains(e.target)) p.hidden = true;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { const p = $("#chat-proj-panel"); if (p) p.hidden = true; }
  });
}

function chatProjMount(btn, projects, currentId) {
  chatProjBtn = btn;
  chatProjItems = projects || [];
  chatProjId = currentId || "";
  chatProjButtonPaint();
  if ($("#chat-proj-panel")) return;
  // 按钮外裹一层相对定位容器，面板挂这里——button 里不能放交互式后代。
  const wrap = el("span", "chat-proj-wrap");
  btn.parentNode.insertBefore(wrap, btn);
  wrap.appendChild(btn);
  const panel = el("div", "chat-proj-menu"); panel.id = "chat-proj-panel";
  panel.hidden = true;
  // 面板内点击拦在这层，不冒泡到 document 的「点外面关闭」；重绘后旧节点脱离
  // DOM，wrap.contains 会误判（V1.160）。面板内无「点了关闭」交互。
  panel.addEventListener("click", (ev) => ev.stopPropagation());
  wrap.appendChild(panel);
  btn.onclick = (ev) => { ev.stopPropagation(); chatProjToggle(); };
  chatProjBindClose();
}

function chatProjRender() {
  const p = $("#chat-proj-panel");
  if (!p) return;
  p.innerHTML = "";
  const filter = el("input"); filter.type = "text";
  filter.id = "chat-proj-filter"; filter.placeholder = "搜索项目名或目录…";
  p.appendChild(filter);
  const list = el("div", "chat-proj-list"); list.id = "chat-proj-list";
  p.appendChild(list);
  const drawList = () => {
    list.innerHTML = "";
    const q = (filter.value || "").trim().toLowerCase();
    const hits = chatProjItems.filter((it) => !q ||
      (it.name || "").toLowerCase().includes(q) ||
      (it.directory || "").toLowerCase().includes(q));
    if (!hits.length) {
      list.appendChild(el("div", "note",
        chatProjItems.length ? "没有匹配的项目" : "还没有项目档案"));
      return;
    }
    const row = (it) => {
      const denied = it.allowed === false;
      const r = el("button", "chat-proj-item");
      const lock = denied ? " 🔒未授权" : "";
      r.appendChild(el("div", "chat-proj-name",
        (it.id === chatProjId ? "✓ " : "") + esc(it.name || it.directory || "未命名") + lock));
      r.appendChild(el("div", "chat-proj-dir", esc(it.directory || "")));
      // 未授权项不直接派发，先显式授权再选中（V1.254 选择/授权拆分）。
      r.onclick = () => denied ? chatProjAuthorizeSelect(it) : chatProjSelect(it.id);
      return r;
    };
    // 已授权置顶为主列表；未授权收进折叠组，不抢常用项的主路径。
    hits.filter((it) => it.allowed !== false).forEach((it) => list.appendChild(row(it)));
    const denied = hits.filter((it) => it.allowed === false);
    if (denied.length) {
      const head = el("button", "chat-proj-group",
        "🔒 未授权项目（" + denied.length + "）");
      const dbox = el("div", "chat-proj-denied"); dbox.hidden = true;
      head.onclick = () => { dbox.hidden = !dbox.hidden; };
      denied.forEach((it) => dbox.appendChild(row(it)));
      list.appendChild(head); list.appendChild(dbox);
    }
  };
  filter.oninput = drawList;
  drawList();

  const acts = el("div", "chat-proj-acts");
  const none = el("button", "chat-proj-act", "不使用项目");
  none.onclick = () => chatProjSelect("");
  acts.appendChild(none);
  // 只留「选本地文件夹」建档入口（V1.167）：旧新建表单也走 project_save，只差名字/备注。
  const fromDir = el("button", "chat-proj-act", "📁 选择本地文件夹");
  fromDir.onclick = () => chatProjBrowse();
  acts.appendChild(fromDir);
  // 改名/备注只对已选中项目可用，表单在 js_chat_project_edit（本文件已贴体积上限）。
  const edit = el("button", "chat-proj-act", "改名 / 备注");
  edit.onclick = () => chatProjEditOpen();
  acts.appendChild(edit);
  p.appendChild(acts);

  const area = el("div", "chat-proj-area"); area.id = "chat-proj-area";
  p.appendChild(area);
}

async function chatProjSelect(id) {
  try {
    await post("/api/agent/project_select", { id: id });
    chatProjId = id;
    chatProjButtonPaint();
    chatProjToggle(false);
    if (typeof chatSidePaint === "function") chatSidePaint();
    toast(id ? "已切项目" : "已不使用项目");
  } catch (e) { toast("切换失败：" + e.message); }
}

// 未授权项目：先显式加白（授权是独立动作），再选中。授权失败不静默落到旧线。
async function chatProjAuthorizeSelect(it) {
  try {
    await post("/api/delegate/projects", { allow_path: it.directory });
    await chatProjSelect(it.id);
  } catch (e) { toast("授权失败：" + e.message); }
}

// 建档写入口只此一个（V1.167 简化后只剩「选本地文件夹」一条路）：
// 名留空取目录末段，与工作台 wbBrowseImport 同一语义，project_save 负责校验目录。
// V1.254：新目录先显式授权再建档；已在白名单里的回执不挡选用。
async function chatProjSave(dir) {
  try {
    try { await post("/api/delegate/projects", { allow_path: dir }); }
    catch (e) { if (!/已经在白名单/.test(e.message)) { toast("授权失败：" + e.message); return; } }
    const res = await post("/api/agent/project_save", { directory: dir, name: "", note: "" });
    if (res.project) chatProjId = res.project.id;
    await chatProjReload(); chatProjToggle(false); toast("已授权并选用");
  } catch (e) { toast("建档失败：" + e.message); }
}

// 建档/切换后重拉清单：选中态来自服务端，前端不自己拼 id（一个事实一个写入口）。
async function chatProjReload() {
  try {
    const data = await api("/api/agent/projects");
    chatProjItems = data.projects || [];
    chatProjId = data.project_id || chatProjId;
  } catch (e) { /* 清单读不到不挡已完成的写入，下次打开面板再试 */ }
  chatProjButtonPaint();
  if (typeof chatSidePaint === "function") chatSidePaint();
}

// -- 轻量目录浏览（复用 /api/agent/dirs） ------------------------------------ //

function chatProjBrowse() {
  const area = $("#chat-proj-area");
  if (!area) return;
  area.innerHTML = ""; area.hidden = false;
  chatProjDirsLoad("");
}

async function chatProjDirsLoad(path) {
  const area = $("#chat-proj-area");
  if (!area) return;
  area.textContent = "读目录…";
  let data;
  try { data = await api("/api/agent/dirs?path=" + encodeURIComponent(path || "")); }
  catch (e) { area.textContent = "读不出来：" + e.message; return; }
  area.innerHTML = "";
  if (data.parent) {
    const up = el("button", "chat-proj-dirrow", ".. 上一级");
    up.onclick = () => chatProjDirsLoad(data.parent);
    area.appendChild(up);
  }
  area.appendChild(el("div", "chat-proj-dircrumb", esc(data.path || "")));
  // 快捷位置 + 盘符：跨盘纯点击是目录选择器的基本预期。
  // 后端 /api/agent/dirs 早返回 places/drives，工作台浏览也早画了同款，
  // 轻量面板不画就只能手输绝对路径跨盘（V1.167 走查发现的缺口）。点下去仍走
  // 同一个 chatProjDirsLoad → 同一道 resolve_workdir 校验，不是第二条写入路径。
  const quick = el("div", "chips");
  (data.places || []).forEach((pl) => {
    const b = el("button", "chip", esc(pl.label || pl.path));
    b.onclick = () => chatProjDirsLoad(pl.path);
    quick.appendChild(b);
  });
  (data.drives || []).forEach((d) => {
    const b = el("button", "chip", esc(d));
    b.onclick = () => chatProjDirsLoad(d);
    quick.appendChild(b);
  });
  if (quick.childNodes.length) area.appendChild(quick);
  const pathInput = el("input"); pathInput.type = "text"; pathInput.value = data.path || "";
  pathInput.placeholder = "粘贴绝对路径回车跳转";
  pathInput.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); chatProjDirsLoad(pathInput.value.trim()); }
  };
  area.appendChild(pathInput);
  const filter = el("input"); filter.type = "text"; filter.placeholder = "过滤当前层…";
  const list = el("div", "chat-proj-dirlist");
  area.appendChild(filter); area.appendChild(list);
  const draw = () => {
    list.innerHTML = "";
    const q = (filter.value || "").trim().toLowerCase();
    const hits = (data.items || []).filter((n) => !q || n.toLowerCase().includes(q));
    if (!hits.length) list.appendChild(el("div", "note", "这一层没有匹配的文件夹"));
    const sep = (data.path || "").indexOf(String.fromCharCode(92)) >= 0
      ? String.fromCharCode(92) : "/";
    const base = (data.path || "").endsWith(sep) ? data.path : (data.path || "") + sep;
    hits.forEach((name) => {
      const row = el("button", "chat-proj-dirrow", esc(name));
      row.title = base + name;
      row.onclick = () => chatProjDirsLoad(base + name);
      list.appendChild(row);
    });
  };
  filter.oninput = draw; draw();

  const row = el("div", "chat-proj-formrow");
  const use = el("button", "btn primary", "授权并选用此目录");
  use.onclick = () => chatProjSave(data.path);
  const back = el("button", "btn", "返回项目列表");
  back.onclick = () => chatProjRender();
  row.appendChild(use); row.appendChild(back);
  area.appendChild(row);
}
"""
