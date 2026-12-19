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
    // all=1：连归档的一起取回来 —— 看不见的东西没法恢复，
    // 所以「已归档」一栏与列表在同一页（V1.248）。
    d = await api("/api/sessions?limit=30&all=1");
  } catch (e) {
    root.appendChild(el("div", "note", "会话读不出来：" + esc(e.message)));
    return;
  }
  root.appendChild(el("h2", null, "我们聊过什么"));
  // 「开一条新线」就是把 Web 这个位置挪到一条新会话上；旧线一行不删。
  const news = el("button", "btn", "开一条新线");
  news.onclick = async () => {
    news.disabled = true;
    try {
      const res = await api("/api/sessions/new", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: "" }) });
      // 跟着换会话 key、清内存消息，免得旧流水残留（V1.521）。
      const sid = res && res.conversation && res.conversation.id;
      if (sid) chatUseSession(sid);
      history_ = [];
      toast("已开新会话");
      await load("chat");
    } catch (e) {
      toast("开新会话失败：" + e.message);
      news.disabled = false;
    }
  };
  root.appendChild(news);
  if (!d.items.length) {
    root.appendChild(el("div", "note",
      "还没聊过 —— 在飞书里说一句就有第一条（这里列的是聊过的全部，不会因为换了一条就消失）。"));
    return;
  }

  const when = (s) => esc((s || "").slice(5, 16).replace("T", " "));
  const who = (r) => (r === "user" ? "我" : "你");
  const live = d.items.filter((c) => !c.archived);
  const shelved = d.items.filter((c) => c.archived);

  live.forEach((c) => root.appendChild(cardFor(c, when, who)));
  if (!live.length) {
    root.appendChild(el("div", "note", "没有还在用的会话 —— 归档的都在下面。"));
  }

  if (shelved.length) {
    // 复用已有的 details.advanced 样式（style.py）：那是一套「默认合上、
    // 一行高」的折叠区，正是归档该有的样子 —— 不新增一套配色。
    const fold = el("details", "advanced");
    fold.appendChild(el("summary", null, "已归档（" + shelved.length + "）"));
    shelved.forEach((c) => fold.appendChild(cardFor(c, when, who)));
    root.appendChild(fold);
  }
  root.appendChild(el("div", "note", esc(d.note)));
}

// 一张会话卡。归档的只给「恢复」，不给「接着说」——
// 收起来的东西再点进去聊，等于归档按钮没生效。
function cardFor(c, when, who) {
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
  card.appendChild(el("div", "note", esc(c.key) + " · 共 " + c.turn_count + " 句"
    + (c.archived_at ? " · 收于 " + when(c.archived_at) : "")));
  card.appendChild(actionsFor(c));
  return card;
}

// 一枚动作 = 一次 POST + 一次重画。抽出来只为不让三条路径各写一遍。
function actBtn(label, path, okText, after) {
  const b = el("button", "btn ghost", label);
  b.onclick = async () => {
    b.disabled = true;
    try {
      await api(path, { method: "POST" });
      toast(okText);
      await after();
    } catch (e) {
      toast(label + "失败：" + e.message);
      b.disabled = false;
    }
  };
  return b;
}

function actionsFor(c) {
  const bar = el("div", "meta");
  const again = () => (c.channel === "web" ? load("chat") : renderSessions($("#root")));
  const base = "/api/sessions/" + encodeURIComponent(c.id);

  if (!c.archived) {
    // V1.247 起跨通道也能切回来（状态按会话 id 存，读的就是同一条线），
    // 所以这枚按钮对**任何通道**的会话都给 —— 从前只给 web 是旧限制留下的。
    bar.appendChild(actBtn("在这条上接着说", base + "/use", "已切回「" +
      (c.title || "未命名") + "」", again));
  }
  bar.appendChild(c.archived
    ? actBtn("恢复", base + "/unarchive", "已放回列表", () => renderSessions($("#root")))
    : actBtn("归档", base + "/archive", "已归档（流水一句没删）", () => renderSessions($("#root"))));

  const ren = el("button", "btn ghost", "改名");
  ren.onclick = async () => {
    const title = (prompt("这条会话叫什么？", c.title || "") || "").trim();
    if (!title) return;
    try {
      await api(base + "/rename",
        { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title }) });
      toast("已改名");
      await renderSessions($("#root"));
    } catch (e) {
      toast("改名失败：" + e.message);
    }
  };
  bar.appendChild(ren);
  // 删除（V1.249）：唯一撤不回来的动作，所以给的是两段 —— 先问「会删掉什么」，
  // 人也看过那句「一共 N 句」再按确定。后端第二段才真删。
  bar.appendChild(purgeBtn(c, base));
  return bar;
}

function purgeBtn(c, base) {
  const b = el("button", "btn ghost danger", "删除");
  b.onclick = async () => {
    b.disabled = true;
    let p;
    try {
      p = await api(base + "/purge", postJson({ confirm: false }));
    } catch (e) {
      // 「还接着一个位置」也走这里：回执本身带着下一步，原样说出来就够了。
      toast("删不了：" + e.message);
      b.disabled = false;
      return;
    }
    const w = p.will_delete || {};
    if (!confirm("删掉「" + (w.title || "未命名") + "」？\n这条一共 " +
        w.turns + " 句，删了找不回来。")) {
      b.disabled = false;
      return;
    }
    try {
      await api(base + "/purge", postJson({ confirm: true }));
      toast("已删除（" + w.turns + " 句）");
      await renderSessions($("#root"));
    } catch (e) {
      toast("删除失败：" + e.message);
      b.disabled = false;
    }
  };
  return b;
}

function postJson(body) {
  return { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) };
}"""