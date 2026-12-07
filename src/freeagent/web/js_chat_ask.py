"""对话页的等待条（V1.184）：授权卡 / 提问卡 / 停止，从工作台搬来，只留这一处。

## 为什么搬

用户的诉求是「彻底集中到对话界面」。而 V1.183 之后对话页派活时，右栏只给一句
「去工作台决定」—— 人得为点一下「允许」离开这一轮，那正是两个界面并存的症状。

后端本来就是一套：``/api/agent/state`` 的 ``turn.ask`` 给出待决卡，
``/api/agent/decide`` 收答复，``/api/agent/stop`` 停一轮 —— 与工作台、飞书
同一个服务层。这里只是把**同一个端点的界面**摆到人干活的地方（一处能力一份实现，
不动写入口，不动审批语义）。

## 为什么不把它插进 #chatlog

对话历史存在 localStorage，插进去的卡会被当成一条消息存下、刷新后重放一份
「等你授权」的假卡。所以它是 ``.chat`` 里独立的 ``#chat-ask``，位于对话流与
输入框之间，每次由 ``/api/agent/state`` 现读现画 —— 没有第二份状态。

## 载荷没变就不动 DOM

工作台踩过的坑（V1.35 真机）：每 2 秒重画一次会把人正在输入的回答抹掉。
这里同样先比对签名（turn.id + status + ask.request_id），不变就一个字都不动。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_ASK"]

JS_CHAT_ASK = r"""// 同一时刻只让一次答复在路上：连点「允许」会发两个 decide，第二个必失败。
let chatAskBusy = false;
// 上一次画出来的载荷签名。同签名不重画 —— 否则输入回答到一半会丢字。
let chatAskSig = "";

function chatAskMount(center) {
  if ($("#chat-ask")) return;
  const bar = center && center.querySelector(".chatbar");
  if (!center) return;
  const box = el("div", "chat-ask"); box.id = "chat-ask"; box.hidden = true;
  // 位置：对话流与输入框之间。人刚发完一句话，眼睛就在这一带。
  if (bar) center.insertBefore(box, bar); else center.appendChild(box);
}

async function chatAskPaint(st) {
  const box = $("#chat-ask");
  if (!box) return;
  let state = st;
  if (!state) { try { state = await api("/api/agent/state"); } catch (e) { return; } }
  const turn = state.turn || null;
  const sig = turn
    ? [turn.id, turn.status, (turn.ask && turn.ask.request_id) || ""].join("|")
    : "";
  if (sig === chatAskSig) return;
  chatAskSig = sig;
  box.replaceChildren();
  // 只有三种时候这条该出现：等授权 / 等回答 / 正在跑（给一个停止）。
  if (!turn || (!turn.ask && turn.status !== "running" && turn.status !== "waiting")) {
    box.hidden = true; return;
  }
  box.hidden = false;
  if (turn.ask) box.appendChild(chatAskCard(turn));
  else box.appendChild(chatAskRunning(turn));
}

// 待决卡：三选项（允许这一次 / 本会话内允许此类 / 拒绝）加提问时的一问一答。
// V1.185 工作台整页删除之后，这张卡是全应用唯一的一份 —— 别在别处再画一遍。
function chatAskCard(turn) {
  const card = el("div", "chat-ask-card");
  const isQ = turn.ask.kind === "question";
  const head = el("div", "chat-ask-head");
  head.appendChild(el("span", "chat-ask-tag", isQ ? "它要问你" : "要你授权"));
  const title = el("span", "chat-ask-title");
  title.textContent = turn.ask.label || "";      // 标签来自引擎，走 textContent
  head.appendChild(title);
  card.appendChild(head);
  // detail 是服务端拼的「动作 / 影响路径 / diff / 授权多久」，原样给、只转义：
  // 截断或重新拼装，人点的就是「信任」而不是「确认」（同工作台的注释）。
  if (turn.ask.detail && !isQ) {
    const d = el("div", "chat-ask-detail");
    d.textContent = turn.ask.detail;
    card.appendChild(d);
  }
  const row = el("div", "chat-ask-acts");
  if (isQ) {
    const input = el("input", "chat-ask-input");
    input.id = "chat-ask-answer";
    input.placeholder = "你的回答（回车提交）";
    input.onkeydown = (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        chatDecide(turn.id, true, (input.value || "").trim());
      }
    };
    row.appendChild(input);
    const ok = el("button", "btn primary", "答复");
    ok.onclick = () => chatDecide(turn.id, true, (input.value || "").trim());
    row.appendChild(ok);
    const skip = el("button", "btn danger", "不答，停掉");
    skip.onclick = () => chatDecide(turn.id, false, "");
    row.appendChild(skip);
  } else {
    const ok = el("button", "btn primary", "允许这一次");
    ok.onclick = () => chatDecide(turn.id, true, "");
    row.appendChild(ok);
    const ses = el("button", "btn", "本会话内允许此类");
    ses.onclick = () => chatDecide(turn.id, true, "", "session");
    row.appendChild(ses);
    const no = el("button", "btn danger", "拒绝");
    no.onclick = () => chatDecide(turn.id, false, "");
    row.appendChild(no);
  }
  card.appendChild(row);
  if (!isQ) card.appendChild(el("div", "chat-ask-note",
    "允许这一次只放这一个动作；本会话内允许此类，同类动作本次不再问" +
    "（换一种动作、换一轮、换目录仍会问，没有「永远允许」）。"));
  return card;
}

function chatAskRunning(turn) {
  const card = el("div", "chat-ask-card chat-ask-run");
  const lbl = el("span", "chat-ask-title");
  lbl.textContent = "它在跑：" + (turn.brief || "");   // 原话来自人，走 textContent
  card.appendChild(lbl);
  const stop = el("button", "btn danger", "停止");
  stop.onclick = () => chatStop(turn.id);
  card.appendChild(stop);
  return card;
}

// 答完立刻重画一次：不重画要等轮询那 1.5 秒，人会以为「点了没反应」。
async function chatDecide(id, allow, answer, scope) {
  if (chatAskBusy) return;
  chatAskBusy = true;
  try {
    await post("/api/agent/decide",
      { id: id, allow: allow, answer: answer || "", scope: scope || "" });
  } catch (e) { toast(e.message); }
  finally { chatAskBusy = false; }
  chatAskSig = ""; chatAskPaint();
  if (typeof chatSidePaint === "function") chatSidePaint();
}

async function chatStop(id) {
  if (chatAskBusy) return;
  chatAskBusy = true;
  try { await post("/api/agent/stop", { id: id }); }
  catch (e) { toast(e.message); }
  finally { chatAskBusy = false; }
  chatAskSig = ""; chatAskPaint();
  if (typeof chatSidePaint === "function") chatSidePaint();
}
"""
