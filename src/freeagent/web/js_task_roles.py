"""事务详情页：脉络归属切换（V1.199）。

把一条事务挂在哪些脉络下，从终端 ``/move`` ``/unrole`` 搬进 Web 详情页。
当前选中来自 ``task.role_ids``，可选项来自 ``role_options``（已合并 / 停用
的不给，与建事务表单同口径）。规则全在服务层：至少留一个脉络、角色存在性、
去重都由端点判；前端只发当前勾选的 id 清单，报错由端点回 toast。

只依赖 JS_CORE 的 ``el/esc/toast`` 与 js_detail 的 ``post/openTask``，
必须在 JS_BOOT 之前进页面。
"""

from __future__ import annotations

__all__ = ["JS_TASK_ROLES"]

JS_TASK_ROLES = r"""
function mountTaskRoles(data, head) {
  const t = data.task;
  const options = data.role_options || [];
  if (!options.length) return;
  const current = new Set(t.role_ids || []);

  const box = el("div", "task-roles");
  const label = el("span", "lbl", "脉络");
  box.appendChild(label);

  const buttons = options.map((o) => {
    const b = el("button", "btn", esc(o.name));
    b.type = "button";
    b.dataset.rid = o.id;
    b.setAttribute("aria-pressed", String(current.has(o.id)));
    b.onclick = () => {
      const next = new Set(collectSelected(box));
      if (next.has(o.id)) next.delete(o.id); else next.add(o.id);
      if (!next.size) { toast("至少要挂一个脉络"); return; }
      saveRoles(t.id, Array.from(next), box, b);
    };
    box.appendChild(b);
    return b;
  });

  head.appendChild(box);
}

function collectSelected(box) {
  return Array.from(box.querySelectorAll("button[data-rid]"))
    .filter((b) => b.getAttribute("aria-pressed") === "true")
    .map((b) => b.dataset.rid);
}

async function saveRoles(id, roleIds, box, btn) {
  try {
    await post("/api/task/" + encodeURIComponent(id) + "/roles",
      { role_ids: roleIds });
    toast("已改脉络归属");
    openTask(id);
  } catch (e) {
    toast(e.message);
  }
}
"""
