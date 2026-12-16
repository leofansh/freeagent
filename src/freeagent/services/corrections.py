"""「被改动」台账（V1.305）：人动手改过我记的东西几次。

三条验收里「不误事」长期没有运行时数 —— 记忆条数、待整理处数是**存量**，
不是质量。而 `task_records` 只存一句人话、没有结构化的前后值，从文本反推
「这是一次纠错」等于把文案当契约（11.9.12）。所以必须在**改写发生的那一刻**
记一笔结构化的账，这个模块就是那本账。

## 为什么叫「被改动」不叫「判错」

字段被改**不等于**我判错了：可能是需求变了、也可能是他自己上次说错。
所以台账叫 `corrections`、屏上说「你改过我 3 次」、比率将来叫「改动率」。
系统只报它知道的那一半（「这个字段被人改过」），不替人下「这是判错」的结论。

## 三类信号，分开记

- ``memory_edit``：记忆正文被改，**计入**改动数。
- ``memory_delete``：记一条被删掉，**单列**（「另删掉 N 条」），不并进改动数 ——
  删里有一半是收拾，并进去会让「整理得勤」看着像「错得多」。
- ``field_edit``：事务字段（到期时间 / 跟进时间）被改，**计入**改动数。

合并、确认、办完、弃掉、排期顺延**都不算**：那是整理与决定，不是纠错。

## 三条硬边界

1. **去抖**：同一个 `target_id + field` 在 ``CORRECTION_DEBOUNCE_MINUTES`` 内
   只记一条，后续改动只把 ``new_value`` 往前推（``old_value`` 仍是最初那句，
   否则「原来记的是什么」会被自己的中间稿覆盖）。没有去抖的计数，量的是手速。
2. **永不抛**：它挂在写入路径上，一笔账记不上不该让「改这条记忆」失败。
   写失败就是没记上（数会偏小），比一个改不动的记忆好。
3. **读不出来就抛**：:meth:`CorrectionLedger.counts` 不吞异常、不返回 0 ——
   ``0`` 是「干净」，读坏是「不知道」，这两件事在屏上是两句话。
"""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import datetime, timedelta

from ..domain import new_id
from .clock import Clock
import logging

log = logging.getLogger(__name__)

__all__ = [
    "CORRECTION_DAYS",
    "CORRECTION_DEBOUNCE_MINUTES",
    "FIELD_EDIT",
    "MEMORY_DELETE",
    "MEMORY_EDIT",
    "Correction",
    "CorrectionLedger",
]

#: 自评里「近几天你改过我几次」的窗口。7 天与闭环率同口径：
#: 更短会被一个周末清空，更长则「这周」这种问法对不上。
CORRECTION_DAYS = 7

#: 去抖窗口（分钟）。人一边看一边改，十分钟内三次改动是**一次**改动。
CORRECTION_DEBOUNCE_MINUTES = 10

#: 记忆正文被改（计入）。
MEMORY_EDIT = "memory_edit"
#: 记忆被删（**单列**，不并进改动数）。
MEMORY_DELETE = "memory_delete"
#: 事务字段被改（计入；只记人改，系统改不记 —— 见 TaskService 的 ``by_system``）。
FIELD_EDIT = "field_edit"

#: 计入「改过几次」的那几类。``MEMORY_DELETE`` 刻意不在里面。
_COUNTED = (MEMORY_EDIT, FIELD_EDIT)


@dataclasses.dataclass(frozen=True, slots=True)
class Correction:
    """一笔改动。``old_value`` 是全文 —— 只存 diff 没法回答「当初记的是什么」。"""

    id: str
    kind: str
    target: str
    target_id: str
    field: str
    old_value: str
    new_value: str
    at: datetime
    via: str


class CorrectionLedger:
    """append-only 的改动台账。**只追加**：改一笔账就是篡改历史。"""

    def __init__(self, conn: sqlite3.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    # -- 写 ------------------------------------------------------------------ #
    def record(
        self,
        kind: str,
        *,
        target: str,
        target_id: str,
        field: str = "",
        old_value: str = "",
        new_value: str = "",
        via: str = "repl",
    ) -> None:
        """记一笔，带 ``CORRECTION_DEBOUNCE_MINUTES`` 去抖。**永不抛**。"""
        try:
            now = self._clock.now()
            since = (
                now - timedelta(minutes=CORRECTION_DEBOUNCE_MINUTES)
            ).isoformat()
            row = self._conn.execute(
                "SELECT id FROM corrections"
                " WHERE kind=? AND target_id=? AND field=? AND at>=?"
                " ORDER BY at DESC LIMIT 1",
                (kind, target_id, field, since),
            ).fetchone()
            if row is not None:
                # 窗口里已有这一笔：只把「改成了什么」与时刻往前推，不新增行。
                self._conn.execute(
                    "UPDATE corrections SET new_value=?, at=? WHERE id=?",
                    (new_value, now.isoformat(), row[0]),
                )
            else:
                self._conn.execute(
                    "INSERT INTO corrections"
                    " (id, kind, target, target_id, field, old_value,"
                    "  new_value, at, via)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id(),
                        kind,
                        target,
                        target_id,
                        field,
                        old_value,
                        new_value,
                        now.isoformat(),
                        via,
                    ),
                )
            self._conn.commit()
        except Exception as exc:            # noqa: BLE001 —— 见模块文档：永不抛
            log.warning("【record】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            return

    # -- 读 ------------------------------------------------------------------ #
    def counts(self, days: int = CORRECTION_DAYS) -> tuple[int, int]:
        """近 ``days`` 天：（被改动次数，删掉条数）。读不出来**抛**。

        两个数分开返回，因为它们的意义相反：改了是「记岔了／听岔了」，
        删了有一半是「收拾完了」。屏上「另删掉 N 条」正是这个区分。
        """
        since = (self._clock.now() - timedelta(days=days)).isoformat()
        rows = self._conn.execute(
            "SELECT kind, COUNT(*) FROM corrections WHERE at>=? GROUP BY kind",
            (since,),
        ).fetchall()
        counts = {row[0]: row[1] for row in rows}
        edited = sum(counts.get(kind, 0) for kind in _COUNTED)
        return edited, counts.get(MEMORY_DELETE, 0)

    def by_kind(self, days: int = CORRECTION_DAYS) -> dict[str, int]:
        """近 ``days`` 天**按类别**分：``{kind: 条数}``（V1.313）。读不出来**抛**。

        改动率要按来源分开算（记忆的基数与事务的基数差一个量级，混成一个
        分母会让比率没有意义 —— 见《判错信号与误记率设计》§四），所以这里
        不做 ``counts()`` 那种「合计」，原样把类别交出去。
        """
        since = (self._clock.now() - timedelta(days=days)).isoformat()
        rows = self._conn.execute(
            "SELECT kind, COUNT(*) FROM corrections WHERE at>=? GROUP BY kind",
            (since,),
        ).fetchall()
        return {row[0]: int(row[1]) for row in rows}

    def recent(self, days: int = CORRECTION_DAYS) -> list[Correction]:
        """近 ``days`` 天逐笔，新的在前。屏上不直接用，排查与将来回看时用。"""
        since = (self._clock.now() - timedelta(days=days)).isoformat()
        rows = self._conn.execute(
            "SELECT id, kind, target, target_id, field, old_value, new_value,"
            " at, via FROM corrections WHERE at>=? ORDER BY at DESC",
            (since,),
        ).fetchall()
        return [
            Correction(
                id=r[0],
                kind=r[1],
                target=r[2],
                target_id=r[3],
                field=r[4],
                old_value=r[5],
                new_value=r[6],
                at=datetime.fromisoformat(r[7]),
                via=r[8],
            )
            for r in rows
        ]