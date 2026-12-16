"""同一件事说两遍，不该变成两条（V1.383）。

守的是什么
----------
探测（``tools/probe_duplicate.py``）跑出来的事实：同一句话连说五遍，
库里就是五行，而回执有时说「记下了」、有时说「已经记下了」—— **两边
都不报错**。第二天「今天有几件」变成两行一模一样的话，得他自己动手删。

老板重复说是常事（没听清、怕漏、手滑），一个秘书不会把同一件事记两遍。

判据收窄的三条（错认的代价比漏认高）：
* 只比**未结束**的 —— 上周做完的同名事，今天再提就该是新的一条；
* **日期必须同** —— 同名不同日是新事；
* 标题去掉空白/标点/尾语气词后**完全相等**，不做模糊匹配。
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.cli.app import Repl
from freeagent.domain import TaskState
from freeagent.services.clock import FrozenClock
from freeagent.services.receipt import already_had_line
from freeagent.services.sorting import EnergyWindows

#: 探针里跑出 5 条的那一句。
SENTENCE = "明天上午十点跟张总碰头聊合同"


def _build(db: Path) -> App:
    app = build_app(db, energy_windows=EnergyWindows())
    app.roles.create("工作项目A", note="销售 周报 客户 合同 预算")
    return app


def _record(app: App, text: str):
    """走**真正的那条落库路**（不再经过模型路由，测试环境没有模型）。"""
    from freeagent.services.capture import capture_task

    roles = app.roles.list_roles()
    return capture_task(
        text,
        kind="action",
        resolve_roles=lambda: [r.id for r in roles],
        tasks=app.tasks,
        clock=app.clock,
        llm=None,
        lock=app.lock,
        title=text,
    )


class TestSameSentenceTwice:
    def test_second_time_does_not_create_another(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "a.db")
        try:
            app.chat.respond(SENTENCE)
            again = app.chat.respond(SENTENCE)
            assert again.kind.name == "RECORDED", again.text
            assert "已经在册上了" in again.text, again.text
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    @pytest.mark.parametrize(
        "second",
        [
            SENTENCE + "啊",
            SENTENCE + "。",
            SENTENCE + "吧",
            "明天上午十点 跟张总碰头聊合同",  # 多一个空格
            "明天上午十点跟张总碰头聊合同！",  # 换个标点
        ],
        ids=["语气词", "句号", "句尾吧", "空格", "感叹号"],
    )
    def test_小改动仍算同一件(self, tmp_path: Path, second: str) -> None:
        app = _build(tmp_path / f"{abs(hash(second))}.db")
        try:
            app.chat.respond(SENTENCE)
            app.chat.respond(second)
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_repl_入口也去重(self, tmp_path: Path) -> None:
        """飞书/终端走的是 ``Repl``，与 Web 不是同一条代码路径。"""
        app = _build(tmp_path / "r.db")
        try:
            out = io.StringIO()
            repl = Repl(app, out=out)
            repl.handle(SENTENCE)
            repl.handle(SENTENCE)
            assert "已经在册上了" in out.getvalue(), out.getvalue()
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_去重之后_记错了不能删掉那条老的(self, tmp_path: Path) -> None:
        """「记错了」指向「刚才新建的那条」。这次没新建 —— 指针不该动。

        设了指针的版本会把已有那条删掉：用户重说一遍只为确认记上了，
        然后一句「记错了」把真正的那条删了，回执还说「已经删了」。
        """
        app = _build(tmp_path / "u.db")
        try:
            out = io.StringIO()
            repl = Repl(app, out=out)
            repl.handle(SENTENCE)
            repl.handle(SENTENCE)
            repl.handle("记错了")
            assert len(app.tasks.list_all()) == 1, "老的那条被删掉了"
        finally:
            app.close()


class TestNotTheSameThing:
    def test_同名不同日是新的一条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "d.db")
        try:
            app.chat.respond("明天上午十点跟张总碰头聊合同")
            app.chat.respond("后天上午十点跟张总碰头聊合同")
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()

    def test_做完的那条不算重复(self, tmp_path: Path) -> None:
        """上周做完的同名事，今天再提就该是新的一条。"""
        app = _build(tmp_path / "done.db")
        try:
            first = app.chat.respond(SENTENCE)
            task = app.tasks.get(first.task_id)
            app.tasks.set_state(task.id, TaskState.DONE)
            app.chat.respond(SENTENCE)
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()

    def test_说的是另一件事(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "o.db")
        try:
            app.chat.respond("明天上午十点跟张总碰头聊合同")
            app.chat.respond("明天上午十点跟张总碰头聊预算")
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()


class TestExplicitCommandIsNotDeduped:
    """``/new`` 说两遍就是要两条 —— 去重只拦口语里重复说（V1.383）。

    分不清这两件事的版本会把第二条吃掉，而回执还说「已经在册上了」：
    用户指着命令要新建，得到的是「我没建」。
    """

    def test_斜杠new_说两遍建两条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "new.db")
        try:
            out = io.StringIO()
            repl = Repl(app, out=out)
            repl.handle("/new 工作项目A | 买牛奶")
            repl.handle("/new 工作项目A | 买牛奶")
            assert len(app.tasks.list_all()) == 2, out.getvalue()
        finally:
            app.close()


class TestADeadlineIsNotASecondThing:
    """「周五前必须给到」不是第二件事（V1.412）。

    真机：「后天下午三点把材料发给财务，周五前必须给到」在库里落下两条，
    第二条就叫「周五前必须给到」—— 清单上多一行读不懂的话。
    """

    def test_只说了交期的那半句不算一件(self) -> None:
        from freeagent.services.capture import is_deadline_only

        assert is_deadline_only("周五前必须给到")
        assert is_deadline_only("明天之前交")
        assert is_deadline_only("12 月 18 日前完成")

    def test_带着自己的宾语就是另一件事(self) -> None:
        from freeagent.services.capture import is_deadline_only

        assert not is_deadline_only("周五前把报价单发出去")
        assert not is_deadline_only("下午三点把材料发给财务")
        assert not is_deadline_only("跟张总对预算")


class TestTheShorterVersionIsTheSameThing:
    """同一件事说短了一遍，也算同一件（V1.409）。

    第八批真机：「把报价单发给财务，周五前必须给到」在册上，转头又说
    「把报价单发给财务」→ 长出了第二条，屏上两行几乎一样的话。
    差的那半截是**截止补充**，不是另一件事。

    反过来也钉住：短的那句**自己说出了另一个日子**时不当重复 —— 同名不同日
    本来就是一新的件，吞掉就是「我说的它没听见」。
    """

    def test_短的那一遍不建第二条(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "stem.db")
        try:
            first = _record(app, "把报价单发给财务，周五前必须给到")
            second = _record(app, "把报价单发给财务")
            assert not first.duplicate
            assert second.duplicate
            assert second.task.id == first.task.id
            assert len(app.tasks.list_all()) == 1
        finally:
            app.close()

    def test_短的那一遍说了别的日子就建(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "stem2.db")
        try:
            _record(app, "把报价单发给财务，周五前必须给到")
            other = _record(app, "下周三把报价单发给财务")
            assert not other.duplicate
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()

    def test_太短的主干不强认(self, tmp_path: Path) -> None:
        """短的那条不够长时不许把两件事认成一件。"""
        app = _build(tmp_path / "stem3.db")
        try:
            _record(app, "明天上午跟张总开会")
            other = _record(app, "跟张总开会前准备材料")
            assert not other.duplicate
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()


class TestTheWords:
    def test_说清哪天几点(self) -> None:
        line = already_had_line(
            title="跟张总碰头聊合同",
            today=date(2026, 12, 15),
            scheduled=date(2026, 12, 16),
            reminder=None,
        )
        assert "已经在册上了" in line
        assert "明天" in line
        assert "不用再记一遍" in line

    def test_不装成刚记下的(self) -> None:
        line = already_had_line(
            title="跟张总碰头聊合同",
            today=date(2026, 12, 15),
            scheduled=date(2026, 12, 16),
        )
        assert not line.startswith("记下了")

class TestTheSecondErrandSurvivesDedupe:
    """第一段已在册上，第二段不许跟着被吞（V1.390）。

    金标评测跑出来的：连着说「明天上午十点跟张总对预算」，再说
    「明天上午十点跟张总对预算，下午三点把材料发给财务」—— 整句回了
    「这条已经在册上了」，而「把材料发给财务」从来没被记过。
    去重只看第一段；只要还有「另一件」，就必须继续往下记。
    """

    def test_the_other_half_is_still_recorded(self, tmp_path: Path) -> None:
        app = _build(tmp_path / "b.db")
        try:
            app.chat.respond("明天上午十点跟张总对预算")
            # ``also`` 来自模型的分段（``plan.also``）；离线规则层不分段，
            # 所以这里直接调 ``_record``，把「同一句里的第二件」喂进去。
            reply = app.chat._record(
                "明天上午十点跟张总对预算，下午三点把材料发给财务",
                ["下午三点把材料发给财务"],
            )
            assert "财务" in reply.text, reply.text
            assert "本来就在册上" in reply.text, reply.text
            titles = " ".join(t.title for t in app.tasks.list_all())
            assert "材料" in titles, titles
            assert len(app.tasks.list_all()) == 2
        finally:
            app.close()
