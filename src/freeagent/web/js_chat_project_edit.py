"""对话页项目档案的改名 / 备注 / 移出（V1.185）。

## 为什么单独一个模块

项目面板（``js_chat_projects``）已贴 226 行，再往里加一套内联编辑表单会
顶过 250 行体积守卫；而这两件事在语义上也是**另一种事实**：面板回答
「用哪个项目」，这里回答「这个项目叫什么、留不留」。写入仍只走
``project_update`` / ``project_delete`` 两个既有端点 —— 与工作台档案
同一组写入口，不是第二套。

## 为什么备注要写在这里

项目备注会作为站立偏好随每轮带进引擎背景（V1.125 / 1.7）。人改它，
就是在改「下一轮它知道什么」，所以必须和名字摆在一起，不藏进设置页。

## 为什么移出只删档案

磁盘目录与历史轮次是人的东西，不是档案的东西（同端点 docstring）。
所以确认框里明说「目录和跑过的记录都不动」，不让人以为它会连文件一起删。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_PROJECT_EDIT"]

JS_CHAT_PROJECT_EDIT = r"""// 项目档案编辑（V1.185）：改项目名 / 备注 / 移出档案。
// 状态仍是 chat_projects 里的 chatProjItems / chatProjId（声明提升，同脚本）。
function chatProjEditOpen() {
  const area = $("#chat-proj-area");
  if (!area) return;
  const cur = chatProjItems.find((p) => p.id === chatProjId) || null;
  if (!cur) { toast("先选一个项目再改"); return; }
  area.innerHTML = ""; area.hidden = false;
  area.appendChild(el("div", "chat-proj-dircrumb", esc(cur.directory || "")));
  const name = el("input"); name.type = "text"; name.value = cur.name || "";
  name.placeholder = "项目名（留空取目录末段）";
  area.appendChild(name);
  const note = el("input"); note.type = "text"; note.value = cur.note || "";
  note.placeholder = "备注（可选，会随每轮带进引擎背景）";
  area.appendChild(note);
  const row = el("div", "chat-proj-formrow");
  const save = el("button", "chat-proj-act", "保存");
  save.onclick = () => chatProjEditSave(cur.id, name.value, note.value);
  const del = el("button", "chat-proj-act", "移出档案");
  del.onclick = () => chatProjDelete(cur.id);
  const back = el("button", "chat-proj-act", "取消");
  back.onclick = () => chatProjRender();
  row.appendChild(save); row.appendChild(del); row.appendChild(back);
  area.appendChild(row);
}

async function chatProjEditSave(id, name, note) {
  try {
    await post("/api/agent/project_update", { id: id, name: name || "", note: note || "" });
    await chatProjReload();
    chatProjToggle(false);
    toast("项目已保存");
  } catch (e) { toast("保存失败：" + e.message); }
}

async function chatProjDelete(id) {
  // 说清边界再删：只删档案记录，目录与历史轮次都不动（端点同语义）。
  if (!window.confirm("把这个项目移出档案？（磁盘目录和跑过的记录都不动）")) return;
  try {
    await post("/api/agent/project_delete", { id: id });
    chatProjId = "";
    await chatProjReload();
    chatProjToggle(false);
    toast("已移出档案");
  } catch (e) { toast("移出失败：" + e.message); }
}
"""
