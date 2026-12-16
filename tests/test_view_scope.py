"""问「还剩多少」不能答成「今天有几件」（V1.385）。

守的是什么
----------
探针里的一句：「现在还剩几件要我自己动」。

它是问**总量**的，可当时的视图判定把「现在」当成「今天」的信号
（``_TODAY_WORDS`` 里有「现在」），于是它落到今天视图，答：

    就一件，今天下午四点你自己过一遍预算表

而库里还挂着七八件。**读起来通顺、范围全错** —— 这类错最难被发现，
因为答案长得像答案。

「现在」在口语里大半是「眼下」，不是「今天」。真问「现在做什么」
靠「做什么 / 先做 / 优先」照样落到今天；什么都不含时也仍兜底到今天
（只是会自报家门，``inferred=True``）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from freeagent.app import App, build_app
from freeagent.domain import TaskKind
from freeagent.services.clock import FrozenClock
from freeagent.services.sorting import EnergyWindows

TODAY = date(2026, 12, 16)


def _app(db: Path, clock: FrozenClock) -> App:
    app = build_app(db, clock=clock, energy_windows=EnergyWindows())
    app.roles.create("工作", note="合同 报价单 预算 客户")
    return app


def _seed(app: App, clock: FrozenClock) -> None:
    """三件都不是今天的：明天一件、后天一件、七天后一件。"""
    for days, title in ((1, "跟张总碰头聊合同"), (2, "把报价单发给财务"), (7, "过一遍明年预算")):
        day = clock.today() + timedelta(days=days)
        app.tasks.create(
            title,
            [app.roles.list_roles()[0].id],
            kind=TaskKind.ACTION,
            scheduled_for=day,
        )


@pytest.fixture()
def seeded(tmp_path: Path):
    clock = FrozenClock(datetime(2026, 12, 16, 9, 0))
    app = _app(tmp_path / "v.db", clock)
    _seed(app, clock)
    try:
        yield app
    finally:
        app.close()


class TestCountIsTotal:
    @pytest.mark.parametrize(
        "ask",
        [
            "现在还剩几件要我自己动",
            "还剩多少件事",
            "剩下几件没做",
            "一共几件",
            "总共还有几件",
            "手头还有哪些事",
        ],
    )
    def test_问总量要数全部(self, seeded, ask: str) -> None:
        reply = seeded.chat.respond(ask)
        assert reply.kind.name == "ANSWER", reply.text
        # 三件都还没结束 —— 不能说成「就一件」，也不该只提今天。
        assert "3 件" in reply.text or "三件" in reply.text, reply.text
        for title in ("跟张总碰头聊合同", "把报价单发给财务", "过一遍明年预算"):
            assert title in reply.text, (ask, reply.text)

    def test_问了总量_别把今天当范围(self, seeded) -> None:
        reply = seeded.chat.respond("现在还剩几件要我自己动")
        assert "今天没有排进来的事务" not in reply.text, reply.text


class TestTodayStillMeansToday:
    """把「现在」拿掉之后，这几句必须仍然答今天 —— 不能修过头。"""

    @pytest.mark.parametrize(
        "ask",
        ["现在做什么", "今天做什么", "先做哪件", "有什么安排", "现在该干什么"],
    )
    def test_现在做什么仍是今天(self, seeded, ask: str) -> None:
        reply = seeded.chat.respond(ask)
        assert reply.kind.name == "ANSWER", reply.text
        # 今天真的空着 —— 就该说今天空着（而不是把三件全倒出来）。
        assert "今天" in reply.text, (ask, reply.text)
        assert "3 件" not in reply.text, (ask, reply.text)


class TestHandfulPhraseIsNarrow:
    """「手头」必须配着「还有 / 有什么 / 哪些」才算总量。"""

    def test_手头这周的事不是全部(self, seeded) -> None:
        reply = seeded.chat.respond("手头这周的事")
        # 这周只有明天、后天两件；七天后的那件不在这一周里。
        assert "过一遍明年预算" not in reply.text, reply.text


class TestNegatedVerbIsNotAnOrder:
    """「没做」是**否认**动作，不是命令（V1.385）。

    ``query_shaped`` 里动作动词是按子串比的（「把会议纪要整理一下」里的
    「整理」在中间，必须挡住），于是「剩下几件没做」的「做」把整句判成
    叫我干活 —— 结果它既不走视图、又不够像命令，掉进「我没把握」。
    """

    @pytest.mark.parametrize(
        "ask",
        ["剩下几件没做", "还有几个没弄", "几条没开始", "一共几件还没办"],
    )
    def test_否认式计数问句算查询(self, ask: str) -> None:
        from freeagent.services.llm.provider import query_shaped

        assert query_shaped(ask) is True, ask

    def test_含糊指令不许被剥成查询(self) -> None:
        """「还没做的先别管」含否认片段，但它是一句含糊指令。"""
        from freeagent.services.llm.provider import query_shaped

        assert query_shaped("还没做的先别管") is False