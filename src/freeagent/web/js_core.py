"""脚本公共部分：DOM helper、请求、toast、列表渲染与「批量算了」勾选态。

## 为什么「批量算了」的勾选态在这里

列表渲染（renderList / taskCard）在本文件，而勾选态要被**三处**读到：
工具条重绘、卡片渲染、视图切换时清理。放在这里而不是 renderList 内部，
是为了让「切视图即清空」有一个稳定的存放处 —— 只活在 renderList 里的状态
会被下一次重渲染吞掉，用户看到的后果是「勾了半天的选择跳个页回来还在」。
"""

from __future__ import annotations

__all__ = ["JS_CORE"]

JS_CORE = r""""use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;");
const el = (tag, cls, html) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (html != null) n.innerHTML = html;
  return n;
};
let view = "chat";
let detail = null;
let history_ = [];   // 对话历史，落在 localStorage（刷新/换视图都不丢）

// --- 批量「算了」的勾选态 --------------------------------------------------- //
// 独立变量而不是 Set 的属性：读它的地方有三处（工具条、卡片渲染、视图切换
// 清理），挂属性在 Set 上虽然短，但 clear() 会不会连它一起清掉要靠猜。
// 集合存 id：勾选/取消 O(1) 且天然去重。只在「今天 / 全部未结束」两个列表
// 视图生效；**离开列表视图即清零**，两个列表视图之间保留（勾到一半去「今天」
// 看一眼是常见动作），但刷新、离开列表、批量完成三条路都清。
let pickMode = false;
const picked = new Set();

function isPickableView() {
  return view === "today" || view === "all";
}

function clearPick() {
  // 只清状态不重渲染 —— 给视图切换用（调用方紧接着会 load）。
  pickMode = false;
  picked.clear();
}

function enterPickMode() {
  pickMode = true;
  picked.clear();
  load(view);
}

function exitPickMode() {
  clearPick();
  load(view);
}

// 批量工具条：已选 N · 批量算了 · 全选 · 退出选择。
// 勾选只是为了指认「要改哪几条」，视图读的仍是全量（无筛选/隐藏）。
function repaintPickBar() {
  $("#pickbar")?.remove();
  if (!pickMode) return;
  const bar = el("div", "pickbar");
  bar.id = "pickbar";
  bar.appendChild(el("span", "pickcount", "已选 " + picked.size + " 条"));
  const go = el("button", "btn primary", "批量算了");
  go.onclick = batchDrop;
  // 删除与「算了」并排放：危险度差着量级，一红一主色并排，
  // 人才不会把「批量删除」看成「批量算了」顺手点下去。
  const del = el("button", "btn danger", "批量删除");
  del.onclick = batchDelete;
  const all = el("button", "btn", "全选");
  all.onclick = () => {
    document.querySelectorAll(".card.clickable").forEach((c) => {
      const b = c.querySelector(".pickbox");
      if (b && !b.checked) { b.checked = true; picked.add(c.dataset.tid); }
    });
    repaintPickBar();
  };
  const off = el("button", "btn", "退出选择");
  off.onclick = exitPickMode;
  bar.appendChild(go); bar.appendChild(del);
  bar.appendChild(all); bar.appendChild(off);
  $("#root").insertBefore(bar, $("#root").firstChild);
}

// 批量操作的共用骨架：发请求 → toast 汇总 → 清勾选重载。「算了」与「删除」
// 在批量这一段完全同形，再抄一份只会给「以后加第三个批量」埋下漂移的伏笔。
async function runBatch(path, payload) {
  if (!picked.size) { toast("先勾几条"); return; }
  try {
    const r = await api(path, { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload) });
    toast(r.summary); clearPick(); load(view);
  } catch (e) {
    // 保留勾选不清：失败时人想改一改再试，清掉等于让重新勾一遍。
    toast("批量操作失败：" + e.message);
  }
}

async function batchDrop() {
  // drop 可审计、终态可逆（DROPPED → INBOX 合法），但一把算掉几十条仍该停一秒。
  if (!confirm("把这 " + picked.size + " 条标为「算了」？记录仍保留、可审计。")) return;
  await runBatch("/api/tasks/drop", { ids: [...picked], reason: "网页端批量算了" });
}

async function batchDelete() {
  // 两道确认都过才发请求：删除不可恢复，一道 confirm 挡不住「顺手确定」。
  if (!confirm("把这 " + picked.size + " 条事务彻底删除？记录与进度一起消失。")) return;
  if (!confirm("这次删了找不回来。确定删掉 " + picked.size + " 条？")) return;
  await runBatch("/api/tasks/delete", { ids: [...picked], confirmed: true });
}

// 详情页的单个删除：两道确认后调同一个批量端点（单条也是批量的一种，
// 服务端逐条结果那套逻辑不必为「一条」单开一扇门）。
function mountDelete(t) {
  const b = el("button", "btn danger", "删除");
  b.onclick = () => {
    b.disabled = true;  // 删除后详情页随即失效，防连点
    const cancel = () => { b.disabled = false; };
    if (!confirm("彻底删除「" + t.title + "」？记录与进度一起消失。")) return cancel();
    if (!confirm("这次删了找不回来。确定删除？")) return cancel();
    api("/api/tasks/delete", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids: [t.id], confirmed: true }) })
      .then((r) => { toast(r.summary); load(view); },
            (e) => { toast(e.message); b.disabled = false; });
  };
  return b;
}

async function api(path, opts) {
  // 令牌由服务端注入页面，用户不用也不该看到它（设计方案 12.7）。
  const tok = window.__FREEAGENT_SESSION__;
  if (!tok) throw new Error("页面缺少会话令牌，请重新打开这个地址");
  opts = opts || {};
  opts.headers = Object.assign(
    { "X-FreeAgent-Session": tok }, opts.headers || {}
  );
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ error: "响应不是 JSON" }));
  // 401 = 这页比服务老：令牌每次启动现生成（session.py 刻意不许注入），
  // 而 dev_server 改一次代码就重启 Web。替人刷一次（刷新不写库）；
  // 8 秒内再 401 说明不是旧页面，那就把话说明白，别转圈。
  if (res.status === 401) {
    const at = Number(sessionStorage.fa401at || 0);
    if (!at || Date.now() - at > 8000) {
      sessionStorage.fa401at = Date.now();
      location.reload();
      throw new Error("页面已过期，正在重新载入…");
    }
    throw new Error("令牌不被接受：请关掉这个标签页重新打开");
  }
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 1900);
}
const when = (iso) => iso ? iso.replace("T", " ").slice(5, 16) : "";
const stateTag = (t) =>
  '<span class="tag' + (t.is_open ? " open" : "") + '">' + esc(t.state_label) + "</span>";

function reasonChips(item) {
  if (!item.signals || !item.signals.length)
    return '<div class="reasons"><span class="reason">无命中信号</span></div>';
  return '<div class="reasons">' + item.signals.map((s) =>
    '<span class="reason">' + esc(s.reason) + " <b>+" + s.weight + "</b></span>"
  ).join("") + "</div>";
}

function taskCard(item, i) {
  const card = el("div", "card clickable");
  card.dataset.tid = item.id;
  card.innerHTML =
    (pickMode
      ? '<span class="pick"><input type="checkbox" class="pickbox"' +
        (picked.has(item.id) ? " checked" : "") + "></span>"
      : "") +
    '<span class="row1"><span class="idx">' + (i + 1) + ".</span>" +
    '<span class="title">' + esc(item.title) + "</span>" +
    (item.rolled_over ? '<span class="tag warn">顺延</span>' : "") + "</div>" +
    '<div class="row1" style="margin-top:5px">' +
      '<span class="roles">' + item.roles.map(esc).join("、") + "</span>" +
      '<span class="tag">' + esc(item.kind_label) + "</span>" + stateTag(item) +
      (item.scheduled_for ? '<span class="meta">排 ' + esc(item.scheduled_for) + "</span>" : "") +
      '<span class="score">' + item.total_weight + " 分</span></div>" +
    reasonChips(item);
  if (pickMode) {
    // 勾选**不许**打开详情：不 stopPropagation 的话点复选框等于点卡片，
    // 人没法「只勾不打开」。所以选择模式下整张卡都不挂打开详情的回调。
    const box = card.querySelector(".pickbox");
    box.onclick = (e) => {
      e.stopPropagation();
      if (box.checked) picked.add(item.id); else picked.delete(item.id);
      repaintPickBar();
    };
  } else {
    card.onclick = () => openTask(item.id);
  }
  return card;
}

function renderList(data, emptyText) {
  const root = $("#root");
  root.innerHTML = "";
  // 进了不可批量操作的视图（已结束/角色）就退掉勾选态：留着它，
  // 下次回到列表时勾选还在，而人早忘了自己勾过什么。
  if (!isPickableView()) clearPick();
  if (data.rollover && data.rollover.summary) {
    root.appendChild(el("div", "note", "顺延：" + esc(data.rollover.summary)));
  }
  if (pickMode && isPickableView()) {
    repaintPickBar();
  } else if (isPickableView() && data.count) {
    // 入口只在「有东西可勾」时出现：空列表上放个「多选」是噪音。
    const bar = el("div", "pickbar");
    const enter = el("button", "btn", "多选·批量算了");
    enter.onclick = enterPickMode;
    bar.appendChild(enter);
    root.appendChild(bar);
  }
  if (!data.count) {
    root.appendChild(el("div", "empty", emptyText));
  } else {
    data.items.forEach((it, i) => root.appendChild(taskCard(it, i)));
  }
  // 没排期/排未来不进今天（6.2），但条数照报——不然刚记的事像没了(V1.84)。
  if (data.unscheduled_count) root.appendChild(el("div", "note",
    "另有 " + data.unscheduled_count + " 条没排期 —— 排个期或到「全部」里找。"));
  if (data.future_count) root.appendChild(el("div", "note",
    "还有 " + data.future_count + " 条排在后面"
    + (data.earliest_future ? "，最早 " + data.earliest_future : "") + "。"));
  $("#foot").textContent =
    data.disclaimer + " —— 助手不替你决定先做哪个。点任意一条可打开恢复契约。";
}

// --- 对话 ------------------------------------------------------------------ //
// 首屏就是一个输入框。能问什么在开场白里给成可点的按钮 ——
// 猜谜语式的助手没人会用第二次。
//
// 对话历史存 localStorage：切页签、刷新都不该丢 ——「像豆包」这点很关键，
// 之前一换视图整段对话就没了。"""
