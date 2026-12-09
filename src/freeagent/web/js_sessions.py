"""Web「我们聊过什么」视图（设计文档 §〇.10.6 / V1.243）。

## 为什么单独成文件

``js_boot.py`` 贴着 250 行上限（``TestWebPackageStaysSmall`` 守着）。这一页
在「回顾」组里当一段，与周回顾、已结束并列 —— 组页只负责入口，不重写渲染。

## 排列规矩（有审美的那部分）

- **一条会话一张卡，不加边框嵌套**：卡里就是「时间 · 通道 · 标题」一行，
  随后两行原文。信息密度靠留白分层，不靠再加一层框。
- **「现在」只标一处**：一个位置正指着的那条打 ``NOW`` 标。理由是「现在」
  这个词本身有歧义 —— 到底指最近活跃，还是指此刻绑着？这里统一按后者，
  因为前者已经在**排序**里表达了（新→旧），再用颜色说一遍就是噪音。
- **空态说清楚为什么空**：不说「暂无数据」，而说「还没聊过 —— 在飞书里
  说一句就有第一条」。
- 所有动态文本过 ``esc()`` 再进 ``el()``（V1.117 的教训）。
"""

from __future__ import annotations

__all__ = ["JS_SESSIONS"]

JS_SESSIONS = r"""async function renderSessions(root) {
  root.innerHTML = "";
  let d;
  try {
    d = await api("/api/sessions?limit=30");
  } catch (e) {
    root.appendChild(el("div", "note", "会话读不出来：" + esc(e.message)));
    return;
  }
  root.appendChild(el("h2", null, "我们聊过什么"));
  if (!d.items.length) {
    root.appendChild(el("div", "note",
      "还没聊过 —— 在飞书里说一句就有第一条（这里列的是聊过的全部，不会因为换了一条就消失）。"));
    return;
  }

  const when = (s) => esc((s || "").slice(5, 16).replace("T", " "));
  const who = (r) => (r === "user" ? "我" : "你");

  d.items.forEach((c) => {
    const card = el("div", "card");
    const head = el("div", "meta");
    head.appendChild(el("span", null, when(c.updated_at) + " · "));
    head.appendChild(el("span", null, esc(c.channel_label) + " · "));
    head.appendChild(el("span", null, esc(c.title || "(未命名)")));
    if (c.current) head.appendChild(el("span", "now-tag", "现在"));
    card.appendChild(head);

    c.turns.forEach((t) => {
      card.appendChild(el("div", null, who(t.role) + "：" + esc(t.text)));
    });
    if (!c.turns.length) {
      card.appendChild(el("div", "note", "这条还没说过话。"));
    }
    // 位置只说在最后一行：它是「这句话从哪儿来」的注脚，不是标题的一部分。
    card.appendChild(el("div", "note",
      esc(c.key) + " · 共 " + c.turn_count + " 句"));
    root.appendChild(card);
  });
  root.appendChild(el("div", "note", esc(d.note)));
}"""