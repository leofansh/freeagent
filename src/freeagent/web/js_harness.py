"""Web「Harness」视图（V1.143 / V1.196）：它为你累积了什么 —— 五块只读回显。

为什么独立成文件：``js_boot`` 是视图分发表，每个视图各占一个渲染模块；
``js_model``（画像）已经是先例。这里只调 ``/api/harness``，**不自算任何计数**
—— 数字与「读不到」的分辨全在服务层（12.1.1）。

## 两条呈现纪律

1. **缺键 ≠ 0**：``workload`` 里没有那个键就是「读不出来」，界面上写「读不到」。
   把它画成 0 等于告诉人「你没有未结束的事务」，那是替人下结论（V1.139 同一条）。
2. **动态文本一律 ```esc()```**：目录、备注、记忆原文都来自磁盘或库，
   名字里可以带尖括号（V1.117 的坑）。

## V1.196 的第五块：它从你的电脑看到的事实

两块，顺序不能反，也不能被别的块隔开：

* 页顶一行 **「它读了哪些目录」**（``machineScopeLine``）—— 主动读别人的电脑
  而先说清读了哪儿，这一行是这一页的边界说明，不是装饰；
* 紧挨着的 **四条磁盘事实**（``machineSection``）—— 路径 / 最近 N 天改动的文件数 /
  日备份连续天数 / 库多大。每条都能去磁盘上核对，**没有形容词、没有推断**
  （Today AI 那句「桌面上还摊着白天没收拾完的东西」就是反例：核不了，
  却和事实写得一样笃定）。

``machine`` 是空对象时不报错、写「读不到」—— 别画成一排 0。
"""

from __future__ import annotations

__all__ = ["JS_HARNESS"]

JS_HARNESS = r"""function harnessNum(v) {
  // 缺键（undefined）是「读不出来」，null 也是；0 是可信的 0。
  return (v === undefined || v === null) ? "读不到" : String(v);
}

function harnessSize(n) {
  if (n == null) return "大小读不到";
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  return (n / 1048576).toFixed(1) + " MB";
}

function harnessRuleLine(rule) {
  if (!rule) return "规矩：这个工作区没记目录，引擎读不到项目规矩";
  if (!rule.exists) return "规矩：这个目录里没有 AGENTS.md —— 引擎没有项目规矩可读";
  const bits = [];
  // 行数没数完时不重复一遍「没数完」：原因已经由服务层的 note 说清
  // （「只读了前 8 KB」），这里只报大小，免同一句话在界面上出现两遍。
  if (rule.lines == null) bits.push("AGENTS.md 在（" + harnessSize(rule.size) + "）");
  else bits.push("AGENTS.md 共 " + rule.lines + " 行（" + harnessSize(rule.size) + "）");
  if (rule.updated_at) bits.push("最后改于 " + rule.updated_at.slice(0, 10));
  if (rule.note) bits.push(rule.note);
  return "规矩：" + bits.join(" · ");
}

// --- V1.196 电脑事实 ------------------------------------------------------ //

// 页顶那一行：它读了哪些目录。**必须先说范围**，否则下面的事实就是黑箱。
function machineScopeLine(m) {
  const roots = (m && m.roots) || [];
  const div = el("div", "meta");
  if (!roots.length) {
    div.innerHTML = "它读了哪些目录：<b>一个都没有</b> —— 还没有工作区档案，"
      + "数据目录也读不出来。";
    return div;
  }
  const list = roots.map((r) =>
    "<b>" + esc(r.path) + "</b>（" + esc(r.kind)
    + (r.exists ? "" : "，现在不在") + "）").join(" · ");
  div.innerHTML = "它读了哪些目录（只这几个，不扫别的盘）：" + list;
  return div;
}

// 一条事实 = 事实一行 + 「来自哪」一行。**出处必须是单独一行**：
// 挤在句尾会变成一句长话，人就不去核了（这一节的全部价值就在「能核」）。
function machineFact(box, title, body, source) {
  box.appendChild(el("div", "meta", "<b>" + title + "</b>：" + body));
  if (source) box.appendChild(el("div", "meta", "来自 " + esc(source)));
}

function machineRecentBody(r) {
  if (r.files == null) return "读不到（" + esc(r.note || "没有给出原因") + "）";
  // 扫到上限时数字只是下限 —— 不写「至少」就是替磁盘保证「就这么多」。
  let s = (r.truncated ? "至少 " : "") + r.files + " 个文件改过";
  // 原因由服务层给（「条目到 4000 就停」），「没扫完全部」这句是界面措辞 ——
  // 括号里再套一个冒号会读成两层从句。
  if (r.note) s += "（" + (r.truncated ? "没扫完全部——" : "") + esc(r.note) + "）";
  return s;
}

function machineBackupBody(b) {
  // 连续天数**以今天为终点**：今天这份没有，就别报一段过去的连胜。
  let s = b.covered_today
    ? "连续 " + b.streak + " 天（今天已备）"
    : "连续 " + b.streak + " 天（今天这份还没有）";
  s += "，共 " + b.count + " 份";
  if (b.latest_at) s += "，最后一份 " + b.latest_at.slice(0, 16).replace("T", " ");
  if (b.note) s += " —— " + esc(b.note);
  return s;
}

function machineDbBody(d) {
  let s = harnessSize(d.size);
  if (d.updated_at) s += "，最后改于 " + d.updated_at.slice(0, 16).replace("T", " ");
  if (d.note) s += " —— " + esc(d.note);
  return s;
}

// 多条工作区时标题后带目录名：三个「最近 7 天改动」排在一起，不写名就分不清
// 哪一条是哪个盘（出处那行在下面，但扫的时候先看标题）。
function machineBase(p) {
  const parts = String(p || "").split(/[\\/]/);
  return esc(parts[parts.length - 1] || p || "");
}

function machineSection(m) {
  const box = el("div");
  box.appendChild(el("h3", null, "它从你的电脑看到的事实"));
  box.appendChild(el("div", "meta",
    "每一条都能去磁盘上核对：路径、大小、时间、条数。没有形容词，也没有推断 —— "
    + "读不到的写读不到，不画成 0。"));
  if (!m || !m.roots) {
    box.appendChild(el("div", "note",
      "这一块读不到（服务端没给这块数据）。别把它当成「什么都没有」。"));
    return box;
  }
  const recent = m.recent || [];
  recent.forEach((r) => {
    machineFact(box,
      "最近 " + r.days + " 天改动" + (recent.length > 1 ? " · " + machineBase(r.directory) : ""),
      machineRecentBody(r), r.directory);
  });
  if (m.backups) {
    machineFact(box, "日备份", machineBackupBody(m.backups), m.backups.directory);
  } else {
    machineFact(box, "日备份", "读不到", "");
  }
  if (m.db) {
    machineFact(box, "库文件", machineDbBody(m.db), m.db.path);
  } else {
    machineFact(box, "库文件", "读不到", "");
  }
  // 收尾这句是**说明**不是异常：``note`` 在这一页是「读的时候有几处不顺」的
  // 警示色框，把一条边界说明塞进警示框，读起来像出了故障（V1.195 的同一条）。
  box.appendChild(el("div", "meta",
    "只看了上面那几个目录、只看文件本身的大小与时间，没读文件内容。"
    + "要看它的记忆与事务，往下看「记忆」「事务与承诺」两块。"));
  return box;
}

async function renderHarness(root) {
  root.innerHTML = "";
  let d;
  try {
    d = await api("/api/harness");
  } catch (e) {
    root.innerHTML = '<div class="note">Harness 读不出来：' + esc(e.message) + "</div>";
    return;
  }
  root.appendChild(el("h2", null, "Harness · 你累积起来的东西"));
  root.appendChild(el("div", "meta",
    "五块：电脑事实 / 项目与规矩 / 记忆 / 事务与承诺 / 能力与设置。全部是已有事实的回显，"
    + "这一页不改任何东西 —— 要改，回它原来那个入口。"));
  // 范围清单摆在最前面：先说读了哪儿，后面的事实才成立（V1.196）。
  // 紧接着就是那四条事实 —— 范围与事实要挨着读，中间隔四块等于让人对不上号。
  root.appendChild(machineScopeLine(d.machine));
  root.appendChild(machineSection(d.machine));

  // ① 项目与规矩：一个工作区一张卡，规矩只报文件事实，不解析内容。
  root.appendChild(el("h3", null, "项目与规矩"));
  if (!d.projects.length) {
    root.appendChild(el("div", "note",
      "还没有工作区档案 —— 点对话页输入栏的项目按钮选一个目录，它才会开始累积。"));
  } else {
    d.projects.forEach((p) => {
      const card = el("div", "card");
      card.appendChild(el("div", "title", esc(p.name || p.directory)));
      card.appendChild(el("div", "meta", esc(p.directory)));
      const bits = [
        p.turns == null ? "轮次读不到"
          : (p.turns ? "跑过 " + p.turns + " 轮" : "还没跑过"),
      ];
      if (p.note) bits.push("备注：" + p.note);
      card.appendChild(el("div", "meta", esc(bits.join(" · "))));
      card.appendChild(el("div", "meta", esc(harnessRuleLine(p.rule))));
      root.appendChild(card);
    });
  }

  // ② 记忆：条数能精确就精确，只能「至少」就写「至少」。
  root.appendChild(el("h3", null, "记忆（core 记忆层）"));
  const total = d.memory_total == null
    ? "至少 " + d.memory.length + " 条"
    : d.memory.length + " 条";
  root.appendChild(el("div", "meta", "共 " + total + "，最近的在下面"));
  if (!d.memory.length) {
    root.appendChild(el("div", "note",
      "还没记过任何偏好 / 约定 / 修正。对话里说「记住：……」就会进到这里。"));
  } else {
    d.memory.slice(0, 20).forEach((m) => {
      const when = (m.created_at || "").slice(0, 10);
      const line = "[" + (m.kind || "记忆") + "] " + m.content + (when ? " · " + when : "");
      root.appendChild(el("div", "meta", esc(line)));
    });
  }

  // ③ 事务与承诺：只报数，动作在别的页。
  root.appendChild(el("h3", null, "事务与承诺"));
  const w = d.workload || {};
  root.appendChild(el("div", "meta",
    "未结束事务 " + harnessNum(w.open_tasks)
    + " · 未兑现承诺 " + harnessNum(w.open_promises)
    + " · 待处理 " + harnessNum(w.pending)));
  root.appendChild(el("div", "note",
    "三项都只是计数 —— 要动手去「今天」「承诺」「待处理」那三页。"));

  // ④ 能力与设置：能力没有就说不有；设置只报当前值。
  root.appendChild(el("h3", null, "能力与设置"));
  if (!d.skills.available) {
    root.appendChild(el("div", "note", esc(d.skills.reason)));
  }
  const s = d.settings || {};
  root.appendChild(el("div", "meta", "模型层：" + esc(s.provider || "未知")));
  root.appendChild(el("div", "meta",
    "凭据：" + (s.key_configured == null
      ? "读不到"
      : (s.key_configured ? "已配置" : "未配置（现在走规则层，离线可用）"))));
  root.appendChild(el("div", "meta",
    "授权档：" + (s.mode === "auto_dir" ? "本目录内自动" : "逐次授权（默认）")));
  if (s.data_dir) root.appendChild(el("div", "meta", "数据目录：" + esc(s.data_dir)));

  if (d.notes && d.notes.length) {
    root.appendChild(el("div", "note", "读的时候有几处不顺：" + esc(d.notes.join("；"))));
  }
}"""
