"""SOUL.md 的**可测部分**。

为什么这里只有一条行为测试，而不是六条
--------------------------------------
SOUL 例了 S1–S6，逐条对代码核过，只有 S1 现在真能测：

* S1 拒绝必带下一步 —— **已经成立**，`_cannot_mutate` / `_which_one` 都给出了
  能照着说的下一句（V1.339 起不再靠斜杠命令，因为拒绝也会出现在飞书里），
  `NOT_A_TASK_HINT` 仍带命令。这里把它钉住，
  防止以后有人加一条新的拒绝文案、只写「做不到」就完事。
* S2 / S3 依赖 `learning_items` 与 `demo/sourced/verified` 三档 —— **表已落地**
  （schema v37 / V1.203），所以这两条现在是**真断言**，直接打在
  `services/learning.py` 的两道闸门上（见 `TestLearningGates`）。
  落地前那两条是条件化 `skipif`：升到 v37 就变红逼人替换 —— 到日子了，已替换。
* S4（不用「绝对 / 一定 / 保证」）—— **实测不可测**，因此**降级为语气条款**。
  拿全包实测过一遍：72 条命中里绝大多数是「绝对路径」这类技术术语、
  JS 的 `!==`、CSS 注释。要把它测准就得维护一张白名单，而白名单等于给
  「绝对」开一个永久后门（以后写「绝对不会」也会靠同一条白名单过掉）。
  **测不准就不假装测了** —— 这条写在 SOUL.md 第 2 节。
* S5 / S6 同理：凑整、句序都是语义判断，规则层给不出确定性断言。

还有一组不是 SOUL 的条款、但必须守的形状：**SOUL.md 全文 ≤ 50 行**。
首稿写了 66 行、当场违反了自己，说明「写短」这件事没人盯着就会破。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest

from freeagent.app import build_app
from freeagent.services.chat import ChatReplyKind
from freeagent.services.clock import FrozenClock
from freeagent.services.llm import NOT_A_TASK_HINT

#: 2026-09-26 是周六（同 test_chat.py，日期只影响「今天」视图，不影响拒绝路径）。
NOW = datetime(2026, 9, 26, 14, 0)

#: 「可执行的下一步」判据：**引用了一条斜杠命令，或给了一句能照着说的话**。
#: 为什么不判「含『可以』两个字」：那是措辞，不是出路。
#:
#: V1.339 把判据放宽了一次：拒绝出现在**推送通道**（飞书）里时，那里没有
#: 命令行可打，出路只能是一句人话（「换个说法点明是哪件」「问我『今天该
#: 做什么』」）。只认斜杠命令的话，只好在飞书里塞一条用户打不出来的命令。
_NEXT_STEP = re.compile(
    r"/[a-z][a-z-]+|换个说法|或者(说|问)|直接说|问我「"
)

SOUL_PATH = Path(__file__).resolve().parents[1] / "SOUL.md"


@pytest.fixture
def app(tmp_path):
    return build_app(tmp_path / "a.db", clock=FrozenClock(NOW))


class TestRefusalGivesNextStep:
    """S1：拒绝必须带下一步。三条描述同一件事，缺一条就说明某个入口漏了。"""

    def test_mutate_request_is_refused_without_touching_data(self, app):
        before = len(app.tasks.list_all())
        reply = app.chat.respond("把周报改到下周三")

        assert reply.kind is ChatReplyKind.CANNOT
        assert len(app.tasks.list_all()) == before, "拒绝时动了数据 —— 比不给下一步更糟"
        assert _NEXT_STEP.search(reply.text), f"拒绝没给出路：{reply.text!r}"

    def test_cannot_mutate_reply_has_a_next_step(self, app):
        """认不出改哪种时也要给出路（V1.339：`CANNOT_MUTATE_HINT` 已退场）。

        那个常量活在「改已有的一条我还不会」的年代，现在改是真做的，
        它也就没人念了 —— 由 ``ChatService._cannot_mutate`` 接手。
        """
        from freeagent.services.chat import ChatService

        text = ChatService._cannot_mutate(None, "随便").text
        assert _NEXT_STEP.search(text), text

    def test_not_a_task_hint_has_a_command(self):
        assert _NEXT_STEP.search(NOT_A_TASK_HINT), NOT_A_TASK_HINT


class TestSoulStaysShort:
    """形状守卫：SOUL 说 ≤ 50 行，就得有人数。首稿 66 行没人数，当场破了。"""

    def test_line_budget(self):
        lines = SOUL_PATH.read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 50, f"SOUL.md 已 {len(lines)} 行（上限 50）—— 砍内容，别放宽上限"

    def test_clauses_are_numbered_contiguously(self):
        text = SOUL_PATH.read_text(encoding="utf-8")
        found = sorted({int(m) for m in re.findall(r"^\|\s*S(\d+)\s*\|", text, re.M)})
        assert found == list(range(1, len(found) + 1)), f"S 编号不连续：{found}"

    def test_three_consumers_are_listed(self):
        """半可控那一处必须留在表里 —— 删了它就等于把「建议」说成「保证」。"""
        text = SOUL_PATH.read_text(encoding="utf-8")
        for name in ("rules.py", "phrase", "assemble_brief"):
            assert name in text, f"三处消费者里缺了 {name}"


class TestLearningGates:
    """S2 / S3 的燃料已落地（schema v37 / V1.203），所以这里是真断言。

    这一组守的是 SOUL 里两条最容易被「顺手实现」破坏的话：
    **没有真值就不评分**、**没有出处的不当结论**。它们不是行为规范，
    是 ``services/learning.py`` 的两条闸门 —— 测试直接打在那两道闸门上。
    """

    def test_no_truth_no_score(self, app):
        """S2：判不出来只记 ``unjudged``，学习量一格不动。"""
        service = app.learning
        row = service.add(
            kind="dispatch", ref="workbench_turns:t1", subject="长任务先探目录",
        )
        before = service.get(str(row["id"]))
        assert before is not None
        after = service.review(str(row["id"]), "unjudged")
        for field in ("ease", "interval_days", "passes", "lapses", "mature"):
            assert after[field] == before[field], f"unjudged 推进了 {field}"
        assert after["last_result"] == "unjudged"
        # 一个分数/评级字段都不许存在 —— 它一旦存在，早晚会被填上模型的意见。
        assert not any(
            key in after
            for key in ("score", "grade", "rating", "quality", "verdict")
        )

    def test_unsourced_facts_stay_draft(self, app):
        """S3：没有出处的事实落草稿（``demo``），且不参与抽测。"""
        service = app.learning
        row = service.add(
            kind="fact", ref="cnc:CuZn39-10.3", subject="CuZn 含铅 1.5%",
            evidence=None, stage="scaffold",
        )
        assert row["stage"] == "demo", "无出处却拿到了 scaffold 阶段"
        # 「有没有出处」只看 evidence —— stage 是抽测阶段，不是可信度标签。
        assert row["evidence"] is None
        assert row["due_at"] is None, "无出处的条目被排进了抽测队列"
        assert row["mature"] == 0
