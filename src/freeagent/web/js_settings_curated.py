"""设置页的「日常可选模型」清单（V1.186 从委派总览页挪来）。

## 为什么它该在设置页

它写的是 ``/api/oc/curation``：**只影响 FreeAgent 自己的选择器**（对话页
输入栏的下拉 + 飞书那四张卡），不碰引擎的配置。也就是说它是一份「偏好」，
不是「派活」，更不是「已派出的活」—— 委派总览页删掉之后，它的家只能是
设置页。

## 为什么懒加载

``/api/oc/options`` 要起引擎探活（实测约 9 秒，网络差时更久）。设置页首屏
不该为一块默认折叠的清单拖慢 —— **展开时才请求**。与之配套：展开失败要说
原因和下一步（引擎没起来 → 去「后台服务」页启动），不能留一张空表让人猜。

## 为什么默认折叠

85 个模型是一屏看不完的滚动条，日常要勾的不到十个。与 V1.186 之前
``js_oc_cards`` 里的口径一致（那块的注释与教训一并继承，见
:mod:`freeagent.web.js_oc_cards` 的历史）。
"""

from __future__ import annotations

__all__ = ["JS_SETTINGS_CURATED"]

JS_SETTINGS_CURATED = r"""
// provider 分组用的显示名 → 回传值用 providerID。
// 不能只靠 value.split("/")[0] 当组名：用户看到的是 "OpenCode Zen"，
// 而载荷里是 "opencode"。混用会让界面出现两个看起来一样的组。
function curatedGroupOf(options, modelValue) {
  const hit = options.find((o) => o.value === modelValue);
  if (!hit || !hit.hint) return "";
  // hint 形如「OpenCode Zen」或「OpenCode Zen · 3 档」
  return hit.hint.split("·")[0].trim();
}

function curatedSection() {
  const box = el("details", "card");
  box.appendChild(el("summary", "", "日常可选模型（对话页与飞书的选择器只列这些）"));
  const body = el("div", "");
  box.appendChild(body);
  // 只请求一次：收起再展开不该再问一遍引擎（那是 9 秒）。
  let loaded = false;
  box.addEventListener("toggle", () => {
    if (!box.open || loaded) return;
    loaded = true;
    body.appendChild(el("div", "loading", "正在问引擎有哪些模型…"));
    api("/api/oc/options").then((d) => {
      body.replaceChildren();
      curatedRender(d.curated || {}, body);
    }, (e) => {
      // fail-closed：读不到就说清原因和出路，不画一张空清单。
      body.replaceChildren(el("div", "note",
        "读不到模型清单：" + esc(e.message) +
        " —— 引擎没起来的话，去「后台服务」页启动它，回来再展开这块。"));
    });
  });
  return box;
}

function curatedRender(curated, body) {
  const on = curated.models || [];
  const available = curated.available || [];
  body.appendChild(el("div", "hint",
    curated.configured
      ? "已勾 " + on.length + " 个。没勾的不会出现在选择器里，但随时能加回来。"
      : "没挑过 —— 现在给的是全部 " + available.length + " 个。勾几个常用的，选择器就只列它们。"));
  if (!available.length) {
    body.appendChild(el("div", "note",
      "现在读不到可用的模型（后台引擎没起来，或没有已连接凭据的 provider）。"));
    return;
  }

  const details = el("details", "");
  if (curated.configured) details.open = true;
  details.appendChild(el("summary", "", curated.configured
    ? "增删（已勾 " + on.length + " 个）"
    : "挑几个放进日常清单"));

  // 勾选即写。重画整块 body（说明 + 清单）：开合状态挂在 box 上，
  // 不受重画影响；只重画 details 会让上面那句「已勾 N 个」停在旧数字上。
  const repaint = () => api("/api/oc/options").then((d) => {
    body.replaceChildren();
    curatedRender(d.curated || {}, body);
  }, (e) => toast("改不了：" + e.message));
  const toggle = (o, isOn) => {
    api("/api/oc/curation", {
      method: "POST",
      body: JSON.stringify({ action: isOn ? "add" : "remove", model: o.value }),
    }).then(repaint, (e) => toast("改不了：" + e.message));
  };

  // 按 provider 分组：用户认的是 provider（它在 OpenCode 里要单独登录），
  // 而 85 个模型平铺着根本看不出「哪些要凭据」。
  const groups = {};
  available.forEach((o) => {
    const g = curatedGroupOf(available, o.value);
    (groups[g || "其他"] = groups[g || "其他"] || []).push(o);
  });
  Object.keys(groups).sort().forEach((g) => {
    details.appendChild(el("div", "hint",
      esc(g) + "（" + groups[g].length + " 个）"));
    const list = el("div", "currow");
    groups[g].forEach((o) => {
      const id = "cur-" + o.value.replace(/[^a-z0-9]/gi, "-");
      const isOn = on.indexOf(o.value) >= 0;
      const item = el("label", "curopt");
      item.innerHTML = '<input type="checkbox" id="' + id + '"' +
        (isOn ? " checked" : "") + "><span>" + esc(o.label) + "</span>" +
        (o.hint ? '<span class="tag">' + esc(o.hint) + "</span>" : "");
      item.querySelector("input").addEventListener("change", (e) =>
        toggle(o, e.target.checked));
      list.appendChild(item);
    });
    details.appendChild(list);
  });

  body.appendChild(details);
  body.appendChild(el("div", "hint",
    "清单<strong>只影响 FreeAgent 的选择器</strong>（对话页输入栏 + 飞书）。" +
    "桌面端里仍然是你自己的那份 —— 两边各管各的，" +
    "FreeAgent 不会去改引擎的配置（那是桌面端的文件，" +
    "两个进程抢一个配置文件迟早互相覆盖）。<br>" +
    "「连接提供商 / 配 API Key」也不在这里做：" +
    "引擎那个接口会返回明文 Key，而这个页面没有鉴权（只监听回环）。" +
    "配凭据请在引擎的桌面端里做。"));
}
"""
