"""Web「它学会了什么」视图（V1.204）。

## 为什么要有这一页

V1.203 把学习单元与到期抽测做进了服务层与端点，但**页面上一个字都没有** ——
一个只有 API 的功能，等于只有开发者能用。豆包那类产品不会让新能力只活在
接口里。这一页补的就是这条：「新能力一定带界面」。

## 这一页只做一件事：让人看得见、点得动

两段：**现在该测**（`due`）与**记过的**（`items`）。每条一行：它管什么、
从哪来、测过几次；右边三个按钮 —— 通过了 / 没过 / 判不出。

**三个按钮就是全部交互**，没有「编辑事实」「改置信度」「批量打分」：

- 不让人改 `ease` / 间隔 —— 那是排程，不是人的意见；
- 不给「评分」输入 —— 分数是这套设计明确拒绝的东西；
- `dispatch` 没有出处时「通过了」按不了，并把原因写在旁边 ——
  闸门在服务层，但**界面上要能看见它**，否则人只会看到一次莫名失败。

## 与 CLI / 服务层的关系

写只走 `POST /api/learning/<id>/review`，判定全在 `services/learning.py`。
这一页不校验 `result` 的合法性（服务层会拒），也不再实现一遍排程。
"""

from __future__ import annotations

__all__ = ["JS_LEARNING"]

JS_LEARNING = r"""// 当前页的数据：点按钮后要按 id 找回那一条，不重新拉整页就能更新状态。
let learningDue = [];

async function renderLearning(root) {
  const d = await api("/api/learning");
  root.innerHTML = "";
  learningDue = d.due || [];

  root.appendChild(el("div", "section-label", "现在该测（" + learningDue.length + "）"));
  if (!learningDue.length) {
    root.appendChild(el("div", "empty", "现在没有到期的。到期的会自己出现在这里 —— 判不出的那种也在这里。"));
  } else {
    learningDue.forEach((r) => root.appendChild(learningCard(r, true)));
  }

  const items = d.items || [];
  // 到期的那些在「记过的」里不再重复摆一遍 —— 同一条出现两次，人会以为
  // 是两条单元（两段各自回答的问题不同，但对象是同一个）。
  const dueIds = new Set(learningDue.map((r) => String(r.id)));
  const rest = items.filter((r) => !dueIds.has(String(r.id)));
  root.appendChild(el("div", "section-label", "记过的（" + rest.length + "）"));
  if (!items.length) {
    root.appendChild(el("div", "empty",
      "还没有记下任何一条。它学的东西要么来自一次派活（/feedback obs），要么来自你给的业务口径。"));
  } else if (!rest.length) {
    root.appendChild(el("div", "empty", "其余都在上面「现在该测」里。"));
  } else {
    rest.forEach((r) => root.appendChild(learningCard(r, false)));
  }

  $("#foot").textContent =
    "「通过了」只表示这条能被外部核对过；判不出来就点「判不出」，别点通过。";
}

function learningCard(r, inDue) {
  const c = el("div", "learn card" + (inDue ? " learn-due" : ""));
  const top = el("div", "learn-top");
  top.appendChild(el("span", "learn-kind", kindLabel(r.kind)));
  top.appendChild(el("span", "learn-subj", r.subject || r.ref || "（没有说明）"));
  c.appendChild(top);

  const meta = [];
  if (r.ref) meta.push(r.ref);
  if (r.evidence) meta.push("出处：" + shortSource(r.evidence));
  if (r.passes) meta.push("通过 " + r.passes + " 次");
  if (r.lapses) meta.push("没过 " + r.lapses + " 次");
  if (r.due_at) meta.push("下次 " + shortTime(r.due_at));
  if (!r.evidence) meta.push("没有出处 → 不排期");
  c.appendChild(el("div", "learn-meta", meta.join(" · ")));

  const bar = el("div", "learn-acts");
  bar.appendChild(learningBtn(r, "pass", "通过了"));
  bar.appendChild(learningBtn(r, "fail", "没过"));
  bar.appendChild(learningBtn(r, "unjudged", "判不出"));
  c.appendChild(bar);
  return c;
}

function learningBtn(r, result, label) {
  const b = el("button", "btn ghost learn-btn", label);
  // 派活类没有出处时「通过了」按不动 —— 服务层也会拒，但先在这里说清楚，
  // 免得人点一次才看到失败（V1.116 同一条：限制要可见）。
  if (result === "pass" && !r.evidence) {
    b.disabled = true;
    b.title = "这条没有可回指的观察，不能记「通过了」。先补一次派活观察（/feedback obs）。";
    return b;
  }
  b.onclick = async () => {
    b.disabled = true;
    try {
      await post("/api/learning/" + encodeURIComponent(r.id) + "/review", { result });
      toast("已记：" + label);
      // 就地重画本段，不走 load(view)：组页里 view 是 "know"，load 会跳回
      // 第一段（记住了什么），人点了按钮却被弹到别的段（V1.193 的组页口径）。
      await renderLearning($("#root"));
    } catch (e) {
      b.disabled = false;
      toast("没记上：" + e.message);
    }
  };
  return b;
}

function kindLabel(kind) {
  if (kind === "dispatch") return "派活";
  if (kind === "fact") return "事实";
  return String(kind || "—");
}

// 出处可能是长绝对路径：只显示最后两段，完整值放 title（鼠标悬停可看全）。
function shortSource(path) {
  const parts = String(path).split("/").filter(Boolean);
  const tail = parts.slice(-2).join("/");
  return tail || String(path);
}

function shortTime(iso) {
  const s = String(iso || "");
  return s.length >= 16 ? s.slice(5, 16).replace("T", " ") : s;
}
"""
