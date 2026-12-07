"""Web「角色（脉络）」管理视图（V1.198）。

## 为什么独立成文件

``js_detail.py`` 已顶到 250 行上限（``TestWebPackageStaysSmall`` 守着），
角色管理从纯只读卡片改成可新建 / 改名 / 备注 / 完成标准 / 图标颜色 /
静置 / 删除 / 合并，体量超过单文件能装；且语义上是另一类事实：
列表回答「有哪些脉络」，这里回答「这条脉络怎么管」。

## 与 CLI 同一条纪律

写入只走 ``/api/roles`` 一组端点，合法性判定全在服务层
（:class:`RoleService`）；Web 不查表、不另建规则。删除 / 合并是结构性
重定向：前端二次 ``confirm`` + 端点 ``confirmed`` 真布尔兜底，与批量
硬删事务同一条口径。

## 编辑边界

- 名字 / 备注 / 完成标准 / 图标 / 颜色都在卡片内联改，保存走 ``update``；
- 静置只是折叠、数据保留，可随时恢复；
- 删除只允许空脉络，有事务时服务层拒删并提示改走合并；
- 合并要选目标脉络，源脉络下的事务原子重定向过去，历史可回看。
"""

from __future__ import annotations

__all__ = ["JS_ROLES"]

JS_ROLES = r"""// 当前视图数据：编辑 / 合并下拉要回到这份列表。
let roleItems = [];

async function renderRoles(data) {
  const root = $("#root");
  root.innerHTML = "";
  roleItems = (data.active || []).concat(data.silenced || []);

  root.appendChild(roleNewForm());

  if (!data.count) {
    root.appendChild(el("div", "empty", "还没有脉络。在上面建一条，或在对话里记下一件事自动建默认脉络。"));
    $("#foot").textContent = "脉络是事务的分组：名字、口径备注、默认完成标准、图标颜色都可在这里改。";
    return;
  }

  roleGroup(root, "活跃", data.active || []);
  roleGroup(root, "静置（数据保留，不出现在新建下拉）", data.silenced || []);
  $("#foot").textContent = "删除只允许空脉络；有事务的脉络请用合并归到别的脉络。";
}

function roleGroup(root, title, list) {
  if (!list.length) return;
  root.appendChild(el("div", "section-label", title));
  list.forEach((r) => root.appendChild(roleCard(r)));
}

function roleNewForm() {
  const f = el("form", "new card");
  f.innerHTML =
    '<div class="section-label" style="margin-top:0">新建脉络</div>' +
    '<div class="grid">' +
      '<input type="text" id="rn-name" placeholder="脉络名，例如：事业-散热接头" required>' +
      '<input type="text" id="rn-icon" placeholder="图标（可选，如 🔧）">' +
      '<input type="text" id="rn-color" placeholder="颜色（可选，如 #2f7d5b）">' +
    "</div>" +
    '<div class="grid" style="margin-top:9px">' +
      '<input type="text" id="rn-note" placeholder="口径备注（可选，参与脉络推断）">' +
      '<input type="text" id="rn-dod" placeholder="默认完成标准（可选）">' +
    "</div>" +
    '<div class="acts"><button class="btn primary" type="submit">新建</button></div>' +
    '<div class="err" id="rn-e" hidden></div>';
  f.onsubmit = async (ev) => {
    ev.preventDefault();
    const err = f.querySelector("#rn-e");
    err.hidden = true;
    try {
      await post("/api/roles", {
        name: f.querySelector("#rn-name").value,
        note: f.querySelector("#rn-note").value,
        default_definition_of_done: f.querySelector("#rn-dod").value,
        icon: f.querySelector("#rn-icon").value,
        color: f.querySelector("#rn-color").value,
      });
      toast("已新建脉络");
      load(view);
    } catch (e) {
      err.hidden = false;
      err.textContent = e.message;
    }
  };
  return f;
}

function roleCard(r) {
  const c = el("div", "card");
  const tags = [];
  if (!r.active) tags.push('<span class="tag">静置</span>');
  if (r.merged_into_name) tags.push('<span class="tag">已并入 ' + esc(r.merged_into_name) + "</span>");
  const icon = r.icon ? '<span class="role-icon">' + esc(r.icon) + "</span>" : "";
  c.innerHTML =
    '<div class="row1">' + icon +
      '<span class="title">' + esc(r.name) + "</span>" + tags.join("") +
    "</div>" +
    (r.note ? '<div class="meta" style="margin-top:4px">' + esc(r.note) + "</div>" : "") +
    (r.default_definition_of_done
      ? '<div class="meta" style="margin-top:4px">默认完成标准：' + esc(r.default_definition_of_done) + "</div>"
      : "");
  const acts = el("div", "acts");

  const edit = el("button", "btn", "编辑");
  edit.onclick = () => roleEditToggle(c, r, false);
  const silence = el("button", "btn", r.active ? "静置" : "恢复");
  silence.onclick = () => roleSilence(r, !r.active);
  const merge = el("button", "btn", "合并到…");
  merge.onclick = () => roleMergeOpen(c, r);
  const del = el("button", "btn danger", "删除");
  del.onclick = () => roleDelete(r);

  acts.appendChild(edit); acts.appendChild(silence);
  acts.appendChild(merge); acts.appendChild(del);
  c.appendChild(acts);
  return c;
}

function roleEditToggle(c, r, open) {
  let box = c.querySelector(".role-edit");
  if (box) { box.remove(); return; }
  box = el("div", "role-edit");
  box.innerHTML =
    '<div class="grid">' +
      '<input type="text" class="re-name" placeholder="脉络名" value="' + esc(r.name) + '">' +
      '<input type="text" class="re-icon" placeholder="图标" value="' + esc(r.icon || "") + '">' +
      '<input type="text" class="re-color" placeholder="颜色 #2f7d5b" value="' + esc(r.color || "") + '">' +
    "</div>" +
    '<div class="grid" style="margin-top:9px">' +
      '<input type="text" class="re-note" placeholder="口径备注" value="' + esc(r.note || "") + '">' +
      '<input type="text" class="re-dod" placeholder="默认完成标准" value="' + esc(r.default_definition_of_done || "") + '">' +
    "</div>" +
    '<div class="acts"><button class="btn primary re-save">保存</button>' +
    '<button class="btn re-cancel">取消</button></div>' +
    '<div class="err re-e" hidden></div>';
  box.querySelector(".re-cancel").onclick = () => box.remove();
  box.querySelector(".re-save").onclick = () => roleSave(c, r, box);
  c.appendChild(box);
}

async function roleSave(c, r, box) {
  const g = (cls) => box.querySelector("." + cls).value;
  const err = box.querySelector(".re-e");
  err.hidden = true;
  try {
    await post("/api/roles/update", {
      id: r.id,
      name: g("re-name"),
      note: g("re-note"),
      default_definition_of_done: g("re-dod"),
      icon: g("re-icon"),
      color: g("re-color"),
    });
    toast("已保存");
    load(view);
  } catch (e) {
    err.hidden = false;
    err.textContent = e.message;
  }
}

async function roleSilence(r, active) {
  try {
    await post("/api/roles/silence", { id: r.id, active: active });
    toast(active ? "已恢复活跃" : "已静置（数据保留）");
    load(view);
  } catch (e) { toast("操作失败：" + e.message); }
}

function roleMergeOpen(c, r) {
  let box = c.querySelector(".role-edit");
  if (box) { box.remove(); return; }
  const others = roleItems.filter((o) => o.id !== r.id && !o.merged_into_name);
  if (!others.length) { toast("没有可合并到的其他脉络"); return; }
  box = el("div", "role-edit");
  const sel = el("select");
  others.forEach((o) => {
    const op = el("option"); op.value = o.id; op.textContent = o.name;
    sel.appendChild(op);
  });
  box.appendChild(el("div", "meta", "把「" + esc(r.name) + "」下的事务归并到："));
  box.appendChild(sel);
  const row = el("div", "acts");
  const ok = el("button", "btn primary", "合并");
  const cancel = el("button", "btn", "取消");
  cancel.onclick = () => box.remove();
  ok.onclick = () => roleMerge(r, sel.value, box);
  row.appendChild(ok); row.appendChild(cancel);
  box.appendChild(row);
  c.appendChild(box);
}

async function roleMerge(r, targetId, box) {
  const target = roleItems.find((o) => o.id === targetId);
  const msg = "把「" + r.name + "」合并进「" + (target ? target.name : targetId) +
    "」？该脉络下的事务会归并过去，历史记录保留。";
  if (!window.confirm(msg)) return;
  try {
    await post("/api/roles/merge", {
      source_id: r.id, target_id: targetId, confirmed: true,
    });
    toast("已合并");
    load(view);
  } catch (e) { box.remove(); toast("合并失败：" + e.message); }
}

async function roleDelete(r) {
  if (!window.confirm("删除脉络「" + r.name + "」？有事务的脉络不能删，需先合并。")) return;
  try {
    await post("/api/roles/delete", { id: r.id, confirmed: true });
    toast("已删除");
    load(view);
  } catch (e) { toast("删除失败：" + e.message); }
}
"""
