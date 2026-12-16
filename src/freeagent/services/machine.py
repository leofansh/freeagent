"""它从你的电脑看到的事实（V1.196）：只读、可核、缺就显示缺。

## 为什么有这一节

起因是看待 Today AI 的「主动了解使用者」：它的说服力**不在散文**，在那几条
说出来能去磁盘上核对的事实 —— 工作区路径、最近改动、备份连续几天、库多大。
它顺手写的那句「桌面上还摊着白天没收拾完的东西」是推断，和事实写得一样笃定，
读者分不出哪句核过 —— 那正是我们不要的那一半（lens L7：标注说证据不说结论）。

## 四条纪律

1. **只读**：不写库、不建文件、不看文件内容（只看路径 / 大小 / 时间 / 条数）。
2. **可核**：每条事实带出处（哪个目录、哪个文件），界面上跟着一行「来自」。
3. **有界**：扫描有条目 / 深度 / 天数上限。扫到上限就如实说「只是下限」——
   不假装扫全了（与 ``harness.MEMORY_LIST_LIMIT`` 的「至少这么多」同一条道理）。
4. **缺就是缺**：读不出来写原因，不写 0、不写形容词。0 是可信的 0（今天真没
   改动），读不到是另一件事。

## 范围清单为什么必须跟事实一起摆

主动读别人的电脑而不给「读了哪儿」的单子，就是隐私黑箱 —— Today AI 界面上
恰恰没有这张单子（V1.196 的对照结论）。所以这一节的 ``roots`` 是**边界说明**，
不是装饰：它先说读了哪几个目录，下面的事实才成立。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from ..app import App
from ..paths import state_dir
from .reset import DAILY_TAG, db_path_of
import logging

log = logging.getLogger(__name__)

__all__ = [
    "MachineView", "RootFact", "RecentFact", "BackupFact", "DbFact", "collect",
    "RECENT_DAYS", "SCAN_MAX_ENTRIES", "SCAN_MAX_DEPTH", "SKIP_DIRS",
]

#: 「最近」几天的改动。7 天是「这一周你在动什么」的直觉刻度：再短看不出节奏，
#: 再长一条清单就长到没人读。
RECENT_DAYS = 7
#: 一次扫描最多看多少个条目。仓库目录动辄几万文件，为了一个计数把磁盘扫一遍
#: 既慢又是在替人做没必要的事 —— 超了就报「至少」。
SCAN_MAX_ENTRIES = 4000
#: 往下看几层。5 层覆盖 ``src/app/package/module/`` 这类布局（Python 仓的
#: 源码到文件正是这个深度）；再往下多是生成物或第三方拷贝，数进来只会把
#: 「你在动什么」淹掉。**这一条容易被当成噪点上限，走查时踩过一次**：原来定 3 层，
#: 一个 277 个条目的仓库被判成「扫到上限」，界面上读起来像「扫了上万文件才停」。
SCAN_MAX_DEPTH = 5
#: 不进的目录。**这些不是内容**：依赖、缓存、构建产物，进去数出来的数字
#: 说的是「装了什么东西」，不是「你在改什么」。
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv",
    ".venv_browser", ".venv_build", "dist", "build", ".next", "target",
    "vendor", ".idea", ".pytest_cache", ".mypy_cache", ".ruff_cache",
})


@dataclass(frozen=True, slots=True)
class RootFact:
    """「读了哪些目录」里的一项。``exists=False`` 是档案里的路径已经不在了。"""

    path: str
    kind: str
    exists: bool


@dataclass(frozen=True, slots=True)
class RecentFact:
    """一个工作区最近 N 天的改动。``files=None`` = 读不到（不是 0）。"""

    directory: str
    days: int
    files: int | None
    scanned: int
    truncated: bool
    note: str = ""


@dataclass(frozen=True, slots=True)
class BackupFact:
    """日备份：份数、连续天数、最后一份。**连续天数以今天为终点**。"""

    directory: str
    count: int
    streak: int
    latest_day: str
    latest_at: str
    covered_today: bool
    note: str = ""


@dataclass(frozen=True, slots=True)
class DbFact:
    """库文件本身的文件事实（不看内容）。"""

    path: str
    size: int | None
    updated_at: str
    note: str = ""


@dataclass
class MachineView:
    #: 它读了哪些目录。**必须最先给**（见模块说明）。
    roots: list[RootFact] = field(default_factory=list)
    recent: list[RecentFact] = field(default_factory=list)
    backups: BackupFact | None = None
    db: DbFact | None = None
    days: int = RECENT_DAYS


def _roots(app: App, notes: list[str]) -> list[RootFact]:
    """工作区目录（按档案）+ 数据目录。去重按 ``normcase``（Windows 大小写不敏感）。

    只列**目录**，不列文件：这一行的用途是让人一眼看见「它在这个盘上能看到多宽」。
    """
    out: list[RootFact] = []
    seen: set[str] = set()

    def add(path: str, kind: str) -> None:
        path = (path or "").strip()
        if not path:
            return
        key = os.path.normcase(path)
        if key in seen:
            return
        seen.add(key)
        try:
            exists = pathlib.Path(path).exists()
        except OSError as exc:
            log.warning("【_roots】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            exists = False
        out.append(RootFact(path=path, kind=kind, exists=exists))

    repo = getattr(app, "project_repo", None)
    if repo is None:
        notes.append("工作区目录读不出来：这套装配里没有项目仓储")
    else:
        try:
            for row in repo.list_all():
                add(str(row.get("directory") or ""), "工作区")
        except Exception as exc:  # noqa: BLE001 - 一块失败不该拖垮整页
            log.warning("【_roots】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            notes.append(f"工作区目录读不出来：{exc}")
    try:
        add(str(state_dir(getattr(getattr(app, "config", None), "home", None))),
            "数据目录")
    except Exception as exc:  # noqa: BLE001
        log.warning("【_roots】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        notes.append(f"数据目录读不出来：{exc}")
    return out


def _recent_in(directory: str, *, days: int, now: float) -> RecentFact:
    """数这个目录里最近 ``days`` 天改过的**文件条数**（有界扫描，见模块常量）。"""
    cutoff = now - days * 86400
    base = pathlib.Path(directory)
    try:
        if not base.exists():
            return RecentFact(directory=directory, days=days, files=None,
                              scanned=0, truncated=False,
                              note="目录不在（档案里记的路径已经没有了）")
    except OSError as exc:
        return RecentFact(directory=directory, days=days, files=None,
                          scanned=0, truncated=False, note=f"读不出来：{exc}")
    files = 0
    scanned = 0
    entry_cut = False
    depth_cut = False
    unreadable = 0
    stack: list[tuple[pathlib.Path, int]] = [(base, 0)]
    while stack:
        here, depth = stack.pop()
        try:
            with os.scandir(here) as it:
                entries = list(it)
        except OSError as exc:
            log.warning("【_recent_in】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            unreadable += 1
            continue
        for entry in entries:
            scanned += 1
            if scanned >= SCAN_MAX_ENTRIES:
                entry_cut = True
                break
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in SKIP_DIRS:
                        continue
                    if depth + 1 > SCAN_MAX_DEPTH:
                        # 层数到头：下面还有东西没数，数字只能当下限。
                        depth_cut = True
                        continue
                    stack.append((pathlib.Path(entry.path), depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    if entry.stat().st_mtime >= cutoff:
                        files += 1
            except OSError as exc:
                log.warning("【_recent_in】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                unreadable += 1
        if entry_cut:
            break
    # note 只说**为什么没数完**，「至少」由界面按 truncated 写一次 ——
    # 两边都写就成了同一句话在界面上出现两遍（V1.143 的 harnessRuleLine 同款）。
    reasons: list[str] = []
    cut = entry_cut or depth_cut
    if entry_cut:
        reasons.append(f"条目到 {SCAN_MAX_ENTRIES} 就停")
    if depth_cut:
        reasons.append(f"只看了 {SCAN_MAX_DEPTH} 层")
    if unreadable:
        reasons.append(f"有 {unreadable} 处读不进去")
    truncated = cut or unreadable > 0
    return RecentFact(directory=directory, days=days, files=files,
                      scanned=scanned, truncated=truncated,
                      note="；".join(reasons))


_BACKUP_RE = re.compile(r"^.+\.(?P<tag>" + re.escape(DAILY_TAG) +
                        r")-(?P<day>\d{8})-(?P<time>\d{6})$")


def _backups(app: App, notes: list[str], *, today: date | None = None) -> BackupFact | None:
    """日备份的连续天数。**以今天为终点数** —— 断了就是 0，不虚报一段过去的连胜。

    从**文件名**读日期（``services/reset.daily_backup`` 起名时就为这个用途），
    不读 mtime：复制 / 同步工具会改 mtime，文件名里的戳才是自己写的。

    ``today`` 给测试留的注入口（本仓纪律：时间必须可注入，``reset.daily_backup``
    同一条）；缺省取真实今天。
    """
    try:
        db_path = db_path_of(app.conn)
    except Exception as exc:  # noqa: BLE001
        log.warning("【_backups】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        notes.append(f"库路径问不出来，备份情况读不到：{exc}")
        return None
    days: set[str] = set()
    latest = ""
    latest_at = ""
    count = 0
    try:
        parent = db_path.parent
        for item in parent.iterdir():
            match = _BACKUP_RE.match(item.name)
            if not match or not item.is_file():
                continue
            if not item.name.startswith(db_path.name + "."):
                continue
            count += 1
            day = match.group("day")
            stamp = day + match.group("time")
            days.add(day)
            if stamp >= latest_at:
                latest, latest_at = day, stamp
    except OSError as exc:  # noqa: BLE001
        log.warning("【_backups】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        notes.append(f"备份目录读不出来：{exc}")
        return None
    day_today = today or date.today()
    today = day_today.strftime("%Y%m%d")
    streak = 0
    if today in days:
        cursor = day_today
        while cursor.strftime("%Y%m%d") in days:
            streak += 1
            cursor = date.fromordinal(cursor.toordinal() - 1)
    note = ""
    if not days:
        note = "一份日备份都没有 —— 每天第一笔跑时才备，可能一直没启动过服务"
    elif today not in days:
        note = "今天还没有日备份（服务没跑，或者今天那次失败了）"
    days_iso = f"{latest[:4]}-{latest[4:6]}-{latest[6:]}" if latest else ""
    at_iso = (f"{latest_at[:4]}-{latest_at[4:6]}-{latest_at[6:8]}T"
              f"{latest_at[8:10]}:{latest_at[10:12]}:{latest_at[12:14]}"
              if latest_at else "")
    return BackupFact(directory=str(db_path.parent), count=count, streak=streak,
                      latest_day=days_iso, latest_at=at_iso,
                      covered_today=today in days, note=note)


def _db(app: App, notes: list[str]) -> DbFact | None:
    """库文件的大小与时间。**必须把 ``-wal`` / ``-shm`` 算进来**。

    WAL 模式下，最新的提交先落在 ``agent.db-wal`` 里，``.db`` 本体的 mtime 可以
    几周不动。只看 ``.db`` 会得出「库上次改于 11-04」——真机 8770 上就这么错过：
    那天库天天在用。这不是措辞问题，是读错了文件（同 ``last_daily_backup`` 不读
    mtime 而读文件名的道理：**读哪一处，决定这条事实成不成立**）。
    """
    try:
        db_path = db_path_of(app.conn)
    except Exception as exc:  # noqa: BLE001
        log.warning("【_db】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        notes.append(f"库路径问不出来：{exc}")
        return None
    parts = [db_path] + [db_path.with_name(db_path.name + suffix)
                         for suffix in ("-wal", "-shm")]
    size = 0
    newest: float | None = None
    found = False
    has_wal = False
    for part in parts:
        try:
            stat = part.stat()
        except OSError as exc:
            log.warning("【_db】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            continue
        found = True
        size += stat.st_size
        if part.name.endswith("-wal"):
            has_wal = True
        if newest is None or stat.st_mtime > newest:
            newest = stat.st_mtime
    if not found:
        notes.append(f"库文件读不出来：{db_path} 不在")
        return DbFact(path=str(db_path), size=None, updated_at="",
                      note="库文件不在（用内存库或已搬家）")
    return DbFact(
        path=str(db_path), size=size,
        updated_at=(datetime.fromtimestamp(newest).isoformat(timespec="seconds")
                    if newest is not None else ""),
        note="含 -wal / -shm（最新提交先在 -wal 里落）" if has_wal else "",
    )


def collect(app: App, notes: list[str] | None = None, *,
            now: float | None = None, today: date | None = None) -> MachineView:
    """聚合。每块独立 catch：一块读不出来只让那块空着并写进 ``notes``。

    ``notes`` 与 ``harness`` 共用一份 —— 这一页只有一处「读的时候有几处不顺」，
    两块各报一份会在界面上出现两张几乎一样的清单（12.1.1：一份能力一份实现）。
    ``now`` / ``today`` 给测试留位：时间必须可注入（否则跨零点跑测试会随机红）。
    """
    shared = notes if notes is not None else []
    roots = _roots(app, shared)
    stamp = now if now is not None else datetime.now().timestamp()
    recent: list[RecentFact] = []
    for root in roots:
        if root.kind != "工作区":
            continue
        recent.append(_recent_in(root.path, days=RECENT_DAYS, now=stamp))
    return MachineView(roots=roots, recent=recent,
                       backups=_backups(app, shared, today=today),
                       db=_db(app, shared), days=RECENT_DAYS)


def as_dict(view: MachineView) -> dict[str, Any]:
    """给端点的形状：``dataclasses.asdict`` 直出，不做措辞加工（L5）。"""
    return dataclasses.asdict(view)
