"""对话页的抽认卡（M1-b / V1.205）。

## 为什么是「卡」而不是「一问一答的消息」

如果做成一条 bot 消息再等用户回文本，就要判断用户那句自然语言算不算答对 ——
那就回到模型自评（M1 明确要防的循环）。卡的做法是：**答案摆在卡里**，人自己
展开、自己对照、自己点三档。判分的人不是它，是使用者 —— 真值仍在外面。

## 为什么不编问句

`subject` 是答案原文。把陈述改写成问句会引入改写（M2 要防的漂移），所以
**不生成题面**：提示就是 `subject` 的前一截，点开看全文。它不是一道题，
它是「这条还在不在」的检查 —— 这层意义写在设计文档 M1-b，别在这里升格。

## 一屏只一张

同一个 id 弹出过就记在 localStorage（跟会话走，同草稿的 key 前缀），不再弹。
没有到期就什么都不画 —— 常态不该有动静。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_PROBE"]

JS_CHAT_PROBE = r"""//: 提示露出的字数。约为一行，再长就等于把答案给了。
const PROBE_HINT_CHARS = 14;

async function chatProbe() {
  const log = $("#chatlog");
  if (!log) return;
  let draw;
  try {
    draw = await api("/api/learning/probe");
  } catch (e) {
    return;  // 抽测取不到不该挡住对话（与 /api/health 同一条：辅助不挡主路）
  }
  const item = draw.item;
  if (!item || !item.id) return;
  if (probeSeenHas(String(item.id))) return;
  probeMark(String(item.id));
  log.appendChild(probeCard(item));
}

// 弹过的 id 跟会话走：换会话不背上一轮的债，同一会话里不反复弹。
function probeKey() {
  return (typeof chatKey === "function" ? chatKey() : "chat") + ".probe";
}

function probeSeenHas(id) {
  try {
    return (JSON.parse(localStorage.getItem(probeKey()) || "[]") || []).includes(id);
  } catch (e) {
    return false;
  }
}

function probeMark(id) {
  let ids = [];
  try {
    ids = JSON.parse(localStorage.getItem(probeKey()) || "[]") || [];
  } catch (e) {
    ids = [];
  }
  ids.push(id);
  // 只留最近 80 个：这份清单只为「别重复弹」，不是一个账本，不必无限长。
  if (ids.length > 80) ids = ids.slice(-80);
  try {
    localStorage.setItem(probeKey(), JSON.stringify(ids));
  } catch (e) { /* 存不进去就下次再弹，不报错 */ }
}

function probeCard(item) {
  const card = el("div", "probe");
  const head = el("div", "probe-h");
  head.appendChild(el("span", "probe-tag", "该测一条了"));
  head.appendChild(el("span", "probe-kind", item.kind === "dispatch" ? "派活" : "事实"));
  card.appendChild(head);

  const text = String(item.subject || item.ref || "");
  const q = el("div", "probe-q", "");
  const hint = text.length > PROBE_HINT_CHARS ? text.slice(0, PROBE_HINT_CHARS) + "…" : text;
  q.appendChild(el("span", "probe-hint", "不看资料，这一条你还记得吗？"));
  q.appendChild(el("div", "probe-text", hint));
  card.appendChild(q);

  const open = el("button", "btn ghost probe-open", "显示答案");
  card.appendChild(open);

  const ans = el("div", "probe-a", "");
  ans.hidden = true;
  ans.appendChild(el("div", "probe-text", text));
  if (item.evidence) {
    ans.appendChild(el("div", "probe-src", "出处：" + probeShort(item.evidence)));
  }
  card.appendChild(ans);

  const acts = el("div", "probe-acts");
  acts.hidden = true;
  [["pass", "答对了"], ["fail", "答错了"], ["unjudged", "说不准"]].forEach(
    ([result, label]) => acts.appendChild(probeBtn(item, result, label, card))
  );
  card.appendChild(acts);

  open.onclick = () => {
    ans.hidden = false;
    acts.hidden = false;
    open.hidden = true;
  };
  return card;
}

function probeBtn(item, result, label, card) {
  const b = el("button", "btn ghost probe-btn", label);
  if (result === "pass" && !item.evidence) {
    b.disabled = true;
    b.title = "这条没有可回指的观察，不能记「答对了」。";
    return b;
  }
  b.onclick = async () => {
    card.querySelectorAll(".probe-btn").forEach((x) => { x.disabled = true; });
    try {
      const r = await post("/api/learning/" + encodeURIComponent(item.id) + "/review", { result });
      const next = r && r.item && r.item.due_at ? "下次 " + String(r.item.due_at).slice(5, 10) : "不再排期";
      const done = el("div", "probe-done", "已记「" + label + "」 · " + next);
      card.appendChild(done);
      card.querySelector(".probe-acts").hidden = true;
      toast("已记：" + label);
    } catch (e) {
      card.querySelectorAll(".probe-btn").forEach((x) => { x.disabled = false; });
      toast("没记上：" + e.message);
    }
  };
  return b;
}

function probeShort(path) {
  const parts = String(path).split("/").filter(Boolean);
  return parts.slice(-2).join("/") || String(path);
}
"""
