# -*- coding: utf-8 -*-
"""「总结一下这周」要的是一段话，不是又一张清单（V1.378）。

探针实测：这句被周视图答成「这周有三件，先办今天上午十点看日报」——
内容全对，答的是「接下来做什么」。用户问的是「这周过得怎么样」：做成了
什么、还卡在哪。**问总结答排序**，与 V1.375 那两条同属「答错题」。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from freeagent.app import App, build_app
from freeagent.services.clock import FrozenClock

#: 2026-12-15 是周二，本周 = 12-14（周一）~ 12-20（周日）。
NOW = datetime(2026, 12, 15, 16, 30)


def _build(db: Path) -> App:
    return build_app(db, clock=FrozenClock(NOW))


def _role(app: App) -> str:
    roles = app.roles.list_roles()
    return roles[0].id if roles else app.roles.create("工作", note="").id


def _task(app: App, title: str, day: date | None = None):
    task = app.tasks.create(title, [_role(app)])
    if day is not None:
        app.tasks.schedule(task.id, day)
    return task


def test_review_counts_what_got_done(tmp_path: Path) -> None:
    app = _build(tmp_path / "a.db")
    done = _task(app, "把报价单发给张总", date(2026, 12, 18))
    app.tasks.complete(done.id)
    _task(app, "给张总打电话聊合同", date(2026, 12, 16))

    text = app.chat.respond("总结一下这周").text

    assert "做完 1 件" in text
    assert "把报价单发给张总" in text


def test_review_says_what_is_still_hanging(tmp_path: Path) -> None:
    """悬着的、没排日子的都要说出来 —— 那是「这周过得怎么样」的一半。"""
    app = _build(tmp_path / "b.db")
    _task(app, "约李总吃饭")  # 没排日子
    _task(app, "看日报", date(2026, 12, 15))

    text = app.chat.respond("总结一下这周").text

    assert "没排日子" in text
    assert "约李总吃饭" in text


def test_review_does_not_become_a_todo_list(tmp_path: Path) -> None:
    """问总结回答排序就是答错题：这条钉住「不写成清单」。"""
    app = _build(tmp_path / "c.db")
    for title, day in (
        ("看日报", date(2026, 12, 15)),
        ("给张总打电话聊合同", date(2026, 12, 16)),
        ("把报价单发给张总", date(2026, 12, 18)),
    ):
        _task(app, title, day)

    text = app.chat.respond("总结一下这周").text

    assert "\n1. " not in text
    assert "这周小结：" in text


def test_the_weekday_question_reaches_review(tmp_path: Path) -> None:
    """「这周怎么样」里的「怎么样」在进展那张表上，不许被它抢走。"""
    app = _build(tmp_path / "d.db")
    done = _task(app, "把报价单发给张总", date(2026, 12, 18))
    app.tasks.complete(done.id)

    text = app.chat.respond("这周怎么样").text

    assert "你说的是哪一条" not in text
    assert "这周小结：" in text


def test_progress_question_still_works(tmp_path: Path) -> None:
    """别修过头：问某一条的进展仍走进展。"""
    app = _build(tmp_path / "e.db")
    _task(app, "看日报", date(2026, 12, 15))

    text = app.chat.respond("看日报的进展怎么样").text

    assert "这周小结：" not in text


def test_empty_library_does_not_fake_a_summary(tmp_path: Path) -> None:
    app = _build(tmp_path / "f.db")
    _role(app)
    text = app.chat.respond("总结一下这周").text
    assert "什么都没有" in text