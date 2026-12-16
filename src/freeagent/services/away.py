"""哪天不在：出差 / 请假 / 整天在外（V1.421）。

## 为什么这不该是一条待办

「下周三我在上海出差」此前被记成一条叫「在上海出差」的事务，还归进了
脉络。症状有三层，一层比一层难发现：

1. 那天本来是空的，屏上却有一件事；
2. 问他「下周三有空吗」，这件被当成 occupier 报成「排着 1 件」——
   **同一句话被读成两个矛盾的事实**；
3. 到了那天，这件「待办」开始算逾期、算拖件 —— 而他从来没打算「办完
   出差」这件事。

老板说这句话的意思是「那天别给我排事」。那是**日子的属性**，不是某件
事的属性，所以要单独一张表（``away_days``，v57）。

## 只存一天 + 一句人话

不带时段、不带半天、不带「从几点到几点」：现在没有任何一问需要它，
先存着的列将来语义八成会变（本仓在 v41 上吃过一次这种账）。
一天一行、主键是日期，覆写即改口（「下周三不出差了」→ 删掉那行）。

## 认得出与认不出

认不出的说法**不猜**：这句话里只要有日子、有「不在」的意思，就记成
不可用；两者缺一个就不是这件事，原路交给记事 / 查询 / 澄清。
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable, Sequence


@dataclass(frozen=True, slots=True)
class Away:
    """一天不在。``note`` 是人话（「上海出差」「请假」）。"""

    day: date
    note: str


class AwayRepo:
    """``away_days`` 的读写。一天一行，覆写即改口。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def mark(self, day: date, note: str, *, now: datetime) -> Away:
        self._conn.execute(
            "INSERT INTO away_days (day, note, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(day) DO UPDATE SET note = excluded.note",
            (day.isoformat(), note, now.isoformat()),
        )
        self._conn.commit()
        return Away(day=day, note=note)

    def clear(self, day: date) -> bool:
        cur = self._conn.execute(
            "DELETE FROM away_days WHERE day = ?", (day.isoformat(),)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def on(self, day: date) -> Away | None:
        row = self._conn.execute(
            "SELECT day, note FROM away_days WHERE day = ?", (day.isoformat(),)
        ).fetchone()
        return None if row is None else Away(day=date.fromisoformat(row[0]), note=row[1])

    def between(self, start: date, end: date) -> list[Away]:
        rows = self._conn.execute(
            "SELECT day, note FROM away_days WHERE day >= ? AND day <= ? "
            "ORDER BY day",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        return [Away(day=date.fromisoformat(r[0]), note=r[1]) for r in rows]

    def upcoming(self, *, since: date, limit: int = 10) -> list[Away]:
        rows = self._conn.execute(
            "SELECT day, note FROM away_days WHERE day >= ? ORDER BY day LIMIT ?",
            (since.isoformat(), limit),
        ).fetchall()
        return [Away(day=date.fromisoformat(r[0]), note=r[1]) for r in rows]


class AwayService:
    """「哪天不在」的服务层：认说法在 ``services.away_words``，这里只管落库。"""

    def __init__(self, repo: AwayRepo, clock: object) -> None:
        self._repo = repo
        self._clock = clock

    def mark(self, day: date, note: str) -> Away:
        return self._repo.mark(day, note, now=self._clock.now())

    def clear(self, day: date) -> bool:
        return self._repo.clear(day)

    def on(self, day: date) -> Away | None:
        return self._repo.on(day)

    def upcoming(self, limit: int = 10) -> list[Away]:
        return self._repo.upcoming(since=self._clock.today(), limit=limit)

    def between(self, start: date, end: date) -> list[Away]:
        return self._repo.between(start, end)


# ── 认说法（纯规则，无库）───────────────────────────────────────────── #

#: 「我不在」的几种说法。**必须是整天**的意思：「周三下午我在开会」是排期，
#: 不是不在 —— 那种说法交给记事（它本来就能排时段）。
_AWAY_PHRASES = (
    "出差",
    "不在",
    "请假",
    "休假",
    "在外面",
    "出门在外",
    "不在公司",
    "不上班",
    "休息",
)

#: 「哪天」的那半截：只认日子词开头（日子由 ``cli.parse.parse_date_expr`` 解）。
_DAY_LEAD_RE = re.compile(
    r"^(?:今天|明天|后天|大后天|本周|这周|下周|周[一二三四五六日天]|星期[一二三四五六日天]"
    r"|礼拜[一二三四五六日天]|\d{1,2}\s*月\s*\d{1,2}\s*[日号])"
)

#: 句子里这些词一出现就不是「报不在」：「吗/呢/？」是问，「安排/排」是让我做事。
_NOT_AWAY_WORDS = ("吗", "呢", "？", "?", "安排", "排", "提醒", "几点", "多少")


#: 「撤掉不在」：「不」必须紧挨着说法（「下周三不出差了」「周五不请假了」）。
#: 认这一条的价值不是整洁，而是**改口**：没有它，「不出差」会被读成又一次
#: 出差，那几天从此再也排不进事，而回执还写着「记下了」。
_CLEAR_AWAY_RE = re.compile(
    r"^(?:今天|明天|后天|大后天"
    r"|(?:本|这|下)?(?:周|星期|礼拜)[一二三四五六日天]"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号])"
    r"\s*我?\s*不(?:再)?(?P<what>出差|请假|休假|在外面|休息)(?:了|啦)?$"
)


def parse_away_clear(text: str, today: date) -> tuple[date, str] | None:
    """「下周三不出差了」—— 撤掉那天的不在。不是这句话就返回 ``None``。"""
    raw = (text or "").strip().rstrip("。.!！…")
    match = _CLEAR_AWAY_RE.match(raw)
    if match is None:
        return None
    from ..cli.parse import parse_date_expr

    day = parse_date_expr(raw, today)
    if day is None:
        return None
    return day, match.group("what")


def parse_away(text: str, today: date) -> tuple[date, str] | None:
    """这句话是不是「哪天我不在」？是就返回 ``(那天, 人话)``。

    三条闸：①句子里有「不在」类说法；②开头就有日子词；③不是问句、也
    不是让我去排事。缺一条返回 ``None``，原路交给别的路。

    人话那格**刻意保留原话**（去掉日子与「我」）：老板说「上海出差」，
    屏上就写「上海出差」；我不替他改写成「差旅」。
    """
    raw = (text or "").strip().rstrip("。.!！…")
    if not raw:
        return None
    if any(word in raw for word in _NOT_AWAY_WORDS):
        return None
    if not _DAY_LEAD_RE.match(raw):
        return None
    hit = next((p for p in _AWAY_PHRASES if p in raw), None)
    if hit is None:
        return None
    # 「不出差」不是「出差」：撤掉那一条走路 ``parse_away_clear``，
    # 这里认了就变成「又出一次差」。
    if "不" + hit in raw:
        return None
    from ..cli.parse import parse_date_expr

    day = parse_date_expr(raw, today)
    if day is None:
        return None
    note = _note_of(raw, hit)
    return day, note


def _note_of(raw: str, hit: str) -> str:
    """从原话里摘下「在哪 / 干什么」，摘不出就用那个说法本身。"""
    # 先摘「下周/本周 + 周X」这整块，再摘剩下的单独日子词 —— 反过来做，
# 「下周」先被吃掉，剩下的「三」就再也认不出是星期几了（真机第一版：
# 「下周三我在上海出差」记成「三在上海出差」）。
    raw = _RANGE_RE.sub(" ", raw) if _RANGE_RE.match(raw) else raw
    raw = re.sub(r"(?:下|本|这|上)?(?:周|星期|礼拜)[一二三四五六日天]", " ", raw)
    raw = re.sub(r"(?:下|本|这|上)?(?:周|星期|礼拜)", " ", raw)
    for lead in ("我", "今天", "明天", "后天", "大后天"):
        raw = raw.replace(lead, " ")
    raw = re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]", " ", raw)
    raw = re.sub(r"^(?:在|去|到)\s*", "", raw.strip())
    cleaned = re.sub(r"\s+", "", raw)
    return cleaned or hit


# ── 一段日子（V1.424）────────────────────────────────────────────── #

#: 一段日子的写法：「下周三到周五」「12月23日至25日」「周三-周四」。
#: 两头都是**日子词**，不是「三天」这种时长 —— 时长由两头之差算出来，
#: 省得再解一套「三天」的语序（「去三天」「三天都在外面」说法太多）。
_RANGE_RE = re.compile(
    r"^(?P<a>今天|明天|后天|大后天"
    r"|(?:下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号])"
    r"\s*(?:到|至|-|~|—|–)\s*"
    r"(?P<b>今天|明天|后天|大后天"
    r"|(?:下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号])"
)

#: 一段日子最多认到 31 天：再长几乎一定是「到月底」这类没解干净的说法，
#: 把它记成一个月的不在，比不认更糟。
_MAX_SPAN_DAYS = 31


def _span_days(match: re.Match[str], today: date) -> list[date] | None:
    """把「A 到 B」解成日子列表。解不出或长得离谱就返回 ``None``。"""
    from ..cli.parse import parse_date_expr

    start = parse_date_expr(match.group("a"), today)
    if start is None:
        return None
    tail = match.group("b")
    # 第二头**以第一头为基准**解：「下周三到周五」的「周五」是下周五，
    # 不是本周五 —— 拿今天当基准会让这段时间倒着走，还不报错。
    end = parse_date_expr(tail, start)
    if end is None or end < start:
        return None
    # 光秃秃的星期词（「周五」）没有自带「下周」这种方向：解出来落在下一周
    # 说明他说反了（「下周五到周三」）。带前缀的（「下周一到周五」）按他
    # 说的算，跨周是有意的。
    bare = re.fullmatch(r"(?:周|星期|礼拜)([一二三四五六日天])", tail)
    if bare is not None and end != start and end.weekday() < start.weekday():
        return None
    days = (end - start).days + 1
    if days > _MAX_SPAN_DAYS:
        return None
    return [start + timedelta(days=offset) for offset in range(days)]


def parse_away_span(text: str, today: date) -> tuple[list[date], str] | None:
    """「下周三到周五我在北京出差」= 那几天都不在（V1.424）。

    单日那半截仍走 :func:`parse_away`，这里只在有「A 到 B」时多解一层；
    两头的闸与单日完全相同（有「不在」类说法 / 不是问句 / 不是让我排事）。
    老板说「去三天」是一种时长，说「周三到周五」是两个日子 —— 这一版只
    认后者：时长要靠语序再编一套规则，而它现在没有一句话需要。
    """
    raw = (text or "").strip().rstrip("。.!！…")
    if not raw:
        return None
    if any(word in raw for word in _NOT_AWAY_WORDS):
        return None
    match = _RANGE_RE.match(raw)
    if match is None:
        return None
    hit = next((p for p in _AWAY_PHRASES if p in raw), None)
    if hit is None or "不" + hit in raw:
        return None
    days = _span_days(match, today)
    if days is None:
        return None
    return days, _note_of(raw, hit)


def parse_away_clear_span(text: str, today: date) -> tuple[list[date], str] | None:
    """「下周三到周五不出差了」—— 撤掉那一段（V1.424）。

    与单日改口同一把尺子：``不`` 必须紧挨着说法，否则「不出差」会被读成
    又出一次差，那几天从此再也排不进事。
    """
    raw = (text or "").strip().rstrip("。.!！…")
    if not raw:
        return None
    match = _RANGE_RE.match(raw)
    if match is None:
        return None
    rest = raw[match.end():].lstrip()
    rest = re.sub(r"^我\s*", "", rest)
    clear = re.match(r"^不(?:再)?(?P<what>出差|请假|休假|在外面|休息)(?:了|啦)?$", rest)
    if clear is None:
        return None
    days = _span_days(match, today)
    if days is None:
        return None
    return days, clear.group("what")