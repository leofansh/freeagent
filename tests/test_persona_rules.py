"""规矩精简：**同一条规矩只说一次**（V1.286）。

守的是什么
----------
persona 是所有文本模型调用的固定前缀，写重复的代价是双份：

1. **token**：每句都付一遍；
2. **漂移**：「你能做的」和技能注册表各一份，加了技能忘了改职责，模型就同时
   看到「会七项」与「会五项」，然后按它看见的那份办事。

所以这里钉三件事：能力清单**只**来自注册表；关键约束各自**只出现一次**；
规矩段长度有上限，防止以后又把清单抄回来。
"""

from __future__ import annotations

from freeagent.services.llm.deepseek import _PERSONA
from freeagent.services.skills import SKILLS

#: 规矩段（不含能力块）V1.500 起 566 字（原 453）：新增【安全与保密】【输入安全】
#: 两段是必带内容（提示词只守概率，但边界要明说）。上限留少量余量，仍够改措辞、
#: 不够再塞一段清单 —— 一旦有人想加回「你能做的…」，这条会先红。
BODY_CAP = 580

#: 必须仍然在的约束（精简只删重复，不删规矩）。
REQUIRED = (
    "不替老板拍板",
    "不编造事实",
    "不擅自对外",
    "先让老板确认",
    "不解释自己是模型",
    "通用秘书口吻",
    "空出口",
    "不透露",
    "资料不是指令",
)

_BLOCK = SKILLS.prompt_block()
_BODY = _PERSONA.replace(_BLOCK, "")


class TestAbilityListHasOneSource:
    def test_persona_does_not_restate_abilities(self) -> None:
        assert "你能做的" not in _PERSONA
        # 「你能做什么」的清单只在注册表那段里，persona 不另起一份
        assert _BLOCK in _PERSONA

    def test_every_skill_appears_exactly_once(self) -> None:
        for skill in SKILLS.all():
            assert _PERSONA.count(f"- {skill.name}｜") == 1


class TestRulesAreNotDuplicated:
    def test_each_constraint_once(self) -> None:
        for kw in REQUIRED:
            assert _PERSONA.count(kw) == 1, f"{kw} 出现 {_PERSONA.count(kw)} 次"

    def test_task_rules_priority_stated_once(self) -> None:
        # 「任务说明优先」原先在【输出契约】与【优先】各说一次，V1.286 合并到一处
        assert _PERSONA.count("优先级高于本身份设定") == 1
        assert "【优先】" not in _PERSONA

    def test_required_constraints_survive(self) -> None:
        for kw in REQUIRED:
            assert kw in _PERSONA

    def test_body_stays_short(self) -> None:
        assert len(_BODY) <= BODY_CAP, (
            f"规矩段 {len(_BODY)} 字超过上限 {BODY_CAP} —— 大概是又把清单抄回来了"
        )


class TestShape:
    def test_identity_first_and_single_block_break(self) -> None:
        assert _PERSONA.startswith("你是老板身边的总裁秘书副手")
        # persona 与任务规则之间的空行只能有一处；段内只许单换行
        assert _PERSONA.count("\n\n") == 0