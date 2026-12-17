"""主动上门汇报（V1.334）：一天只敲一次门，并且说得比上次准。

## 这一段在补什么

V1.300 让终端开工时说一句「N 件在拖 —— 最久的是……」；P1.2 的留项因此
从「从来不说」变成「说了，但只在终端说，而且每次开工都说一遍」。
两个毛病都不大，但都会让它失效：

1. **一天说五遍**：一天开五次终端就念五次同一件事。第三遍开始它就是
   开机横幅，不是「上门」——被划过一次的东西，之后每次都会被划过。
2. **只说「有几件」，不说「变了没有」**：`3 件在拖` 这句话今天说、下周
   说都一样。秘书开口的价值不在报数，在**跟上次比变了什么**。

所以这一版做两件事，都不新造数据：

* **按天占坑**：借 ``daily_digests`` 那张「哪天推过」的表，键写成
  ``upfront:<日期>``（与每日总览的纯日期键同表不同键，互不吞）。当天
  第一个开口的出口说，其余出口安静。
* **跟上次比**：借 ``scorecard_days`` 里已记的逾期件数（``overdue_wait``
  ＋ ``overdue_promise``）。**同一口径**：自评这两个数就是 ``nudge.targets``
  按方向数的（``scorecard.snapshot`` 原样），所以「今天几件 vs 上次几件」
  比的是同一把尺子。

## 边界

1. **零候选不说话**，也**不占坑** —— 早上没事、下午才冒出一件，下午
   那趟仍然要说。
2. **逾期类优先，其次才是「今天该交」**（V1.404 扩了一类候选）：等候超时 /
   承诺过期是「已经错了」，今天到期是「今天结束就错」；两类都值得占掉今天
   那一次开口，但同一句只说前者 —— 后者只在没有前者时顶上。
3. **读不出来要说**：统计坏了明说「判不了」，不安静地当成没事。
4. **装配缺件时安静**：没有 ``clock`` / ``nudge`` 的桩对象（``run-due`` 的
   降级装配就是这么调的）直接返回空串 —— 那不是「今天没在拖的事」，也
   不是统计坏了，是这一台根本没接这套装配。
5. **打印失败不重试**：这条是简报不是提醒。占坑已落，今天少说一句，
   明天照旧 —— 不做 release，因为重放一遍同样的句子没有意义。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

log = logging.getLogger(__name__)

__all__ = ["upfront_line", "UPFRONT_KEY_PREFIX"]

#: ``daily_digests.day`` 里的用途前缀。老行（纯日期）归每日总览，
#: 新行按用途分开写，免得两件事互相吞掉当天的唯一一次机会。
UPFRONT_KEY_PREFIX = "upfront:"

#: 降频门槛（V1.508）：连续这么多次开口都没听到回音，就开始隔天说。
CADENCE_REDUCE_AFTER = 3
#: 连续这么多次没回音，改成每周说一次。
CADENCE_SLOW_AFTER = 7
#: 降频后隔几天说一次 / 再降后隔几天说一次。
CADENCE_SLOW_EVERY = 3
CADENCE_CALM_EVERY = 7
#: 最多往回数多少个开口日。
CADENCE_LOOKBACK = 14
#: 系统自己写的记录不算「回音」：提醒到点、顺延都不是 CEO 搭话。
_SYSTEM_RECORD_TYPES = ("reminder_fired", "rollover")


def _activity_on(app, day: date) -> bool | None:
    """那天 CEO 有没有搭话/动过手。``None`` = 读不出来（当没降频）。"""
    conn = getattr(app, "conn", None)
    if conn is None:
        return None
    d = day.isoformat()
    try:
        turn = conn.execute(
            "SELECT 1 FROM conversation_turns WHERE role = 'user'"
            " AND substr(created_at, 1, 10) = ? LIMIT 1",
            (d,),
        ).fetchone()
        if turn is not None:
            return True
        marks = ",".join("?" for _ in _SYSTEM_RECORD_TYPES)
        rec = conn.execute(
            f"SELECT 1 FROM task_records WHERE substr(ts, 1, 10) = ?"
            f" AND type NOT IN ({marks}) LIMIT 1",
            (d, *_SYSTEM_RECORD_TYPES),
        ).fetchone()
        return rec is not None
    except Exception as exc:  # noqa: BLE001 —— 读不出来不降频、也不拦话
        log.info("【上门】查不到那天有没有回音：%s", exc)
        return None


def _spoken_days(app) -> list[date] | None:
    """历次上门开口的日期（``upfront:`` 占坑行），升序。"""
    repo = getattr(app, "daily_digests", None)
    lister = getattr(repo, "list_prefix", None)
    if lister is None:
        return None
    try:
        keys = lister(UPFRONT_KEY_PREFIX)
    except Exception as exc:  # noqa: BLE001
        log.info("【上门】历次开口读不出来（不降频）：%s", exc)
        return None
    days: list[date] = []
    for key in keys:
        raw = str(key)[len(UPFRONT_KEY_PREFIX):]
        try:
            days.append(date.fromisoformat(raw))
        except ValueError:
            log.info("【上门】认不出的占坑键：%s", key)
    return sorted(days)


def _unanswered_streak(app, today: date) -> int:
    """往回数：最近连续几次开口之后都没听到回音。"""
    days = _spoken_days(app) or []
    before = [d for d in days if d < today][-CADENCE_LOOKBACK:]
    streak = 0
    for day in reversed(before):
        active = _activity_on(app, day)
        if active is None or active:
            break
        streak += 1
    return streak


def _cadence_gate(app, moment) -> tuple[bool, str]:
    """降频闸：返回 ``(今天先别说, 要附在话尾的说明)``（V1.508）。

    规则：连续 3 次开口没回音 → 隔 3 天说一次；连续 7 次 → 每周一次；
    今天只要 CEO 搭过话（对话或动过事务）就当场恢复每天。读不到历史/活动
    记录时一律不降频（保守：宁可多说一次，也不能悄悄不说）。
    """
    today = moment.date()
    if _activity_on(app, today):
        return False, ""
    streak = _unanswered_streak(app, today)
    if streak >= CADENCE_SLOW_AFTER:
        spacing = CADENCE_CALM_EVERY
    elif streak >= CADENCE_REDUCE_AFTER:
        spacing = CADENCE_SLOW_EVERY
    else:
        return False, ""
    days = _spoken_days(app) or []
    before = [d for d in days if d < today]
    last = before[-1] if before else None
    if last is not None and (today - last).days < spacing:
        log.info(
            "【上门】降频中：已连续 %s 次没听到回音，隔 %s 天说一次（上次 %s）",
            streak, spacing, last.isoformat(),
        )
        return True, ""
    note = (
        f"（这几回上门汇报没听到您回音，我先隔 {spacing} 天说一次；"
        "回我一句就恢复每天。）"
    )
    return False, note


def _previous_overdue(app) -> int | None:
    """上一次开工时记下的逾期件数（``scorecard_days`` 里今天之前最近一行）。

    读不到、没有历史行、或者那行有一格是 ``NULL``（当时算不出来）都返回
    ``None`` —— 「不知道上次几件」和「上次 0 件」是两件事，混在一起会
    把「从算不出来变成 3 件」说成「多了 3 件」。
    """
    repo = getattr(app, "scorecard_repo", None)
    if repo is None:
        return None
    today = app.clock.today()
    yesterday = today - timedelta(days=1)
    try:
        rows = repo.recent(7, upto=yesterday.isoformat())
    except Exception as exc:  # noqa: BLE001 —— 对比是加分项，不许拖垮这一句
        log.info("【上门】上次快照读不出来：%s", exc)
        return None
    if not rows:
        return None
    last = rows[-1]
    if last.overdue is None:
        return None
    return last.overdue


def _delta_clause(now_count: int, prev_count: int | None) -> str:
    """「比上次多 / 少 / 一样」那一截；没有可比的历史就空串。"""
    if prev_count is None:
        return ""
    if prev_count == now_count:
        return "，和上次一样"
    if now_count > prev_count:
        return f"，比上次多 {now_count - prev_count} 件"
    return f"，比上次少 {prev_count - now_count} 件"


def _due_button(app) -> Any:
    """今天（或更早）就该交的一件事（V1.404）。

    「上门的门槛」原本只到**逾期**（等候超时 / 承诺过期）。可「今天要交」
    这一类有明确的失败时刻：今天不问，明天就晚了。所以它不是「日程提醒」
    —— 它是**今天之内必须落到手上的事**，值得占掉今天那一次开口。
    逾期未交的也算（`due.date() <= today`）：那条比今天到期更urgent。
    """
    tasks = getattr(app, "tasks", None)
    clock = getattr(app, "clock", None)
    if tasks is None or clock is None:
        return None
    try:
        today = clock.today()
        open_tasks = tasks.list_open()
    except Exception as exc:  # noqa: BLE001 —— 读不出来就不说这一句
        log.info("【上门】交期读不出来：%s", exc)
        return None
    for task in open_tasks:
        due = getattr(task, "due_time", None)
        if due is not None and due.date() <= today:
            return task
    return None


def _claim_today(app, moment) -> bool:
    """按天占坑：今天还有机会说就不说。返回 ``True`` = 归我了。"""
    repo = getattr(app, "daily_digests", None)
    if repo is None:
        return True
    key = f"{UPFRONT_KEY_PREFIX}{moment.date().isoformat()}"
    try:
        return bool(repo.claim(key, moment))
    except Exception as exc:  # noqa: BLE001 —— 占不上就别去重，照说
        log.info("【上门】按天占坑失败（今天可能重复一句）：%s", exc)
        return True


def _say_about_due(app, task, moment) -> str:
    """今天有东西该交的那一句（V1.404）。只报一件，不排顺序。"""
    if not _claim_today(app, moment):
        return ""
    due = task.due_time
    late = (moment.date() - due.date()).days
    if late > 0:
        return (
            f"先报一句（今天说这一次）：「{task.title}」本来就该在 "
            f"{late} 天前交，现在还没交 —— 今天先处理它。"
        )
    return (
        f"先报一句（今天说这一次）：「{task.title}」今天就得交，还没交。"
        "（明细：/today）"
    )


def upfront_line(app) -> str:
    """今天这一句「上门汇报」；不该说（没在拖 / 今天已经说过）时返回空串。"""
    # 装配缺件时安静：``run_due`` 会被只带一半服务的桩调用（测试与降级装配
    # 都这么干），那里没有 clock / nudge 不代表「今天没在拖的事」，但也确实
    # 没什么可说的 —— 说「判不了」会把「这一台没这套装配」误报成统计坏了。
    clock = getattr(app, "clock", None)
    nudge = getattr(app, "nudge", None)
    if clock is None or nudge is None:
        return ""
    try:
        moment = clock.now()
    except Exception as exc:  # noqa: BLE001 —— 没有「今天」就谈不上今天这一句
        log.info("【上门】取不到当前时间：%s", exc)
        return ""
    try:
        targets = nudge.targets(moment)
    except Exception as exc:  # noqa: BLE001 —— 读不出来要说，不静默成「没事」
        log.info("【上门】跟进候选读不出来：%s", exc)
        return "先报一句：跟进情况这次判不了（读不出来，统计出错），/today 可手动看。"
    if not targets:
        # 没有逾期件，但今天有东西该交（V1.404）：那同样不该等被问。
        # 仍然**零候选不说话、也不占坑** —— 这条只是把候选扩了一类。
        due = _due_button(app)
        if due is None:
            return ""
        hold, note = _cadence_gate(app, moment)
        if hold:
            return ""
        line = _say_about_due(app, due, moment)
        return f"{line}{note}" if line else ""

    # 降频闸（V1.508）：连续几次没听到回音就先隔几天说一次；今天搭过话就当场恢复。
    hold, note = _cadence_gate(app, moment)
    if hold:
        return ""

    # 占坑在「决定要说」之后、算细节之前：算细节失败也照说一句「判不了」，
    # 否则统计坏掉的那天会每开一次终端就重复一次错误。
    repo = getattr(app, "daily_digests", None)
    if repo is not None:
        key = f"{UPFRONT_KEY_PREFIX}{moment.date().isoformat()}"
        try:
            if not repo.claim(key, moment):
                return ""
        except Exception as exc:  # noqa: BLE001 —— 占不上就别去重，照说
            log.info("【上门】按天占坑失败（今天可能重复一句）：%s", exc)

    first = targets[0]
    doing = "我在等对方" if first.direction == "wait" else "我答应对方的还欠着"
    delta = _delta_clause(len(targets), _previous_overdue(app))
    tail = "（另有的看 /today）" if len(targets) > 1 else "（明细：/today）"
    return (
        f"先报一句（今天说这一次）：{len(targets)} 件在拖{delta} —— "
        f"最久的是「{first.task.title}」，{doing}，{first.elapsed}{tail}。"
        f"{note}"
    )