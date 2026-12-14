"""记完一件事，回执怎么说。

**为什么单独成文件（V1.338）**：同一句话在飞书里回的和在 Web 里回的不是一段
文字 —— Web 走 :meth:`ChatService._record`，飞书走 :meth:`Repl._create`，两份
实现各自拼句子。V1.335–337 把 Web 那份改成了人话，飞书那边仍在念：

    已记下：周五前把合同发给张总
      形状 动作｜状态 待办｜角色 工作
      已排到 2026-12-18
      提到 张总，可挂关系账（/contact 张总）
      id=21a533f2729d4a9c8e9fddb9dad1729b

「形状」「id=」「/contact」这三样，用户一样也用不上；日期还是库里格式。
**两份实现是这件事反复复发的原因**，所以把这一句话收在这一处，两个入口都调它
（终端另有详细块，见 ``Repl._create`` 的注释 —— 终端要 id 去敲命令）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

__all__ = ["receipt_line", "speak_day"]


def speak_day(day: date, today: date) -> str:
    """日期说人话：「今天 / 明天 / 昨天 / 12 月 18 日」。"""
    delta = (day - today).days
    if delta == 0:
        return "今天"
    if delta == 1:
        return "明天"
    if delta == -1:
        return "昨天"
    return f"{day.month} 月 {day.day} 日"


def _scheduled_phrase(day: date, today: date) -> str:
    words = speak_day(day, today)
    # 「排到今天」不加空格，「排到 12 月 18 日」要加 —— 中文里那是两句话。
    return f"排到{words}" if words in ("今天", "明天", "昨天") else f"排到 {words}"


def receipt_line(
    *,
    title: str,
    today: date,
    role_names: str = "",
    waiting_on: Any = None,
    scheduled: date | None = None,
    due: datetime | None = None,
    reminder: datetime | None = None,
) -> str:
    """一句话回执：**先说记成了什么**，再一句人话讲清时间与归属。

    顺序是有讲究的：用户要确认的永远是「它把我那句记成什么了」，所以标题在最前；
    其余（哪个脉络、排到哪天、什么时候提醒）是次要信息，跟在破折号后面。
    """
    clean = (title or "").strip().rstrip("。")
    bits: list[str] = []
    if role_names:
        bits.append(role_names)
    if waiting_on is not None:
        who = getattr(waiting_on, "who_or_what", "") or ""
        bits.append(f"在等 {who}".strip())
    if scheduled is not None:
        bits.append(_scheduled_phrase(scheduled, today))
    else:
        # 必须明说：不说的话用户记完再问「今天该做什么」看不到它，会再记一遍。
        bits.append("还没排期，今天这一屏里不会出现")
    if due is not None:
        bits.append(f"{due:%H:%M} 前截止")
    if reminder is not None:
        bits.append(f"{reminder:%H:%M} 提醒你")
    tail = f" —— {'，'.join(bits)}。" if bits else "。"
    return f"已记下：{clean}{tail}"