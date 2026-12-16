"""这一句交期不许在转述里丢掉（V1.412）。"""

from __future__ import annotations

from freeagent.services.chat import _drops_the_deadline


class TestTheDeadlineIsNotSpokenAway:
    def test_只剩到点提醒就是丢了交期(self) -> None:
        facts = (("记下的", "把材料发给财务"), ("截止", "后天前得完"), ("提醒", "后天 15:00"))
        assert _drops_the_deadline("后天下午三点把材料发给财务，到点提醒你", facts)

    def test_说出了哪天之前就不算丢(self) -> None:
        facts = (("记下的", "把材料发给财务"), ("截止", "后天前得完"), ("提醒", "后天 15:00"))
        assert not _drops_the_deadline(
            "记下了，把材料发给财务，周五前得完，后天 15:00 提醒你", facts
        )
        assert not _drops_the_deadline("记下了，最晚周五给他", facts)

    def test_没有交期的那条不管这一格(self) -> None:
        facts = (("记下的", "跟张总对预算"), ("提醒", "明天 10:00"))
        assert not _drops_the_deadline("明天十点提醒你跟张总对预算", facts)