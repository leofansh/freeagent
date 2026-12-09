"""「更多」里的三个组页（V1.193）。

## 为什么要有组

原来下拉一栏 12 项：记忆的四个侧面（记住什么 / 画像 / 角色 / 关系）、事务的
三个状态（承诺 / 待处理 / 催办）、回顾两件（周回顾 / 已结束），加上后台服务、
飞书通道、设置。第一性原理上看，导航只承担一件事：**让人在两秒内找到想找的那
一件**。人一次扫得动的入口是 5±2 项；到 12 项，找就变成了逛，而且同一件事被
拆成四五个入口（「它对我的认识」被拆成记住什么 / 画像 / 角色 / 关系），
每次都得先猜「这件事在哪个词下面」。

所以按「同一件事一个入口」合成三组，进去页内分段：

- **它了解我**：记住什么 / 画像 / 角色 / 关系
- **回顾**：周回顾 / 已结束
- **等着的**：承诺 / 待处理 / 催办

## 为什么不重写渲染

每一段都调用**原来那个** render 函数，一个字没改。两个理由：① 一处能力一份
实现 —— 组页只是入口，不是第二份页面；② 那些函数进场就 ``root.innerHTML = ""``，
所以分段条必须挂在 ``#root`` **外面**（``#groupbar``，见 markup.py），
否则第一段就把条子清掉了。这条是这套做法里唯一的形状约束，改了就会崩。

## 旧视图名一个不删

``harness`` / ``model`` / ``roles`` / ``contacts`` / ``week`` / ``closed`` /
``promises`` / ``pending`` / ``nudge`` 仍是可用 view（``load()`` 的老分支照旧），
深链、脚本、测试里的旧调用都不受影响；只是菜单不再把它们列成平级入口。
"""

from __future__ import annotations

__all__ = ["JS_NAV_GROUPS"]

JS_NAV_GROUPS = r"""// 组名 → [组标题, [[段名, 段标题, 渲染函数], ...]]。
// 段渲染一律拿 $("#root") 现取：段函数内部先清空容器，所以不能预先缓存。
const NAV_GROUPS = {
  know: ["它了解我", [
    ["harness", "记住了什么", () => renderHarness($("#root"))],
    // 学习账（V1.204）：与「记住了什么」分开一段 —— 前者是事实回显，
    // 这里回答「哪些已经能被外部核对过、下次什么时候再测」。
    ["learning", "学会了什么", () => renderLearning($("#root"))],
    ["model", "画像", () => renderModel($("#root"))],
    ["roles", "角色", async () => renderRoles(await api("/api/roles"))],
    ["contacts", "关系", () => renderContacts($("#root"))],
  ]],
  review: ["回顾", [
    ["week", "周回顾", () => renderWeek($("#root"))],
    // 聊过的会话（V1.243 / 〇.10.6）：与「周回顾」并列 —— 两个都是**回头看**，
    // 一个看做过的事，一个看说过的话。会话是对象，所以它得有个能被看见的地方。
    ["sessions", "我们聊过什么", () => renderSessions($("#root"))],
    ["closed", "已结束", async () => {
      const d = await api("/api/all?scope=closed");
      renderList(d, "还没有已结束的事务。");
    }],
  ]],
  owing: ["等着的", [
    ["promises", "承诺", () => renderPromises($("#root"))],
    ["pending", "待处理", () => renderPending($("#root"))],
    ["nudge", "催办", () => renderNudge($("#root"))],
  ]],
};

// 画分组条并把第一段渲染出来。返回 false 表示这不是组页（调用方走老分支）。
async function loadGroup(name) {
  const g = NAV_GROUPS[name];
  if (!g) return false;
  const bar = $("#groupbar");
  if (!bar) return false;
  bar.hidden = false;
  bar.textContent = "";
  bar.appendChild(el("span", "grp-title", g[0]));
  const tabs = [];
  const show = async (i) => {
    tabs.forEach((t, k) => t.setAttribute("aria-selected", String(k === i)));
    await g[1][i][2]();
  };
  g[1].forEach((part, i) => {
    const t = el("button", "grp-tab", part[1]);
    t.setAttribute("aria-selected", String(i === 0));
    t.onclick = () => { show(i); };
    tabs.push(t);
    bar.appendChild(t);
  });
  await show(0);
  return true;
}

function groupIsActive(name) { return !!NAV_GROUPS[name]; }

// 离开组页时收起分段条。放在这里而不是 load() 里，是为了让 load() 少长几行
// （js_boot.py 贴着 250 行上限）。
function hideGroupBar() {
  const bar = $("#groupbar");
  if (bar) { bar.hidden = true; bar.textContent = ""; }
}
"""
