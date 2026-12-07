"""对话页的三栏外壳（V1.154；V1.159 起两侧默认收起；V1.160 窄屏互斥；V1.163 输入栏加推理档）：左工作区 / 中对话 / 右产物。

OpenCode 与 WorkBuddy 都是这个形态：中间永远是一条对话，工作痕迹在右栏。
本模块只负责把现有数据端点摆成两侧面板，不改任何写入口 / 授权 / 端点。
右栏的渲染（V1.179 起含引擎 / 定位 / 变更账）已拆到 js_chat_side.py：
本文件贴着 250 行上限，再塞三块就撞线；调用点 chatSidePaint() 由运行时拼接的同名函数提供。
"""
from __future__ import annotations

__all__ = ["JS_CHAT_SHELL"]

JS_CHAT_SHELL = r"""// 对话页三栏外壳：左工作区 / 中对话 / 右产物，两侧默认收起（V1.159），窄屏互斥（V1.160）。
// 开合有两处入口——栏内"收起"与"…"菜单——都走 chatPanelToggle 这一个函数，
// 免得两处各自记一份状态后漂移（同 V1.115 不另存 touched_files 的道理）。
// 窄屏（视口 <1000px）放不下两条侧栏，开一侧就收另一侧，中间对话不被挤扁（V1.160）。
const CHAT_NARROW = 1000;
function chatPanelToggle(which, force) {
  const panel = which === "rail" ? $("#chat-rail") : $("#chat-side");
  const btn = which === "rail" ? $("#chat-rail-toggle") : $("#chat-side-toggle");
  if (!panel || !btn) return;
  const name = which === "rail" ? "工作区" : "产物";
  const open = force === undefined ? panel.hidden : force;
  panel.hidden = !open;
  // 规则固定：窄屏开这一侧就收另一侧，不记"后开哪个"（记了就是第二个真源）。
  // 另一侧按钮在收起的面板里看不见，文案不必改；下次打开菜单时按状态刷新。
  if (open && window.innerWidth < CHAT_NARROW) {
    const other = which === "rail" ? $("#chat-side") : $("#chat-rail");
    if (other) other.hidden = true;
  }
  // 按钮就在面板里，只有打开时才看得见；文案固定说"收起"，不跟着翻来翻去。
  btn.textContent = "收起" + name + " ×";
  btn.title = "收起" + name;
}

function chatShellMount() {
  const root = $("#root");
  const center = root && root.querySelector(".chat");
  if (!root || !center || $("#chat-shell")) return;
  const shell = el("div", "chat-shell");
  const left = el("aside", "chat-rail"); left.id = "chat-rail";
  const right = el("aside", "chat-side"); right.id = "chat-side";
  // 第一眼只给一条对话：两侧"备着"而不是一上来就占满屏（V1.159）。
  left.hidden = true; right.hidden = true;
  const lt = el("button", "chat-panel-close", "收起工作区 ×"); lt.id = "chat-rail-toggle";
  const rt = el("button", "chat-panel-close", "收起产物 ×"); rt.id = "chat-side-toggle";
  lt.onclick = () => chatPanelToggle("rail", false);
  rt.onclick = () => chatPanelToggle("side", false);
  left.appendChild(lt); right.appendChild(rt);
  // 数据区单独成容器：paint 只清空它，不动"收起"按钮（V1.169 修重复渲染）。
  // 不清空会怎样：切视图 / 状态刷新 / 项目切换都反复调 paint，每次往 aside
  // 里堆一份同样的清单，截图里产物栏就重复了两遍。
  const railBody = el("div", "chat-rail-body"); railBody.id = "chat-rail-body";
  const sideBody = el("div", "chat-side-body"); sideBody.id = "chat-side-body";
  left.appendChild(railBody); right.appendChild(sideBody);
  shell.appendChild(left); shell.appendChild(center); shell.appendChild(right);
  root.appendChild(shell);
  // 等待条（V1.184）：授权 / 提问 / 停止摆进对话页，人不必为点一下离开这一轮。
  if (typeof chatAskMount === "function") chatAskMount(center);
  chatRailPaint(); chatSidePaint(); chatBarControls(); chatAskPaint();
}

// 输入栏那排选择器已拆到 js_chat_controls.py（V1.184）：控件改一行就动派活参数，
// 与外壳（三栏 / 开合 / 轮询）本就该分开读。这里不留同名空壳 —— 两个同名
// function 声明后一个会静默覆盖前一个，那种「拼错顺序」比缺失更难查。

async function chatRailPaint() {
  // 两级会话栏（V1.176）：项目 → 该项目下的会话，整块交给 chat_sessions 模块。
  // 这里只做一层委托，避免 js_chat_shell.py 撞 250 行上限（同 js_chat_store 的拆法）。
  if (typeof chatSessionsPaint === "function") { await chatSessionsPaint(); return; }
  // 兜底：模块没拼进来时退回单层项目列表（旧形态），不让左栏空白。
  const box = $("#chat-rail-body");
  if (!box) return;
  box.textContent = "";
  let data;
  try { data = await api("/api/agent/projects"); }
  catch (e) { box.appendChild(el("div", "hint", "工作区读不到：" + e.message)); return; }
  const list = (data.projects || []).slice(0, 20);
  if (!list.length) { box.appendChild(el("div", "hint", "还没有项目档案 —— 点输入栏的项目按钮选一个本地文件夹就能建档。")); return; }
  const wrap = el("div", "chat-rail-list");
  list.forEach((p) => {
    // 字段是 ``directory`` 不是 ``path``（同 js_chat_sessions 的注释；
    // 这段是模块没拼进来时的兜底，也按同一个字段名写，别让两处说两种话）。
    const b = el("button", "chat-rail-item", p.name || p.directory || "未命名");
    b.title = p.directory || "";
    b.onclick = async () => {
      try {
        await post("/api/agent/project_select", { id: p.id });
        toast("已切到「" + (p.name || p.directory) + "」");
        chatSidePaint();
      } catch (e) { toast("切换失败：" + e.message); }
    };
    wrap.appendChild(b);
  });
  box.appendChild(wrap);
}

let chatSideTimer = null;
// 派活后不跳工作台（V1.175）：右栏自己轮询，直到这一轮进终态才停。
// 只挂一条链——重复挂会让多条响应各自重画，产物栏闪成一片。
function chatSideArm() {
  if (chatSideTimer) return;
  chatSideTimer = setInterval(async () => {
    const st = await api("/api/agent/state").catch(() => null);
    if (!st || !st.turn || ["running", "waiting"].indexOf(st.turn.status) < 0) {
      clearInterval(chatSideTimer); chatSideTimer = null;
    }
    chatSidePaint();
    // 等待条跟着同一份 state 刷（V1.184）：再拉一次只会让两处看到的进度差半拍。
    if (st && typeof chatAskPaint === "function") chatAskPaint(st);
  }, 1500);
}

// 右栏渲染函数已拆到 js_chat_side.py（V1.179）：这里三处调用（挂面板 / 切项目 /
// 轮询）不变，运行时由拼接的同名函数接住；删掉本地那份免得两个真源说两种话。
"""
