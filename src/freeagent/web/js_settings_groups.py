"""设置页的分组、现值行与「数据 / 关于」两组（V1.132 立；V1.195 改成折叠清单）。

## 为什么从「分组标题」改成「折叠组」（V1.195）

用户贴了豆包与 Today 的设置面板（左栏分组、右栏每行「名称 · 当前值 · ›」）
问「我们也把所有设置放在一起？」。看清那两张图的做法：设置的价值不在「能改」，
而在**一屏看得见所有现值** —— 值守原先把三张长表单平铺在一页里，改一项要滚
很久，也看不出「现在到底是什么」。

学的是那条判据（一屏见现值），不学横向左栏：页面正文宽 691px 时左栏会把内容
挤成一列三十来字，比滚一屏更难看。所以改成**每组一行标题行**（组名 + 现值摘要
+ ›），点开才见控件。开合由 `<details>` 自己保证，不靠 JS 记住状态 —— 记住状态
就要多一份真源，刷新后还会和界面不一致。

## 为什么控件仍要挂在同一张 `form.set` 里

V1.132 起所有字段样式都以 `form.set` 为前缀（后代选择器）。`<details>` 包一层
不影响命中，但**一次提交仍是全量**：拆成「组内各自提交」就得让后端支持部分更新，
而 `save_settings` 现在的语义是「整份替换 + 先校验后落盘」—— 为界面便利去拆它，
会把「半吊子状态」那条纪律（先校验再写，见 endpoints_read.save_settings）拆掉。
"""
from __future__ import annotations

__all__ = ["JS_SETTINGS_GROUPS"]

JS_SETTINGS_GROUPS = r"""// 一组设置：标题行显示现值，点开才见控件（V1.195）。
// value 可以后填 —— 通道组的现值要等 /api/feishu/config 回来才知道，
// 那时直接改 summary 里的 .setg-v（不重画整组，免得把用户已经打开的输入框冲掉）。
function settingsGroup(title, value, body, open) {
  const g = el("details", "setg");
  if (open) g.open = true;
  const s = el("summary");
  s.appendChild(el("span", "setg-t", esc(title)));
  s.appendChild(el("span", "setg-v", esc(value || "")));
  s.appendChild(el("span", "setg-x", "›"));
  g.appendChild(s);
  const b = el("div", "setg-body");
  if (body) b.appendChild(body);
  g.appendChild(b);
  return g;
}

function settingsSetValue(group, text) {
  const v = group.querySelector(".setg-v");
  if (v) v.textContent = text;
}

// 只读一行：名称 / 现值 / 说明。用来回答「它现在到底是什么」，
// 不是用来改 —— 能改的都在组里。
function settingsFact(label, value, hint) {
  const row = el("div", "setg-fact");
  row.appendChild(el("span", "setg-fact-l", esc(label)));
  row.appendChild(el("span", "setg-fact-v", esc(value)));
  if (hint) row.appendChild(el("div", "hint", hint));
  return row;
}

// 备份时间是 ISO 串（2026-12-01T09:24:24）—— 摆在标题行右边读起来像一串密码。
// 只留「月-日 时:分」，与消息时间戳同一读法；解析不出就原样显示（不编一个）。
function settingsShortTime(iso) {
  if (!iso) return "还没有";
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(iso));
  return m ? m[2] + "-" + m[3] + " " + m[4] + ":" + m[5] : String(iso);
}

// 「关于与位置」—— 全部只读。它的用处是「出问题时知道该去哪看」：
// 配置文件在哪、Key 在哪、备份在哪。
function settingsAboutGroup(d) {
  const stateDir = String(d.config_path || "").replace(/[\\/][^\\/]+$/, "")
    || String(d.home || "") || "~/.steward";
  const body = el("div");
  body.appendChild(settingsFact("配置文件", d.config_path || "—",
    "非秘密项都在这里；改界面等于改这个文件，也可以直接编辑它（记得重启）。"));
  body.appendChild(settingsFact("Key 文件", stateDir + "/llm.env",
    "Key 只进这里，不写进 config.json。环境变量优先级更高。"));
  body.appendChild(settingsFact("数据目录", d.home || stateDir,
    "数据库与备份都在这里；schema 与引擎用量在「后台服务」页看。"));
  return settingsGroup("关于与位置", stateDir, body);
}

// 「数据与备份」—— 恢复出厂藏在组里（默认收起）。
// 为什么不让它出现在「不小心看到」的状态里：破坏性按钮的误触成本最高；
// 而埋到页面最底又没人找得到（实测第一位使用者就没看到）。组折叠是两不牺牲：
// 一行入口在页顶、不用滚，展开是显式动作。
function settingsDataGroup(d) {
  const body = el("div");
  const box = el("div", "card");
  box.innerHTML =
    '<div class="row1"><span class="title">恢复出厂</span>' +
    '<span class="tag warn">危险</span></div>';
  box.appendChild(el("div", "note",
    "清空全部事务数据（事务、记录、产物、审批卡）。" +
    "角色脉络、配置、Key 全部保留。执行前会自动备份，可还原。"));
  const row = el("div", "field");
  const ta = el("input");
  ta.type = "text";
  ta.id = "resetphrase";
  ta.placeholder = "确认口令";
  ta.autocomplete = "off";
  ta.style.width = "100%";
  const go = el("button", "btn", "清空并备份");
  go.onclick = async () => {
    if (!ta.value.trim()) { toast("先输入确认口令"); return; }
    // 二次确认（宁可丑也要多一道「你确定」）
    if (!confirm("将清空全部事务数据（先自动备份）。确定？")) return;
    go.disabled = true;
    try {
      const r = await api("/api/system/reset-data", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ phrase: ta.value.trim() }),
      });
      const total = Object.values(r.deleted || {})
        .reduce((a, b) => a + b, 0);
      toast("已清空 " + total + " 条；备份在 " + r.backup);
      renderSettings(await api("/api/settings"));
    } catch (e) {
      toast("没有执行：" + e.message);
      go.disabled = false;
    }
  };
  row.appendChild(ta);
  row.appendChild(go);
  box.appendChild(row);
  const hint = el("div", "hint",
    "口令（逐字输入）：<b>我确定清空所有事务数据</b>。执行器或桥接在跑时会拒绝" +
    "（正在写同一个库）—— 先停再试；备份文件名带时间戳。");
  if (d && d.last_backup) hint.innerHTML +=
    " 最近一次自动备份：<b>" + esc(d.last_backup) +
    "</b>（启动时每日一份，保留 7 份）。";
  box.appendChild(hint);
  body.appendChild(box);

  // 备份事实单独摆一行：它是「万一」那一下的底气，不该只在恢复出厂旁边出现。
  body.appendChild(settingsFact("最近自动备份", settingsShortTime(d && d.last_backup),
    "启动时每日一份，保留 7 份。"));
  const g = settingsGroup("数据与备份",
    "最近备份 " + settingsShortTime(d && d.last_backup), body);
  return g;
}

// 「委派与项目」组（V1.253）。白名单是终端 / Web / 飞书**三端共用**的准入边界，
// 不是飞书通道配置 —— 所以从「飞书通道」状态页搬到设置页，与「通道」组平级。
// 面板本体在 js_delegate_projects 的 delegateProjectsView；本组只负责分组外壳、
// 异步取清单、摘要行回显「N / M 已授权」。授权 / 撤销后面板用端点回传的整份
// 列表自绘重画（onChanged 回调即这里的 paint），不重拉整份 settings。
function delegateProjectsGroup() {
  const body = el("div");
  const g = settingsGroup("委派与项目", "正在读取…", body);
  body.appendChild(el("div", "hint", "正在读取可委派项目…"));
  const paint = (dp) => {
    body.replaceChildren();
    const items = dp.items || [];
    const n = items.filter((i) => i.allowed).length;
    settingsSetValue(g, n + " / " + items.length + " 已授权");
    body.appendChild(delegateProjectsView(dp, paint));
  };
  api("/api/delegate/projects").then(paint, (e) => {
    body.replaceChildren(el("div", "note",
      "读不到可委派项目清单：" + esc(e.message)));
    settingsSetValue(g, "读不到");
  });
  return g;
}
"""
