"""一句话起手的**追问状态**：按 ``open_id`` 键控、单次有效、**纯内存**。

## 这个模块解决什么

飞书里委派原本要连点四段卡（项目 → 工作模式 → 模型 → 推理档），选完再
写一句话简报、再确认。用户说的是「主体是语言、其他是选择」—— 项目 /
模型这些该由**一句话**带出来，缺了再追问，而不是逼人逐段点。

:mod:`services.delegate_intake` 已经实现了「一句话 → 认项目 + brief →
缺啥问啥」的判定，且追问的答案**按规则消费、不重复调模型**。本模块只存
那份判定跨消息要带的 ``carry``（``need/project/brief``）与 ``chat_id``，
是桥接侧的**会话状态**，不重造判定逻辑。

## 为什么按 ``open_id`` 键控、纯内存、取即删

与 :mod:`brief_pending` 完全同一把尺子，理由逐条相同：

- **按人**：确认卡发在群里全员可见，群友点一下不能取到别人的起手进度；
- **纯内存**：桥接重启就该清态，失败关闭，用户再说一遍代价很小；
- **取即删**：飞书卡片会重投、用户会手快连点，``claim`` 保证只消费一次。

这里额外存 ``chat_id``：追问的回话要发回**起手那一条会话**（群聊里人与
会话不是一一对应），不能靠消息现场猜。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["IntakeSession", "arm", "peek", "advance", "claim", "discard",
           "mark_done", "is_done"]


@dataclass(slots=True)
class IntakeSession:
    """一次进行中的一句话起手。

    :attr:`carry` 是交给 :func:`services.delegate_intake.plan` 的上下文：
    ``{"need": ..., "project": ..., "brief": ...}``。空 ``need`` 表示
    首次解析（还没追问过）。
    """

    open_id: str
    chat_id: str
    carry: dict[str, str]


#: 唯一存储：``open_id -> 会话``。**模块级、纯内存**，见模块 docstring。
_SESSIONS: dict[str, IntakeSession] = {}


def arm(open_id: str, *, chat_id: str) -> IntakeSession:
    """开始一次一句话起手：清掉这个人上一轮没走完的进度，从头来。

    同 ``open_id`` 重复 arm 是**覆盖写** —— 用户重新点「让它改代码」就是
    要重起一炉，留着上一轮的追问上下文只会让这句被当成上一问的答案。
    """
    if not open_id:
        raise ValueError("一句话起手必须按 open_id 键控，不能为空")
    session = IntakeSession(open_id=open_id, chat_id=chat_id, carry={})
    _SESSIONS[open_id] = session
    return session


def peek(open_id: str) -> IntakeSession | None:
    """只读不删：给「这句话是不是在接上一轮追问」判定用。"""
    return _SESSIONS.get(open_id)


def advance(open_id: str, *, carry: dict[str, str]) -> IntakeSession | None:
    """把一轮解析的结果（下一问 + 已认字段）写回会话。

    没有会话就返回 ``None``，不凭空造 —— 造出来就没有起手那条的
    ``chat_id``，回话会发错会话。
    """
    session = _SESSIONS.get(open_id)
    if session is None:
        return None
    session.carry = dict(carry)
    return session


def mark_done(open_id: str) -> IntakeSession | None:
    """标记「已认全、确认卡已发」。

    **不删除会话** —— 与 :mod:`brief_pending` 同一个理由：飞书会重投那条
    简报，若认全就删会话，重投那句找不到会话就漏回 ``channel.handle``，
    被意图分类当成一条新事务。留一个 done 标记，让重投被本模块的去重闸门
    挡掉（返回静默），而**新的**一句（用户改主意）则清掉标记、放行。

    确认卡真正建委派时由 ``brief_pending.claim`` 消费那份快照；这里只是
    防止「认全之后到点确认之间」的重投泄漏。
    """
    session = _SESSIONS.get(open_id)
    if session is None:
        return None
    session.carry = {"done": "1"}
    return session


def is_done(session: IntakeSession | None) -> bool:
    """这个会话是不是已完成（等用户点确认卡）。``None`` 不算。"""
    return bool(session and session.carry.get("done") == "1")


def claim(open_id: str) -> IntakeSession | None:
    """取走并删除（单次消费）。第二次必定 ``None``。"""
    return _SESSIONS.pop(open_id, None)


def discard(open_id: str) -> bool:
    """取消 / 清态。返回原来是否确实有东西（没东西却说「已取消」是骗人）。"""
    return _SESSIONS.pop(open_id, None) is not None
