"""跨通道**唯一**的会话焦点枚举与纯判定。

## 这个模块解决什么

一句话该按什么解释，由「用户此刻在哪一步」这个**状态**决定，而不是由
每条消息重新猜关键词。历史上飞书桥接是一条链式路由（answer → menu →
brief → capture → action_hint → handle），menu / action_hint 靠关键词
包含猜意图，是「正经任务被吞」的根因；Repl / Web 则在 `_dispatch` 内联
分流，状态散在 `_pending` / `_pending_delegate` / `_mode` 几个字段里，
没有统一出口。

本模块把这套三态提升为跨终端 / Web / 飞书共用的一份枚举：

- :attr:`Focus.BRIEF`：等委派简报 / 委派要件补全 —— 下一句是交委派的输入；
- :attr:`Focus.ANSWER`：等一道追问的答案（角色归属 / 委派提问）—— 下一句是回答；
- :attr:`Focus.IDLE`：没有活动流程 —— 自然语言才交给理解层，离散选择走按钮。

## 为什么只放纯判定，不放身份规则

``focus_of`` 只吃两个布尔前提，按硬优先级归到三态之一，**不碰外部状态、
不看身份键**。「空 open_id 不许猜焦点」是飞书按人键控的专属规则，留在
飞书适配层（``feishu/conversation.py``）；Repl / Web 没有身份键概念，
它们的焦点来自自己内存里的半截状态，直接调本模块即可。

## 优先级是硬顺序

简报（BRIEF）高于提问（ANSWER）：四段选完是一个当场要收尾的主动流程，
挂着的提问可能来自更早的一条委派。若先答提问，简报会被吞掉 —— 症状是
「我明明在交简报，它却问我另一件事」。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = ["Focus", "FocusState", "focus_of"]


class Focus(Enum):
    """会话焦点的三种取值。字符串值稳定，可供日志与前端直接消费。"""

    IDLE = "idle"        # 无活动流程：自然语言走理解层，选择走按钮
    BRIEF = "brief"      # 等委派简报 / 要件补全：下一句入委派输入
    ANSWER = "answer"    # 等追问答案：下一句入问答槽位


@dataclass(frozen=True, slots=True)
class FocusState:
    """一次焦点判定的结果。

    :attr:`focus` 是判定，:attr:`reason` 是人话原因（只进日志，不回给用户）：
    排查「这句话怎么被吞了」时，光知道 focus 不够，得知道**哪一个**状态
    命中的。
    """

    focus: Focus
    reason: str


def focus_of(*, has_brief: bool, has_question: bool) -> FocusState:
    """按硬优先级判定当前焦点（纯函数，不读外部状态）。

    :param has_brief: 是否在等委派简报 / 要件补全（BRIEF 前提）。
    :param has_question: 是否挂着一道待答追问（ANSWER 前提）。
    """
    if has_brief:
        return FocusState(Focus.BRIEF, "四段已选完，下一句是委派简报")
    if has_question:
        return FocusState(Focus.ANSWER, "有挂起的提问，下一句是答案")
    return FocusState(Focus.IDLE, "无活动流程")
