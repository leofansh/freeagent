"""常设指令（V1.307）：你交代一次的「定期交什么」，按周期交一次账。

## 它不是什么

**不是定时任务**。服务里不起线程、不起定时器 —— 谁决定「现在几点该跑」
是宿主的事（下一步 ``freeagent run-due`` 一次性检查，由系统计划任务调）。
这里只提供三件纯函数式的判断：**这个周期叫什么**、**交过没有**、
**按口径要报哪几笔**。

理由：一个自带 ``while True: sleep`` 的服务，在 REPL、Web、飞书三个宿主里
各有各的重复起法，关不干净；而且「昨晚三点该跑的报表没跑」这种问题，
在自建定时器里只能靠读日志猜。把触发交给宿主，故障面小一个数量级。

## 周期只给三档

``daily`` / ``weekly:mon`` / ``monthly:1``。不给 cron 表达式 ——
能表达的周期这三档够秘书用，而 cron 会让人写进「每 5 分钟」，
然后这个功能就被关掉（信息密度为零的产出比没有产出更伤）。

## 幂等键

``period_key`` 把「现在」折成周期名（``2026-12-13`` / ``2026-W50`` /
``2026-12``）。同一周期只交一次：宿主一天检查十遍，也只会交一遍账。
这同时解决了「补跑」：手滑点了两次 ``/standing run``，第二次会明确说
「这一周期已经交过了，要重跑加 --force」，而不是悄悄再交一份。

## 产出契约（设计稿 §4 的前四条，本版落实）

* 每条都带出处与本周期截止时间 —— 数字后面必须能追到是哪几件事。
* 事实与推测分开：这一版**只有事实**（库里已有的逾期件、未兑现承诺），
  没有任何推测行，因为本仓还没有联网检索能力。
* 没查到就说没查到：三处都是 0 时，输出「查过，都是 0」而不是空屏 ——
  「没跑」和「跑了没变化」必须能区分。
* 有长度上限：每段最多列 3 笔（最该看的在前），不铺全量。

## 为什么第一版叫「客户/承诺周报」

本仓没有联网检索，第一版产出只能基于库内既有事实。所以它能回答的是
「我欠谁、谁欠我、承诺有没有到期」，不是「市场发生了什么」。
名字要诚实，否则用一周就会发现「它说没什么变化」其实是「它看不见」。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..domain import NotFoundError, StandingOrder, new_id
from ..domain.errors import ValidationError

__all__ = [
    "CADENCE_HELP",
    "StandingReport",
    "StandingService",
    "parse_cadence",
    "period_key",
]

#: 周几的写法 → 中文名。**刻意只认三字母缩写**：``weekly:周一`` 这种写法
#: 要在解析里再做一层中文别名，而别名一旦开口就收不住（周1、周天、礼拜天…）。
_WEEKDAYS = {
    "mon": "周一",
    "tue": "周二",
    "wed": "周三",
    "thu": "周四",
    "fri": "周五",
    "sat": "周六",
    "sun": "周日",
}

#: 帮助文本里给用户看的写法（``/standing add`` 的原样提示）。
CADENCE_HELP = "daily | weekly:mon..sun | monthly:1..28"

#: 每段最多列几笔。上限不是排版洁癖：秘书交账是让人三十秒读完的，
#: 列全量等于把活推回给人。
_MAX_ITEMS = 3


def parse_cadence(text: str) -> str:
    """把用户写的周期规整成库里的规范写法；写不对**当场报错**。

    报错要带可用写法 —— 只说「格式不对」等于让人猜。
    """
    raw = (text or "").strip().lower().replace("：", ":")
    if not raw:
        raise ValidationError(f"周期没写。可用：{CADENCE_HELP}")
    if raw == "daily":
        return "daily"
    if raw.startswith("weekly:"):
        day = raw.split(":", 1)[1].strip()
        if day not in _WEEKDAYS:
            raise ValidationError(
                f"周几只认 mon..sun 三字母缩写（如 weekly:mon），收到「{day}」。"
                f"可用：{CADENCE_HELP}"
            )
        return f"weekly:{day}"
    if raw.startswith("monthly:"):
        day = raw.split(":", 1)[1].strip()
        try:
            n = int(day)
        except ValueError:
            raise ValidationError(
                f"每月几号要写数字（如 monthly:1），收到「{day}」。"
                f"可用：{CADENCE_HELP}"
            ) from None
        # 只到 28：29–31 在小月不存在，写进去就是「这个月不跑了」，
        # 而人不会意识到那是自己的写法造成的。
        if not 1 <= n <= 28:
            raise ValidationError(
                f"每月几号只支持 1–28（29–31 在小月不存在）。可用：{CADENCE_HELP}"
            )
        return f"monthly:{n}"
    raise ValidationError(f"周期认不出来：{text}。可用：{CADENCE_HELP}")


def period_key(cadence: str, moment: datetime) -> str:
    """把时刻折成「这一周期叫什么」。周期变了，键就变。"""
    if cadence == "daily":
        return moment.date().isoformat()
    if cadence.startswith("weekly:"):
        y, w, _ = moment.isocalendar()
        return f"{y}-W{w:02d}"
    if cadence.startswith("monthly:"):
        return f"{moment.year}-{moment.month:02d}"
    # 库里的 cadence 都是 parse_cadence 写进去的；走到这里说明有人手改了库。
    raise ValidationError(f"库里的周期认不出来：{cadence}（可用：{CADENCE_HELP}）")


def cadence_label(cadence: str) -> str:
    """周期的中文说法，只用于屏上。"""
    if cadence == "daily":
        return "每天"
    if cadence.startswith("weekly:"):
        return f"每{_WEEKDAYS.get(cadence.split(':', 1)[1], cadence)}"
    if cadence.startswith("monthly:"):
        return f"每月 {cadence.split(':', 1)[1]} 号"
    return cadence


@dataclass(frozen=True, slots=True)
class StandingReport:
    """一次交账的结果。**事实与缺口都装在这里**，排版在 CLI。

    ``skipped`` 有值表示这次没交（已交过 / 周期没到），``lines`` 里是
    一句说明。区分「没交」与「交了但是空的」是这版最重要的一件事 ——
    两者的屏幕表现如果都是空白，人就没法判断秘书是没干活还是没活干。
    """

    order_id: str
    title: str
    question: str
    cadence: str
    period: str
    ran_at: datetime
    lines: tuple[str, ...] = ()
    #: 没交的原因（空串 = 交了）。非空时 ``lines`` 只有一句说明。
    skipped: str = ""
    #: 交账时三处计数（逾期等对方 / 逾期我欠 / 未兑现承诺）。
    counts: tuple[int, int, int] = (0, 0, 0)
    #: 是否静默（``quiet_when`` 命中且没东西可报 —— 记了「查过」但不出声）。
    quiet: bool = False

    @property
    def empty(self) -> bool:
        return self.counts == (0, 0, 0)

    def headline(self) -> str:
        if self.skipped:
            return f"· {self.title} —— {self.skipped}"
        head = f"· {self.title}（{cadence_label(self.cadence)}，本期 {self.period}）"
        if self.quiet:
            return f"{head} —— 没有变化，静默（查过）"
        return head


class StandingService:
    """常设指令的增、查、跑、撤。

    依赖都用现成服务（``nudge`` / ``promise``），不自己拼 SQL ——
    否则口径会漂：今天视图说「该催 3 件」，周报说「2 件」，两张屏就对不上，
    而人对不上的第一反应是「这助手不可靠」，不是「口径不同」。
    """

    def __init__(self, repo, nudge, promise, clock) -> None:
        self._repo = repo
        self._nudge = nudge
        self._promise = promise
        self._clock = clock

    # ------------------------------------------------------------------ 写

    def add(
        self,
        title: str,
        question: str,
        cadence: str,
        *,
        quiet_when: str = "",
        via: str = "repl",
    ) -> StandingOrder:
        title = (title or "").strip()
        question = (question or "").strip()
        if not title:
            raise ValidationError("常设指令得有个名字（列表里靠它认）。")
        if not question:
            raise ValidationError("常设指令得写清「报什么」—— 一句话即可。")
        order = StandingOrder(
            id=new_id(),
            title=title,
            question=question,
            cadence=parse_cadence(cadence),
            created_at=self._clock.now(),
            quiet_when=(quiet_when or "").strip(),
        )
        self._repo.add(order)
        return order

    def revoke(self, order_id: str) -> StandingOrder:
        order = self._repo.get(order_id)
        if order is None:
            raise NotFoundError("常设指令", order_id)
        if order.revoked_at is not None:
            return order
        self._repo.revoke(order_id, self._clock.now())
        fresh = self._repo.get(order_id)
        return order if fresh is None else fresh

    # ------------------------------------------------------------------ 读

    def active(self) -> list[StandingOrder]:
        return self._repo.active()

    def all(self) -> list[StandingOrder]:
        return self._repo.all()

    def get(self, order_id: str) -> StandingOrder:
        order = self._repo.get(order_id)
        if order is None:
            raise NotFoundError("常设指令", order_id)
        return order

    def mark_viewed(self) -> None:
        """记「有人打开看了」。由 ``/standing list`` 与 ``/standing run`` 调 ——
        看过产出才算看过；宿主 ``run-due`` **不算**（机器自己跑出来的账，
        不能替人记「我读了」）。"""
        self._repo.mark_viewed(self._clock.now())

    def unread(self) -> list[StandingOrder]:
        """交过账、但交账之后没人再打开过的指令（V1.309）。

        只回答一个问题：**交出去的东西有没有人看**。不按条追问「看了几条」
        —— 那记不到，记不到就别假装。也**不算「连续几期」**：三期的门槛
        是拍的，拍出来的数会变成一个 KPI，而这个数只该用来提醒「该撤了」。
        """
        out: list[StandingOrder] = []
        for order in self._repo.active():
            if order.last_run_at is None:
                continue  # 还没交过账，谈不上没人看
            seen = order.last_viewed_at
            if seen is None or seen < order.last_run_at:
                out.append(order)
        return out

    def is_due(self, order: StandingOrder, now: datetime | None = None) -> bool:
        """这一周期该不该交。**只回答「该不该」，不写库**。

        判定只有一条：这个周期的键与上次交的键不同。周几/几号只是键的
        一部分 —— 「周三的周报周四也能补交」是想要的行为，不是漏洞。
        """
        if order.revoked_at is not None:
            return False
        moment = now or self._clock.now()
        return period_key(order.cadence, moment) != order.last_period

    # ------------------------------------------------------------------ 跑

    def run(
        self,
        order_id: str,
        *,
        force: bool = False,
        via: str = "repl",
    ) -> StandingReport:
        """按口径交一次账，并落「交过」的记号。

        ``force=True`` 重交当前周期（手滑点错、或数据刚补进来要重看）。
        重交也照样刷 ``last_period`` —— 幂等键记的是「这个周期交过」。
        """
        order = self.get(order_id)
        if order.revoked_at is not None:
            moment = self._clock.now()
            return StandingReport(
                order_id=order.id,
                title=order.title,
                question=order.question,
                cadence=order.cadence,
                period=period_key(order.cadence, moment),
                ran_at=moment,
                lines=("这条已经撤销了，不再交账。要恢复请重新 /standing add。",),
                skipped="已撤销",
            )
        moment = self._clock.now()
        period = period_key(order.cadence, moment)
        if not force and order.last_period == period:
            return StandingReport(
                order_id=order.id,
                title=order.title,
                question=order.question,
                cadence=order.cadence,
                period=period,
                ran_at=moment,
                lines=(f"本期（{period}）已经交过了。真要重跑：/standing run --force。",),
                skipped=f"本期已交（{period}）",
            )

        counts, body, fingerprint = self._collect(moment)
        quiet = bool(order.quiet_when) and counts == (0, 0, 0)
        # 连着几期一个样（V1.312）：只**数**，不自动改周期。周期定得太细
        # 是人的决定，机器只负责让这件事看得见 —— 每周一份「还是那两笔」
        # 而没人说，等于这个产出已经废了还在占位。
        streak = 0
        if order.last_period and fingerprint == order.last_fingerprint:
            streak = order.same_streak + 1
        if streak >= 2:
            body = body + (self._too_frequent_line(order, streak),)
        # 交出去的原文一起落库（V1.310）：只写宿主日志等于没交到人眼前。
        # 静默的那份也存 —— 「上次查了、没事」本身就是结论。
        self._repo.mark_run(
            order.id, period, moment, "\n".join(body), fingerprint, streak,
        )
        return StandingReport(
            order_id=order.id,
            title=order.title,
            question=order.question,
            cadence=order.cadence,
            period=period,
            ran_at=moment,
            lines=body,
            counts=counts,
            quiet=quiet,
        )

    @staticmethod
    def _too_frequent_line(order, streak: int) -> str:
        """连着三期一个样时那一句：**只说事实与出口，不替人改周期**。"""
        n = streak + 1
        return (
            f"连着 {n} 期报的是同一批事 —— 周期可能定得太细。"
            f"要改：/standing revoke <序号> 撤掉，再 add 时换个宽周期"
            f"（daily / weekly:mon / monthly:1-28）。不自动改，决定权在你。"
        )

    # ------------------------------------------------------------------ 内

    def _collect(
        self, moment: datetime
    ) -> tuple[tuple[int, int, int], tuple[str, ...], str]:
        """按三处口径收事实，外加一个**内容指纹**（V1.312）。

        指纹只由「被报出来的那几笔的 id」组成：不含 ``截至 …`` 的时刻、
        也不含 ``· 3 天`` 这种经过时长 —— 带上它们每期都不同，指纹就永远
        不相等，「每期都一样」这条信号等于没有。换句话说它答的是
        「要报的东西换没换」，不是「这份文本一不一样」。
        """
        targets = self._nudge.targets(now=moment)
        waiting = [t for t in targets if t.direction == "wait"]
        owing = [t for t in targets if t.direction == "promise"]
        open_promises = self._promise.open_promises()
        undated = [p for p in open_promises if p.promised_for is None]
        counts = (len(waiting), len(owing), len(open_promises))

        lines: list[str] = []
        lines.append(f"截至 {moment:%Y-%m-%d %H:%M}，三处口径各查一遍：")

        if waiting:
            lines.append(f"· 逾期等对方回：{len(waiting)} 件（最久在前）")
            for t in waiting[:_MAX_ITEMS]:
                who = f"（{t.contact_name}）" if t.contact_name else ""
                lines.append(f"    - {t.task.title}{who} · {t.elapsed}")
        else:
            lines.append("· 逾期等对方回：0 件")

        if owing:
            lines.append(f"· 你逾期没兑现：{len(owing)} 件（最久在前）")
            for t in owing[:_MAX_ITEMS]:
                who = f"（{t.contact_name}）" if t.contact_name else ""
                lines.append(f"    - {t.task.title}{who} · {t.elapsed}")
        else:
            lines.append("· 你逾期没兑现：0 件")

        if open_promises:
            tail = f"，其中没给日期 {len(undated)} 条" if undated else ""
            lines.append(f"· 未兑现承诺：{len(open_promises)} 条{tail}")
            for p in open_promises[:_MAX_ITEMS]:
                when = f"{p.promised_for:%m-%d}" if p.promised_for else "未给日期"
                lines.append(f"    - {p.statement} · 答应 {when} 前")
        else:
            lines.append("· 未兑现承诺：0 条")

        if counts == (0, 0, 0):
            lines.append("本周期没有该报的事。三处都是 0 —— 是查过了，不是没跑。")
        lines.append("（以上全部来自库内既有事务，没有推测行；要外部信息得先接检索。）")
        marks = [f"w:{t.task.id}" for t in waiting]
        marks += [f"o:{t.task.id}" for t in owing]
        marks += [f"p:{p.id}" for p in open_promises]
        return counts, tuple(lines), "|".join(marks)
