"""对话输入栏的选择器（V1.156 起；V1.184 从 js_chat_shell 拆出并收成一个写入口）。

## 为什么要有这一份，而不是各页各写一套

真机症状（2026-11-30）：委派总览里选了 Hy4，对话页输入栏显示 Big Pickle，
那一轮实际按引擎默认跑成 Big Pickle。根因不是「没保存」，而是**两套存储**：
委派总览写 ``oc_selection.json``，对话页写 ``workbench.json``，而派活只读后者。

所以从 V1.184 起分工写死：

- **项目 / 授权档** → ``workbench.json``（「在哪个目录、哪一档授权」，与引擎无关）；
- **工作模式 / 模型 / 推理档** → ``oc_selection.json``（飞书、执行器与派活
  **共用同一份**）。V1.186 起委派总览页已删，这份选择在界面上只剩这里能改。

三个下拉唯一的写入口是 ``POST /api/oc/selection`` —— 它按依赖顺序校验
（project → agent → model → variant），值不在选项里就拒绝并说清原因。
前端不自己写文件，也不再走 ``prefs_save``（那条白名单已把这三键摘掉）。

## 为什么拆出这个文件

``js_chat_shell.py`` 贴着 250 行上限。拆出去不是为了好看，是为了让
「外壳（三栏 / 开合 / 轮询）」与「输入栏控件」各自可读 —— 后者改一行
就动到派活参数，前者改一行只动布局。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_CONTROLS"]

JS_CHAT_CONTROLS = r"""async function chatBarControls() {
  const tools = document.querySelector(".chatbar-tools");
  const arrow = tools && tools.querySelector("#chatsend");
  if (!tools || !arrow || $("#chat-ctrl-project")) return;
  const mk = (id, title) => {
    const s = el("select", "chat-ctrl"); s.id = id; s.title = title;
    // 先藏着：下面要等三个接口回来才填选项。空壳期在界面上就是几个 30px 宽的
    // 白方块 —— 走查实测打开页面 2 秒内就是这副样子，比「晚出现」更让人以为坏了。
    s.hidden = true;
    tools.insertBefore(s, arrow); return s;
  };
  // 顺序 = 插入顺序（都插在箭头前）：项目 / 工作模式 / 模型 / 推理档 / 授权档 / 派活。
  // 四个配置下拉连着摆，派活与 ↑ 并列在最右 —— 先配好，最后决定怎么发（V1.172）。
  // 工作模式紧跟项目：它决定「用哪个 agent 身份跑」，比模型更靠前（V1.184）。
  const proj = el("button", "chat-ctrl chat-proj-btn");
  proj.id = "chat-ctrl-project"; proj.title = "项目";
  proj.hidden = true;  // 同 mk：名字由 chatProjMount 填，填好才露
  tools.insertBefore(proj, arrow);
  const agent = mk("chat-ctrl-agent", "工作模式");
  const model = mk("chat-ctrl-model", "模型");
  const variant = mk("chat-ctrl-variant", "推理档");
  const mode = mk("chat-ctrl-mode", "授权档");
  // 派活按钮（V1.171；V1.172 挪到最右）：一句话起手的显式入口。不在每句话自动识别
  // （白花模型 + 答非所问误判回潮），要点才识别——自动认项目/填目录，确认闸门仍由
  // chatDelegate 弹，误点也只是弹确认框、取消即可。
  const dispatch = el("button", "btn primary chat-ctrl chat-dispatch-btn", "派活");
  dispatch.id = "chat-ctrl-dispatch"; dispatch.title = "认出项目和要做的事，确认后交给引擎";
  tools.insertBefore(dispatch, arrow);
  // 第三项可选：工作模式里「隔离环境不可用」的项禁选，但**已选中的那个不禁**
  // —— disabled + selected 会让下拉显示成空白，人反而看不出自己选了什么。
  const fill = (sel, items, current) => {
    // 重填前先清空：换模型后推理档要按新模型重列，不清空会越堆越多（V1.163）。
    sel.textContent = "";
    items.forEach(([v, label, off]) => {
      const o = el("option"); o.value = v; o.textContent = label;
      if (off && v !== current) o.disabled = true;
      if (v === current) o.selected = true;
      sel.appendChild(o);
    });
    // 选项到位才显形（V1.192）。variant 的显隐在下一行按「有没有可用档位」重判，
    // 这里无条件放开不会把它漏出来。
    sel.hidden = false;
  };
  // 两处写入，按上面的分工：授权档进 workbench.json，其余三档进选择文件。
  const save = async (body) => {
    try { await post("/api/agent/prefs_save", body); }
    catch (e) { toast("保存失败：" + e.message); }
  };
  const saveSel = async (stage, value) => {
    const payload = { selection: {} };
    payload.selection[stage] = value;
    try { await post("/api/oc/selection", payload); }
    catch (e) { toast("没记住：" + e.message); }
  };
  const [ps, st, oc] = await Promise.all([
    api("/api/agent/projects").catch(() => ({ projects: [] })),
    api("/api/agent/state").catch(() => ({ prefs: {}, modes: [] })),
    api("/api/oc/options").catch(() => ({ selection: {} })),
  ]);
  const prefs = st.prefs || {};
  const selNow = oc.selection || {};
  // 项目选择器交给豆包式面板模块挂载（保留 #chat-ctrl-project 这个 id 供守卫识别）。
  chatProjMount(proj, ps.projects || [], prefs.project_id || "");
  proj.hidden = false;  // 名字已填好，显形
  chatIntakeMount(dispatch);  // 派活按钮绑 onclick（V1.171）
  // 首项恒是「不指定」：没保存过模型时下拉若靠浏览器默认选中某一项，
  // 界面就会报一个没人选过的名字（真机：显示 Hy4、实际按引擎默认跑成
  // Big Pickle）。显示值必须来自选择文件，空就是空，不替人做选择（V1.184）。
  const modelOpts = [["", "引擎默认（不指定）"]].concat(
    (oc.model && oc.model.options || []).map((o) => [o.value, o.label]));
  fill(model, modelOpts, selNow.model || "");
  // 工作模式同一条规矩：空 = 用引擎默认，并且把「隔离环境不可用」写在选项上 ——
  // 选了它界面一路绿灯、派发才报失效，实测连踩两次（V1.163 的 agent_warning
  // 就是为这件事加的：失效的 agent 必须在选项上就看得出来）。
  const agentOpts = [["", "引擎默认（不指定）"]].concat(
    (oc.agent && oc.agent.options || []).map((o) => [
      o.value,
      (o.hint ? o.label + "（" + o.hint + "）" : o.label) +
        (o.executable === false ? " —— 隔离环境不可用，派发会失败" : ""),
      o.executable === false,
    ]));
  fill(agent, agentOpts, selNow.agent || "");
  fill(mode, (st.modes || []).map((m) => [m.key, m.label]), prefs.mode || "ask");
  // 推理档选项依附模型：首项恒是空值「不指定」。模型没有可用档位时一次都不摆
  // 这个控件（V1.187）—— 留一个空胶囊在窄栏里既占位置，又让人以为「档位丢了」；
  // 豆包的做法也是「没这项就不显示」。有档位才出现，出现时首项仍是「不指定」。
  const variantOpts = (oc.variant && oc.variant.options) || [];
  const usableVariants = variantOpts.filter((o) => o.value);
  fill(variant, variantOpts.map((o) => [o.value, o.label]), selNow.variant || "");
  variant.hidden = usableVariants.length === 0;
  variant.disabled = usableVariants.length === 0;
  variant.title = usableVariants.length === 0 ? "当前模型没有可选推理档" : "推理档";
  agent.onchange = () => saveSel("agent", agent.value);
  model.onchange = async () => {
    // 换模型清档（后端 clear_from 已清；这里把界面也归零并重拉）：
    // 旧档位可能对新模型无效，留着会让人以为「选了 high 却没生效」。
    await saveSel("model", model.value);
    try {
      const fresh = await api("/api/oc/options");
      const opts = (fresh.variant && fresh.variant.options) || [];
      const usable = opts.filter((o) => o.value);
      fill(variant, opts.map((o) => [o.value, o.label]), "");
      variant.hidden = usable.length === 0;
      variant.disabled = usable.length === 0;
      variant.title = usable.length === 0 ? "当前模型没有可选推理档" : "推理档";
    } catch (e) { /* 拉不到就保留空项并禁用，不猜档位 */ variant.disabled = true; }
  };
  variant.onchange = () => saveSel("variant", variant.value);
  mode.onchange = () => save({ mode: mode.value });
}
"""
