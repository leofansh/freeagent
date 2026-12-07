"""对话首屏欢迎区（V1.145；V1.194 分两组；V1.197 第二组升成灵感卡）。

为什么独立成文件：``js_chat.py`` 已贴 250 行上限，首屏只做「空对话时
摆一块居中欢迎区 + 可点例子」，不该挤进去。

纪律：点例子只**填进输入框**（与 chips 同一交互，可改再发），不替人发；
欢迎区只在历史为空时出现，有消息后由 ``addMsg`` 摘掉 ``.is-empty``。
它取代 V1.133 的可关闭引导卡 —— 空对话本来就该友好，永久关闭是反模式
（关掉之后首屏只剩一个空框，人反而更不知道从哪开始）。

## 为什么要两组（V1.194）

原先只有一组「试试这样问」，七条全是问句。照 Today AI 看明白一件事：
它首屏摆的不是「你能问什么」，而是「**我可以替你做哪几件小事**」——
点一下就给你一整段写好的活，人只改两个词。这两种东西发出去以后**走的
不是同一条路**：问句进规则层（读已经记下的事），任务稿交给引擎（读写
文件、跑测试）。混在一组里，人会把派活稿当问题发出去，然后奇怪它答非所问。

所以分两组摆，第二组标题里就写明「填好后点『派活』」——
路线在填之前就说清，不靠填完再解释。

## 第二组为什么长成卡（V1.197）

原先那张卡只有「标题 + 整段稿子的前两行」—— 人看到的其实是提示词的
开头，而不是「这件事交给我会得到什么」。改成 ``符号 + 标题 / 交付说明``
两行：符号给扫读锚点，交付说明回答「做成什么样」。顶上一行 ``draft_note``
写清这四条凭什么 —— **推荐说不出依据就是广告**，Today 的灵感卡前面那句
「你的算力散热这条线正需要…」学的就是这处（``test_web_chat_start`` 盯着它
必须是真的：这几件确实只碰本地目录）。

问句那一组只取前 4 条：首屏不是清单，是入口。其余几条在 ``/help``
里仍在（同一份 ``CAN_DO``，这里只是展示裁剪，不另存一份）。
"""

from __future__ import annotations

__all__ = ["JS_ONBOARD"]

JS_ONBOARD = r"""// 首屏欢迎区：空对话时居中摆一句介绍 + 两组可点的例子（问句 / 任务稿）。
// 点一下填框，不发送。
const CW_ASK_MAX = 4;   // 首屏只摆前四条问句，其余在 /help 里

function cwFill(text) {
  const ta = $("#chatinput");
  if (!ta) return;
  ta.value = text;
  ta.focus();
  ta.dispatchEvent(new Event("input"));   // 让草稿钩子把它存下来
}

function renderChatWelcome(menu) {
  const log = $("#chatlog");
  if (!log || log.querySelector(".chat-welcome")) return;

  const box = el("div", "chat-welcome");
  box.appendChild(el("div", "cw-hero", "你好，我是值守"));
  box.appendChild(el("div", "cw-sub", esc(menu.notice || "")));

  box.appendChild(el("div", "cw-label", "想先知道点什么"));
  const grid = el("div", "cw-grid");
  (menu.can_do || []).slice(0, CW_ASK_MAX).forEach((s) => {
    const b = el("button", "cw-card", esc(s));
    b.onclick = () => cwFill(s);
    grid.appendChild(b);
  });
  box.appendChild(grid);

  // 灵感卡（V1.197）：一行「符号 + 标题」，下面一行交付说明；整段稿子在
  // dataset 里，点一下进框。说明书（交付形态 / 边界 / 做完问什么）不上卡面 ——
  // 卡面只回答「这是件什么活」，细节进输入框后照样看得见。
  const drafts = menu.drafts || [];
  if (drafts.length) {
    box.appendChild(el("div", "cw-label", "让它做（改好后点「派活」）"));
    if (menu.draft_note) box.appendChild(el("div", "cw-note", esc(menu.draft_note)));
    const list = el("div", "cw-list");
    drafts.forEach((d) => {
      const b = el("button", "cw-task");
      const top = el("div", "cw-task-top");
      top.appendChild(el("span", "cw-task-e", esc(d.emoji || "")));
      top.appendChild(el("span", "cw-task-t", esc(d.title || "")));
      b.appendChild(top);
      b.appendChild(el("div", "cw-task-s", esc(d.subtitle || "")));
      b.dataset.draft = d.draft || "";
      b.onclick = () => cwFill(b.dataset.draft);
      list.appendChild(b);
    });
    box.appendChild(list);
  }

  log.appendChild(box);
}
"""
