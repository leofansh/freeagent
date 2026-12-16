"""秘书自评：把「定位口径」的三条验收摊成一屏数（V1.302）。

《秘书级产品定义》§1.3 把定位收成一句「不会漏事、也不会替你乱决定的秘书」，
并落到三条可测项：不漏事（跟进闭环）、不误事（脏数据/漏记/意图）、
不越权（可追溯与红线）。定位写在文档里只是一句话，**每天看不见就等于没有**
—— 这一版是「成熟度可见」的第一块砖：只读的一屏，把当下这三个方向
各一项账面数摆出来。

三条边界，比三个数字重要：

1. **只读**。不写库、不落库、不占坑。「不漏事」用的是
   :meth:`TodayService.scheduled_for` 而**不是** ``view()`` —— 后者会顺延
   （把过期的重排到今天 = 写库），自评不能因为你想看一眼就把台账改了。
2. **不新增判定**。逾期件数直接用 ``nudge.targets()``（与 ``/nudge``、
   开机简报同一份口径），待整理用 ``memory.review_candidates()``。
   自评一旦有自己的「什么算拖」，它就会和催办漂移，而漂移的症状是
   「自评说 0 件、``/nudge`` 列三条」。
3. **读不出来就说读不出来**。某一项算不出来时那一行明写「这次读不出来」，
   **不省略、也不填 0** —— 缺数和零是两件事，把它当 0 是这里最容易犯的错。
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any

from ..domain import TaskState
from .corrections import CORRECTION_DAYS, FIELD_EDIT, MEMORY_EDIT
import logging

log = logging.getLogger(__name__)

#: 分母低于这个数就**只报件数、不报比率**（V1.313）。
#:
#: 周一刚装时「新增 1 条、被改 1 次」= 100%，那个数比没有数更误导人
#: （与 V1.304「只报件数不报百分比」同一条理由）。
RATE_MIN_BASE = 5

__all__ = ["CLOSURE_DAYS", "Scorecard", "ScorecardService"]

#: 闭环率的窗口（天）。7 天是刻意的：更短会被一个周末清空，更长则「本周
#: 办成几件」这种问法对不上；而这个数是给「这周怎么样」用的。
CLOSURE_DAYS = 7


@dataclasses.dataclass(frozen=True, slots=True)
class Scorecard:
    """一屏自评的全部事实。缺数据时对应字段为 ``None``，``gaps`` 记原因。

    ``None`` 与 ``0`` 刻意分开：0 是「算过了，确实没有」，``None`` 是
    「这次没算出来」。两者在屏上都说得清，但混用会让一句「0 件」变成
    谎话（用户看到 0 会以为干净了）。
    """

    overdue_wait: int | None = 0
    overdue_promise: int | None = 0
    due_today: int | None = 0
    memory_total: int | None = 0
    review_open: int | None = 0
    captured: int | None = 0
    approvals: int | None = 0
    #: 近 ``CLOSURE_DAYS`` 天**滚动件数**（V1.304 闭环率）：
    #: 办成 / 其中逾期才办成 / 弃掉。弃掉**不算办成** —— 它是「决定不办」，
    #: 与「办成了」是两件事，合在一起会把放弃包装成成绩。
    closed_recent: int | None = 0
    late_closed_recent: int | None = 0
    dropped_recent: int | None = 0
    #: 近 ``CORRECTION_DAYS`` 天**人动手改过我记的东西**几次（V1.305）。
    #: ``edited`` = 正文被改（计入改动率）；``deleted`` = 被删掉（**单列**，
    #: 因为删里一半是收拾）。措辞刻意是「你改过我」而不是「我判错」——
    #: 字段被改不等于我判错（需求会变、人会改口），系统只报它知道的。
    edited_recent: int | None = 0
    deleted_recent: int | None = 0
    gaps: tuple[str, ...] = ()

    @property
    def overdue(self) -> int | None:
        if self.overdue_wait is None or self.overdue_promise is None:
            return None
        return self.overdue_wait + self.overdue_promise

    # -- 渲染 --------------------------------------------------------------- #

    def lines(self) -> tuple[str, str, str]:
        """三行：不漏事 / 不误事 / 不越权。顺序与 §1.3 的验收顺序一致。"""
        return (self._no_slip(), self._no_false(), self._no_overreach())

    def _no_slip(self) -> str:
        if self.overdue is None:
            head = "不漏事：逾期件数这次读不出来"
        elif self.overdue == 0:
            head = "不漏事：逾期 0 件（眼下没有在拖的）"
        else:
            head = (
                f"不漏事：逾期 {self.overdue} 件"
                f"（等对方 {self.overdue_wait} / 我欠 {self.overdue_promise}）"
            )
        if self.due_today is None:
            tail = "；今天到期几件没算出来"
        else:
            tail = f"；今天到期 {self.due_today} 件"
        return head + tail + self._closure()

    def _closure(self) -> str:
        """闭环率（V1.304）：近 N 天办成几件、其中几件是逾期才办成、弃掉几件。

        这是「不漏事」唯一能算出**率**的地方，所以措辞要克制：分母只是
        「这几天关掉的事」，不是「这几天该办的事」—— 后者需要计划基线，
        本仓没有。把「办成 / 弃掉」分开报，是因为弃掉不是成绩。
        """
        if self.closed_recent is None:
            return "；近几天办成几件没算出来"
        if self.closed_recent == 0 and not self.dropped_recent:
            return f"；近 {CLOSURE_DAYS} 天没有关掉的事"
        late = self.late_closed_recent
        on_time = (
            self.closed_recent - late if late is not None else None
        )
        text = f"；近 {CLOSURE_DAYS} 天办成 {self.closed_recent} 件"
        if on_time is None:
            text += "（其中几件逾期才办成没算出来"
        elif late:
            text += f"（逾期才办成 {late}，按期 {on_time}"
        else:
            text += "（全部按期"
        if self.dropped_recent:
            text += f"，另弃掉 {self.dropped_recent} 件）"
        else:
            text += "）"
        return text

    def _no_false(self) -> str:
        parts = [
            "记忆" + ("这次读不出来" if self.memory_total is None
                      else f"{self.memory_total} 条"),
            "待整理" + ("判不了" if self.review_open is None
                        else f"{self.review_open} 处"),
            "待归属" + ("读不出来" if self.captured is None
                        else f"{self.captured} 条"),
        ]
        return "不误事：" + "，".join(parts) + self._corrections()

    def _corrections(self) -> str:
        """近 N 天「你改过我几次」（V1.305）。

        这是「不误事」里第一个**质量**读数，另外三个都是存量。措辞的每条
        分歧都有理由：

        - 说「你改过我 3 次」，不说「我判错 3 次」：字段被改不等于我判错；
        - 删单列（「另删掉 1 条」）：删里一半是收拾，并进去会让整理看着像犯错；
        - 一次也没动 → 明说「没动过」，不省略（省略会让人以为没在算）；
        - 读不出来 → 说「没算出来」，不报 0（0 是「干净」，那是另一件事）。
        """
        if self.edited_recent is None or self.deleted_recent is None:
            return "；近来你改过我几次没算出来"
        edited, deleted = self.edited_recent, self.deleted_recent
        if edited == 0 and deleted == 0:
            return f"；近 {CORRECTION_DAYS} 天你没动过我记的东西"
        if edited and deleted:
            return (
                f"；近 {CORRECTION_DAYS} 天你改过我 {edited} 次，"
                f"另删掉 {deleted} 条"
            )
        if edited:
            return f"；近 {CORRECTION_DAYS} 天你改过我 {edited} 次"
        return f"；近 {CORRECTION_DAYS} 天你没改我的正文，删掉 {deleted} 条"

    def _no_overreach(self) -> str:
        if self.approvals is None:
            return "不越权：待你点头的件数这次读不出来"
        if self.approvals == 0:
            return "不越权：眼下没有等你点头的事"
        return f"不越权：桌上 {self.approvals} 件等你点头"


class ScorecardService:
    """读三个方向、算一屏数；可选地把当天那笔记下来（趋势用）。

    依赖都用现成服务（不自己拼 SQL），理由同 :meth:`NudgeService.targets`：
    同一件事只留一份口径，自评才不会变成第二个真相。

    **只有 ``record()`` 会写库**，而且只写 ``scorecard_days`` 一行数字
    （同一天覆盖同一行）。``snapshot()`` 与 ``trend()`` 都是只读 ——
    「看一眼自评」绝不能顺手改台账。
    """

    #: 待整理 = 「好久没动静」候选 + 内容相近对子 + 只差一处处子。
    #: 三类各算一处：一个对子要处理的是**这一对**，不是两条。

    def __init__(
        self,
        *,
        nudge: Any,
        today: Any,
        memory: Any,
        pending: Any,
        #: 事务仓（:class:`~freeagent.storage.repos.TaskRepo`）。闭环率要按
        #: 「结束时间落在窗口内」查，那是仓储的能力（``list_closed_between``），
        #: 不是某个用例的。``None`` = 这一台不报闭环率（说「没算出来」，不报 0）。
        task_repo: Any = None,
        approvals: Any,
        clock: Any,
        repo: Any = None,
        #: 「被改动」台账（:class:`~freeagent.services.corrections.CorrectionLedger`，
        #: V1.305）。``None`` = 这一台装配没带台账 → 说「没算出来」，不报 0。
        corrections: Any = None,
    ) -> None:
        self._clock = clock
        self._nudge = nudge
        self._today = today
        self._memory = memory
        self._pending = pending
        self._approvals = approvals
        self._task_repo = task_repo
        self._corrections = corrections
        #: 快照仓（:class:`~freeagent.storage.repos.ScorecardRepo`）。
        #: ``None`` = 这一台装配不带趋势；那时 ``record()`` 空转、``trend()``
        #: 不说话 —— 不假装有数据。
        self._repo = repo

    def snapshot(self) -> Scorecard:
        gaps: list[str] = []
        wait = promise = None
        try:
            targets = self._nudge.targets()
            wait = sum(1 for t in targets if t.direction == "wait")
            promise = sum(1 for t in targets if t.direction == "promise")
        except Exception as exc:            # noqa: BLE001 —— 自评不许因为一项坏掉就整屏空
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("逾期件数")

        due_today = None
        try:
            # 刻意 **不调** ``today.view()``：它会顺延（写库）。自评只读。
            due_today = len(self._today.scheduled_for(self._clock.today()))
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("今天到期")

        total = review_open = None
        try:
            report = self._memory.review_candidates()
            total = report.total
            review_open = (
                len(report.candidates)
                + len(report.near_duplicates)
                + len(report.minimal_pairs)
            )
            if report.degraded_reason:
                # 留痕读不出来时「好久没动静」那一组是空的 —— 报数字等于
                # 说「整理干净了」。整项按「判不了」处理，不报数。
                review_open = None
                gaps.append("待整理")
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("记忆与待整理")

        captured = None
        try:
            captured = self._pending.count()
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("待归属")

        approvals = None
        try:
            approvals = len(self._approvals.pending_for_web())
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("待你点头")

        closed = late = dropped = None
        try:
            if self._task_repo is None:
                raise LookupError("这一台装配没带事务仓")
            closed, late, dropped = self._closure_counts()
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("近来办成件数")

        edited = deleted = None
        try:
            if self._corrections is None:
                raise LookupError("这一台装配没带改动台账")
            edited, deleted = self._corrections.counts()
        except Exception as exc:            # noqa: BLE001
            log.warning("【snapshot】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            gaps.append("改过几次")

        return Scorecard(
            overdue_wait=wait,
            overdue_promise=promise,
            due_today=due_today,
            memory_total=total,
            review_open=review_open,
            captured=captured,
            approvals=approvals,
            closed_recent=closed,
            late_closed_recent=late,
            dropped_recent=dropped,
            edited_recent=edited,
            deleted_recent=deleted,
            gaps=tuple(gaps),
        )

    def _closure_counts(self) -> tuple[int, int, int]:
        """近 ``CLOSURE_DAYS`` 天：办成 / 其中逾期才办成 / 弃掉。

        「逾期才办成」的判据只有一条：``completed_at > due_time``。
        **不用 scheduled_for 判**：排期是「打算哪天做」，与承诺的到期时刻
        不是一回事（9.1 / 12.6 的区分），拿排期算迟到会把顺延过的事全算成迟到。
        没设 ``due_time`` 的事**不算迟到也不算按期** —— 没有到期时刻就没有
        「是否按期」这回事，硬归类是编数据。
        """
        now = self._clock.now()
        # 仓储的区间是**右开**的 ``[start, end)``，而「刚刚关掉的那一件」正好
        # 落在 ``end == now`` 上 —— 差一秒就把它漏掉，屏上于是显示「没有关掉的
        # 事」，而用户手边刚点完 /done。这里把右端补一秒，让「此刻」属于窗口。
        rows = self._task_repo.list_closed_between(
            now - timedelta(days=CLOSURE_DAYS), now + timedelta(seconds=1)
        )
        done = [t for t in rows if t.state is TaskState.DONE]
        late = sum(
            1 for t in done
            if t.due_time is not None and t.completed_at is not None
            and t.completed_at > t.due_time
        )
        dropped = sum(1 for t in rows if t.state is TaskState.DROPPED)
        return len(done), late, dropped

    # -- 落一笔（趋势用） --------------------------------------------------- #

    def record(self) -> bool:
        """把当天的数记一行（同一天覆盖同一行）。写成功返回 ``True``。

        **永不抛**：它挂在开工流程上，一条趋势账记不上不该让秘书开不了工。
        失败返回 ``False``，由调用方决定要不要说一句 —— 而大多数情况下
        不说也合理（明天还会再记一次）。

        算不出来的那项**落 NULL 而不是 0**：趋势线上 ``NULL`` 是断点，
        0 是「确实没有」；把「没算出来」记成 0，一条下跌的线可能只是
        那一天库坏了。
        """
        if self._repo is None:
            return False
        card = self.snapshot()
        try:
            self._repo.save(
                self._clock.today().isoformat(),
                overdue_wait=card.overdue_wait,
                overdue_promise=card.overdue_promise,
                due_today=card.due_today,
                memory_total=card.memory_total,
                review_open=card.review_open,
                captured=card.captured,
                approvals=card.approvals,
                closed_7d=card.closed_recent,
                late_closed_7d=card.late_closed_recent,
                dropped_7d=card.dropped_recent,
                corrections_7d=card.edited_recent,
                ts=self._clock.now(),
            )
        except Exception:            # noqa: BLE001 —— 见 docstring：永不抛
            return False
        return True

    # -- 改动率（V1.313）---------------------------------------------------- #

    def change_rates(self, days: int = CORRECTION_DAYS) -> tuple[str, ...]:
        """近 ``days`` 天**改动率**：我记下的东西里，有多少被你自己动手改过。

        两行分开算，**不混成一个分母** —— 记忆与事务的量级差一个数量级，
        混起来那个比率就没有意义（《判错信号与误记率设计》§四）。

        三条纪律都落在这里：

        * **分母是「新记的」**，不是「库里现有的」：后者装得越久比率越
          好看，与质量无关；
        * **分母 < ``RATE_MIN_BASE`` 只报件数**：周一刚装时说「100%」比
          不说更误导人；
        * **读不出来就说读不出来**，不报 0 —— 0 是「干净」，那是另一件事。

        删掉的条数**不进比率**（删里一半是收拾，并进去会让「整理得勤」
        看着像「错得多」），只在这块末尾单列一句。
        """
        try:
            if self._corrections is None:
                raise LookupError("这一台装配没带改动台账")
            kinds = self._corrections.by_kind(days)
            mem_base = self._memory.created_recent(days)
            if self._task_repo is None:
                raise LookupError("这一台装配没带事务仓")
            task_base = self._task_repo.count_created_since(
                self._clock.now() - timedelta(days=days)
            )
        except Exception:            # noqa: BLE001 —— 一块读不出来不拖垮整屏
            return (f"改动率：这次算不出来（近 {days} 天的账读不全）——"
                    f" 不是 0，是没算出来。",)

        mem_edits = kinds.get(MEMORY_EDIT, 0)
        field_edits = kinds.get(FIELD_EDIT, 0)
        deletes = kinds.get("memory_delete", 0)

        lines = [
            "改动率：我记下的东西里，有多少被你动手改过（近 "
            f"{days} 天，删掉的单列不算进来）",
            "· 记忆："
            + _rate_text(mem_base, mem_edits, "条", "被改"),
            "· 事务字段："
            + _rate_text(task_base, field_edits, "条", "被改"),
        ]
        if deletes:
            lines.append(f"（另删掉 {deletes} 条 —— 删里一半是收拾，不并入比率。）")
        return tuple(lines)

    # -- 趋势 --------------------------------------------------------------- #

    def trend(self, days: int = 7) -> list[str]:
        """近 ``days`` 天的两条线：逾期件数、待整理处数。读不出来就直说。

        只画两样，理由：这两样是「秘书有没有长本事」的直接读数
        （漏没漏事、账乱不乱）；今天到期与待归属每天随工作量抖动，
        画出来只是噪音。
        """
        if self._repo is None:
            return []
        try:
            rows = self._repo.recent(days, upto=self._clock.today().isoformat())
        except Exception:            # noqa: BLE001
            return ["（近几天的记录这次读不出来 —— 不是没变化，是没读到。）"]
        if len(rows) < 2:
            return [
                f"（趋势要看两天以上：今天这笔已经记下了，"
                f"过几天再敲 /scorecard 就能看出走向。）"
            ]
        return [
            _trend_line("逾期件数", [r.overdue for r in rows]),
            _trend_line("待整理处数", [r.review_open for r in rows]),
            _trend_line("记忆条数", [r.memory_total for r in rows]),
            # 闭环率（V1.304）：先看「办成」有没有量，再看「逾期才办成」有没有降。
            _trend_line("近七天办成", [r.closed_7d for r in rows]),
            _trend_line("其中逾期才办成", [r.late_closed_7d for r in rows]),
            # 改动率那条线（V1.314）：画的是「近 7 天被改动次数」这个滚动件数。
            # 不画比率 —— 比率的分母每天在变，画出来的折线会把「分母小了」
            # 画成「变准了」。
            _trend_line("近七天被改动", [r.corrections_7d for r in rows]),
        ]


def _rate_text(base: int, edits: int, base_unit: str, edit_unit: str) -> str:
    """一格改动率。分母不足就只报件数（V1.313）。"""
    if base < RATE_MIN_BASE:
        return (
            f"新增 {base} {base_unit}、{edit_unit} {edits} 次"
            f" —— 不到 {RATE_MIN_BASE} 条先不报比率（样本太小，"
            f"一个 100% 可能只建立在一条上）"
        )
    pct = round(100 * edits / base)
    return f"新增 {base} {base_unit}、{edit_unit} {edits} 次 —— 改动率 {pct}%"


def _trend_line(label: str, values: list[int | None]) -> str:
    """一条趋势线。``None`` 画成「—」，不补 0、也不跳过那一天。

    跳过会让人以为那几天没数据是「没变化」；补 0 更糟 —— 那是在编数据。
    """
    shown = " → ".join("—" if v is None else str(v) for v in values)
    known = [v for v in values if v is not None]
    if len(known) < 2:
        verdict = "还看不出走向"
    elif known[-1] < known[0]:
        verdict = "往下走"
    elif known[-1] > known[0]:
        verdict = "往上走"
    elif len(set(known)) == 1:
        verdict = "持平"
    else:
        verdict = "有起伏"
    return f"近 {len(values)} 天{label}：{shown}（{verdict}）"