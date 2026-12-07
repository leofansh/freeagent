"""对话页右栏的工作痕迹（V1.179）：引擎状态 / 产物定位 / 变更账。

工作台那三栏信息更全，但动作控件（停止 / 授权卡 / 配置表单）是唯一真源，
不能搬来对话页做第二份。这里只把 `/api/agent/state` 已经给的**只读事实**
照原样摆到对话右栏：定位（复用工作台同一端点）、改动账三态、引擎 + Token。
读不出来就说读不出来，绝不显示 0、绝不替引擎保证「没改」。
"""
from __future__ import annotations

__all__ = ["JS_CHAT_SIDE"]

JS_CHAT_SIDE = r"""// 对话页右栏：与工作台共用同一份 state，只摆只读事实、不摆动作控件（V1.179）。
// js_chat_shell.py 已贴 250 行上限故另立本模块；chatSidePaint 由它在运行时提供。

// 定位只走那一个受控端点（`/api/agent/reveal` 验根内、用参数数组起进程）。
// V1.185 起自己调，不再转借工作台的 wbReveal —— 工作台整页要下线，
// 右栏不能留一根指向已删函数的手。端点仍然只有一个，不是第二套实现。
function chatSideReveal(path) {
  api("/api/agent/reveal", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: path }),
  }).then(
    () => toast("已在文件管理器中定位。"),
    (e) => toast("定位失败：" + e.message)
  );
}

// 一条可定位的文件行。路径放 dataset、文字先 esc()：路径来自引擎或文件系统，
// 带引号 / 尖括号时拼 innerHTML 会变成 HTML（V1.117 的坑，工作台同款）。
function chatSideLocateRow(path, suffix) {
  const row = el("div", "chat-side-row");
  row.appendChild(el("span", "chat-side-file", esc(path)));
  if (suffix) row.appendChild(el("span", "chat-side-count", esc(suffix)));
  const loc = el("button", "chip chat-locate", "定位");
  loc.dataset.path = path;
  loc.onclick = () => chatSideReveal(loc.dataset.path);
  row.appendChild(loc);
  return row;
}

// 步骤清单（V1.185 从工作台搬来）：一轮交给它之后，人能看到的中间过程就是这份
// 清单 —— 只报「在跑 + 工具 12 次」说不出「跑到第几步、哪一步卡住」。
// 超过 8 步收起早期步骤：一轮三四十次工具调用全展开会把答复挤到屏幕外。
const CHAT_STEP_COLLAPSE_AT = 8;
function chatStepLabel(status) {
  // 三种状态各写各的：把「还没完」和「出错」都叫「执行」，
  // 等于让人回去数工具次数（11.9.12 标注说证据，不说结论）。
  return { running: "进行中", done: "已执行", failed: "出错" }[status] || status;
}

function chatSideSteps(box, steps) {
  box.appendChild(el("div", "chat-side-lbl", "步骤（" + steps.length + "）"));
  const list = el("div", "chat-steps");
  let lastRunning = -1;
  steps.forEach((s, i) => { if (s.status === "running") lastRunning = i; });
  const hidden = steps.length > CHAT_STEP_COLLAPSE_AT
    ? steps.length - CHAT_STEP_COLLAPSE_AT : 0;
  steps.forEach((s, i) => {
    const row = el("div", "chat-step is-" + (s.status || "running"));
    if (hidden && i < hidden) row.classList.add("is-hidden");
    if (i === lastRunning) row.classList.add("is-current");
    row.appendChild(el("span", "chat-step-idx", String(i + 1) + "."));
    row.appendChild(el("span", "chat-step-name", esc(s.name || "")));
    if (s.target) row.appendChild(el("span", "chat-step-target", esc(s.target)));
    row.appendChild(el("span", "chat-step-status", esc(chatStepLabel(s.status))));
    list.appendChild(row);
  });
  box.appendChild(list);
  if (hidden) {
    const more = el("button", "chip chat-step-more", "展开全部 " + steps.length + " 步");
    more.onclick = () => {
      const open = list.classList.toggle("is-open");
      more.textContent = open ? "收起" : "展开全部 " + steps.length + " 步";
    };
    box.appendChild(more);
  }
}

// 复制 / 导出只操作这一轮的答复原文（V1.133 的语义原样搬来）：浏览器本地完成，
// 不上传、不经过服务端。两路降级，都不通则说清原因 —— 不装作复制成功。
function chatCopyAnswer(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(
      () => toast("答复已复制到剪贴板。"),
      () => toast("复制失败，请手动选中文本。")
    );
    return;
  }
  toast("复制不了：这个浏览器没有剪贴板接口，请手动选中。");
}

function chatExportAnswer(text) {
  const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "steward-答复.md";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// 变更账三态与工作台逐字同口径（V1.135）：unreadable 不许说成「没改」，
// 账里只有路径与次数、没有逐行差异 —— 如实说，不编一个 diff。
function chatSideLedger(box, ledger) {
  const l = ledger || {};
  if (l.state === "unreadable") {
    box.appendChild(el("div", "chat-side-file",
      "读不到改动账：" + esc(l.reason || "原因未知") + " —— 别把「没记录」当成「没改」。"));
    return;
  }
  // 命令那一格三句话（V1.200 同一个理由）：没跑 / 都成功 / 有几条非 0。
  // 只印失败数时，「0」分不清「都成功了」与「一条没跑」。
  // ``changed`` 决定「没跑命令」要不要说：零改动又零命令的会话本来就没有
  // 「改动没验证」这件事，写上反而是给一句话加了个不存在的罪名。
  function cmdLine(changed) {
    const bTotal = (l.bash_total || 0), bBad = (l.bash_failed || 0);
    if (bTotal || bBad) {
      box.appendChild(el("div", "chat-side-file",
        "跑了 " + esc(String(bTotal)) + " 条命令" +
        (bBad ? "，" + esc(String(bBad)) + " 条非 0 退出" : "，全部 0 退出")));
    } else if (changed) {
      box.appendChild(el("div", "chat-side-file", "没跑命令 —— 改动没有经过命令验证"));
    }
  }
  if (l.state === "none") {
    box.appendChild(el("div", "chat-side-file",
      "这次会话里没有记到写文件操作 —— 这不等于没做事。"));
    cmdLine(false);
    return;
  }
  const rows = l.files || [];
  if (!rows.length) {
    box.appendChild(el("div", "chat-side-file", "账里没有逐文件记录（引擎只给了路径与次数，没有逐行差异）。"));
    cmdLine(false);
    return;
  }
  rows.forEach((f) => box.appendChild(chatSideLocateRow(f.path, " ×" + f.count)));
  cmdLine(true);
  if (l.truncated) {
    box.appendChild(el("div", "chat-side-file", "只翻了前几页，上面是下界（至少这么多）。"));
  }
}

// 引擎与用量（V1.136 底座不突出显示）：只说状态与 Token，不摆 pid / 会话 / 目录。
// 用量先看 state：unreadable 要说原因，不许把「读不到」印成 0。
function chatSideEngine(box, engine, usage) {
  const eng = engine || {};
  box.appendChild(el("div", "chat-side-lbl", "引擎"));
  box.appendChild(el("div", "chat-side-file", "状态：" + esc(eng.status || "未知")));
  const u = usage || {};
  if (u.state === "ok") {
    box.appendChild(el("div", "chat-side-file",
      "Token 输入 " + esc(String(u.input)) + " / 输出 " + esc(String(u.output))));
  } else {
    box.appendChild(el("div", "chat-side-file",
      "Token 读不到：" + esc(u.reason || "原因未知")));
  }
}

async function chatSidePaint() {
  const box = $("#chat-side-body");
  if (!box) return;
  // 切视图 / 刷新 / 项目切换都会重画，先清空再 append（V1.169 重复渲染的坑）。
  box.textContent = "";
  let st;
  try { st = await api("/api/agent/state"); }
  catch (e) { box.appendChild(el("div", "hint", "产物读不到：" + e.message)); return; }
  box.appendChild(el("div", "row1", "产物"));
  chatSideEngine(box, st.engine, st.usage);
  // 工作区文件（V1.185 从工作台右栏搬来）：只读一层，读不到要说原因。
  await chatSideFilesPaint(box);
  const turn = st.turn;
  if (!turn) {
    box.appendChild(el("div", "hint", "还没有委派产物。在对话里写一句，点「派活」或直接回车。"));
    return;
  }
  box.appendChild(el("div", "hint", "最近一轮：" + (turn.status || "未知") +
    (turn.brief ? " · " + turn.brief : "")));
  // 一行进度摘要（V1.185 从工作台正文顶部搬来）：用时 / 工具次数 / 用了哪些工具。
  const bits = [];
  if (turn.elapsed != null) bits.push("用时 " + turn.elapsed + "s");
  if (turn.tool_calls) bits.push("工具 " + turn.tool_calls + " 次");
  if (turn.tools && turn.tools.length) bits.push("（" + turn.tools.join("、") + "）");
  if (bits.length) box.appendChild(el("div", "chat-side-file", esc(bits.join(" · "))));
  // 「它带了什么」必须可见（V1.185 从工作台搬来）：注入关掉时那句
  // 「你关掉了上下文注入 —— 只带了你那句话」就是这一行，读不出来与「没有事」是两句话。
  if (turn.context_note) {
    box.appendChild(el("div", "chat-side-file", "背景：" + esc(turn.context_note)));
  }
  const steps = turn.steps || [];
  if (steps.length) chatSideSteps(box, steps);
  if (turn.reason) {
    box.appendChild(el("div", "chat-side-file",
      (turn.status === "failed" || turn.status === "stopped" ? "⚠ " : "") + esc(turn.reason)));
  }
  // 这一轮在等决定：真正的入口只有输入框上方那条等待条（chat-ask），
  // 这里只给一条路标 —— V1.184 起工作台不再能批卡，别再把人指过去。
  if (turn.ask) {
    box.appendChild(el("div", "chat-side-ask", "这一轮等你决定：" + (turn.ask.label || "") +
      " —— 在输入框上方那条等待条上点允许 / 拒绝"));
  }
  // 本轮产物（从 steps 现算）与「变更（本会话）」账是两个口径，分开标，
  // 免得两个数字被读成互相矛盾（一个是没有完成证据的步骤，一个是会话里的写文件账）。
  const files = turn.files || [];
  if (files.length) {
    box.appendChild(el("div", "chat-side-lbl", "产物（本轮）"));
    files.forEach((f) => box.appendChild(chatSideLocateRow(
      typeof f === "string" ? f : (f.path || ""), "")));
  }
  box.appendChild(el("div", "chat-side-lbl", "变更（本会话）"));
  chatSideLedger(box, st.ledger);
  // 跑过的命令（V1.116 的安全项）：自动档下不弹卡，这里不说就只有引擎自己知道。
  const cmds = turn.commands || [];
  if (cmds.length) {
    box.appendChild(el("div", "chat-side-lbl", "跑过的命令"));
    const cu = el("div", "chat-side-files");
    cmds.forEach((c) => cu.appendChild(el("div", "chat-side-file",
      esc(typeof c === "string" ? c : (c.text || "")))));
    box.appendChild(cu);
  }
  // 答复正文：模型输出不是 HTML，一律 textContent（同工作台）。
  // 必须自带标签（V1.184 补）：它原先紧跟「变更（本会话）」那张账卡、
  // 同底色同边框，中间没有任何分隔，会被读成「变更」里的第二条记录
  // （真机截图里那段英文答复就长在变更账下面）。
  if (turn.text) {
    box.appendChild(el("div", "chat-side-lbl", "引擎的回答"));
    const pre = el("pre", "chat-side-answer");
    pre.style.whiteSpace = "pre-wrap";
    pre.textContent = turn.text;
    box.appendChild(pre);
    // 复制 / 导出（V1.185 从工作台右栏搬来）：本地完成，不经过服务端。
    const acts = el("div", "chat-side-acts");
    const cp = el("button", "chip", "复制答复");
    cp.onclick = () => chatCopyAnswer(turn.text);
    const ex = el("button", "chip", "导出 .md");
    ex.onclick = () => chatExportAnswer(turn.text);
    acts.appendChild(cp); acts.appendChild(ex);
    box.appendChild(acts);
  }
  if (!files.length && !cmds.length && !turn.text) {
    box.appendChild(el("div", "hint", "这一轮没有可列出的改动 / 命令 / 答复。"));
  }
  // running / waiting 时装轮询，进终态由 chatSideArm 自己清。
  if (turn.status === "running" || turn.status === "waiting") chatSideArm();
}
"""
