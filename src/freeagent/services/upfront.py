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
2. **只报逾期类**（``nudge.targets``），今天到期不是「上门」级别的事。
3. **读不出来要说**：统计坏了明说「判不了」，不安静地当成没事。
4. **装配缺件时安静**：没有 ``clock`` / ``nudge`` 的桩对象（``run-due`` 的
   降级装配就是这么调的）直接返回空串 —— 那不是「今天没在拖的事」，也
   不是统计坏了，是这一台根本没接这套装配。
5. **打印失败不重试**：这条是简报不是提醒。占坑已落，今天少说一句，
   明天照旧 —— 不做 release，因为重放一遍同样的句子没有意义。
"""

from __future__ import annotations

import logging
from datetime import timedelta

log = logging.getLogger(__name__)

__all__ = ["upfront_line", "UPFRONT_KEY_PREFIX"]

#: ``daily_digests.day`` 里的用途前缀。老行（纯日期）归每日总览，
#: 新行按用途分开写，免得两件事互相吞掉当天的唯一一次机会。
UPFRONT_KEY_PREFIX = "upfront:"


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
    )