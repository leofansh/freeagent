"""对话右栏的「工作区文件（一层）」（V1.185 从工作台右栏搬来）。

## 为什么搬

工作台整页下线，但「这个工作区里有什么」是只读事实、且是选目录之后第一件
要确认的事 —— 与 WorkBuddy / 豆包工作「左侧文件树」同一个位置感。端点
``GET /api/agent/files`` 一个字节没动（只列一层、不读内容、根收紧到工作区
目录、越界与绝对路径都在服务端拒），这里只另画视图层。

## 为什么拆成独立模块

``js_chat_side`` 已贴 233 行，加这一块会顶过 250 行体积守卫。

## 为什么读不到要说原因

``state`` 有 ``no_dir``（还没选工作区）与 ``gone``（目录被删 / 改名 / 挪盘）
两种「不是空」的状态。把它们画成一个空列表，等于说「这里什么都没有」——
而真相是「这里我读不到」。与 V1.116 起立的「读不到不许报 0」同一条纪律。
"""

from __future__ import annotations

__all__ = ["JS_CHAT_FILES"]

JS_CHAT_FILES = r"""// 工作区文件（V1.185）：只列一层、不读内容，也不支持下钻 ——
// 下钻是「找文件」的动作，在本地工具里点「打开工作区」更快。
async function chatSideFilesPaint(box) {
  let data;
  try { data = await api("/api/agent/files?path="); }
  catch (e) {
    box.appendChild(el("div", "chat-side-lbl", "工作区文件"));
    box.appendChild(el("div", "chat-side-file", "读不到：" + e.message));
    return;
  }
  box.appendChild(el("div", "chat-side-lbl", "工作区文件（一层）"));
  if (data.state === "no_dir" || data.state === "gone") {
    // 空列表 ≠ 读不到：把 no_dir / gone 画成「没有文件」就是在说谎。
    box.appendChild(el("div", "chat-side-file", esc(data.reason || "读不到这个目录。")));
    return;
  }
  const rows = data.entries || [];
  if (!rows.length) {
    box.appendChild(el("div", "chat-side-file", "这个目录里没有可见条目。"));
    return;
  }
  const wrap = el("div", "chat-side-files");
  rows.forEach((e) => wrap.appendChild(el("div", "chat-side-file",
    (e.is_dir ? "[目录] " : "") + esc(e.name) +
    (e.size != null ? " · " + String(e.size) + " B" : ""))));
  box.appendChild(wrap);
  if (data.truncated) {
    box.appendChild(el("div", "chat-side-file",
      "只列了前 " + rows.length + " 项（这一层至少有 " + String(data.total || 0) + " 项）。"));
  }
}
"""
