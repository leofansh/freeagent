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

__all__ = [
    "promise_due_line",
    "waiting_due_line",
    "brief_line",
    "memory_review_line",
    "standing_line",
    "first_look_line",
    "screen_hints",
    "today_hints",
]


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
        # 今天人在不在（V1.425）：晨报每天都一样的话，出差那天最该说的
        # 那句（「你今天在外地」）反而永远不说。空的一天也破例说这一句 ——
        # 它是**事实**，不是提醒，静默契约管的是「没有到期就别叫我」。
        away_note = ""
        away = getattr(app, "away", None)
        if away is not None:
            try:
                found = away.on(view.day)
            except Exception as exc:  # noqa: BLE001 —— 晨报不为读这张表陪葬
                log.info("【晨报】今天在不在读不出来：%s", exc)
                found = None
            if found is not None:
                away_note = found.note
        if view.unscheduled_count:
            extras.append(f"另有 {view.unscheduled_count} 条没排期")
        if view.future_count:
            when = f"，最早 {view.earliest_future}" if view.earliest_future else ""
            extras.append(f"{view.future_count} 条排在后面{when}")
        if not view.items and not extras:
            if away_note:
                return f"今天 · {view.day} · 你在「{away_note}」，这天不给你排事"
            return ""
        tail = "；" + "；".join(extras) if extras else ""
        away_part = f"；你在「{away_note}」" if away_note else ""
        return f"今天 · {view.day} · {len(view.items)} 件事{tail}{away_part}"
    except Exception as exc:  # noqa: BLE001
        log.info("【晨报】今天视图读不出来：%s", exc)
        return "今天：读不出来（今天视图查询失败），/today 可手动看"


def memory_review_line(app) -> str:
    """记忆待整理那行（V1.296 落地，V1.327 搬来）：有 N 处待整理；没有就空串。

    ``/memory review`` 的 docstring 早就写着「候选要自己找上门」，可它此前
    只在人主动敲这条命令时才露面 —— 没有人会无缘无故去翻一个诊断命令，
    于是「该整理了」这件事永远不会被它自己说出来。

    三条边界：**只读**（渲染视图时顺带一算，不改任何数据）、**超时才报**
    （零候选不占一行，否则每天一句「0 条」就成了噪音）、**报坏也说**
    （统计读不出来时明说判不了，而不是安静地显示「没有」）。
    """
    svc = getattr(app, "memory", None)
    if svc is None:
        return ""
    try:
        report = svc.review_candidates()
    except Exception as exc:  # noqa: BLE001 —— 视图不为统计陪葬
        log.info("【记忆】整理候选读不出来：%s", exc)
        return "记忆：判断不了哪些该整理（统计读不出来），/memory review 可手动看"
    if report.degraded_reason:
        return f"记忆：判断不了哪些该整理（{report.degraded_reason}），/memory review 可手动看"
    count = (
        len(report.candidates)
        + len(report.near_duplicates)
        + len(report.minimal_pairs)
    )
    if not count:
        return ""
    return (
        f"记忆：{count} 处待整理（{report.days} 天没动静 / 内容相近 / 只差一处）"
        " —— 看一眼：/memory review"
    )


def standing_line(app) -> str:
    """常设指令那行（V1.311 落地，V1.327 搬来）：该交账 / 交过没人看；否则空串。

    V1.310 之后「上次交了什么」查得到了，但**没人会想起来去查** —— 和记忆
    整理那个坑同一个形状。所以挂到每天都看的那块屏上。

    三条边界：**只读**（判断该不该交，不落账、不代跑 —— 跑不跑是
    ``/standing run`` 或宿主 ``run-due`` 的事）、**只说一句**（十几条也只
    报数，不铺列表）、**坏了自己吞**。
    """
    svc = getattr(app, "standing", None)
    if svc is None:
        return ""
    try:
        orders = svc.active()
        if not orders:
            return ""
        due = [o for o in orders if svc.is_due(o)]
        if due:
            names = "、".join(o.title for o in due[:2])
            more = f" 等 {len(due)} 条" if len(due) > 2 else ""
            return (
                f"常设指令：这一期该交账的有 {len(due)} 条（{names}{more}）"
                " —— /standing run <序号>；上次交了什么：/standing show <序号>"
            )
        unread = svc.unread()
        if unread:
            names = "、".join(o.title for o in unread[:2])
            return (
                f"常设指令：{len(unread)} 条交过账后没人打开（{names}）"
                " —— 回看：/standing show <序号>，不看就撤"
            )
        return ""
    except Exception as exc:  # noqa: BLE001 —— 视图不为这一格陪葬
        log.info("【常设】该不该交判断不了：%s", exc)
        return "常设指令：判断不了这一期该不该交（读不出来），/standing list 可手动看"


def first_look_line(app) -> str:
    """晨报里那句「先看哪件」（V1.328）：参谋报告的头一条；没有就空串。

    为什么这句话必须出现在 9:00 那一趟：报告数（「今天 3 件事」）回答的是
    「有没有事」，不回答「先干哪个」。而人早上真正要的是一句能照着动的
    判断 —— 这也是参谋层（``services/advisor.py``）存在的理由。此前它只在
    ``/today`` 与 Web 面板里，**要人先想起来打开**才算数。

    三条边界：**只读**（不写库、不重排）；**判据不新造**（顺序就是
    ``AdvisorService.report().top`` 的顺序，来自承诺逾期 > 等候超时 > 今天
    打分的既有优先级）；**坏了自己吞**（读不出来说「判断不了」，不静默）。
    """
    svc = getattr(app, "advisor", None)
    if svc is None:
        return ""
    try:
        report = svc.report()
        if report is None or not report.top:
            return ""
        head = report.top[0]
        fact = head.fact if len(head.fact) <= 40 else head.fact[:39] + "…"
        more = len(report.top) - 1
        tail = f"；另有 {more} 件排后面" if more else ""
        return f"先看：{head.title}（{fact}{tail}）—— 完整参谋：/today"
    except Exception as exc:  # noqa: BLE001 —— 见模块 docstring 第 3 条
        log.info("【先看】参谋读不出来：%s", exc)
        return "先看：判断不了先看哪件（参谋读不出来），/today 可手动看"


def screen_hints(app) -> list[str]:
    """终端 ``/today`` 屏尾那几行：承诺 → 该催 → 记忆整理 → 常设指令。

    顺序沿用 V1.319–V1.325 定下的出场顺序（越靠前越容易忘）。**不含抬头**：
    那块屏本身就在说今天，再顶一句「今天 · N 件事」是重复。
    """
    lines = [
        promise_due_line(app),
        waiting_due_line(app),
        memory_review_line(app),
        standing_line(app),
    ]
    return [line for line in lines if line]


def today_hints(app) -> list[str]:
    """Web 今天页要显示的那几行：抬头 + 屏尾四行。

    抬头放最前，因为网页那一页**没有**终端那块现成的表头；其余顺序与终端
    一字不差（V1.327：同一份判据、三端同序）。
    """
    lines = [brief_line(app), *screen_hints(app)]
    return [line for line in lines if line]