"""对话左栏的两级会话列表（项目 → 会话）。

为什么独立成模块（V1.176）：``js_chat_shell.py`` 已 221 行，会话栏要再塞
两级列表 / 切会话 / 历史迁移，必然撞 250 行守卫。这里只做视图层，
写入全走既有端点（session_switch / session_new / session_import 等），
不复制后端逻辑（12.1.1 一份能力一份实现）。

一处真源：聊天历史按会话分 key（见 js_chat_store.py 的 chatKey()），
切会话只换 chatSessionId；引擎侧的会话由 prefs.session_id 与后端
EngineHost 持有，前端不另存一份。
"""

__all__ = ["JS_CHAT_SESSIONS"]

JS_CHAT_SESSIONS = r"""
// 历史会话迁移：老 key freeagent.chat.v1 有数据、但库里还没会话时，
// 建一条 hist: 会话承接。只搬一次（搬完删老 key）。
async function chatSessionsBoot() {
  try {
    const saved = localStorage.getItem(CHAT_KEY + ".current");
    chatSessionId = saved || "";
  } catch (e) { chatSessionId = ""; }

  let st;
  try { st = await api("/api/agent/state"); }
  catch (e) { return; }

  const pref = st && st.prefs ? String(st.prefs.session_id || "") : "";
  if (pref && pref !== chatSessionId) chatUseSession(pref);

  // 没有目录就读不到会话（sessions.available=false）——那不是「空」，
  // 也不是迁移时机：没有归属目录，建不出历史会话。
  const ss = st && st.sessions;
  if (!ss || !ss.available) return;
  const rows = ss.sessions || [];

  // V1.187：会话还没名字时，用第一句人话命名（豆包 / WorkBuddy 的默认行为 ——
  // 左栏两行都写「未命名」，人根本分不出哪条是哪件事）。只补「空 / 新会话 /
  // 未命名」，**人改过名的绝不覆盖**；写入仍只走 session_rename 一个口子。
  await chatAutoTitle(rows);

  let old = null;
  try {
    const raw = localStorage.getItem(CHAT_KEY);
    const data = raw ? JSON.parse(raw) : null;
    if (Array.isArray(data) && data.length) old = data;
  } catch (e) { return; }
  if (!old || rows.length) return;  // 有会话，或没有老消息：不迁移

  let imported;
  try {
    imported = await post("/api/agent/session_import", { title: "历史会话" });
  } catch (e) { return; }
  const sid = imported && imported.session ? imported.session.id : "";
  if (!sid) return;
  chatUseSession(sid);
  chatSave(old);
  try { localStorage.removeItem(CHAT_KEY); } catch (e) {}
}

// 左栏两级：项目（可点选） → 该项目下的会话（带日期 / 选中态）。
// 每个项目各拉一次 /api/agent/sessions?directory= —— 项目数上限 20，
// N+1 次只读请求可接受；后端只列目录、不读内容。
async function chatSessionsPaint() {
  const box = $("#chat-rail-body");
  if (!box) return;
  box.textContent = "";
  let data;
  try { data = await api("/api/agent/projects"); }
  catch (e) { box.appendChild(el("div", "hint", "工作区读不到：" + e.message)); return; }
  const list = (data.projects || []).slice(0, 20);
  if (!list.length) {
    box.appendChild(el("div", "hint", "还没有项目档案 —— 点输入栏的项目按钮选一个本地文件夹就能建档。"));
    return;
  }

  // 新建会话：归属当前目录（后端 session_new 自己从 prefs 解析）。
  const add = el("button", "btn ghost chat-rail-add", "＋ 新建会话");
  add.onclick = async () => {
    try {
      const res = await post("/api/agent/session_new", {});
      if (res && res.session && res.session.id) {
        await chatSessionSwitch(res.session.id);
        toast("已新建会话");
      }
    } catch (e) { toast("新建失败：" + e.message); }
  };
  box.appendChild(add);

  const wrap = el("div", "chat-rail-list");
  for (const p of list) {
    // 项目是分组头（豆包工作左栏两级：项目加粗一行，其下缩进排会话）。
    // 项目行不再套会话行的卡片底，避免两级视觉同级、层级糊掉。
    const group = el("div", "chat-rail-group");
    // 项目档案的目录字段叫 ``directory``（``/api/agent/projects`` 的输出见
    // ``_project_out``），不是 ``path``。写成 ``p.path`` 时值是 undefined →
    // 下面的目录参数变成空串 → 后端 ``agent_sessions`` 见到空目录会回退成
    // prefs 的目录（那是"当前项目"），于是**每个项目组都显示同一批会话**，
    // 两个项目看起来都有一条一样的会话与一样的旧委派读数（真机 13:38 的
    // 现场）。这不是"会话串了目录"，是左栏压根没按组目录去问。
    const headBtn = el("button", "chat-rail-item is-project", p.name || p.directory || "未命名");
    headBtn.title = p.directory || "";
    headBtn.onclick = async () => {
      try {
        await post("/api/agent/project_select", { id: p.id });
        toast("已切到「" + (p.name || p.directory) + "」");
        chatSidePaint();
      } catch (e) { toast("切换失败：" + e.message); }
    };
    group.appendChild(headBtn);
    wrap.appendChild(group);

    let sd;
    try {
      sd = await api("/api/agent/sessions?directory=" + encodeURIComponent(p.directory || ""));
    } catch (e) { sd = { available: false, reason: e.message, sessions: [] }; }
    if (!sd.available) {
      wrap.appendChild(el("div", "hint", sd.reason ? ("会话读不到：" + sd.reason) : "会话读不到"));
      continue;
    }
    const items = sd.sessions || [];
    if (!items.length) {
      // 旧轮次还没归进会话（派活自动建会话之前落下的）：别让它连同
      // 「活干了、界面却说没有」一起消失（V1.182）。
      if (!chatRailLoose(sd, p, wrap)) {
        wrap.appendChild(el("div", "hint", "这个项目还没有会话"));
      }
      continue;
    }
    for (const s of items) {
      const current = s.id === chatSessionId;
      const row = el("div", "chat-rail-item is-session");
      row.classList.toggle("is-current", current);
      row.title = s.title || "";

      const main = el("div", "chat-rail-sess-main");
      const label = el("span", "chat-rail-sess-title");
      label.textContent = s.title || "未命名";
      const date = el("span", "chat-rail-sess-date");
      date.textContent = s.updated_at ? when(s.updated_at) : "";
      main.appendChild(label); main.appendChild(date);
      row.appendChild(main);

      // 操作收进行尾一小块：平时隐去（同消息级按钮 hover 才露），
      // 不再把「改 / 删」两个裸按钮常驻在会话行上。
      const acts = el("div", "chat-rail-sess-acts");
      const ren = el("button", "chat-rail-sess-act", "改");
      ren.title = "重命名会话";
      ren.onclick = async (ev) => {
        ev.stopPropagation();
        const title = window.prompt("会话名称", s.title || "");
        if (title === null) return;
        try {
          await post("/api/agent/session_rename", { id: s.id, title: title });
          chatSessionsPaint();
        } catch (e) { toast("改名失败：" + e.message); }
      };
      const del = el("button", "chat-rail-sess-act", "删");
      del.title = "删除会话";
      del.onclick = async (ev) => {
        ev.stopPropagation();
        if (!window.confirm("删除会话「" + (s.title || "") + "」？历史对话仍按会话保留，不会一起删。")) return;
        try {
          await post("/api/agent/session_delete", { id: s.id });
          if (s.id === chatSessionId) chatUseSession("");
          chatSessionsPaint();
        } catch (e) { toast("删除失败：" + e.message); }
      };
      acts.appendChild(ren); acts.appendChild(del);
      row.appendChild(acts);

      row.onclick = () => chatSessionSwitch(s.id);
      wrap.appendChild(row);
    }
    chatRailLoose(sd, p, wrap);
  }
  box.appendChild(wrap);
}

// 目录上「没归进会话的旧委派」合成一条只读条目（V1.182）。
// 不造假会话 id、不补写库 —— 那些轮次与任何会话都没有对应关系。
// V1.185 删掉工作台之后，这条**不再把人指去一个不存在的页面**：它只是
// 一句如实读数（点一下把项目切过去，方便从输入栏接着派活），不承诺能回看。
// 读不到时后端给 readable=false，这里就什么都不摆（不拿 0 冒充「没有」）。
function chatRailLoose(sd, p, wrap) {
  const loose = sd && sd.loose;
  if (!loose || !loose.readable || !loose.count) return false;
  const row = el("div", "chat-rail-item is-session is-loose");
  row.title = "这些轮次没有会话归属（旧版派活留下的），点一下把项目切过来";
  const main = el("div", "chat-rail-sess-main");
  const label = el("span", "chat-rail-sess-title");
  label.textContent = "没归进会话的旧委派（" + loose.count + " 轮）";
  const date = el("span", "chat-rail-sess-date");
  date.textContent = loose.last ? when(loose.last) : "";
  main.appendChild(label); main.appendChild(date);
  row.appendChild(main);
  row.onclick = async () => {
    try {
      await post("/api/agent/project_select", { id: p.id });
      toast("已切到该工作目录；这 " + loose.count + " 轮没有会话归属，接不回来");
    } catch (e) { toast("切换失败：" + e.message); }
  };
  wrap.appendChild(row);
  return true;
}

// 切会话：换前端 key + 清内存消息 + 停右栏轮询 + 走 load("chat") 整页重绘。
// 会话归属写进 prefs 由后端 session_switch 负责；前端不碰 prefs_save，
// 避免与项目/模型等字段的全量覆盖打架（V1.174 教训）。
async function chatSessionSwitch(sid) {
  if (!sid) return;
  try {
    await post("/api/agent/session_switch", { id: sid });
  } catch (e) { toast("切换失败：" + e.message); return; }
  chatUseSession(sid);
  history_ = [];
  if (typeof chatSideTimer !== "undefined" && chatSideTimer) {
    clearInterval(chatSideTimer);
    chatSideTimer = null;
  }
  load("chat");
}

// 会话自动命名在 js_chat_title.py（V1.187）：本文件已贴 250 行上限，
// 而起名字与画左栏 / 切会话不是一件事。
"""
