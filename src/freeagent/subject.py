"""对象（服务对象 / principal）作用域 —— **换人换库，底盘不动**。

## 为什么需要这一层

《秘书成长演进路线》3.4 把助手的资产分成两条线::

    底盘（跨对象复用）：方法、规矩、技能、红线、prompt 骨架 —— 换谁都一样
    画像（绑当前对象）：偏好、关系网、目标承诺、历史账本、脉络角色 —— 换人重学

现在的实现是**单人单老板单库**：所有东西都躺在同一个 ``agent.db`` 里，
一旦要服务第二个人，旧总裁的画像、承诺、历史账本会直接进新对象视野 ——
那不是「不太合适」，是把别人私下交代的事念给另一个人听。

## 做法：隔离在**库**这一层，不在每一行加列

给每张表加 ``subject`` 列也能隔离，但要改 schema、改所有查询、还要保证
「没有一处漏加 WHERE」—— 漏一处的后果是静默串数据，而这种漏是最难在
测试里找全的。分库没有这个问题：**跨对象读不到，是因为那根本不在这份库里**。
顺带三件事也免费了：重置 = 换一个空库（现有 reset 直接可用）、备份 /
删档是文件操作、单个对象库坏了不牵连别的对象。

代价如实记：跨对象的统计要分别打开各自的库（目前也不需要）；再就是
**路径必须是安全的一段**（对象名会变成目录名），见 :func:`normalize`。

## 默认对象沿用老路径（这条是硬约束）

``STEWARD_SUBJECT`` 没设 = ``default`` = 仍然是 ``<home>/agent.db``。
升级不能搬家：老用户的库、配置、密钥都还在原地，行为一模一样；
只有显式切到别的对象时，才会走进 ``<home>/subjects/<id>/``。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
import logging

log = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_SUBJECT",
    "SUBJECT_ENV",
    "SUBJECTS_DIR",
    "archive_path",
    "current",
    "db_path",
    "list_subjects",
    "normalize",
]

#: 没设 ``STEWARD_SUBJECT`` 时的对象。**沿用老路径**，见模块文档。
DEFAULT_SUBJECT = "default"

#: 切对象的那个环境变量。
SUBJECT_ENV = "STEWARD_SUBJECT"

#: 非默认对象的数据放在这个子目录下（每个对象一格）。
SUBJECTS_DIR = "subjects"

#: 归档目录（reset / 换人时旧库挪到这里，不删）。
ARCHIVE_DIR = "archive"

#: 对象名要当**目录名**用，所以限死形状：小写字母数字开头，其后可带 ``_`` / ``-``。
#: 长度上限 32 不是为了美观 —— 拼进路径后还要给 ``subjects/`` 和 ``archive/``
#: 留余量，Windows 的路径长度限制没必要在这上面冒险。
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize(raw: str | None) -> str:
    """把 ``STEWARD_SUBJECT`` 的原始值收成一个安全的对象名。

    空白 = :data:`DEFAULT_SUBJECT`（和 ``STEWARD_HOME`` 同一条口径：空值当没设）。
    **大小写先统一成小写再校验**：``Boss`` 与 ``boss`` 被当成两个对象的话，
    用户会得到「两份互不可见的画像」这种最难自查的故障。
    其余不合法形状直接抛 ``ValueError`` —— 这个名字会变成目录名，
    ``..`` / ``/`` / 盘符这类东西放进去就是写到库外面去，不能默默改写。
    """
    text = (raw or "").strip().lower()
    if not text:
        return DEFAULT_SUBJECT
    if not _NAME_RE.match(text):
        raise ValueError(
            f"对象名只能是小写字母 / 数字 / 下划线 / 连字符（首字符须为字母或数字、"
            f"不超过 32 个字符），收到 {raw!r}"
        )
    return text


def current() -> str:
    """当前对象。读 ``STEWARD_SUBJECT``，没设或为空即 :data:`DEFAULT_SUBJECT`。"""
    return normalize(os.environ.get(SUBJECT_ENV))


def db_path(home: str | Path, subject: str | None = None) -> Path:
    """某个对象在这个状态目录下的库路径。**不建目录**。

    默认对象仍然是 ``<home>/agent.db``（老路径不搬）；
    其余对象是 ``<home>/subjects/<id>/agent.db``。
    """
    name = normalize(subject) if subject is not None else current()
    base = Path(home)
    if name == DEFAULT_SUBJECT:
        return base / "agent.db"
    return base / SUBJECTS_DIR / name / "agent.db"


def list_subjects(home: str | Path) -> tuple[str, ...]:
    """这个状态目录下**已经有库**的对象，默认对象在前。

    判据是「目录里有 ``agent.db``」，不是「目录存在」—— 与
    :func:`freeagent.paths.state_dir` 沿不沿用旧目录用的是同一条道理：
    空目录不算「已经在用」，否则刚 ``mkdir`` 出来的一格会被误报成一个对象。
    """
    base = Path(home)
    found: list[str] = []
    if (base / "agent.db").exists():
        found.append(DEFAULT_SUBJECT)
    sub = base / SUBJECTS_DIR
    try:
        entries = sorted(p for p in sub.iterdir() if p.is_dir())
    except OSError as exc:
        log.warning("【list_subjects】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        entries = []
    for path in entries:
        name = path.name
        try:
            name = normalize(name)
        except ValueError as exc:
            log.warning("【list_subjects】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            continue  # 不是我们建的目录，跳过而不是报错
        if (path / "agent.db").exists():
            found.append(name)
    return tuple(found)


def archive_path(home: str | Path, subject: str | None, stamp: str) -> Path:
    """旧库的归档目标：``<home>/archive/<对象>-<时间戳>.db``。

    **归档而不是删除**：重置是「不再让新对象看见」，不是「把旧账烧掉」——
    万一用户想回头看，文件还在。``stamp`` 由调用方给（通常是
    ``YYYYmmdd-HHMMSS``），这里不自己读钟：路径解析保持纯粹、可测。
    """
    name = normalize(subject) if subject is not None else current()
    safe_stamp = re.sub(r"[^0-9A-Za-z_-]", "", stamp or "") or "backup"
    return Path(home) / ARCHIVE_DIR / f"{name}-{safe_stamp}.db"