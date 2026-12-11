"""设置页（V1.195 改成「一组一行、点开才改」的折叠清单）。

## 这一版的起因

用户贴了豆包 / Today 的设置面板问「我们也把所有设置放在一起？」。原来这一页
是三张长表单平铺：模型、运行与降级、排序偏好、恢复出厂，要改最后一项得滚很久，
而且**看不出现在是什么** —— 现值全藏在输入框里，得逐个点进去读。

改成五组，每组一行标题（组名 + 现值摘要 + ›），点开才见控件：

| 组 | 里面 |
|---|---|
| 模型与引擎 | 服务商 / 地址 / 模型名 / Key / 测试连通 / 日常可选模型 |
| 运行与排序 | 超时 / 失败退回 / 精力档位 |
| 通道 | 飞书凭据（复用 js_feishu_config 那份表单，见那里的四条约束） |
| 委派与项目 | 可委派目录白名单（三端共用，面板在 js_delegate_projects） |
| 数据与备份 | 恢复出厂 + 备份时间（`settingsDataGroup`，见 js_settings_groups） |
| 关于与位置 | config / Key / 数据目录（全只读） |

## 为什么这是「放在一起」而不是「放进一个弹层」

设置是低频、一次改一项的事，它的价值是**一屏扫完所有现值**；在这一页里做弹出
图层只会多一层，不省一次点击。而**运行状态**（进程在不在跑、日志）不住这里 ——
那是「现在怎么了」，不是「定成什么」，混进来会让两个问题互相干扰。所以「后台
服务」「飞书通道」仍是各自的页，本页通道组只给一句指路。

## 为什么提交仍是整张表单

见 `js_settings_groups` 的说明：拆成「每组各自提交」要动 `save_settings` 的
「先校验后落盘」纪律。所以组只是视觉上的折叠，字段始终在同一张 `form.set` 里，
一次提交全量 —— 每组的「保存并生效」按钮都是同一个 submit。

## 踩过的坑（别当注释删）

本文件曾长期正好 250 行（`TestWebPackageStaysSmall`）。这一版把「恢复出厂 /
数据 / 关于」三块搬去 `js_settings_groups`，才腾出空间 —— 加内容先想「哪块能
搬走」，别缩注释，注释在这里就是论证。
"""
from __future__ import annotations

__all__ = ["JS_SETTINGS"]

JS_SETTINGS = r"""// 三个精力档。[key, 标签]。必须与 EnergyWindows（services/sorting.py）一致。
const BANDS = [
  ["morning", "早晨"],
  ["afternoon", "下午"],
  ["evening", "晚上"],
];

// 被环境变量压住的字段名 -> 人话。键必须与 config.overridden_by_env() 返回的一致。
const FIELD_LABEL = {
  provider: "服务商",
  model: "模型名",
  base_url: "接口地址",
  timeout: "超时",
  llm_enabled: "智能层开关",
  allow_fallback: "失败退回规则层",
};

function renderSettings(d) {
  const root = $("#root");
  root.innerHTML = "";

  // --- 环境变量覆盖提示：不说，用户会以为设置坏了 ---
  if (d.overridden_by_env && d.overridden_by_env.length) {
    const names = d.overridden_by_env
      .map((f) => FIELD_LABEL[f] || f).join("、");
    root.appendChild(el("div", "note",
      "⚠ 启动时设了环境变量，" + esc(names) +
      " 由环境变量决定，改这里<b>不会生效</b>。要去掉那个环境变量，或改它的值。"));
  }

  root.appendChild(el("div", "hint",
    "点任意一行展开改。全部设置都在这一页；" +
    "「模型 / 工作模式 / 推理档 / 授权档」是每轮都要动的，留在对话页输入栏。"));

  const llm = renderLlmSection(d);
  const f = el("form", "set");
  // 每个可改组各放一个「保存并生效」—— 折叠状态下页底那个按钮要滚很久才够得着。
  // 它们都提交**同一张**表单，所以更新提示要一起更新（见 f.onsubmit）。
  const msgs = [];
  const saveBox = () => {
    const acts = el("div", "actions");
    const b = el("button", null, "保存并生效");
    b.type = "submit";
    const m = el("span", "hint");
    msgs.push(m);
    acts.appendChild(b);
    acts.appendChild(m);
    return acts;
  };

  // ---------- 组 1：模型与引擎 ----------
  const mBody = el("div");
  mBody.appendChild(llm.node);   // 必须挂进 form.set：字段样式全是它的后代选择器
  mBody.appendChild(curatedSection());   // 日常可选模型（V1.186 从委派总览搬来）
  mBody.appendChild(saveBox());
  f.appendChild(settingsGroup("模型与引擎",
    (d.provider_label || d.provider || "未定") + " · " + (d.model || "未指定") +
    (d.provider_needs_key !== false && !d.key_configured ? " · 未配 Key" : ""),
    mBody));

  // ---------- 组 2：运行与排序 ----------
  const to = el("input"); to.type = "number"; to.min = "1"; to.max = "600";
  to.step = "1"; to.value = String(d.timeout);
  const fb = el("input"); fb.type = "checkbox"; fb.checked = !!d.allow_fallback;
  const ewOn = el("input"); ewOn.type = "checkbox";
  ewOn.checked = !!d.energy_windows;

  const tBody = el("div");
  const tField = el("div", "field");
  tField.appendChild(el("label", null, "超时（秒）"));
  tField.appendChild(to);
  tField.appendChild(el("div", "hint", "1–600。调大适合慢网络，但失败时会等更久。"));
  tBody.appendChild(tField);

  const fbField = el("div", "field");
  const fbWrap = el("label", "check");
  fbWrap.appendChild(fb);
  fbWrap.appendChild(el("span", null, "模型失败时自动退回规则层（关掉则直接报错）"));
  fbField.appendChild(fbWrap);
  fbField.appendChild(el("div", "hint",
    "建议保持开启：降级时至少还能用，只是没那么聪明。"));
  tBody.appendChild(fbField);

  const ewField = el("div", "field");
  const ewHead = el("label", "check");
  ewOn.id = "ewOn";
  ewHead.appendChild(ewOn);
  ewHead.appendChild(el("span", null, "启用精力档位（按时段微调排序）"));
  ewField.appendChild(ewHead);
  const bands = el("div", "bands");
  const bandInputs = {};
  BANDS.forEach(([key, label]) => {
    const pair = d.energy_windows ? d.energy_windows[key] : null;
    // 「已启用但这一档没设」要显示**默认三档的值**，不能留空。
    //
    // 踩过的坑（真在浏览器里点出来的）：留空时界面上是空的，而保存时
    // `_settings_energy` 会**跳过**空档、再由 `EnergyWindows(**out)` 用
    // **默认值补上** —— 于是「界面显示的」和「落盘的」不是一回事。
    // 用户看一个空格，配置文件里却躺着一个 5–12，怎么都对不上。
    const DEF = { morning: [5, 12], afternoon: [12, 18], evening: [18, 24] };
    const shown = pair || DEF[key];
    const lo = el("input"); lo.type = "number"; lo.min = "0"; lo.max = "23";
    lo.value = String(shown[0]);
    lo.setAttribute("aria-label", label + "起始小时");
    const hi = el("input"); hi.type = "number"; hi.min = "1"; hi.max = "24";
    hi.value = String(shown[1]);
    hi.setAttribute("aria-label", label + "结束小时");
    bandInputs[key] = [lo, hi];
    const box = el("div");
    box.appendChild(el("span", null, esc(label)));
    box.appendChild(lo);
    box.appendChild(el("span", null, "–"));
    box.appendChild(hi);
    bands.appendChild(box);
  });
  ewField.appendChild(bands);
  ewField.appendChild(el("div", "hint",
    "左闭右开，单位为小时。默认早晨 5–12、下午 12–18、晚上 18–24。"));
  tBody.appendChild(ewField);
  tBody.appendChild(saveBox());

  const syncBands = () => {
    Object.values(bandInputs).forEach(([lo, hi]) => {
      lo.disabled = hi.disabled = !ewOn.checked;
    });
  };
  ewOn.onchange = syncBands;
  syncBands();

  f.appendChild(settingsGroup("运行与排序",
    "超时 " + d.timeout + "s · " +
    (d.allow_fallback ? "失败退回规则层" : "失败直接报错") + " · 精力档" +
    (d.energy_windows ? "开" : "关"),
    tBody));

  // ---------- 组 3：通道（飞书凭据，表单在 js_feishu_config） ----------
  f.appendChild(settingsChannelGroup());

  // ---------- 组 4：委派与项目（三端共用的目录白名单，面板在 js_delegate_projects） ---
  f.appendChild(delegateProjectsGroup());

  f.onsubmit = async (e) => {
    e.preventDefault();
    msgs.forEach((m) => { m.textContent = "保存中…"; });
    let payload;
    try {
      // 服务商/Key/模型由 llm 那块收集，这里只补本表单自己的字段。
      // 顺序很要紧：先拿 llm 的，再让本表单覆盖（两边没有同名字段，
      // 但写反了会让人以为「以模型名为准」而漏掉服务商）。
      payload = llm.read();
      payload.timeout = Number(to.value);
      payload.allow_fallback = fb.checked;
      payload.energy_windows = ewOn.checked
        ? Object.fromEntries(BANDS.map(([k]) => {
            const [lo, hi] = bandInputs[k];
            return [k, [Number(lo.value), Number(hi.value)]];
          }))
        : null;
    } catch (err) {
      msgs.forEach((m) => { m.textContent = "数值不对，检查一下精力档位"; });
      return;
    }
    try {
      const after = await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("已保存，立即生效");
      renderSettings(after);   // 用后端回的真相重画（现值行才对得上）
      await refreshHeader();
    } catch (err) {
      msgs.forEach((m) => {
        m.innerHTML = '<span class="err">' + esc(err.message) + "</span>";
      });
    }
  };

  root.appendChild(f);
  // ---------- 组 4 / 5：全部只读，挂在表单之外 ----------
  // 为什么在表单外：它们一个字段都没有，混进 form.set 只会让「保存」按钮
  // 看起来能保存「配置文件在哪」。
  root.appendChild(settingsDataGroup(d));
  root.appendChild(settingsAboutGroup(d));

  // 页脚不再复述「Key 在哪填」—— 那句话已经在第一组的 Key 框下面写着，
  // 摆在页面最底部反而离题。这里留一条真有用的：保存的纪律。
  // 长度要卡住：`.wrap .disclaimer` 有 `max-width: 72ch`（约 485px），
  // 写长了会折成两行，而折行处正好落在「重 / 启」中间，读起来像断了一个词。
  $("#foot").textContent =
    "保存先校验再落盘：数值不对就整次拒绝，不会写入一半；存完立即生效。";
}"""
