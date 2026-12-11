"""Web「参谋」面板（P2.1 / V1.258）。

复用 ``/api/advisor`` 只读聚合报告，在「今天」视图顶部摆一段：建议先看、风险面
两组并列，每条回指事务、可点开详情。渲染层**不自算任何业务判断**——优先级、
取舍、空库判定全在 :class:`~freeagent.services.advisor.AdvisorService`（12.1.1
一份能力一份实现），这里只把报告翻成 DOM。

纪律与服务层一致：
- 只摆事实与选项，不替用户拍板；风险面并列，不参与先后取舍；
- 出处标签只做翻译，fact 原样来自库内字段，不补库外信息；
- 空库（``empty``）不硬凑一段参谋，直接不挂面板。
"""

from __future__ import annotations

__all__ = ["JS_ADVISOR"]

JS_ADVISOR = r"""// 出处标签翻人话（与 services/advisor.py 的 SRC_* 常量同族；渲染层只翻译）。
const ADVISOR_SOURCES = {
  promise_overdue: "承诺逾期",
  wait_overdue: "等候超时",
  today: "今天排期",
  slip: "顺延",
  unscheduled: "悬空",
};

function advisorSourceLabel(src) {
  return ADVISOR_SOURCES[src] || src || "";
}

function advisorCard(it) {
  const card = el("div", "card clickable");
  card.dataset.tid = it.task_id;
  card.innerHTML =
    '<div class="row1"><span class="tag">' + esc(advisorSourceLabel(it.source)) +
    '</span><span class="title">' + esc(it.title) + '</span></div>' +
    '<div class="meta">' + esc(it.fact) + '</div>' +
    (it.reason ? '<div class="meta" style="margin-top:3px">' + esc(it.reason) + '</div>' : "");
  card.onclick = () => openTask(it.task_id);
  return card;
}

function advisorWeekLine(w) {
  if (!w) return "";
  const parts = [];
  if (w.closed) parts.push("本周结束 " + w.closed + " 件");
  if (w.slips) parts.push("顺延 " + w.slips + " 次");
  if (w.next) parts.push("下周 " + w.next + " 件");
  if (w.unscheduled) parts.push("悬空 " + w.unscheduled + " 件");
  if (w.waiting) parts.push("在等 " + w.waiting + " 件");
  return parts.join(" · ");
}

// 在 today 视图顶部挂参谋块；renderList 已清空 root，这里插回第一个孩子之前。
// 报告读不到（adv 为 null）时不挂面板，不挡住主列表。
function renderAdvisor(adv, root) {
  if (!adv || adv.empty) return;
  const box = el("div", "advisor");
  box.appendChild(el("div", "advisor-head", "参谋 · 先看哪个"));

  if (adv.top.length) {
    box.appendChild(el("div", "advisor-group", "建议先看"));
    adv.top.forEach((it) => box.appendChild(advisorCard(it)));
  }
  if (adv.watch.length) {
    box.appendChild(el("div", "advisor-group", "风险面（并列摆事实，不替你取舍）"));
    adv.watch.forEach((it) => box.appendChild(advisorCard(it)));
  }
  const line = advisorWeekLine(adv.week);
  if (line) box.appendChild(el("div", "meta", "本周回顾：" + esc(line)));

  root.insertBefore(box, root.firstChild);
}

// 拉取报告并挂载；stillCurrent 由 boot 闭包给（连续切视图时放弃回包）。
// 报告读不到不挂面板，不挡住主列表。
async function mountAdvisor(root, stillCurrent) {
  let adv = null;
  try { adv = await api("/api/advisor"); } catch (e) { adv = null; }
  if (stillCurrent()) renderAdvisor(adv, root);
}
"""
