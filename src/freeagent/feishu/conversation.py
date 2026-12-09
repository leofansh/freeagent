"""飞书会话的**统一焦点状态**：一句话该按什么解释，由状态决定，不由关键词猜。

## 这个模块解决什么

历史上 ``bridge._process`` 是一条「每条消息都重新猜一遍」的链式路由：

    answer → menu → brief → capture → action_hint → handle

其中 ``menu``（招呼 / 角色 / 菜单名词）和 ``action_hint``（「周报做完了」）
靠**关键词包含**猜意图。前几版把关键词一个个收紧成封闭集（V1.228/229），
但那是止损不是根治：中文没有词边界，每收窄一次就有一句新的正事被误吞。

本模块把「用户此刻处在什么对话流程里」提升为**一等状态**。核心规则只有
一条：**焦点存在时，下一句话的含义由焦点决定，不再过意图猜测**。

- :attr:`Focus.BRIEF`：四段选完，下一句**必然**是委派简报（第 5 步）。
  哪怕它含「菜单」「进度」「你好」也照收 —— ``brief_pending`` 已实现。
- :attr:`Focus.ANSWER`：委派提了问，下一句**必然**是那道题的答案。
  ``pending_question`` 已实现（在 ``ApprovalStore`` 里）。
- :attr:`Focus.IDLE`：没有活动流程 —— 这时自然语言才交给理解层
  （``channel.handle``，内部由 LLM 裁决），离散选择走按钮。

## 为什么是**纯内存、按 open_id 键控**

与 :mod:`brief_pending` 同一把尺子：桥接重启就该清态（失败关闭），
用户重来一遍代价很小；落盘会把它拖进跨进程共享的语义里，而「一次会话的
临时焦点」与「跨入口的选型状态」根本不是一回事。按 ``open_id`` 而不是
``chat_id`` 键控，是因为群聊里多人共用一条会话 —— 焦点必须归到**人**。

## 为什么**不替换** brief_pending / pending_question

那两个模块各自被几十条测试钉着，且 ``pending_question`` 的答案要落库
（写问答槽位）。本模块是**只读的聚合视图**：把两处已有的状态读出来，
给路由层一个统一的判定入口。它不造第二份状态，也就不会出现「两处焦点
打架」这种没有症状的错位。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = ["Focus", "FocusState", "focus_of"]


class Focus(Enum):
    """会话焦点的三种取值。字符串值稳定，可供日志与前端直接消费。"""

    IDLE = "idle"        # 无活动流程：自然语言走理解层，选择走按钮
    BRIEF = "brief"      # 等第 5 步简报：下一句原样入简报
    ANSWER = "answer"    # 等委派提问的回答：下一句入问答槽位


@dataclass(frozen=True, slots=True)
class FocusState:
    """一次焦点判定的结果。

    :attr:`focus` 是判定，:attr:`reason` 是人话原因（只进日志，不回给用户）：
    排查「这句话怎么被吞了」时，光知道 focus 不够，得知道**哪一个**状态
    命中的。
    """

    focus: Focus
    reason: str


def focus_of(
    open_id: str,
    *,
    has_brief: bool,
    has_question: bool,
) -> FocusState:
    """判定这个人当前的会话焦点。

    **优先级是硬顺序，不是风格**：简报（BRIEF）高于提问（ANSWER）。
    理由是第 5 步的四段选择是一个**用户主动发起、当场要收尾**的流程 ——
    而挂着的提问可能来自更早的一条委派。若一个人正选完四段准备交简报，
    同时库里还有一道更早的委派提问在等他，先答提问会把简报吞掉，
    症状是「我明明在交简报，它却问我另一个任务的问题」。

    调用方负责把两个布尔值算好传进来（``brief_pending.peek`` 与
    ``pending_question_for``），本函数**不碰外部状态** —— 纯判定好测，
    也保证「焦点只有一套判定逻辑」，两条通道不会漂移。
    """
    if not open_id:
        # 空键是「全体共享一个槽」的入口，与 brief_pending 同一把尺子：
        # 不能猜是谁，就直接落回 IDLE，让调用方走标准（带身份的）路径。
        return FocusState(Focus.IDLE, "没有 open_id，无法判定焦点")
    if has_brief:
        return FocusState(Focus.BRIEF, "四段已选完，下一句是委派简报")
    if has_question:
        return FocusState(Focus.ANSWER, "有挂起的委派提问，下一句是答案")
    return FocusState(Focus.IDLE, "无活动流程")
