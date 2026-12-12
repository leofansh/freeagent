"""技能注册表：说到的与做到的必须同源（V1.284）。

守的是什么
----------
1. 每条技能的三个描述字段都非空 —— 空着等于「什么时候用」没人想过，
   而模型选错技能正是从这里开始的；
2. 机器名唯一、合形、标签不重复 —— 重复会让「一行一条」的清单里出现两条一样的；
3. 「你能做什么」**从表渲染**，不再是三行硬编码：加一项技能不必改文案，
   文案也不会自己漂窄；
4. 模型侧的能力发现块与用户侧清单**同源**：两个地方都指向同一张表，
   不允许各写一份；
5. 表里不许有「没人实现」的项 —— 这一条靠人工，但边界字段 ``not_`` 必填
   至少让「它不该接什么」在登记时就被迫写出来。
"""

from __future__ import annotations

import pytest

from freeagent.services.capability import CapabilityRouter, CapabilityView
from freeagent.services.skills import SKILLS, Skill, SkillRegistry, validate


class TestRegistry:
    def test_names_are_unique_and_shaped(self) -> None:
        names = SKILLS.names()
        assert len(names) == len(set(names))
        for name in names:
            assert name.islower() and " " not in name

    def test_every_field_is_filled(self) -> None:
        for skill in SKILLS.all():
            assert skill.label.strip()
            assert skill.what.strip()
            assert skill.when.strip()
            assert skill.not_.strip()

    def test_labels_are_unique(self) -> None:
        labels = [s.label for s in SKILLS.all()]
        assert len(labels) == len(set(labels))

    def test_duplicate_name_is_refused(self) -> None:
        reg = SkillRegistry()
        skill = Skill("x", "甲", "干什么", "何时", "别用")
        reg.register(skill)
        with pytest.raises(ValueError):
            reg.register(skill)

    def test_get_unknown_returns_none(self) -> None:
        assert SKILLS.get("no-such-skill") is None
        assert SKILLS.get("remember") is not None

    def test_validate_catches_bad_shape_and_empty(self) -> None:
        with pytest.raises(ValueError):
            validate(SkillRegistry((Skill("Bad Name", "甲", "a", "b", "c"),)))
        with pytest.raises(ValueError):
            validate(SkillRegistry((Skill("ok", "甲", "a", "", "c"),)))
        # 标签重复：两行一样的清单，用户分不清
        with pytest.raises(ValueError):
            validate(
                SkillRegistry(
                    (Skill("a", "同一", "干什么", "何时", "别用"),
                     Skill("b", "同一", "干什么", "何时", "别用"))
                )
            )


class TestRendering:
    def test_can_do_lines_cover_every_skill(self) -> None:
        lines = SKILLS.can_do_lines()
        assert len(lines) == len(SKILLS.all())
        joined = "\n".join(lines)
        for skill in SKILLS.all():
            assert skill.label in joined

    def test_prompt_block_names_and_boundaries(self) -> None:
        block = SKILLS.prompt_block()
        assert "【你的能力（只这些）】" in block
        for skill in SKILLS.all():
            assert f"- {skill.name}｜" in block
        # 边界必须进发现块，否则模型只知道「会」不知道「不该」
        assert "别用：" in block
        # 空出口要说清：没有的能力不临时发明
        assert "做不到" in block

    def test_prompt_block_has_no_implementation_paths(self) -> None:
        block = SKILLS.prompt_block()
        assert "src/" not in block
        assert ".py" not in block

    def test_can_do_answer_renders_from_registry(self) -> None:
        router = CapabilityRouter(llm=None, enabled=False)
        reply = router._can_do(CapabilityView())  # noqa: SLF001 - 渲染即被测对象
        assert f"{len(SKILLS.all())} 件事" in reply.text
        for skill in SKILLS.all():
            assert skill.label in reply.text
        # 未授权时如实说不能改代码，不把委派说成现成可用
        assert "还没授权项目" in reply.text

    def test_can_do_mentions_authorized_projects(self) -> None:
        router = CapabilityRouter(llm=None, enabled=False)
        view = CapabilityView(projects=("/w/a",), project_names=("OpenMOS",))
        reply = router._can_do(view)  # noqa: SLF001
        assert "OpenMOS" in reply.text
        assert "还没授权项目" not in reply.text


class TestPersonaCarriesDiscovery:
    def test_persona_appends_skill_block(self) -> None:
        from freeagent.services.llm.deepseek import _PERSONA

        assert _PERSONA.startswith("你是老板身边的总裁秘书副手")
        assert SKILLS.prompt_block() in _PERSONA
        # persona 与任务规则之间的空行只应有一处：能力块用单换行接
        assert _PERSONA.count("\n\n") == 0