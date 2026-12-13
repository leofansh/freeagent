"""三处提示行（V1.326）：承诺临期、该催了、今天几件事。

## 为什么单独成一个模块

这三行此前长在 ``cli/app.py`` 里（V1.319 / V1.322 / V1.325），只给终端与
``run-due`` 用。而 Web 是主要入口之一 —— 同一个「承诺快到期」，终端说得
出、网页上看不见，这不是功能缺失，是**同一句话有两份实现**的必然结果。

所以把「这一行说什么」收口到这里一份，三个出口（终端、宿主日志、Web）
都调它。收口的标准很直白：**同一句话的字，只该有一处写**。

## 三条共同的边界

1. **只读**：全部只碰 `list_open` / `due_soon` 这类读接口，不改任何状态；
2. **只说一句**：几条都只报数，前两条带名字，多的只报数；
3. **坏了自己吞**：任何一条读不出来时，明说「判断不了」，绝不安静地
   显示「没有」——后者会让人以为账很干净。
"""

from __future__ import annotations

import logging

from .promise import DUE_SOON_HOURS

log = logging.getLogger(__name__)

__all__ = ["promise_due_line", "waiting_due_line", "brief_line", "today_hints"]


def promise_due_line(app) -> str:
    """承诺临期那一行：N 小时内到期几条，一句；没有就空串。

    为什么不能只留在 ``/promise`` 列表里：``/promise`` 是**人想起来才去
    看**的地方，而「答应别人的事快到期了」恰恰是最容易被忘掉的那一类 ——
    它不在自己的待办里，它在别人脑子里。
    """
    svc = getattr(app, "promise", None)
    if svc is None:
        return ""
    try:
        items = svc.due_soon()
        if not items:
            return ""
        names = {c.id: c.name for c in svc.contacts()}
        parts: list[str] = []
        for item in items[:2]:
            who = names.get(item.contact_id or "", "")
            parts.append(f"{who} · {item.statement}" if who else item.statement)
        more = f" 等 {len(items)} 条" if len(items) > 2 else ""
        return (
            f"承诺：{DUE_SOON_HOURS} 小时内到期 {len(items)} 条"
            f"（{'；'.join(parts)}{more}）—— 看一眼：/promise"
        )
    except Exception as exc:  # noqa: BLE001 —— 见模块 docstring 第 3 条
        log.info("【承诺】临期读不出来：%s", exc)
        return "承诺：判断不了这两天有没有到期的（读不出来），/promise 可手动看"


def waiting_due_line(app) -> str:
    """该催的那几件：跟进日过了的等候，一句；没有就空串。

    排序层早就在算 ``OVERDUE_WAIT``，但那条信号只在排序里体现 —— 一件
    排到第五位的事务，用户看不出「它是被该催了才排上来的」，而该催
    本来就是秘书最该主动说的一句。

    **判据与排序层同一个**（``waiting_on.follow_up_at`` 已过）：一旦两处
    各写一个阈值，症状就是「排序说该催，这一行说没有」。
    """
    svc = getattr(app, "tasks", None)
    if svc is None:
        return ""
    try:
        now = app.clock.now()
        items = [
            task
            for task in svc.list_open()
            if task.waiting_on is not None
            and task.waiting_on.follow_up_at is not None
            and task.waiting_on.follow_up_at <= now
        ]
        if not items:
            return ""
        items.sort(key=lambda t: t.waiting_on.follow_up_at)
        parts: list[str] = []
        for task in items[:2]:
            waited = now - task.waiting_on.follow_up_at
            days = waited.days
            span = (
                f"已过 {days} 天"
                if days >= 1
                else f"已过 {max(1, waited.seconds // 3600)} 小时"
            )
            parts.append(f"{task.title}（等{task.waiting_on.who_or_what}，{span}）")
        more = f" 等 {len(items)} 件" if len(items) > 2 else ""
        return f"该催了：{len(items)} 件（{'；'.join(parts)}{more}）—— /nudge 出草稿"
    except Exception as exc:  # noqa: BLE001
        log.info("【该催】等候读不出来：%s", exc)
        return "该催了：判断不了（读不出来），/nudge 可手动看"


def brief_line(app) -> str:
    """晨报抬头：今天几件事；空的一天返回空串。

    **空的一天不说话** —— ``run-due`` 的静默契约（V1.308）要求「没有到期
    就一个字不说」，抬头不能成为每天一条的噪音。

    只报 ``TodayView`` 已有的四格（今天 / 没排期 / 未来 / 最早未来日），
    不在这里自己算「什么算逾期」—— 那会变成第三套口径。
    """
    try:
        view = app.today.view()
        extras: list[str] = []
        if view.unscheduled_count:
            extras.append(f"另有 {view.unscheduled_count} 条没排期")
        if view.future_count:
            when = f"，最早 {view.earliest_future}" if view.earliest_future else ""
            extras.append(f"{view.future_count} 条排在后面{when}")
        if not view.items and not extras:
            return ""
        tail = "；" + "；".join(extras) if extras else ""
        return f"今天 · {view.day} · {len(view.items)} 件事{tail}"
    except Exception as exc:  # noqa: BLE001
        log.info("【晨报】今天视图读不出来：%s", exc)
        return "今天：读不出来（今天视图查询失败），/today 可手动看"


def today_hints(app) -> list[str]:
    """Web 今天页要显示的那几行（顺序与终端一致：欠我 → 我讨 → 今天）。"""
    lines = [promise_due_line(app), waiting_due_line(app), brief_line(app)]
    return [line for line in lines if line]