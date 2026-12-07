"""派活确认与派发（V1.183）：对话页唯一的「交给引擎」入口。

## 为什么自己做一张确认卡，不用 window.confirm

V1.171 起派活要先弹确认（花钱、可能改文件），原先用原生 ``window.confirm``
—— 它只有一句话和一个「确定」，**放不下勾选框**。而「带不带今天的事、未结清的
承诺与相关记忆」是隐私开关：它把本机的私人记录送进模型，必须在按下派发那一刻
能关，不能藏在另一页的某个角落（V1.183 把工作台那个勾选搬到这里，就是因为
工作台已不再是派活入口，人不会为关一个参数特意跑一趟）。

## 这张卡只做确认，不派发

派发仍在 ``chatDelegate()`` 一处，卡只是 ``await`` 它的结论。确认闸门没有被
复制成两份 —— V1.171 / V1.180 都守这条：一个动作一个入口，一个闸门一份实现。

## 动态文本一律 textContent

目录、原话都来自人和文件系统，绝不进 innerHTML（V1.117 的教训）。``el()`` 的
第三参是 innerHTML，所以这类字段只写 ``textContent``。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_DELEGATE"]

JS_CHAT_DELEGATE = r"""// 同一时刻只允许一张派活确认卡；重复点击不该叠出两个 Promise。
let chatConfirmOpen = false;

function chatConfirmCard(info) {
  return new Promise((resolve) => {
    if (chatConfirmOpen) { resolve({ ok: false, inject: false }); return; }
    chatConfirmOpen = true;

    const mask = el("div", "chat-mask");
    const card = el("div", "chat-mask-card");
    card.appendChild(el("div", "chat-mask-title", "把这句交给引擎？"));
    card.appendChild(el("div", "chat-mask-hint",
      "派出去会花模型额度，也可能改工作区里的文件。"));

    [["目录", info.dir], ["档位", info.modeText], ["要它做的事", info.text]]
      .forEach((pair) => {
        const row = el("div", "chat-mask-row");
        const key = el("div", "chat-mask-k");
        key.textContent = pair[0];
        const val = el("div", "chat-mask-v");
        val.textContent = pair[1];          // 路径与原文走 textContent
        row.appendChild(key); row.appendChild(val);
        card.appendChild(row);
      });

    // 默认开（与后端默认一致）：关掉时必须说清代价，否则人不知道少了什么。
    const checkRow = el("label", "chat-mask-check");
    const box = el("input");
    box.type = "checkbox";
    box.id = "chat-confirm-inject";
    box.checked = true;
    const tip = el("span", null, " 带上今天的事、未结清的承诺与相关记忆" +
      "（会把本机私人记录送进模型；关掉它这轮就只看这句话）");
    checkRow.appendChild(box); checkRow.appendChild(tip);
    card.appendChild(checkRow);

    const acts = el("div", "chat-mask-acts");
    const cancel = el("button", "btn", "取消");
    const go = el("button", "btn primary", "交给引擎");
    acts.appendChild(cancel); acts.appendChild(go);
    card.appendChild(acts);
    mask.appendChild(card);

    const done = (ok) => {
      chatConfirmOpen = false;
      document.removeEventListener("keydown", onKey);
      if (mask.parentNode) mask.parentNode.removeChild(mask);
      resolve({ ok: !!ok, inject: !!box.checked });
    };
    function onKey(e) {
      if (e.key === "Escape") { e.preventDefault(); done(false); }
    }
    cancel.onclick = () => done(false);
    go.onclick = () => done(true);
    // 点遮罩空白处 = 取消；点卡片内部不算（事件目标是卡片本身或它的子节点）。
    mask.onclick = (e) => { if (e.target === mask) done(false); };
    document.addEventListener("keydown", onKey);
    $("#root").appendChild(mask);
    if (go.focus) go.focus();
  });
}

async function chatDelegate() {
  const ta = $("#chatinput");
  const text = (ta ? ta.value : "").trim();
  if (!text) { toast("先写一句要做什么"); return; }
  let st;
  try { st = await api("/api/agent/state"); }
  catch (e) { toast("读不到界面设置：" + e.message); return; }
  const p = st.prefs || {};
  const dir = p.directory || "";
  // V1.183：项目与目录的唯一入口在输入栏的项目按钮，不再把人指去工作台。
  if (!dir) { toast("还没选工作目录 —— 先在输入栏选个项目"); return; }
  const modeText = p.mode === "auto_dir" ? "本目录内自动" : "逐次授权";
  const ans = await chatConfirmCard({ dir: dir, modeText: modeText, text: text });
  if (!ans.ok) return;
  try {
    // 三档跟着这一句一起发（V1.184）：``state.prefs`` 里的 model / agent /
    // variant 来自选择文件，与输入栏显示的是同一份。以前这里不带，后端也不
    // 回退，于是「界面显示 Hy4、实际按引擎默认跑成 Big Pickle」。
    const r = await post("/api/agent/start", {
      text: text, directory: dir, mode: p.mode || "ask", force: true,
      model: p.model || "", agent: p.agent || "", variant: p.variant || "",
      inject: ans.inject,
    });
    // 后端在「当前目录还没有会话」时会自动开一条（V1.182）并把 id 带回来。
    // 这里必须当场换 key、把这段对话搬进新会话：消息若留在「无会话」的基座
    // key 上，刷新后 boot 见到库里有会话就不再迁移，那段话等于丢了。
    if (r && r.session_id && r.session_id !== chatSessionId) {
      const prev = chatLoad() || [];
      chatUseSession(r.session_id);
      chatSave(prev);
    }
    // 这一句只是「交出去了」的回执，**不替这一轮保证「正在跑」**（V1.184）：
    // 真机上它 12 秒后就被引擎自己报了 interrupted，气泡却还写着「正在后台跑」，
    // 与右栏「最近一轮：stopped」对着干。进度与结果只认右栏（那里读的是同一份
    // state），这里只说"交出去了、去哪儿看"。
    addMsg("bot", "已交给引擎 —— 进度与结果看右栏",
      "kind-answer", null, false);
    ta.value = ""; ta.style.height = "auto";
    // 不跳工作台（V1.175）：进度 / 答复 / 改动就在对话页右栏看，人才不离开这一轮。
    // 宽屏直接开右栏；逐次授权要弹卡时，卡出现在输入框上方的等待条上
    // （V1.184 起；V1.185 删工作台后右栏不再指路，授权闸门本身没动）。
    if (typeof chatPanelToggle === "function") chatPanelToggle("side", true);
    if (typeof chatSidePaint === "function") chatSidePaint();
    // 派活时后端会在「当前目录还没有会话」时自动开一条（V1.182），
    // 左栏必须当场重画，否则新会话要等刷新页面才出现。
    if (typeof chatSessionsPaint === "function") chatSessionsPaint();
    // V1.187：新开的会话没有聊天消息，用 brief 前 16 字命名（只补占位名）。
    if (typeof chatAutoTitle === "function") chatAutoTitle(null, text);
  } catch (e) { toast("派发失败：" + e.message); }
}
"""
