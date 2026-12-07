"""学习单元的读写端点（P1 / V1.203）。

**规则全在服务层**（``services/learning.py``）：允许哪些 kind、什么情况下
不许记 ``pass``、``due_at`` 怎么算，一处也不在这里重写（12.1.1 一份能力
一份实现）。这里只做两件事：清洗参数、把行投影成人读的形状。

## 为什么读侧一次回两段

``items``（最近的那些）与 ``due``（到期待测）是**两个不同的问题**：
前者回答「我学过什么」，后者回答「现在该测什么」。合成一段就要在前端
按 ``due_at`` 再过滤一遍 —— 那就有了第二份到期口径。
"""

from __future__ import annotations

from ..app import App
from ..domain import FreeAgentError

__all__ = ["learning_page", "learning_probe", "review_item"]

#: 一次最多回多少行。与 ``LearningItemRepo.list_all`` 的默认值同源。
_PAGE = 200


def _row(row: dict[str, object]) -> dict[str, object]:
    """投影成前端直接可用的形状：字段名保持列名，不翻译、不改写。"""
    return {
        "id": row.get("id"),
        "kind": row.get("kind"),
        "ref": row.get("ref"),
        "evidence": row.get("evidence"),
        "subject": row.get("subject"),
        "stage": row.get("stage"),
        "due_at": row.get("due_at"),
        "passes": row.get("passes"),
        "lapses": row.get("lapses"),
        "mature": row.get("mature"),
        "last_result": row.get("last_result"),
        "last_seen_at": row.get("last_seen_at"),
    }


def learning_page(app: App, query: dict) -> dict:
    """``GET /api/learning``：最近的学习单元 + 到期清单。**只读。**"""
    try:
        limit = int((query.get("limit") or [_PAGE])[0])
    except (TypeError, ValueError):
        raise FreeAgentError("limit 必须是整数") from None
    limit = max(1, min(limit, _PAGE))
    return {
        "items": [_row(r) for r in app.learning.all(limit=limit)],
        "due": [_row(r) for r in app.learning.due(limit=limit)],
        # 前端画「这条为什么不能记 pass」时要用：口径在服务层，这里只转发。
        "kinds": sorted(["dispatch", "fact"]),
        "results": ["pass", "fail", "unjudged"],
    }


def learning_probe(app: App, query: dict) -> dict:
    """``GET /api/learning/probe``：出一条该测的（M1-b 抽认卡）。

    **只回一条**，按 ``due_at`` 最早的来（``due()`` 已排好序）。为什么不在
    这里挑「最重要的」：挑就要权重，权重就要人给分 —— 那正是这套设计拒绝的
    自评入口。时间到了就是该测了，先来后到，规则窄到不会错。

    没有到期时回 ``{"item": null}`` 而不是 404：这不是错误，是常态。
    """
    rows = app.learning.due(limit=1)
    return {"item": _row(rows[0]) if rows else None}


def review_item(app: App, item_id: str, payload: dict) -> dict:
    """``POST /api/learning/<id>/review``：记一次抽测结果。

    请求体 ``{"result": "pass" | "fail" | "unjudged"}``。非法值由服务层拒
    （这里不必先判一遍 —— 判两遍就有两条不同的错误文案）。
    """
    raw = payload.get("result")
    if not isinstance(raw, str) or not raw.strip():
        raise FreeAgentError("缺少 result（pass / fail / unjudged）")
    with app.lock:
        row = app.learning.review(item_id, raw.strip().lower())
    return {"item": _row(row)}
