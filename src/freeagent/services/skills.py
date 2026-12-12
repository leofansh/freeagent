"""技能注册表：**助手真能做什么，只有这一份说法**。

## 为什么要一张表

《Harness 五层对照》§2.4 指出的缺口是「能力发现靠内置规则 / 路由表」，
而更早暴露的是**说法漂移**：``capability._can_do`` 里写着「我能做三件事」
（记事 / 查 / 改代码），可实际能力已经有七项 —— 用户问「你能做什么」，
拿到的是一份比真实能力**更窄**的清单，而没有任何地方会报错。

所以这张表的定位不是「再加一层抽象」，而是**把散落的说法收成一处**：

- 用户问「你能做什么」→ 从表里渲染（:meth:`SkillRegistry.can_do_lines`）；
- 模型要发现自己会什么 → 从表里拼一段描述（:meth:`SkillRegistry.prompt_block`）；
- 文档 / 测试要核「说到的都做到了吗」→ 查同一张表。

## 一条技能写什么

仿 Skill 的 YAML 元数据三段（What / When / Not）：

- :attr:`Skill.what` —— 干什么，一句，**不含实现细节**；
- :attr:`Skill.when` —— 什么话该归到它；
- :attr:`Skill.not_` —— 什么话**别**归到它。

``not_`` 不是客套：能力之间最容易出的错是**抢活**（「怎么改 X」被当成
「改 X」直接建委派、「我有哪些脉络」被答成项目清单 —— 两处都真踩过）。
把「不归我」写在同一行里，才可能在发现阶段就拦住。

## 这里不放什么

不放函数指针、不放执行逻辑。技能**怎么做**在各自的服务里（``tasks`` /
``today`` / ``capability`` / ``delegate``），这张表只说「有它、叫什么、
什么时候归它」。注册表一旦开始装执行代码，就会变成第二个路由层 ——
那正是这一版要收掉的东西。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "SKILLS",
    "Skill",
    "SkillRegistry",
    "validate",
]

#: 机器名的形状：小写英文 + 连字符，给日志 / 前端 / 未来 MCP 导出用。
#: 中文标签走 :attr:`Skill.label`，两者分开 —— 名字要稳定，标签要好读。
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")


@dataclass(frozen=True, slots=True)
class Skill:
    """一条技能的**元数据**（没有行为）。

    ``name`` 是稳定标识（日志、前端、导出用），``label`` 是给人看的中文名。
    三个描述字段都必填 —— 空着等于「什么时候用」这件事没人想过，
    而那正是模型选错技能的根因。
    """

    name: str
    label: str
    what: str
    when: str
    not_: str

    @property
    def description(self) -> str:
        """单行描述：给模型 / 文档读的完整三段式。"""
        return f"{self.label}：{self.what}｜何时：{self.when}｜别用：{self.not_}"

    def line(self) -> str:
        """给人看的短行：只留标签与「干什么」。"""
        return f"{self.label} —— {self.what}"


class SkillRegistry:
    """有序的技能集合。**顺序即展示顺序**，按使用频率排，不按字母。

    重复名字**当场报错**而不是覆盖：覆盖会让「两个技能同名」这件事
    静默发生，而症状是「模型偶尔选错」—— 那种症状查不出来。
    """

    def __init__(self, skills=()) -> None:
        self._skills: list[Skill] = []
        for skill in skills:
            self.register(skill)

    def register(self, skill: Skill) -> None:
        if not isinstance(skill, Skill):
            raise TypeError(f"只能登记 Skill，收到 {type(skill).__name__}")
        if self.get(skill.name) is not None:
            raise ValueError(f"技能名重复：{skill.name}")
        self._skills.append(skill)

    def all(self) -> tuple[Skill, ...]:
        return tuple(self._skills)

    def names(self) -> tuple[str, ...]:
        return tuple(s.name for s in self._skills)

    def get(self, name: str) -> Skill | None:
        for skill in self._skills:
            if skill.name == name:
                return skill
        return None

    def can_do_lines(self) -> tuple[str, ...]:
        """「你能做什么」的正文：一行一条，标签在前。

        **不再写死条数**：原先那句「我能做三件事」在加到第四项时就开始
        撒谎，而没有任何断言会失败。
        """
        return tuple(s.line() for s in self._skills)

    def prompt_block(self) -> str:
        """拼给模型的能力发现块：一行一条，What + When + Not。

        刻意不含实现与路径：那部分命中之后再去取（正文按需加载），
        先塞进上下文只会挤掉真正要说的话。
        """
        lines = ["【你的能力（只这些）】"]
        lines.extend(f"- {s.name}｜{s.description}" for s in self._skills)
        lines.append("没有列在这里的事，如实说做不到，不临时发明能力。")
        return "\n".join(lines)


def validate(registry: SkillRegistry) -> None:
    """契约自检：**不合格就抛**，让错误停在导入期而不是用户面前。

    查三件事：机器名合形、四个文本字段都非空、``label`` 不重复
    （重复标签会让「一行一条」的清单里出现两条一样的，用户分不清）。
    """
    seen_labels: set[str] = set()
    for skill in registry.all():
        if not _NAME_RE.match(skill.name):
            raise ValueError(f"技能名不合形（要小写英文/连字符）：{skill.name!r}")
        for field_name in ("label", "what", "when", "not_"):
            value = getattr(skill, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"技能 {skill.name} 的 {field_name} 为空")
        if skill.label in seen_labels:
            raise ValueError(f"技能标签重复：{skill.label}")
        seen_labels.add(skill.label)


#: 当前真能做的那几件事。**加一项之前先问：代码里真有人做它吗？**
#: 表里多一条而没人实现，就是「说得到做不到」，比少一条危险得多。
SKILLS = SkillRegistry(
    (
        Skill(
            name="remember",
            label="记事",
            what="把一句要办的事记成一条事务，带时间、项目、轻重",
            when="说要做某件事、要交、要提醒、要去、要联系谁",
            not_="问句、纯表态、抱怨，或要求我立刻动手改代码",
        ),
        Skill(
            name="today",
            label="查今天",
            what="列出今天该做什么，按轻重缓急排好",
            when="问今天 / 明天 / 这周要做什么、忙不忙",
            not_="问某一条的来由（那是「解释排序」）",
        ),
        Skill(
            name="pending",
            label="看在等什么",
            what="列出等我答复、待归属、待批准的事",
            when="问在等什么、卡在哪、还有什么事没定",
            not_="问已经做完的事",
        ),
        Skill(
            name="explain",
            label="解释排序",
            what="说清某条为什么排在这个位置，依据哪几条规则",
            when="问为什么排在这、凭什么先做这条",
            not_="问清单本身（那是「查今天」）",
        ),
        Skill(
            name="delegate",
            label="委派改代码",
            what="把「改哪个项目、改成什么样」交给执行器，动手前逐条问你批不批",
            when="明确要改一个已授权项目的代码",
            not_="只问项目是什么、问怎么发起（那是「能力与项目」）",
        ),
        Skill(
            name="capability",
            label="能力与项目",
            what="说清有哪些授权项目、接了哪些执行器、能做什么、怎么用",
            when="问你能做什么、有哪些项目、怎么发起改代码",
            not_="要求我真动手（那是「委派改代码」）",
        ),
        Skill(
            name="greet",
            label="招呼",
            what="接住招呼，表示在、留个口子",
            when="你好、在吗、忙吗这类不带信息量的开场",
            not_="带具体请求的话（直接办事，不必先寒暄）",
        ),
    )
)

validate(SKILLS)