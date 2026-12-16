"""Web 表面的**命令层**（设计文档 11.8.1「通道的统一边界」）。

段号更正：这里原先写「12.7.2」，而 12.7.2 是「委派交互：两阶段」——
「通道的统一边界」实际在 11.8.1 下。写错段号比不写更费事：
读者按 12.7.2 找过去，看到的是另一件事，于是以为自己读到了规范。

## 为什么单独一个模块

不是「看着整齐」，而是 :mod:`endpoints_read` 有**行数上限**
（``tests/test_web.py::test_no_web_module_exceeds_limit``）。把命令层塞进去
会把它顶到 327 行 —— 那条守卫存在的意义正是逼这种职责分流。

## 这里只有派发，**没有业务规则**

真正的规则全在 :class:`~freeagent.cli.app.Repl` 里。这里只做三件事：
判断「该不该走命令层」、把输出抓出来、拼成 Web 界面已经认得的形状。
"""

from __future__ import annotations

import io

from ..app import App
from ..cli.app import CHANNEL_WEB, MODE_BUILD, Repl, _ChannelCtx
from . import serialize_api
import logging

log = logging.getLogger(__name__)

__all__ = ["WEB_CHAT_ID", "command_payload", "is_planning"]

#: Web 侧的**位置键**（不是用户身份）。
#:
#: 它回答两件事：`/session` 一族在 Web 里改的是哪个位置的绑定；Plan 与待答
#: 状态落盘时由它解析出会话 id（v43 起键是会话 id，见
#: :mod:`freeagent.services.repl_state`）。
#: 拿一个固定串当位置键是安全的 —— Web 只监听回环、且有 CSRF 令牌（见
#: :mod:`freeagent.web.session`）。
WEB_CHAT_ID = "web"


def _web_repl(app: App):
    """Web 表面**那一个** :class:`~freeagent.cli.app.Repl`，懒建并缓存。

    ## 为什么要一个**常驻**的，而不是每次请求新建

    ``Repl`` 持有两处状态：``_pending``（角色追问的半截输入）与 ``_last_items``
    （上一轮的事务 id）。每次新建就等于把多轮对话切断 —— 而 ``/mode-plan``
    攒计划、``/mode-build`` 确认，本来就是多轮的。

    这**确实**让 Web 对话变成了有状态的，与下面自然语言那条路不同。
    那条路刻意无状态（``last_items`` 由客户端回传），是有意的：重启不丢、
    易测。加命令层是拿这个换「命令能用」，我认为值 —— 但要如实记下来，
    而不是假装两边一样。
    """
    repl = app.web_repl
    if repl is None:
        repl = Repl(
            app,
            out=io.StringIO(),
            channel_ctx=_ChannelCtx(
                chat_id=WEB_CHAT_ID, sender_open_id="", channel=CHANNEL_WEB,
                # Web 只有一个位置，位置键就是它（V1.247 起与 chat_id 分字段）。
                conversation_key=WEB_CHAT_ID,
            ),
        )
        # 建好就把上一轮攒的计划读回来 —— 浏览器关掉再开也算数。
        try:
            repl.restore_plan()
        except Exception as exc:  # noqa: BLE001 - 读不回来就当没在规划
            log.warning("【_web_repl】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass
        app.web_repl = repl
    return repl


def wants_repl(app, text: str, *, is_planning: bool) -> bool:
    """这句话该不该走 :class:`~freeagent.cli.app.Repl` 而不是只读问答？

    三种情形（第三种是 2026-10-06 补的）：

    1. 文本以 ``/`` 开头 —— 命令本来就是 Repl 的职责，塞进 ChatService
       就是第二份命令表，而那份必然与 Repl 漂移。
    2. 会话正在规划中 —— Plan 靠**自由文本**累积，走 ChatService 计划永远是空的。
    3. **要求改代码** —— 要**写库**（建委派事务），而 ChatService 是只读的。

    ## 代价要说清

    走 Repl 意味着这条回复是**纯文字**，没有 ``items`` —— 那是 Web 结构化
    渲染的依据。所以只有这三种情形才走这条路。

    第 3 种的判据是那个**闭合动作集**（LLM 判）：关键词穷举不完「让 opencode
    改 X」「X 项目修一下」这类说法。漏判的代价是这句被**悄悄记成普通事务**
    —— 看着成功、实际执行器根本不会碰。
    """
    if text.startswith("/") or is_planning:
        return True
    router = app.chat.capability_router
    return bool(
        router
        and router.wants_code_change(text, app.chat.capabilities)
    )


def command_payload(app: App, text: str) -> dict:
    """文本以 ``/`` 开头时走**命令层**，与飞书/终端**同一个**派发。

    ## 为什么不把 Web 整体改走 ChannelService

    那样会把自然语言那段的**结构化回复**退化成纯文字：Web 界面是靠
    :class:`~freeagent.services.chat.ChatReplyKind`
    （ANSWER/RECORDED/CLARIFY/CANNOT/HELP）决定怎么渲染的，还要拿
    结构化的 ``ChatItem`` 列表 —— 换成只有文字的 ``ChannelReply`` 就 degrade 了。

    所以这里**只**把命令分流出去，其余仍走 ``ChatService``。命令那条路复用
    **同一个** ``Repl._command``，12.1.1「一份能力一份实现」成立。

    ## 返回值仍然走 ``chat_payload``

    刻意**不新造返回结构**：构造一个 ``ChatReply`` 再交给同一个序列化，
    于是 Web 的渲染层完全不用改。
    """
    from ..services.chat import ChatReply, ChatReplyKind

    repl = _web_repl(app)
    buffer = io.StringIO()
    repl.out = buffer          # 每条消息重绑，否则第二次起就静默
    repl._last_choices = ()
    repl.handle(text, check_reminders=False)
    said = buffer.getvalue().strip()
    return serialize_api.chat_payload(ChatReply(
        kind=ChatReplyKind.ANSWER,
        text=said or "（这条命令没有输出。）",
        # 命令产生的按钮（只读视图选项、Plan 确认卡）**不在这条路上**：
        # 它们需要飞书那套卡片回调，而 Web 的渲染只认 items/suggestions。
        # 刻意留空而不是塞半份数据 —— 半份比没有更难处理。
    ))


def is_planning(app: App) -> bool:
    """这个 Web 会话**正在规划中**吗？

    单独一个函数，是为了让 :func:`freeagent.web.endpoints_read.chat` 不必知道
    「规划中」这件事该问谁。路由条件因此只有一句「命令 或 规划中」。
    """
    return _web_repl(app)._mode != MODE_BUILD
