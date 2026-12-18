"""飞书长连接桥接。**本模块是唯一需要 ``lark-oapi`` 的地方。**

为什么只有这里要：长连接的握手、心跳、自动重连自己手搓不划算。
而收消息之后的解析、发消息都已经在 :mod:`events` / :mod:`sender` 里
用标准库做完了。所以 SDK 依赖被限制在这一个文件、且是**可选依赖**。

## 结构：为什么必须「先入队再处理」

飞书要求事件在 **3 秒内**确认，否则会重投。而本地命令可能很慢 ——
``/today`` 会触发顺延并写库，``/delegate`` 会过白名单。所以：

    回调线程：解析 → 入队 → 立刻返回（秒回，不阻塞）
    工作线程：单线程 FIFO 串行取队列 → 执行 → 回消息

单线程而不是线程池，是为了**保序 + 免并发冲突**：同一个 chat 里
``/new`` 之后紧跟一条自然语言，第二条要看到第一条建出的角色。
多个线程并发处理就会串台，而且 SQLite 连接不是线程安全的。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import re
import signal
import socket
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal

if TYPE_CHECKING:  # 仅类型标注用：运行时不需要 services 层（装配在 main 里做）
    from ..services.pending import PendingService
    from ..services.principal import PrincipalService

from .config import (
    ConfigError,
    FeishuConfig,
    load_config,
    merged_env,
    state_home,
)
from .events import (
    IncomingMessage,
    Ignored,
    describe_sdk_shape,
    from_sdk_event,
)
from .identity import resolve_identity
from ..help_text import render_help
from . import brief_pending, intake
from .conversation import Focus, FocusState, focus_of
from .sender import (  # noqa: E402
    _approval_card,
    _card_action_response,
    _decided_card,
    BRIEF_CONFIRM_ACTION,
    COMMAND_ACTION,
    VIEW_CHOICE_ACTION,
    MENU_ACTION,
    PLAN_CONFIRM_ACTION,
    SELECT_ACTION,
    send_menu_card,
    send_help_card,
    send_pairing_card,
    send_suggestion_card,
    send_task_action_card,
)
from .status import (
    SEEN_SENDERS_KEY,
    StatusReporter,
    config_revision,
    record_sender,
    status_path,
)

def _wants_help_card(text: str) -> bool:
    """这条输入是不是**纯** ``/help``。

    刻意不认 ``/help xxx``：带参数时那个分支可能还回别的内容，一律换卡
    会把它吞掉。判断依据是**用户输入**，不是回复文本的形状 —— 按文本形状
    判就是「把文案当契约」（L5），改一句措辞就静默失效。
    """
    return (text or "").strip().lower() == "/help"


def _intake_delegation_started(plan) -> bool:
    """首句解析结果算不算「可以起手委派」：缺字段待追问，或已认全。

    其余（不像委派 / 无项目 / 无模型 / 模型报错 / 空句）一律不算，懒 arm
    不得据此建会话 —— 放行给正常理解。
    """
    if plan.need:
        return True
    return bool(plan.recognized) and not plan.reason


__all__ = [
    "FeishuBridge",
    "PortLock",
    "AlreadyRunning",
    "lock_port_from_env",
    "DEFAULT_LOCK_PORT",
    "ENV_LOCK_PORT",
    "main",
]

log = logging.getLogger("freeagent.feishu")

#: 队列上限。满了就**丢最旧的**而不是无限增长 —— 助手落后几十条消息
#: 毫无价值，但把内存吃光会影响机器上别的事。
_QUEUE_MAX = 256

#: 同一个 open_id 至少隔这么久才再给一张配对卡（秒）。
#:
#: 为什么需要限流：陌生人的 ``event_id`` **不进**去重表（设计文档 11.9.2
#: 明确「白名单检查必须在去重之前」，否则陌生人能拿垃圾事件把表撑爆）。
#: 于是重投事件时 :meth:`ChannelService.handle` 会**再拒一次**，而没有任何
#: 东西记住「已经给过卡」—— 对方每重投一次就多收一张。
#:
#: 为什么按**open_id** 而不是 event_id 去重：event_id 我们**故意不记**
#: （见上），而这个只需要知道「这个人刚拿过一张」。
#:
#: 刻意**只做内存限流、不做持久**：配对卡不是安全边界 —— 白名单判定在
#: :meth:`ChannelService.handle` 的第一行、一个字都没动。重复发一张只是
#: 难看，不是危险，不值得为它引入一份跨重启状态。
_PAIRING_RATE_LIMIT_SECONDS = 3600.0

#: 卡片按钮**允许合成哪些命令**（设计文档 11.9.8「卡片按钮 → 合成命令」）。
#:
#: **刻意只放四条**：三个状态迁移 ＋ 一个采纳。按钮 ``value`` 是客户端
#: 回传的，而 :meth:`ChannelService.handle`` 见 ``/`` 开头就当命令派发 ——
#: 照单全收等于开一个「点一下就能执行任意命令」的口子，伪造载荷即可借桥接
#: 跑到 ``/merge``、``/role-del``、``/delegate`` 上。
#:
#: 设计文档 11.8.1 引的官方警告是同一件事：*不要试图枚举所有危险命令，
#: 要用**窄白名单***。所以这里是白名单而不是黑名单：新增按钮要**显式**
#: 加一行，而不是「没被列出来就自动放行」。
#:
#: 前三条都只改 ``state``，且真伪由 :meth:`TaskService.set_state` 自己校验
#: （``ALLOWED_TRANSITIONS`` + 不变式），非法迁移会报错而不会静默改坏数据。
#:
#: ``/accept`` 是 2026-10-17 加的第四条，理由与前三条不同 —— 它是**补一个
#: 断掉的闭环**：委派产出被 ``create_draft`` 落成 DRAFT 后，飞书文案写着
#: 「待你验收」，但 ``accept`` 的唯一调用点在终端，于是承诺在飞书、兑现
#: 在另一个终端（违反 12.1.1「一份能力一份实现」）。
#: 它安全：只改 artifact 状态，不碰代码、不改组织结构，且真伪由
#: :meth:`ArtifactService.accept` 自己校验（任务下最多一个 ACCEPTED）。
_CARD_COMMAND_ALLOWLIST: frozenset[str] = frozenset({
    "/start", "/done", "/pause", "/accept",
    # 情境建议按钮（V1.235）：记完事务后的「下一步加工」。
    # /steps、/draft 都带对象 id（按钮载荷里必有），/pending 无参列出
    # 待处理清单 —— 只读，不带对象。
    "/steps", "/draft", "/pending",
    # 会话抽屉（V1.251）：``/session <会话id>`` = 切到那条线。载荷里的 id
    # 是我们自己发卡时写进去的，而这条路**只改「这个位置指着哪条会话」**，
    # 撤得回（再点一次就回来），不碰事务、不碰组织结构、不触发本地执行。
    # 与 /done /pause 同一条「可逆才放进白名单」的判据。
    "/session",
})

#: 允许**不带对象 id** 的命令。载荷校验用：其余白名单命令的 id 缺失
#: 直接拒（没有对象的 ``/done`` 是噪声），``/pending`` 天生无参。
_CARD_IDLESS_COMMANDS: frozenset[str] = frozenset({"/pending"})

#: 身份探测失败后的重试退避（秒）。取值抄 openclaw 的
#: ``monitor.bot-identity.ts``：1min → 2min → 5min → 10min → 15min。
#:
#: 为什么要有：探测失败的**表现**是「群里 @ 它永远不回」，而启动日志里
#: 只有一行告警 —— 用户很难联想到「重启一下就好了」，于是要么一直等，
#: 要么去查完全无关的方向（权限？网络？白名单？）。
#: 网络抖动、飞书临时故障这类**瞬时**原因，重试就能自愈。
#: 配置错误（Secret 填错）重试确实没用，但那种情况跑 ``doctor`` 一眼就看到，
#: 不该由这个线程替用户猜。
#:
#: 刻意不设成「密集重试」：探测是网络请求，短间隔既容易撞上飞书的频率限制，
#: 也会在日志里刷出一片失败，看着像出了大事。
_IDENTITY_RETRY_DELAYS: tuple[float, ...] = (60.0, 120.0, 300.0, 600.0, 900.0)


def _safe_attachment_name(name: str) -> str:
    """把附件名压成可安全做文件名的串。

    飞书的 ``file_name`` 可能带路径分隔符、冒号等会污染落盘路径的字符，
    必须剥掉。同时限制长度，免得一条长文件名把路径顶爆。
    """
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (name or "").strip())
    cleaned = cleaned.strip(". ")
    return cleaned[:120] if cleaned else ""


def _download_fail_reason(exc: Exception) -> str:
    """下载失败回执里给人看的一句话原因。**照实说，不猜。**

    V1.233 之前回执写死「多半没联网或没权限」，真机那次实际是端点用错
    （HTTP 400）—— 用户照着去查自家网络，方向就是错的。这里把异常翻成
    一句短人话：网络不通说网络不通，飞书拒了就说它拒了；细节（code/msg）
    留在日志里，不往聊天里倒机器话。
    """
    text = str(exc)
    if "连不上飞书" in text:
        return "连不上飞书，像是网络问题"
    matched = re.search(r"HTTP (\d+)", text)
    if matched:
        return f"飞书接口回了 HTTP {matched.group(1)}"
    return "飞书那边没给文件"


@dataclass(frozen=True, slots=True)
class ReceivedAttachment:
    """一次「收下附件」的结果：**给用户看的说明** + 读到的正文。

    为什么不是直接返回字符串：说明（``note``）要发出去，而正文（``doc``）
    要喂给模型 —— 两件东西同一次动作产生，传两个返回值会让调用方担心
    「这次只拿到一半」。合成一个对象，谁要哪半谁取。

    ``doc`` 只有**文本类文件**才有：图片没有文字层（那是视觉能力的活），
    下载失败时也没有（字节都没拿到）。
    """

    #: 给用户看的一句话（已排除字节数、本机路径、飞书 media_key 这类机器话）
    note: str
    #: 抽正文的结果。**``None`` = 根本没有正文可抽**（图片 / 下载就没成）；
    #: 非 ``None`` 但 ``.ok`` 为假 = 读不出字（扫描件 / 加密 / 格式不支持）。
    #:
    #: 这两种必须分得开：前者的下一步是查网络与权限，后者是另存格式 ——
    #: 混成一个 ``None`` 会把网络问题说成格式问题。
    doc: "Any | None" = None
    #: 落盘位置。**只有真拿到字节才有** —— 识图要它（V1.227），下载失败时
    #: 为 ``None``：那时盘上只有一份 ``.meta.json`` 引用，没有图可读。
    path: Path | None = None


#: 入站消息的**时效窗口**（秒）。晚到超过它的消息判为重投残件，直接忽略。
#:
#: 取值依据：飞书长连接只对**未确认**的事件做重投，重投发生在秒~分钟级；
#: 真正的用户新消息从发送到送达远小于它。取 10 分钟是放宽一档的保守值
#: —— 宁可漏掉极端离线积压的旧消息（用户重发即可），不可重复处理一条
#: 重投（重复建事务正是 11.9.2 要防的事）。与 :mod:`.dedup` 的 24h TTL
#: 是两道独立的闸：那道挡「同键重投」，这道挡「无键重投」。
STALE_MESSAGE_SECONDS = 600


def _event_seconds(create_time: str) -> "float | None":
    """把飞书的毫秒字符串（``"1730000000000"``）折成秒。缺/坏返回 ``None``。

    返回 ``None`` = 没有可信的创建时刻，时效窗口**放弃判定**（退回旧行为），
    而不是把坏时间当成「刚发生」—— 后者会把真消息误杀。
    """
    if not create_time:
        return None
    try:
        return float(create_time) / 1000.0
    except ValueError as exc:
        log.warning("【_event_seconds】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        return None


class FeishuBridge:
    """把飞书消息接到本地助手上。**不直接持有 SDK 客户端**，只管路由。"""

    def __init__(
        self,
        channel,
        sender,
        config: FeishuConfig,
        *,
        bot_open_id: str | None = None,
        reporter: StatusReporter | None = None,
        home: "Path | None" = None,
        pending: "PendingService | None" = None,
        principal: "PrincipalService | None" = None,
        clock: "Callable[[], float] | None" = None,
    ) -> None:
        """
        ``bot_open_id`` 是 bot 自己的 ``open_id``，**群聊 @ 门控的唯一依据**。

        传 ``None``（探测失败）时门控**失败关闭**：群里带 @ 的消息一律不响应。
        这时必须由调用方在启动时**显著告警**，否则用户会对着沉默的 bot 猜。
        见设计方案 11.9.1。

        ``reporter`` 用来把「最近见过谁」写进状态文件，供控制面显示 ——
        白名单最难的就是「不知道该填什么」，界面直接列出实际 ID 就绕过了。
        不传则不记（离线测试与 FakeBridge 都不需要）。

        ``pending`` 是待处理收集器（11.18）。收下的附件除了落盘，还要
        进这条队列等用户显式澄清 —— 不传（离线测试）时只落盘不入队，
        行为与 V1.48 一致：**收下但不建事务**这条纪律两种情况下都成立。

        ``clock`` 是时效窗口（11.9.2）用的钟，**必须可注入** —— 测试用
        FrozenClock 驱动「消息晚到多久算过期」，真钟一跑测试就没法离线了。

        ``principal`` 是身份表（架构文档 §10 Step 0）。**只用来「认人」，
        不用来「放行」**：谁能指挥本机仍由 ``channel.is_allowed``（白名单）
        说了算，两件事不能合成一件 —— 白名单外的人也该在审计里留下
        「某某来过」，而不是一片空白。不传（离线测试）则不记身份。
        """
        self.channel = channel
        self.sender = sender
        # 每发出一条**新消息**就登记它是话题根（V1.245）。挂在发送器上而不是
        # 逐个发卡点手写：漏一处不会报错，只会在「用户在那张卡下面回一句」时
        # 掉进新会话 —— 那种错看着像分桶坏了，其实是一行登记没写。
        #
        # 取 `getattr` 是因为测试替身里有几个 channel 只管白名单与派发，
        # **不做会话分桶**；它们没有这个方法，也就没有「登记」这件事可说。
        # 生产路径上的 `ChannelService` 一定有它（`test_bridge_wires_the_hook`
        # 钉住「接上了」）。
        hook = getattr(channel, "remember_card_root", None)
        if sender is not None and hook is not None:
            sender.on_sent = hook
        self.config = config
        self.bot_open_id = bot_open_id or None
        self.reporter = reporter
        self._principal = principal
        self._clock = time.time if clock is None else clock
        #: 状态目录（config.json / 附件落盘都在这下面）。``None`` 时落盘用
        #: ``state_home(None)`` 重新解析，与 ``build_app`` 同一条规则。
        self._home = home
        #: 待处理收集器。``None`` = 不落队（只落盘），见 __init__ 文档。
        self._pending = pending
        self._seen_senders: dict[str, dict[str, object]] = {}
        #: 「最近给这个 open_id 发过配对卡」的时刻。**内存态、刻意不落盘**。
        #:
        #: 为什么需要它：陌生人的 ``event_id`` **不进**去重表（设计文档 11.9.2
        #: 白名单检查必须在去重之前，否则陌生人能拿垃圾事件把表撑爆），所以
        #: 重投事件时 :meth:`ChannelService.handle` 会**再拒一次**，而没有
        #: 任何东西记住「已经给过卡」—— 于是对方每重投一次就多收一张卡。
        #:
        #: 为什么是「按 open_id 限流」而不是「按 event_id 去重」：后者的键
        #: 我们**故意不记**（见上），而前者只需要知道「这个人刚拿过一张」。
        #:
        #: 刻意**只做限流不做持久**：配对卡不是安全边界（白名单判定在
        #: :meth:`ChannelService.handle` 第一行，一个字都没动），重复发一张
        #: 只是难看，不是危险。所以不值得为它引入一份跨重启状态。
        self._pairing_sent_at: dict[str, float] = {}
        self._queue: queue.Queue[IncomingMessage | None] = queue.Queue(
            maxsize=_QUEUE_MAX
        )
        self._worker: threading.Thread | None = None
        self._reminder: threading.Thread | None = None
        self._stop = threading.Event()

    # -- 入口 --------------------------------------------------------------- #
    def start_worker(self) -> None:
        self._worker = threading.Thread(
            target=self._run_worker, name="feishu-worker", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)          # 叫醒正在阻塞的 take()

    # -- 回调：必须秒回 ----------------------------------------------------- #
    def on_message(self, event: Any) -> None:
        """长连接回调。**必须 3 秒内返回**，所以只解析 + 入队。"""
        try:
            parsed = from_sdk_event(event, bot_open_id=self.bot_open_id)
        except Exception:                # 解析器也不许把回调搞崩
            log.exception("解析飞书事件失败")
            return
        if parsed is None:
            return                      # 不是收消息事件，静默跳过
        if isinstance(parsed, Ignored):
            log.info("忽略一条消息：%s", parsed.reason)
            # **同时把实际结构打出来。** from_sdk_event 是照文档写的，
            # 从没在真实事件上验证过 —— 万一结构对不上，光有「缺 message」
            # 这句话是查不出根因的，机器人只会安静地不理人。
            # 只列属性名不列值：事件里有消息正文和 open_id，那是隐私。
            log.info("实际结构：%s", describe_sdk_shape(event))
            return
        # 群里必须 @ **bot 自己** 才响应 —— 否则整群聊天都会被我插嘴。
        # 判据是身份比对，不是「@ 了某个东西就算」（见设计方案 11.9.1）。
        # ``mention_note`` 带着具体原因，@ 了别人和身份未知要能分开看：
        # 前者是正常的，后者是配置问题、不修就一直不响应。
        if parsed.is_group and not parsed.mentioned:
            log.info(parsed.mention_note or "群里未 @ 机器人，不响应")
            return
        # 记下「这个人在事件里带了哪些 ID」，供界面显示（见 record_sender）。
        #
        # 刻意放在**群聊门控之后**：这里只记「主动找过 bot 的人」，不记
        # 群里所有成员。否则这张表会变成一份群成员名单 —— 既没用到
        # （要授权的是找过它的人），又让人不必要地知道自己被记了。
        #
        # 必须在**白名单之前**记：白名单没配好的人正是最需要看到自己 ID
        # 的那批人 —— 漏了他们，用户就只能去日志里翻。
        if self.reporter is not None:
            record_sender(self._seen_senders, parsed)
            self.reporter.update(**{SEEN_SENDERS_KEY: dict(self._seen_senders)})
        try:
            self._queue.put_nowait(parsed)
        except queue.Full:
            dropped = self._get_nowait()
            log.warning("队列满，丢掉最旧的一条：%s", dropped.text[:20] if dropped else "")

    def _note_identity(self, msg: IncomingMessage) -> None:
        """认人：这张脸是谁。**只记不拦**（见 ``__init__`` 的 ``principal``）。

        为什么写日志而不是存在 msg 上：审计的回答是「谁在什么时候问过什么」，
        它必须落在一个**事后翻得到**的地方。飞书日志正是那个地方。
        为什么带 user_id（UUID）而不是只带名字：名字会重、会改；
        跨通道比对（同一个人在 Web / 飞书 / 业务系统各问一句）靠的就是它。

        未登记**不是错误**，是一句事实 —— 不登记的人照样能过白名单
        （白名单和身份表是两件事），只是查不到「他是谁」。
        """

        # 用 getattr 而不是直读 self._principal：这个方法排在 _process 最前面，
        # 是每条消息的必经之路。认人只是「记一笔」，它不该因为桥是被别的方式
        # 拼出来的（测试里 __new__ 手工塞字段、将来别的装配路径）就没有属性、
        # 把整条消息链打断。没注入 principal 就是「不认识人」，与「未登记」同义。
        principal = getattr(self, "_principal", None)
        if principal is None or not msg.sender_open_id:
            return
        alias = f"feishu:{msg.sender_open_id}"
        try:
            user = principal.resolve(alias)
        except Exception:  # noqa: BLE001 - 认不出人不许拖垮消息处理
            log.exception("解析发送者身份失败（alias=%s）", alias)
            return
        if user is None:
            log.info("【身份】%s 未登记（不在身份表里）", alias)
            return
        faces = ",".join(ln.alias_id for ln in principal.aliases(user.id))
        log.info(
            "【身份】%s → %s user_id=%s 脸=[%s]",
            alias, user.display_name or "(未填显示名)", user.id, faces,
        )

    def _get_nowait(self) -> IncomingMessage | None:
        try:
            return self._queue.get_nowait()
        except queue.Empty:
            # 队列空是**正常状态**，不是错误（V1.513）。
            log.debug("【_get_nowait】队列空")
            return None

    # -- 工作线程 ----------------------------------------------------------- #
    def _run_worker(self) -> None:
        idle = 0
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                # 一秒内没有新消息 = **正常空闲**（V1.513）。
                #
                # 以前这里是 ``log.warning(..., exc_info=True)``：空闲时每秒
                # 一条 WARNING 外带整段 traceback，日志被撑到 5 MB，真正的
                # 错误埋在里面 —— 查一次「它为什么没回复」要先翻掉几万行
                # 噪声，而噪声本身一个字都不说明问题。
                #
                # 改 DEBUG 还不够：本仓的桥接是 DEBUG 级别，每秒一行同样能
                # 把文件刷到几 MB。所以**每分钟留一行**——它的唯一用途是回答
                # 「工作线程还活着吗」，一秒一条并不能多回答任何问题。
                idle += 1
                if idle % 60 == 0:
                    log.debug("工作线程已空闲 %d 秒（无新消息）", idle)
                continue
            idle = 0
            if item is None:
                break
            try:
                self._process(item)
            except Exception:
                # 一条消息处理失败不能拖垮整个通道。
                log.exception("处理消息时出错")
            finally:
                self._queue.task_done()

    def _route_answer(self, msg) -> str | None:
        """这条消息是否应该当作提问的**答案**。不是则返回 ``None``。

        返回值一律是“要回给人的话”（空字符串 = 已记下，不回话）。

        ## 这里是**新增的远程输入路径** —— 所以两个硬约束

        1. **命令永远优先**：以 ``/`` 开头的不当答案。否则用户被逼着
           回答问题，连命令都打不上 —— 而 ``/skip-question`` 这个退出通道
           依赖它能被识别。
        2. **只能写问答槽位**：调用的是 ``put_answer``，它只填答案槽位。
           打字**绝不能**回到 ``resolve``（那才是批准授权）——两路之间
           没有任何连线，所以一条消息最多能「回答问题」，绝不能
           「批准授权」。
        """
        if msg.unsupported_type:
            return None                      # 非文字不当答案
        text = (msg.text or "").strip()
        if not text:
            return None
        if text.startswith("/") and not text.startswith(SKIP_QUESTION):
            return None                      # 命令优先 —— 退出通道

        if _card_conn is None:
            return None                      # 没带库 = 不能落盘，不能猜
        from ..services.approval import ApprovalStore

        store = ApprovalStore(_card_conn, clock=_card_clock)
        who = msg.sender_open_id or ""
        # V1.90：**先按话题归属**，再退回「取最新一条」。
        #
        # 用户在哪条委派的话题里说话，``root_id`` 就指向那张进度卡
        # （真机实证：话题里每条消息的 root_id/parent_id 都是根消息），
        # 而发卡时把它记进了 ``pending_approvals.thread_root``（delegate
        # 传 reply_to → record_card）。所以在话题里答题是**确定**归属的。
        #
        # 话题里没有对应提问时**不退回**「最新一条」：那等于把这句话写进
        # 另一条委派的问答槽位 —— 替人答错题，比不答更坏。这时返回 None，
        # 消息照常走命令/闲聊路径（fail-closed，同 11.19.5 的一贯口径）。
        root = (getattr(msg, "root_id", "") or "").strip()
        pending = store.pending_question_for(who, thread_root=root or None)
        if pending is None:
            return None                      # 没有挂起的提问 → 不拦

        skipping = text.startswith(SKIP_QUESTION)
        total = len(pending.spec["questions"])
        slot = store.put_answer(
            pending.credential,
            SKIP_ANSWER_TEXT if skipping else text,
            answered_by=who,
        )
        # 跳过必须**填满所有尚空的槽位**。
        #
        # 端到端测试等到的：`put_answer` 只填一个槽，所以两问的提问
        # 跳过一次只留下第 2 个空槽，执行器仍然卡在 `wait_answer(1)`。
        # 而卡上写着「不想回答可以回 /skip-question」—— 三个问题就得打三次，
        # 那不是退出通道，是小型得到。
        while skipping and slot is not None and slot < total - 1:
            slot = store.put_answer(
                pending.credential, SKIP_ANSWER_TEXT, answered_by=who,
            )
        if slot is None:
            log.info("【提问】记不上（凭据=%s）", pending.credential)
            return ("这条答案没记上 —— 可能已过期，"
                    "或不是发起那条委派的人。")

        done = store.is_complete(pending.credential)
        log.info("【提问】凭据=%s 第 %d/%d 问：%s（%s）",
                 pending.credential, slot + 1, total,
                 "跳过" if skipping else "已收到答案", who)
        # 跳过与回答必须**分开说**。
        #
        # `is_complete` 的含义是「没有空槽位」，**不是「人回答过」**。
        # 用它选文案，就会对一个全部跳过的提问说「全部答完」——
        # 那与卡上承诺了退出通道又不给人说是跳过，属于同一类夸大。
        if done:
            if skipping:
                return (f"已跳过这 {total} 个问题，不阻它。"
                        "它会按「没有答案」继续（或自己放弃）。")
            return (f"收到了，这 {total} 个问题全部答完。"
                    "它继续干活。")
        return (f"收到了（第 {slot + 1}/{total} 问）。还有 "
                f"{total - slot - 1} 个问题，直接回消息答。")

    #: 显式要菜单的说法。**刻意不含 ``/help``** —— 它是文档里写明的
    #: 权威命令表，覆盖它等于用一个更差的版本换掉已经能用的东西。
    _MENU_COMMANDS = ("/menu", "/菜单", "/start-menu")

    #: 招呼封闭集的唯一真源在 :mod:`freeagent.services.intent`，Web 与飞书共用，
    #: 不再两处各写一份（同一契约两把尺子是 V1.229 修过的漂移坑）。
    #: 「菜单」「帮助」「怎么用」这类同时是常见名词的词另走
    #: :attr:`_MENU_RE_NOUN`，与招呼严格分开。

    #: 「我有哪些角色」这类查询的**封闭说法**。原先是「句中含『角色』
    #: 且有『什么/哪些』」的包含匹配，于是「帮我看下角色有什么权限」
    #: 「这个角色有什么用」都被吞成角色选择卡。角色名属于用户数据，
    #: 问的是**某个**角色的用途时不该弹一张「选你的角色」的卡。
    _MENU_RE_ROLES = re.compile(
        r"^(?:(?:你|我|咱|您)(?:的)?)?"
        r"(?:有(?:哪些|什么|几个)|有哪些|有什么|都有(?:哪些|什么)?|列一下|看看)?"
        r"角色(?:脉络)?"
        r"(?:有(?:哪些|什么|几个)|有哪些|有什么)?"
        r"(?:呢|吧|呀|啊|吗)?[？?！!。.~～]*$"
    )

    #: 「菜单」「帮助」「怎么用」这类词同时是常见名词：只有**整句就是
    #: 来要菜单／帮助**时才算菜单消息，绝不做包含匹配。
    #: 允许前面加「请/给/看/要」等轻动词、后面加语气词与标点，
    #: 但「左侧菜单中，模具寿命看板…」这种任务句必须落到派发。
    _MENU_RE_NOUN = re.compile(
        r"^(?:(?:请|麻烦|给|发|来|看|要|打开|显示|一下|我))*"
        r"(?:你能做什么|能做什么|怎么用|菜单|帮助)"
        r"(?:呢|吧|呀|啊|一下|吗)?[？?！!。.~～]*$"
    )

    @classmethod
    def _is_menu_noun(cls, text: str) -> bool:
        """名词性的「菜单／帮助／怎么用」：整句匹配（见 :attr:`_MENU_RE_NOUN`）。"""
        return cls._MENU_RE_NOUN.match(text.strip()) is not None

    def _send_entry_menu(self, msg) -> None:
        """把入口菜单卡发进聊天窗口。发卡失败只记日志，不抛。

        以人为本的第一屏（V1.230）：**主体是语言，按钮是可选捷径**。
        标题直接告诉对方「直接用说话的就好」，卡片退到「也可以点这里」。
        历史上这里叫「要做什么？」，把选择压到用户身上 —— 而用户明明
        已经用一句话说清了要做什么，只是那句话被关键词误吞了（V1.228）。

        V1.251：**有上一条线时，第一项是「接着上次说」**。豆包让人上瘾的
        是「打开就有延续感」，而这里原来每次都是从零开始的一张菜单 ——
        用户要切回去得先想起 ``/session``。这一项只在**已经有第二条线**
        时出现：只有一条线时它指向的就是脚下这条，「接着」这个词在那里
        是假的。
        """
        try:
            items = _menu_entries()
            resume = self._resume_entry(msg)
            if resume is not None:
                items.insert(0, resume)
            send_menu_card(
                self.sender,
                open_id=msg.sender_open_id,
                subject="你想做什么，直接说就行",
                items=items,
                note="一句话说给我听就好；下面这些只是常用入口，不点也没关系。",
                chat_id=msg.chat_id,
            )
            # 登记由 `FeishuSender.on_sent` 统一做（V1.245）—— 这张卡是
            # 用户最常「在下面回一句」的那一张，但不再需要在这里手写一次：
            # 发卡点各写一行，漏一处就掉一条线，而漏了不会报错。
            log.info("【菜单】已发入口卡：chat=%s", msg.chat_id)
        except Exception:
            log.warning("【菜单】发入口卡失败", exc_info=True)

    def _resume_entry(self, msg) -> tuple[str, str] | None:
        """入口卡第一项：「接着「<上一条>」说」；没有第二条线时 ``None``。

        判据只有两条：**读得到库**、**这条 chat 之外还有一条没归档的线**。
        刻意不按通道筛（V1.247：会话是对象），也不猜「哪条更重要」——
        取最近更新的那条，因为那是用户最后一次说话的地方。

        读不到就返回 ``None``（这张菜单照常发出，只是少一项）——
        入口卡是门面，**不能因为一次读数失败就整张不发**。
        """
        log_ = getattr(getattr(self, "channel", None), "app", None)
        if log_ is None:
            return None
        log_ = getattr(log_, "conversations", None)
        try:
            root = (getattr(msg, "root_id", "") or "").strip()
            key = self.channel.conversation_key(msg.chat_id, root)
            cur = log_.by_key(self.channel.channel, key)
            rows = [
                c for c in log_.list_recent(limit=6)
                if not c.archived_at and (cur is None or c.id != cur.id)
            ]
        except Exception:  # noqa: BLE001 - 门面不为读数失败陪葬
            log.debug("【菜单】读会话失败，入口卡少一项", exc_info=True)
            return None
        if not rows:
            return None
        title = (rows[0].title or "未命名")[:12]
        return (f"接着「{title}」说", "sessions")

    @classmethod
    def _menu_kind(cls, text: str) -> str | None:
        """这句话要不要走菜单。``None`` = 不是菜单消息。

        **纯判断，不碰任何外部状态。** 这一步刻意放在白名单与去重之前：
        若对「不是菜单」的消息也去调 :meth:`Deduplicator.is_duplicate`，
        那条事件就被提前记下了，接着 ``channel.handle`` 会把自己刚记的那条
        当成重投而拒掉 —— 于是**每一条普通消息都会被当重复事件拒绝**。
        所以「先分类，再过闸门」的顺序是硬要求，不是风格问题。
        """
        low = text.lower()
        if low in cls._MENU_COMMANDS:
            return "menu"
        if cls._MENU_RE_ROLES.match(text.strip()) is not None:
            return "roles"
        if cls._is_menu_noun(text):
            return "menu"
        return None

    def _focus_of(self, msg) -> FocusState:
        """读出这个人此刻的会话焦点（只读，不写任何状态）。

        两个前提分别取自两处既有状态，且**都在各自路由里会再查一次**——
        这里重复读是故意的：焦点只用于「决定走哪条路由」，真正的状态消费
        （填简报 / 写答案槽位）仍由那条路由自己做，避免两处都改状态而打架。

        - 简报：:mod:`brief_pending` 的纯内存快照，直接 ``peek``；
        - 提问：:class:`ApprovalStore.pending_question_for`，需要库连接。
          没带库（测试替身 / 未装配）时不算有提问，交回 IDLE 走标准路径。

        话题归属与 ``_route_answer`` 同一把尺子（``root_id`` 优先），否则
        焦点会说「有提问」而路由说「没有」，两条路由对同一句话有分歧。
        """
        from .conversation import FocusState

        who = msg.sender_open_id or ""
        has_brief = brief_pending.peek(who) is not None

        has_question = False
        if _card_conn is not None:
            try:
                from ..services.approval import ApprovalStore

                store = ApprovalStore(_card_conn, clock=_card_clock)
                root = (getattr(msg, "root_id", "") or "").strip()
                has_question = store.pending_question_for(
                    who, thread_root=root or None,
                ) is not None
            except Exception:  # noqa: BLE001 - 判焦点失败就当没有，交回标准路径
                log.debug("【焦点】查挂起提问失败，按无提问处理", exc_info=True)

        return focus_of(who, has_brief=has_brief, has_question=has_question)

    def _route_menu(self, msg) -> str | None:
        """这句话是否应该在进派发逻辑**之前**被菜单接走。

        返回值口径与 :meth:`_route_answer` 一致：``None`` = 不拦，
        空串 = 已处理且不用再回话，非空 = 已处理且要把这段话回过去。

        ## 为什么必须在这里拦，而不是让 ``channel.handle`` 自己处理

        实测踩到的：用户说「你有什么角色？」，而当时挂着一条待答的提问，
        于是这句话被 :meth:`_route_answer` **当成答案吃掉**了 ——
        用户问的是「有哪些角色」，系统收到的是「答案：你有什么角色？」。
        这类「我没在派发」的菜单／角色查询，菜单先给一个明确落点。

        **招呼不在此拦截**：寒暄放行到 ``channel.handle``，由能力路由的模型
        主路径接起（认得才带上对面称呼）。历史上「你好」曾落进角色澄清，
        那是主路径未修时的止血；如今主路径已修好，菜单不再前置把寒暄短路
        成一张卡片 —— 否则模型压根没看到这句话，又退回规则应答的老路。

        ## 白名单与去重：菜单插在前面，所以这两道闸门要自己补

        两道闸门原本都在 :meth:`ChannelService.handle` 里面，而菜单插在它
        **前面** —— 于是菜单路径把它们一起绕过了。两个实测后果：

        1. **白名单外的人发「你好」也会收到菜单卡。** 回一句就等于向陌生人
           确认「这里有个 bot 在跑」，而那正是白名单要挡的泄露面。
        2. **飞书重连重投同一事件时，菜单卡会再发一遍。** 去重表是在
           ``handle`` 里写的，菜单压根没走到那里。

        所以这里显式补上，与 :meth:`_capture_unsupported` 同一把尺子 ——
        不能因为「这条路径不发敏感内容」就省掉闸门：泄露面不取决于内容，
        取决于「对方知道这里有个东西在回话」。
        """
        if msg.unsupported_type:
            return None
        text = (msg.text or "").strip()
        if not text:
            return None

        kind = self._menu_kind(text)
        if kind is None:
            return None                      # 不是菜单消息：一个字都不记

        # ── 到这里已确定要发菜单，以下两道闸门必须在**发任何东西之前** ──
        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，菜单不回：%s",
                self.channel.allowlist_mismatch(msg.sender_ids),
            )
            # 交回 ``channel.handle`` 走标准拒绝路径：它会拒，而且**不说话**
            #（不在白名单的人连提示都不该收，见 :meth:`_capture_unsupported`）。
            return None

        key = msg.dedup_key
        if key and self.channel.dedup.is_duplicate(key):
            log.info("重复事件（%r），不重复发菜单", key)
            return ""                        # 已处理过，静默
        if not key:
            # 绝不能静默跳过：没有键就无法去重，重投会把菜单卡再发一遍。
            log.warning(
                "这条菜单消息既无 event_id 也无 message_id，**无法去重**；"
                "若被飞书重投，菜单卡会重复发出（event_id=%r message_id=%r）",
                msg.event_id, msg.message_id,
            )

        plan = _menu_dispatch(kind)
        if plan.get("menu"):
            # 「我能做什么」打字路径：与按钮路径**发同一张卡**
            # （同一个 _send_capability_card、同一份 plan["menu"]）。
            problem = _send_capability_card(
                self.sender, open_id=msg.sender_open_id,
                chat_id=msg.chat_id, items=plan["menu"],
            )
            return problem or ""          # 发不出去才说原因，发出去就不必再回话
        if plan.get("roles"):
            return self._send_role_card(msg)
        text = plan.get("text")
        if text:
            # 入口卡那一项在表里是空的（它只给按钮、不给正文），所以这里
            # 实际只会有将来的表项落进来。留着是为了加新项时不必改这里。
            return text
        self._send_entry_menu(msg)
        return ""                            # 卡已说明一切，不必再回文字

    def _route_action_hint(self, msg) -> str | None:
        """这句话像不像「某条事务做完了 / 开工了」？像就发一张**确认卡**。

        返回值口径同 :meth:`_route_menu`：``None`` 不拦、空串已处理不发言、
        非空是要回出去的话。

        ## 为什么只发卡、不直接执行

        一句话里的动词与「哪条事务」都不是确凿的。这一层做的是**识别 +
        摆按钮**：点一下才生效，而按钮走的仍是 ``_run_card_command`` 那条
        老白名单。少写一步「直接改」，就少一类「一句话改错了数据」。

        ## 三道闸门必须在发卡之前

        这条路径与 :meth:`_route_menu` 一样绕过了 ``channel.handle``，而
        白名单与去重都住在那里。少一道的后果很具体：群里任何人对 bot 说一句
        「周报做完了」，bot 就弹一张卡 —— 那正是白名单要挡的泄露面。

        ## 认不出就原样放行

        ``match_open_task`` 返回 ``None``（没匹配 / 两条一样像 / 库读不到）
        时**一个字都不发**，交回正常流程：这句话多半就是想新建一条事务。
        「漏判」只是没被特殊处理，「错判」才是改错数据 —— 代价不对称。
        """
        if msg.unsupported_type:
            return None
        text = (msg.text or "").strip()
        if not text:
            return None
        hit = action_hint(text)
        if hit is None:
            return None

        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，动作提示不发：%s",
                self.channel.allowlist_mismatch(msg.sender_ids),
            )
            return None
        key = msg.dedup_key
        if key and self.channel.dedup.is_duplicate(key):
            return ""                        # 已处理过，静默

        target = match_open_task(text)
        if target is not None:
            task_id, title, state = target
            try:
                send_task_action_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    title=title,
                    task_id=task_id,
                    chat_id=msg.chat_id,
                    state=state,
                    prompt=f"你说的是这条吗？（「{hit[1]}」）",
                )
            except Exception:  # noqa: BLE001 - 发卡失败要能退回正常流程
                log.warning("【动作提示】发确认卡失败，交回正常流程", exc_info=True)
                return None
            log.info("【动作提示】已发确认卡：task=%s 命中=%r",
                     task_id[:8], hit[1])
            return ""                        # 卡已说明一切，不必再回文字

        # 分不出是哪一条（并列最像 / 一条都不像）：**把候选摆出来让人点**。
        # 这正是「命令改成选择」那一半 —— 用户说了动作、没说对象，该点不该猜。
        picks = pick_task_candidates(text)
        if not picks:
            return None                      # 库里没有未结束事务：多半想新建
        problem = _send_task_pick_card(
            self.sender, open_id=msg.sender_open_id, chat_id=msg.chat_id,
            items=picks, said=hit[1],
        )
        if problem is not None:
            return None                      # 发不出去 → 交回正常流程，别吞话
        log.info("【动作提示】已发选择卡：%d 条候选（命中=%r）", len(picks), hit[1])
        return ""

    def _route_brief(self, msg) -> str | None:
        """这句话是不是「待填简报」的正文（第 5 步）。``None`` = 不拦。

        返回值口径与 :meth:`_route_menu` 一致：``None`` = 不拦，
        空串 = 已处理且不用再回话，非空 = 已处理且要把这段话回过去。

        ## 为什么插在 ``channel.handle`` 之前

        四段选完后用户说的那句话**必然**是简报，而 ``channel.handle``
        第一件事就是意图分类 —— 于是「了解最新开发进度」会被判成
        「查某条事务的进展」，而用户当天没排事务，回了「没找到你说的是
        哪一条」。把「这句话是简报还是提问」从**意图分类**降级为
        **流程状态**，正是第 5 步的全部意义。

        ## 白名单与去重：插在前面，所以这两道闸门要自己补

        与 :meth:`_route_menu` 完全同因（见那段注释）：两道闸门原本都在
        ``handle`` 里，插在它前面就一起绕过了。两个后果：

        1. **白名单外的人发简报也会被消费。** 回一句就等于向陌生人确认
           「这里有个 bot」，而那正是白名单要挡的泄露面。
        2. **飞书重连重投同一条消息时，会再发一张确认卡。** 去重表是在
           ``handle`` 里写的，简报路径压根没走到那里 —— 而第一次已经
           ``fill_brief`` 并发卡，第二次 ``peek`` 仍在，于是**再发一张**。
           这是本段最容易漏的坑，所以下面**必须**把 ``dedup_key`` 记进去重表。
        """
        if msg.unsupported_type:
            return None
        text = (msg.text or "").strip()
        if not text:
            return None

        who = msg.sender_open_id or ""

        # 命令优先：以 ``/`` 开头的不当简报，**顺手清掉待填态** ——
        # 用户改主意去打命令了，那份快照就该作废（否则下一条普通文字
        # 会被当成简报，而用户其实已经不在第 5 步了）。
        if text.startswith("/"):
            brief_pending.discard(who)
            return None                      # 继续往下走 channel.handle

        entry = brief_pending.peek(who)
        if entry is None:
            return None                      # 不在待填态：一个字都不记

        # 纯招呼不消费成简报：人在第 5 步随口打个招呼，不该被写进委派正文
        # （那是"看着成功"的最坏失败形状）。放行给主路径接起，待填态保留，
        # 下一句正经简报照常填。这里只是流程内不吞寒暄的窄保护，措辞仍由模型。
        from ..services.intent import is_greeting
        if is_greeting(text):
            return None

        # 确认卡已经发过（简报已填）：此刻这句不是在交简报，而是卡等点
        # 确认期间插进来的一句话。**不覆盖待定点的委派快照**，放行给正常
        # 理解；卡仍在原处等用户点（#36）。否则「你觉得呢」会被写成委派
        # 简报、还重发一张被改坏的确认卡。
        if entry.brief:
            return None

        # ── 到这里已确定要消费简报，以下两道闸门必须在**发任何东西之前** ──
        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，简报不消费也不回话：%s",
                self.channel.allowlist_mismatch(msg.sender_ids),
            )
            # 刻意返回空串（已处理、不回话）而**不是** None：None 会交回
            # ``channel.handle``，而它对白名单外的人会回一句「没有权限。」
            # —— 那正是「向陌生人确认这里有个 bot」。这里要的是**真静默**。
            return ""

        key = msg.dedup_key
        if key and self.channel.dedup.is_duplicate(key):
            log.info("重复事件（%r），不重复消费简报", key)
            return ""                        # 已处理过，静默
        if not key:
            log.warning(
                "这条简报消息既无 event_id 也无 message_id，**无法去重**；"
                "若被飞书重投，会重复发确认卡（event_id=%r message_id=%r）",
                msg.event_id, msg.message_id,
            )

        entry = brief_pending.fill_brief(who, text)
        if entry is None:
            # 竞态：peek 之后、fill 之前被清掉了（例如同一会话另一条命令）。
            # 不猜，静默交回 handle。
            return None

        self._send_brief_confirm(msg, entry)
        return ""                            # 卡已说明一切，不必再回文字

    def _route_intake(self, msg) -> str | None:
        """这句话是不是在接「一句话起手」的追问，或是一句新的起手输入。``None`` = 不拦。

        两条进入路径：

        1. **主动点按钮**：用户点「让它改代码（说一句就行）」后 :func:`intake.arm`
           存了会话，此后这个人说的下一句必然是起手输入（首句或追问回答），
           不再过 ``channel.handle`` 的意图分类 —— 与 :meth:`_route_brief` 同一
           把尺子：**流程状态优先于意图猜测**。
        2. **懒 arm（V1.255）**：没点按钮、直接在入口卡下面打了一句话，也先试
           一次委派识别。认出是委派（缺字段追问 / 认全走确认卡）就当场建会话；
           不像委派就放行给正常理解，不留会话、不卡住。

        ## 为什么这里也调模型，却不违反「不在每句话自动识别」

        点按钮那条路，arm 的触发是**用户主动点按钮**——他明确表达了「我要委派」。
        懒 arm 那条路只在 IDLE、且其他路由（问答 / 菜单 / 简报 / 捕获）都没接住
        时才试一次；判定不像委派立刻放行。这与「每条普通对话白花一次模型请求」
        仍有区别：方向是定向解析，不是无差别拦截。而且只有**首句**调模型；追问
        的回答按规则消费（见 :func:`services.delegate_intake.plan` 的 ``carry``
        分支），不重复计费。

        ## 白名单与去重：插在前面，两道闸门自己补

        与 :meth:`_route_brief` 完全同因，逐条照做。此外命令（``/`` 开头）
        优先并清掉起手态 —— 用户改主意去打命令，会话就该作废。
        """
        if msg.unsupported_type:
            return None
        text = (msg.text or "").strip()
        if not text:
            return None
        who = msg.sender_open_id or ""

        if text.startswith("/"):
            intake.discard(who)
            return None                      # 命令优先，交回 channel.handle

        session = intake.peek(who)

        # 判定唯一真源：Web 与飞书共用 services.delegate_intake.plan。
        from ..services import delegate_intake

        app = getattr(self.channel, "app", None)
        view = getattr(getattr(app, "chat", None), "capabilities", None)
        llm = getattr(app, "llm", None)

        if session is None:
            # 懒 arm 只在 IDLE 下试：待填简报 / 待回答提问时，那句话是交那条
            # 流程的，不能被委派识别抢走（否则简报被吞进起手会话）。
            if self._focus_of(msg).focus is not Focus.IDLE:
                return None

            # 白名单先于模型请求；但**去重刻意延后到确认起手之后** —— 若放行
            # 前就把这句记进去重表，后面的 _route_brief 会判成重复而跳过，
            # 简报就这么被吞掉了（真机回归踩过）。
            #
            # 白名单外**不在这里静默**：交回 ``channel.handle`` 走标准拒绝，
            # 回一句「没有权限。」（与 :meth:`_route_menu` 同一把尺子）。
            # 在这里 ``return ""`` 会把陌生人的首句吞成无回执，连拒绝都收不到。
            if not self.channel.is_allowed(msg.sender_ids):
                log.info("发送者不在白名单，起手交回标准拒绝：%s",
                         self.channel.allowlist_mismatch(msg.sender_ids))
                return None

            plan = delegate_intake.plan(text, view, llm, carry=None)
            if not _intake_delegation_started(plan):
                # 不像委派（含无项目 / 无模型 / 模型报错 / 空句）：不留会话，
                # 放行给 channel.handle 走正常理解。
                return None

            key = msg.dedup_key
            if key and self.channel.dedup.is_duplicate(key):
                log.info("重复事件（%r），不重复消费起手输入", key)
                return ""
            if not key:
                log.warning(
                    "这条起手消息既无 event_id 也无 message_id，**无法去重**；"
                    "若被飞书重投，会重复追问（event_id=%r message_id=%r）",
                    msg.event_id, msg.message_id,
                )
            intake.arm(who, chat_id=msg.chat_id)
            session = intake.peek(who)
        else:
            # 已完成态（确认卡已发，等用户点）：这句改说别的。先清起手态并
            # **放行给正常理解**，这里不记去重键、不消费 —— 若在这里把键记进
            # 去重表，下游 _route_brief / channel.handle 会把同一条消息判成
            # 重复事件静默吞掉（#36）。重投仍由 handle 自己的去重闸门挡。
            if intake.is_done(session):
                intake.discard(who)
                return None

            # 既有起手态且仍在追问：闸门白名单 + 去重（顺序不能反，见 _route_brief）。
            if not self.channel.is_allowed(msg.sender_ids):
                log.info("发送者不在白名单，起手不消费也不回话：%s",
                         self.channel.allowlist_mismatch(msg.sender_ids))
                return ""
            key = msg.dedup_key
            if key and self.channel.dedup.is_duplicate(key):
                log.info("重复事件（%r），不重复消费起手输入", key)
                return ""
            if not key:
                log.warning(
                    "这条起手消息既无 event_id 也无 message_id，**无法去重**；"
                    "若被飞书重投，会重复追问（event_id=%r message_id=%r）",
                    msg.event_id, msg.message_id,
                )
            plan = delegate_intake.plan(
                text, view, llm,
                carry=session.carry,
            )

        # 还缺字段 / 追问没匹配上：写回 carry，回追问文案，保持会话等下一句。
        # carry 的形状与 Web 端点一致（need/project/brief），不另造字段。
        #
        # **有 need 就走追问，哪怕 reason 非空**：「项目没认出来」在
        # delegate_intake 里是 ``reason="unmatched_project"`` 且 ``need="project"``
        # —— 它是追问的一环，不是失败。若按 reason 清态，用户答错一个项目名
        # 就被踢出流程，得从头点按钮再来，而正确做法是再问一次。
        if plan.need:
            intake.advance(who, carry={
                "need": plan.need, "project": plan.project, "brief": plan.brief,
            })
            return plan.question

        # 没认出来 / 前提没齐（need 空但 reason 非空）：如实说原因，清掉会话，
        # 不再追问 —— 不能留着会话让用户在死循环里打转。
        if plan.reason and not plan.recognized:
            intake.discard(who)
            return plan.question or "没认出这句话，再试一次。"

        # 认全了：**标记完成而非删除**，把识别到的项目/简报 arm 成待填简报
        # 快照，走既有确认卡链路 —— 不造第二套委派实现。
        #
        # 标记完成（不删）是为了挡重投：飞书重连会重投这条消息，若此刻删了
        # 会话，重投那句找不到会话就漏回 channel.handle，被意图分类当成一条
        # 新事务。留 done 标记让重投在上面的去重闸门被静默挡掉。
        intake.mark_done(who)
        project = plan.directory or plan.project
        try:
            brief_pending.arm(
                who, project=project,
                model=self._oc_default("model"),
                agent=self._oc_default("agent"),
                variant=self._oc_default("variant"),
                chat_id=msg.chat_id,
            )
        except ValueError:
            return "没有身份标识，没法建委派。"
        # 简报已在快照里，直接发确认卡（复用 _route_brief 的同一段）。
        entry = brief_pending.fill_brief(who, plan.brief)
        if entry is not None:
            self._send_brief_confirm(msg, entry)
        return ""

    @staticmethod
    def _oc_default(stage: str) -> str:
        """当前选型里某一阶段的默认值（一句话起手没让人逐段挑时用）。

        读不到 / 没选过就空串 —— 确认卡会如实显示，不会替用户编一个模型。
        """
        try:
            return str(getattr(_oc_load_selection(), stage, "") or "")
        except Exception:  # noqa: BLE001 - 默认值读不到不该让起手崩掉
            return ""

    def _route_capture(self, msg) -> str | None:
        """这条是不是飞书长文本录入口（``/capture`` / ``/mail``）？``None`` = 不拦。

        返回值口径与 :meth:`_route_menu` 一致：``None`` = 不拦，
        空串 = 已处理且不用再回话，非空 = 已处理且要把这段话回过去。

        ## 为什么在 ``channel.handle`` 之前

        飞书没有终端那种「多行粘贴」—— 长文本录入口的形态是**命令带内容**：
        ``/capture`` 后直接附多行文本（按行切成多条进待处理队列），
        ``/mail`` 后附邮件正文（整段一条，首行当标题）。两者都走同一个服务层
        入口（``PendingService.capture_batch`` / ``capture_text``），与 CLI /
        Web 一份能力一份实现。**只入队，不建事务**（11.18：澄清由用户显式
        触发），所以必须在 ``channel.handle`` 之前拦 —— 否则 `「/capture 周三…」
        会被意图分类当成建事务的话来解析。

        ## 白名单与去重：插在前面，所以这两道闸门要自己补

        与 :meth:`_route_menu` 完全同因（见那段注释）：两道闸门原本都在
        ``handle`` 里，插在它前面就一起绕过了。白名单外的人回一句话等于向
        陌生人确认「这里有个 bot」；而 ``is_duplicate`` 一次调用即完成
        「查重 + 记下」—— 首次返回 ``False`` 已写表，重投返回 ``True`` 跳过。
        """
        if msg.unsupported_type:
            return None
        text = (msg.text or "").strip()
        if not text:
            return None
        lines = [ln.strip() for ln in text.splitlines()]
        if not lines:
            return None
        cmd = lines[0]
        if cmd not in ("/capture", "/mail"):
            return None
        body_lines = [ln for ln in lines[1:] if ln]
        body = "\n".join(body_lines)

        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，%r 不消费也不回话：%s",
                cmd, self.channel.allowlist_mismatch(msg.sender_ids),
            )
            return ""                        # 真静默：None 会交回 handle 回「没有权限」

        key = msg.dedup_key
        if key and self.channel.dedup.is_duplicate(key):
            log.info("重复事件（%r），不重复入队（key=%s）", cmd, key)
            return ""
        if not key:
            log.warning(
                "这条 %r 消息既无 event_id 也无 message_id，**无法去重**；"
                "若被飞书重投，会重复入队（chat=%s）",
                cmd, msg.chat_id,
            )

        if not body:
            # 命令单独一行（没带内容）：回用法，不建状态 —— 不猜用户想倒什么。
            hint = (
                "批量倾倒：/capture 后直接附文本，每行一条进待处理队列。"
                "例如：\n/capture\n周三和张总确认合同\n周四交季度报告"
                if cmd == "/capture"
                else "邮件：/mail 后直接附邮件正文，整段一条进待处理队列（首行当标题）。"
            )
            return hint

        try:
            if cmd == "/capture":
                with self._db_lock():
                    items = self._pending.capture_batch(
                        source="feishu", text=body
                    )
                return (
                    f"已入待处理队列 {len(items)} 条 → 用「待处理」查看并澄清。"
                )
            with self._db_lock():
                item = self._pending.capture_text(
                    source="mail", text=body, name=body_lines[0]
                )
            return f"已收进待处理队列 1 条（{item.name}）→ 「待处理」查看并澄清。"
        except Exception:  # noqa: BLE001 - 入队是辅助步骤，不许把回复搞崩
            log.exception("飞书 %r 入队失败（chat=%s）", cmd, msg.chat_id)
            return "入待处理队列失败（详见日志）；文本没丢，可稍后再试。"

    def _send_brief_confirm(self, msg, entry) -> None:
        """收到简报后发确认卡。**发卡失败只记日志，不抛** —— 简报已填进
        快照，用户重发一次即可；抛出去会连带吃掉这条消息的处理。

        ``role`` 按**现有规则预览**：读第一条角色（纯读，不复制
        ``_create_delegation`` 的判定逻辑）。没有角色就如实写在卡上 ——
        建委派时会被拒，提前说清比事后丢回一个失败有用。
        """
        from .sender import BriefPreview, send_brief_confirm_card

        role = ""
        if _card_channel is not None:
            try:
                roles = _card_channel.app.roles.list_roles()
                role = roles[0].name if roles else ""
            except Exception:  # noqa: BLE001 - 读角色失败不该让简报发不出去
                log.warning("【简报】读角色失败，确认卡按「没有脉络」渲染",
                            exc_info=True)
        if not role:
            role = "（没有脉络，建委派时会被拒）"

        preview = BriefPreview(
            project=entry.project, agent=entry.agent, model=entry.model,
            variant=entry.variant, role=role, brief=entry.brief,
        )
        try:
            send_brief_confirm_card(
                self.sender, open_id=msg.sender_open_id,
                subject="确认建这条委派？", preview=preview, chat_id=msg.chat_id,
            )
        except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
            log.warning("【简报】确认卡发不出去（chat=%s）", msg.chat_id,
                        exc_info=True)

    def _send_role_card(self, msg, *, open_id=None, chat_id=None) -> str:
        """打字路径的入口。**转手** :func:`_send_role_card_via`，不自己实现。

        刻意薄到只有一次调用：这一层存在的唯一理由是打字路径手里有 ``msg``、
        而那份共享实现要的是 ``open_id`` / ``chat_id``。一旦在这里再写一遍
        发卡逻辑，就又是第二份实现（设计文档 12.1.3）。

        ## 这里必须做一次 ``None`` → ``""`` 的转换

        两层的「不说话」约定**不一样**，而这个差异是有原因的：

        - 按钮路径（:func:`_run_menu`）拿到 ``None`` 就 return，**不回话**
        - 打字路径（:meth:`_route_menu`）用 ``""`` 表示「已处理、不用回话」，
          而 ``None`` 在那一层是**「没拦到」** —— 会继续往下走、交给
          ``channel.handle``

        所以这里若直接把 ``None`` 透传上去，「你有什么角色？」就会**穿透
        菜单回到派发 machinery** —— 也就是 12.1.3 修的那个分叉原样复发。
        两条既有测试当场抓住了它（`test_role_query_becomes_a_role_card`、
        `test_menu_short_circuits_before_dispatch`）。

        教训记下来：**在注释里写下「要做什么」不等于做了。** 上一版我把
        这句转换写进了 docstring 却没实现，而测试抓到的正是这个缺口。
        """
        problem = _send_role_card_via(
            sender=self.sender,
            open_id=open_id if open_id is not None else msg.sender_open_id,
            chat_id=chat_id if chat_id is not None else msg.chat_id,
        )
        return "" if problem is None else problem

    def _root_is_known(self, root_id: str) -> bool:
        """这个话题根我们认得吗（V1.241）。

        认得 = 「我们发的卡」或「已经建过会话的用户话题」。认得就不必反查
        发送者 —— 那是多一次接口调用，而话题里每条消息都会带 `root_id`，
        一句一查等于把每句话都变慢。
        """
        log = getattr(self.app, "conversations", None)
        if log is None or not root_id:
            return False
        channel = getattr(self.channel, "channel", "feishu")
        return (
            log.owner_of_root(root_id) is not None
            or log.by_key(channel, root_id) is not None
        )

    def _process(self, msg: IncomingMessage) -> None:
        # 认人先于一切（架构文档 §10 Step 0 的验收：同一人用飞书和业务系统
        # 各问一句，审计里归到同一个 user_id）。放在最前面而不是白名单之后：
        # 重投残件、白名单外的人也都该在审计里留下痕迹 —— 否则「这条是谁发的」
        # 在事后完全无从回答。
        self._note_identity(msg)
        ## 时效窗口（11.9.2）：晚到太久的一律不算数
        #
        # 去重挡的是「同一把键来两次」，但键**可能双双缺失**（实测发生过），
        # 且去重表损坏隔离后会以空表重启 —— 那时重投就是「新消息」。
        # 创建时刻是**不依赖任何 id** 的最后防线：晚到超过窗口的消息判为
        # 重投残件，直接忽略。
        #
        # **为什么不回话**：能晚到这么久的消息几乎必然是重投（原投早已
        # 处理并回复过），再回一句等于替重投又刷一次屏。证据进日志。
        created = _event_seconds(msg.create_time)
        if created is not None and self._clock() - created > STALE_MESSAGE_SECONDS:
            log.warning(
                "这条消息创建于 %.0f 秒前，超过时效窗口 %ss —— 判为重投残件，"
                "忽略（chat=%s event_id=%r message_id=%r）",
                max(self._clock() - created, 0.0), STALE_MESSAGE_SECONDS,
                msg.chat_id, msg.event_id, msg.message_id,
            )
            return
        if msg.unsupported_type:
            # 不支持的消息类型：回一句提示，但**绝不进派发逻辑**。
            # 见设计方案 11.9.1「不支持的消息类型要回一句提示，不能沉默」。
            #
            # 语音是唯一的例外（V1.511）：它**有内容**，只是一层壳。转成文字
            # 之后就该走文字那条路 —— 在车上说一句，与打一行字是同一件事。
            # 转不成 / 没配转写时落回 ``_capture_unsupported``：照旧收下。
            if msg.unsupported_type == "audio" and self._answer_with_voice(msg):
                return
            self._capture_unsupported(msg)
            return
        # 去重键用 ``msg.dedup_key``（``event_id`` → ``message_id`` 兜底），
        # **不是** ``msg.event_id or None``。
        #
        # 踩过的坑（实测撞出来的，不是推的）：飞书**确实会**投递不带
        # ``event_id`` 的事件。那种情况下传 None 进去，
        # ``ChannelService.handle`` 里的去重整段被跳过 —— 而飞书重连时会
        # **重投**事件，于是同一条消息会**再建一次事务**。
        #
        # 证据：实测收到一条消息、处理成功、也回了话，但去重表条目数没动，
        # 说明那次的 ``event_id`` 是空的、去重压根没跑。
        #
        # 这个坑在非文字那条路径上**已经修过一次**（见 :meth:`_capture_unsupported`
        # 的注释），当时只改了那一处，文字这条漏了 —— 同一个坑要踩两次。
        # ``dedup_key`` 这个属性就是为此存在的（设计方案 11.9.2）。
        key = msg.dedup_key
        if not key:
            # 绝不能静默跳过（和 :meth:`_capture_unsupported` 同一把尺）：
            # 没有键就无法去重，重投会重复建事务，而用户只看到「怎么有两条」。
            log.warning(
                "这条消息既无 event_id 也无 message_id，**无法去重**；"
                "若被飞书重投，会重复处理（chat=%s，event_id=%r message_id=%r）",
                msg.chat_id, msg.event_id, msg.message_id,
            )
        # ── 统一会话焦点（V1.230）：一句话该按什么解释，由**状态**决定 ──
        #
        # 以前这里是五条各自为政的路由，每条消息都重新猜一遍意图；其中
        # menu / action_hint 用关键词猜，是「正经任务被吞」的根因（V1.228/229
        # 一直在给那两把尺子打补丁）。现在先算一次焦点（conversation.py），
        # 让「用户此刻在哪一步」成为路由的第一判定来源：
        #
        # - ANSWER：有挂起的委派提问 → 这一句是答案（命令仍优先）；
        # - BRIEF：四段选完 → 这一句**必然**是简报，哪怕含「菜单」「你好」；
        # - IDLE：没有活动流程 → 才轮到菜单/动作提示/派发这些**猜测**路径。
        #
        # 焦点的两个前提取自既有状态（brief_pending / pending_question），
        # 本处只读不写，不造第二份状态。命令（``/``）在两条路由内部都优先，
        # 所以焦点不会劫持命令。
        focus = self._focus_of(msg)
        log.info("【焦点】判定为 %s（who=%s，原因=%s）",
                 focus.focus.value, msg.sender_open_id, focus.reason)
        # 【收到】一行（V1.513）：**每一句到底进没进来**要能事后回答。
        #
        # 实测踩到的场面：用户说「我发了 7 条」，库里只多一条流水，日志里
        # 只有三个「焦点 idle」—— 那三个事件既没有回复记录也没有异常，于是
        # 「没收到」与「回了卡但没说话」两种完全不同的原因长得一模一样。
        # 这一行把 type/字数/会话/话题根摆在一起，两条路立刻分开。
        # **不打任何正文**（与「已回复」那条同一把尺）：字数加时间足够把
        # 手机上的那几句对上号，而私事一个字都不进日志。
        log.info(
            "【收到】type=%s 共%d字（chat=%s root=%s）",
            msg.unsupported_type or "text",
            len(msg.text or ""),
            msg.chat_id,
            (getattr(msg, "root_id", "") or "-"),
        )

        # 先问：这条是不是回答提问的文字。命令优先，非文字不答。
        answered = self._route_answer(msg)
        if answered is not None:
            if answered:
                # 走现有的发送口径，不自己新建一个。
                try:
                    self.sender.send_text(msg.chat_id, answered)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回复提问回执失败（chat=%s）", msg.chat_id)
            return

        # 再问：这句话要不要走菜单。**必须在 channel.handle 之前** ——
        # 「你有什么角色」这类菜单／角色查询不是派发；让派发 machinery 去
        # 处理，换来的就是一张用户从没申请过的表（详见 :meth:`_route_menu`）。
        #
        # **招呼不在菜单这一刀拦**：寒暄放行进主路径，由模型接起。待填简报
        # 态下随口一句，由 :meth:`_route_brief` 按流程状态判断（焦点维度），
        # 不靠菜单前置截胡。菜单管「是不是在查能力/角色」，焦点管「这句要
        # 不要改事务状态」，两条各管各的，不能互斥。
        menu = self._route_menu(msg)
        if menu is not None:
            if menu:
                try:
                    self.sender.send_text(msg.chat_id, menu)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回菜单提示失败（chat=%s）", msg.chat_id)
            return

        # 再问：这句话是不是在接「一句话起手」的追问（V1.231）。
        # 用户点了「让它改代码（说一句就行）」后，下一句由 _route_intake
        # 认项目 + brief，缺啥追问啥。**必须在 channel.handle 之前**：
        # 那句话会被意图分类当成普通派发，而不是起手输入。
        intake_reply = self._route_intake(msg)
        if intake_reply is not None:
            if intake_reply:
                try:
                    self.sender.send_text(msg.chat_id, intake_reply)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回起手提示失败（chat=%s）", msg.chat_id)
            return

        # 再问：这句话是不是「待填简报」的正文（第 5 步）。
        #
        # **必须插在 channel.handle 之前**：四段选完后用户说的那句话
        # **必然**是简报，而 channel.handle 第一件事就是意图分类 ——
        # 于是「了解最新开发进度」会被判成「查某条事务的进展」，而用户
        # 当天没排事务，回了「没找到你说的是哪一条」。把「这句话是简报
        # 还是提问」从**意图分类**降级为**流程状态**，正是第 5 步的意义。
        #
        # 代价是这里绕过了 handle 里的白名单与去重两道闸门，所以
        # :meth:`_route_brief` 自己补（与 :meth:`_route_menu` 同一把尺子）。
        brief = self._route_brief(msg)
        if brief is not None:
            if brief:
                try:
                    self.sender.send_text(msg.chat_id, brief)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回简报提示失败（chat=%s）", msg.chat_id)
            return

        # 再问：这是不是飞书长文本录入口（/capture、/mail）。**必须在
        # channel.handle 之前** —— 否则「/capture 周三…」会被意图分类当成建
        # 事务的话来解析。与 _route_brief 同一把尺子（流程状态优先于意图分类）。
        capture = self._route_capture(msg)
        if capture is not None:
            if capture:
                try:
                    self.sender.send_text(msg.chat_id, capture)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回捕获提示失败（chat=%s）", msg.chat_id)
            return

        # 再问：这句话是不是在报告某条事务的状态（「周报做完了」）。
        #
        # **必须在 channel.handle 之前**：那句话会被意图分类当成「新建一条
        # 事务」——于是库里多出一条叫「周报做完了」的待办，而用户以为它被
        # 标成完成了。这一层只做识别 + 摆按钮，点一下才改状态。
        #
        # 同样只在 IDLE 下猜（V1.230）：等简报时说「这个做完了」是在交简报，
        # 不是要改某条事务的状态。焦点不清就摆动作卡，等于把简报又吞一次。
        hint = None if focus.focus is not Focus.IDLE else self._route_action_hint(msg)
        if hint is not None:
            if hint:
                try:
                    self.sender.send_text(msg.chat_id, hint)
                except Exception:  # noqa: BLE001 - 回复失败不得拖垮处理
                    log.exception("回动作提示失败（chat=%s）", msg.chat_id)
            return

        # ---- 附件**先收下**，再派发（V1.225 调序） ---------------------
        #
        # 用户真实用法是「把文件拖进输入框 → 打一句要干什么 → 一次发送」。
        # 这句话的意思**依赖文件**：先派发再收附件，等于让人回答「总结这份
        # 报告」时报告还没到 —— V1.224 就是这个顺序，代价是模型只能对着
        # 文件名瞎答，或者干脆把「总结这份报告」记成一条待办。
        #
        # 两道闸门必须先过（与模块级纪律一致，顺序不能反）：
        # - **白名单**：不能让陌生人靠发文件触发下载（那是让别人消耗你的
        #   带宽与磁盘）；
        # - **去重**：飞书重投一次就会在待处理队列里多一条，而用户只看到
        #   「怎么有两份」。
        #
        # 这里记过去重之后，下面的 ``channel.handle`` **必须传
        # ``event_id=None``** —— 否则它会再记一次、把当前这条判成重复，
        # 症状是「文件收下了，但那句话一个字都没回」。
        received: ReceivedAttachment | None = None
        if msg.attachment is not None and self.channel.is_allowed(msg.sender_ids):
            if key and self.channel.dedup.is_duplicate(key):
                log.info(
                    "重复事件（附件 %r），不重复收下（key=%s）",
                    msg.attachment.name, key,
                )
                return
            received = self._receive_attachment(msg, key)
            # 图片走**视觉**能力，而不是抽正文（V1.227）：图没有文字层，
            # 「抽不出字」不等于「看不懂」。白名单与去重已在上面过完。
            if received is not None and self._answer_with_image(msg, received):
                return

        # 文件 + 一句话：**读得出来就直接答**（对齐「拖个文件进来说一句」）。
        #
        # 只在「附件是文件、有正文、用户那句话不是命令」时接管：
        # - 图片已在上面交给视觉能力（没配视觉才落到这里「收下 + 回话」）；
        # - 命令（``/pending`` 等）优先于读文件 —— 用户发文件时顺手敲个命令，
        #   他想的是执行命令，不是让模型读文件。
        attachment = msg.attachment
        if (
            received is not None
            and attachment is not None
            and attachment.type != "image"
            and msg.text.strip()
            and not msg.text.strip().startswith("/")
        ):
            if received.doc is not None and received.doc.ok:
                self._answer_with_document(msg, received)
                return
            if received.doc is None:
                # 下载就没成：``note`` 已经说清了原因（联网 / 权限），
                # 不派发、也不再补一句「没读出文字」—— 那句话会把网络问题
                # 说成格式问题，用户会去另存一遍文件，然后发现还是不行。
                log.info(
                    "附件没收下来（%s），不派发那句话：%s",
                    attachment.name, msg.text[:40],
                )
                self.sender.send_text(msg.chat_id, received.note)
                return
            # 读不出字（扫描件 / 老式 .doc / 加密 / 不支持的格式）：
            # **不派发**。派发的后果是「帮我总结这份合同」被记成一条待办，
            # 而用户以为文件被读了 —— 那是最坏的失败形状：看着成功。
            log.info(
                "附件读不出文字（%s），不派发那句话：%s",
                attachment.name, msg.text[:40],
            )
            self.sender.send_text(
                msg.chat_id,
                f"{received.note}\n\n"
                "这份文件我没读成文字，所以不敢就它下结论。"
                "把它另存成 Word(.docx) / Excel(.xlsx)，或把关键内容贴成文字发我。",
            )
            return

        # 只在**不认识这个根**时才反查一次发送者（多一次接口调用，见
        # `FeishuSender.message_sender`）。认识的根（我们自己发的卡）不走这里。
        root = (getattr(msg, "root_id", "") or "").strip()
        root_sender = ""
        if root and not self._root_is_known(root):
            root_sender = self.sender.message_sender(root)
        reply = self.channel.handle(
            msg.chat_id, msg.sender_ids, msg.text,
            # 附件先收那条路已经记过去重，这里不能再记一次（见上面的说明）。
            event_id=None if received is not None else (key or None),
            # V1.241：这句话属于哪条会话 —— 话题里说的话与主聊天流分开。
            # 键由服务层算（四条第 1—2 条要查库），桥接只把 `root_id` 和
            # 「根消息是谁发的」递过去。
            conversation_key=self.channel.conversation_key(
                msg.chat_id, root,
                root_sender=root_sender,
                sender_open_id=msg.sender_open_id or "",
            ),
        )
        if reply.denied:
            # **被拒时必须打出发送者的每一层标识 + 白名单内容。**
            #
            # 理由很实际：白名单填错时的表现是「bot 一句话都不回」，而用户
            # 拿不到任何可操作的信息。原先只打一个 open_id，够用但不够 —— 换过
            # 飞书应用之后 open_id 变了，光看它无法判断「是它变了」还是
            # 「我配错了」。把双方的对照一起打出来，这一行就成了自证。
            #
            # 仍然**不打用户的消息正文** —— 正文可能有隐私内容，而排查
            # 「谁被拒了」只需要身份。
            #
            # 但要把**bot 自己那句回复**带上：``denied`` 有四种来源
            # （白名单 / 重复事件 / 空输入 / 通道不支持 ``/quit``），
            # 而这一行原来一律写成「发送者不在白名单」—— 四种里只有一种
            # 真是白名单。排查空输入时看到「不在白名单」，会误判成白名单
            # 配错了，而那与白名单毫无关系（实测踩过：日志与原因不符，
            # 查的方向整个是错的）。
            #
            # 带上之后一眼可分：``没有权限。``= 白名单，``''``= 重复事件，
            # ``说点什么吧。``= 空输入。记的是**回复**不是用户输入，
            # 所以不违反上面那条隐私规矩。
            detail = self.channel.allowlist_mismatch(msg.sender_ids)
            if msg.event_id:
                log.info(
                    "未派发（bot 回复=%r）：%s（%s，event_id=%s）",
                    reply.text[:40], msg.sender_label, detail, msg.event_id,
                )
            else:
                log.info(
                    "未派发（bot 回复=%r）：%s（%s）",
                    reply.text[:40], msg.sender_label, detail,
                )
            # 白名单被拒时，**私聊**里额外给一张配对卡（设计文档 11.9.8）。
            #
            # 为什么不改那句「没有权限。」：它是既有行为，有测试锁着，
            # 而且**它说得对** —— 这个人现在确实没权限。配对卡是**追加**的
            # 一条出路，不是把拒绝换成同意。
            #
            # ⚠️ 群里**绝不发**：群里发卡等于向全群确认「这里有个 bot」，
            # 而那正是白名单要挡的泄露面（设计文档 11.9.1 边界 2）。
            if reply.deny_reason == "allowlist" and not msg.is_group:
                self._maybe_send_pairing_card(msg)
            if not reply.text:
                return                    # 重复事件：静默，不打扰
        elif not reply.text:
            # **没被拒、却算出空回复** —— 这是异常，必须出声。
            #
            # 踩过的坑（真在飞书里撞出来的）：原先空回复一律 `return`，和
            # 「重复事件」混在一起。可那正是 ``ChannelService._run`` 少绑一次
            # ``repl.out`` 时的症状 —— **同一会话第 2 条起全部沉默**。
            # 两个缺陷叠在一起：症状是沉默，沉默又不留日志，于是**完全无法
            # 被诊断**，我为此白查了一轮。
            #
            # 所以这里分开：重复事件是**预期**（``denied=True``），空回复是
            # **不该发生**，后者要 warning。
            log.warning(
                "处理了消息却算出**空回复**，已不给用户回任何话（chat=%s，"
                "发送者=%s，event_id=%s）。这是异常不是重复事件 —— "
                "若用户说「发了没反应」，先看这里。",
                msg.chat_id, msg.sender_label, msg.event_id,
            )
            return
        else:
            # 成功也**必须留痕**。原先成功时一行都不打，于是「bot 回了什么 /
            # 到底回了没有」在日志里完全不可见 —— 用户报「没反应」时，
            # 日志是空的，和「消息压根没到」长得一模一样。
            #
            # 只记元信息、**不记正文**：回复里会带用户自己的话（任务标题等），
            # 而这个文件明确不打消息正文（见上面「被拒」分支的说明）。
            # 排查「回了没有 / 回了多长」不需要正文。
            log.info(
                "已回复：chat=%s，发送者=%s，%d 字",
                msg.chat_id, msg.sender_label, len(reply.text),
            )

        # 图文一起发（post 带正文 + 附件）里的附件在**派发之前**已经收下
        # （见上面的「附件先收下」）。说明拼在回复**前面**：先看到文件收下，
        # 再看到指令结果，和豆包的呈现顺序一致。
        if not reply.denied and received is not None:
            reply = replace(reply, text=f"{received.note}\n\n{reply.text}")
            log.info(
                "附件收下说明已并入回复（chat=%s，发送者=%s）",
                msg.chat_id, msg.sender_label,
            )

        # **有只读选项时改发按钮卡**（设计文档 12.1.1 的 A 方案）。
        #
        # 只在 ``CLARIFY`` 时才有选项 —— 那是「我没把握，请选一个」的时刻，
        # 也就是唯一值得花一次交互成本去问的时刻。正常回答照旧发纯文本，
        # 否则飞书会变成「每条消息一张卡」。
        #
        # 卡片里**仍然把正文也发一遍**（``send_text``），因为发卡可能失败，
        # 而「点了没反应」比「多点一次」糟得多。
        if reply.plan_confirm:
            # Plan → Build 的确认卡（设计文档 12.7.2）。
            #
            # **与下面的选项卡分开**：那张是「我没把握，请选一个」——
            # 只读、无副作用。这张点了**会建事务**，是写操作。混在一起
            # 就没法判断该不该走审批凭据，而漏判的后果是「点一下就建了」。
            from .sender import send_plan_confirm_card

            try:
                send_plan_confirm_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    subject="确认执行这些？",
                    plan_lines=reply.plan_confirm,
                    chat_id=msg.chat_id,
                )
                log.info("已发确认卡：chat=%s，%d 条待确认",
                         msg.chat_id, len(reply.plan_confirm))
            except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
                log.warning("发确认卡失败，回退成纯文本", exc_info=True)
        if reply.task_action:
            # **事务动作卡**（设计文档 11.9.8）：`/delegate` 建好委派之后，
            # 正文已经说了「确认要派的话：/start<id>」—— 那是要用户**手打**
            # 的一条命令。这张卡就是那句话的按钮版。
            #
            # 刻意**排在选项卡之后**：两者互斥（选项卡只在 CLARIFY 时有，
            # 动作卡只在 `/delegate` 后有），真同时出现时两张都发比二选一诚实。
            #
            # 正文**照发**（上面已经 `send_text` 了）：发卡可能失败，而
            # 「点了没反应」比「多点一次」糟得多。
            task_id, title, state_label = reply.task_action
            try:
                send_task_action_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    title=title,
                    task_id=task_id,
                    chat_id=msg.chat_id,
                    state=state_label,
                )
                log.info("已发事务动作卡：chat=%s，task=%s", msg.chat_id, task_id[:8])
            except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
                log.warning("发事务动作卡失败，正文已说过 /start，不影响使用",
                            exc_info=True)
        if reply.suggestions:
            # **情境建议卡**（V1.235）：记完事务后附「拆步骤 / 出个骨架」
            # 按钮 —— 那句话以前是回执里的一行命令教学，违背 V1.231
            # 「主体是语言，选择是辅助」。按钮内部合成命令，用户永远
            # 不见 ``/draft`` 长什么样。
            #
            # 排在动作卡之后、选项卡之前：同为「这条回复的附属卡」，
            # 失败同口径 —— 正文照发，卡丢了只是少个捷径。
            try:
                send_suggestion_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    # 抬头由 Repl 给（V1.251）：会话抽屉那一屏要说「会话」，
                    # 不能沿用「下一步」—— 卡面说一句与它做的事无关的话，
                    # 比不说更费解。空串时退回原来那句（行为不变）。
                    note=reply.suggestions_note
                    or "下一步（点一下就行，也可以直接说）：",
                    items=reply.suggestions,
                    chat_id=msg.chat_id,
                )
                log.info("已发情境建议卡：chat=%s，%d 项",
                         msg.chat_id, len(reply.suggestions))
            except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
                log.warning("发情境建议卡失败，正文照旧", exc_info=True)
        if reply.choices:
            from .sender import send_view_choice_card

            try:
                send_view_choice_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    subject="你要看哪个？",
                    choices=reply.choices,
                    chat_id=msg.chat_id,
                )
                log.info("已发选项卡：chat=%s，%d 个选项", msg.chat_id,
                         len(reply.choices))
            except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
                log.warning("发选项卡失败，回退成纯文本", exc_info=True)
        # **``/help`` 发卡**（V1.206）：50 多条命令原先是**一整段文本**，
        # 飞书虽然会自动折成「展开」，但那份清单只能从头读到尾 ——
        # 而命令本来就分成 8 组，天然该是 8 个折叠面板。
        #
        # 只认**纯 ``/help``**：带参数或夹在别的话里的仍旧走文本。
        # 理由是这里的判据只能看输入串，而「顺口问一句」被一张大卡盖住
        # 比「多读两屏」糟得多（L5：文案不是契约，所以按用户输入判，
        # 不按回复文本的形状判）。
        if _wants_help_card(msg.text):
            try:
                send_help_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    chat_id=msg.chat_id,
                )
                # Plan 模式下 ``/help`` 前面还有一句「当前：Plan 模式……」，
                # 卡片里没有它 —— 丢了就等于没说，所以单独补一句。
                #
                # ⚠️ 判「有没有前缀」只能用**结尾匹配**，不能用 ``str.replace``：
                # 真机踩过 —— ``reply.text`` 与 ``render_help()`` 首尾空白不同，
                # ``replace`` 匹配不上，``prefix`` 就成了整份命令表，
                # 于是「卡片 + 全文」各发一条，同一句说两遍。
                body = reply.text.strip()
                full = render_help().strip()
                if body != full and not body.endswith(full):
                    # 拼法变了（``_cmd_help`` 改了写法）。不猜：抛出去让外层
                    # 回退成纯文本 —— 宁可这次不发卡，也不许发错或发两遍。
                    raise ValueError("帮助正文的前缀无法识别，回退成纯文本")
                prefix = body[: len(body) - len(full)].strip()
                if prefix:
                    self.sender.send_text(msg.chat_id, prefix)
                log.info("已发帮助卡：chat=%s", msg.chat_id)
                return
            except Exception:  # noqa: BLE001 - 发卡失败必须回退，不能没反应
                log.warning("发帮助卡失败，回退成纯文本", exc_info=True)
        self.sender.send_text(msg.chat_id, reply.text)

    def _maybe_send_pairing_card(self, msg: IncomingMessage) -> None:
        """陌生**私聊**里给一张配对卡（设计文档 11.9.8）。

        ## 它**不是**放行，是给一条出路

        白名单判定在 :meth:`ChannelService.handle` 第一行、一个字都没动；
        这张卡只解决「**怎么拿到 open_id**」，而白名单为空仍然拒绝启动
        （:func:`freeagent.feishu.config.check_ready`）。所以「配对」与
        「不配对」的用户，权限完全一样。

        ## 绝不抛出去

        发卡失败只记日志。这条路在 :meth:`_process` 的**拒绝分支**里，
        抛出去会连带吃掉那条既有的「没有权限。」回复 —— 而那条回复有测试
        锁着、且它是对的。**新增能力不该有能力让旧能力坏掉。**

        ## 为什么按 open_id 限流而不是按 event_id 去重

        见 :data:`_PAIRING_RATE_LIMIT_SECONDS` 的说明：陌生人的
        ``event_id`` 故意不记（11.9.2），所以只能记「这个人刚拿过一张」。
        """
        open_id = msg.sender_open_id or ""
        if not open_id:
            # 没有 open_id 就**没法当白名单条目**（白名单认的是这一层）。
            # 这种情况极少（飞书总会带），但静默发一张没用的卡更糟。
            log.info("想发配对卡却没有 open_id，放弃（chat=%s）", msg.chat_id)
            return

        now = time.monotonic()
        last = self._pairing_sent_at.get(open_id)
        if last is not None and now - last < _PAIRING_RATE_LIMIT_SECONDS:
            log.info(
                "%s 一小时内已经发过配对卡，不重复发", open_id,
            )
            return

        if _card_conn is None:
            # 与 :meth:`_route_answer` 同一纪律：没带库 = 不能落盘，
            # 而配对码**必须**落库（另一个进程要来核销它）。
            log.info("没带库，发不了配对卡（open_id=%s）", open_id)
            return

        from ..services.pairing import PAIRING_TTL_SECONDS, PairingStore

        try:
            issued = PairingStore(_card_conn, clock=_card_clock).issue(
                open_id, ttl_seconds=PAIRING_TTL_SECONDS,
            )
            send_pairing_card(
                self.sender,
                open_id=open_id,
                code=issued.code,
                ttl_seconds=PAIRING_TTL_SECONDS,
            )
        except Exception:  # noqa: BLE001 - 发卡失败不得拖垮处理
            log.exception("发配对卡失败（open_id=%s）", open_id)
            return

        self._pairing_sent_at[open_id] = now
        # 顺手清掉过期的键，免得这张表随陌生人增长而**永不回收** ——
        # 公开的 bot 会遇到大量一次性id，那是缓慢的内存泄漏。
        cutoff = now - _PAIRING_RATE_LIMIT_SECONDS
        for key in [k for k, t in self._pairing_sent_at.items() if t < cutoff]:
            del self._pairing_sent_at[key]
        log.info("已给 %s 发一张配对卡（%d 分钟内有效）",
                 open_id, PAIRING_TTL_SECONDS // 60)

    def _db_lock(self):
        """桥接侧写库用的进程级锁（``App.lock``）。

        SQLite 连接不能被两个线程同时用（``check_same_thread=False`` 只解除
        线程归属检查，不提供并发安全），而桥接进程里 worker、提醒线程、
        卡片回调三条路都碰同一个 conn。持锁口径与
        :meth:`ChannelService.handle` 一致 —— 那边整段服务调用都在
        ``self.app.lock`` 里，这里不自己造第二套。

        channel 上取不到 app（离线假件）时退回空上下文：那些场景本来就
        不写库；为它们造一把锁，只会让「生产路径拿了把假锁」更难发现。
        """
        lock = getattr(getattr(self.channel, "app", None), "lock", None)
        return lock if lock is not None else nullcontext()

    def _enqueue_capture(self, *, source: str, kind: str, key: str,
                         name: str, size: int,
                         path: str) -> Literal["queued", "unwired", "failed"]:
        """把一条收下的捕获写进待处理队列（11.18）。

        返回三态，**调用方必须让回复与事实一致**：

        - ``"queued"``：真入队了 —— 回复才许说「进了待处理队列」；
        - ``"unwired"``：这条桥接没接待处理服务（离线/测试）—— 回复维持
          V1.48 的口径（只说到存到哪），**不许提队列**：提了用户就会去
          /pending 找个不存在的条目；
        - ``"failed"``：入队抛异常（库锁/磁盘）—— 附件已落盘（东西没丢），
          回复照发但说清「队列没记上（详见日志）」，并给下一步出路。

        为什么不是 bool：第一版把 unwired 当时 True，于是没接队列的桥接
        回复里写着「进了待处理队列」—— 而 /pending 里什么都没有。用户
        拿到的是句假话，而测试只断言「已收下」三个字，抓不到它。
        """
        if self._pending is None:
            return "unwired"
        try:
            with self._db_lock():
                self._pending.add(
                    source=source, kind=kind, media_key=key,
                    name=name, size=size, path=path,
                )
            return "queued"
        except Exception:  # noqa: BLE001 - 入队是辅助步骤，不许把回复搞崩
            log.exception("入待处理队列失败（key=%s）；附件已落盘，不受影响", key)
            return "failed"

    def _capture_unsupported(self, msg: IncomingMessage) -> None:
        """非文字消息：**收下而非丢弃**（捕获摩擦），仍发一句提示。

        群聊 @ 门控在 :meth:`on_message` 入队前就过了（没 @ 到 bot 的根本
        不会走到这里），所以这里只剩**白名单**这一道。

        白名单**必须**复用 :meth:`ChannelService.is_allowed`，不在这里自己
        比一遍 allowed 列表 —— 两份白名单逻辑迟早会漂移，而漂移的表现是
        「提示语漏给了陌生人」：那等于向任意人确认「这里有个 bot 在跑」，
        正是白名单要挡的泄露面。

        踩过的坑（**实测发现的**，离线测试全绿）：去重发生在
        :meth:`ChannelService.handle` 里面，而这里刻意不走 ``handle``
        （它只处理可派发的正文）。于是非文字消息**从不写去重表** ——
        飞书重连重投同一张图时，就会**再收一次**。所以这里必须显式补记一次，
        否则「跨重启去重」这个承诺对图片是假的。

        **关键：收下附件但**不建事务**。事务要等用户后处理时显式发起 ——
        保持设计文档 11.9.10「非文字消息不建事务」这个前提，否则
        ``tests/test_doc_contract.py`` 的用户文档断言会红。收下的是**引用 +
        下载的字节**（落到状态目录 ``attachments/``），下载失败也记引用，
        总之不再「回一句就丢」。

        V1.50 起多走一步：收下的同时**入待处理队列**（11.18）——
        落盘只是「收下」，入队才是「等着被澄清」。没有队列，附件就是
        write-only 的垃圾场：用户不知道它躺在那，GTD 的 capture → clarify
        在中间断掉。队列写入失败**不改「已收下」的事实**（东西在盘上），
        只让回复说实话（见 :meth:`_enqueue_capture`）。
        """
        # 先记去重再决定回不回：判定本身就是「处理」，处理过就该被记住。
        #
        # 键用 ``dedup_key``（event_id → message_id 兜底），**不再用裸
        # ``event_id``**：原写法 ``if msg.event_id and ...`` 在 event_id 为空
        # 时把整段跳过了 —— 回了提示却不写表，同一张图重投会再回一次。
        # 而离线 fixture 的 event_id 一直都有，所以测试全绿。
        key = msg.dedup_key
        if key and self.channel.dedup.is_duplicate(key):
            log.info(
                "重复事件（%r），不重复收下（key=%s）",
                msg.unsupported_type, key,
            )
            return
        if not key:
            # **绝不能静默跳过**（设计方案 11.9.2）。没有键就无法去重，
            # 这条消息在重投时会重复收下 —— 用户只看到「同一张图被收了两次」。
            # 明确报出来，至少能查。
            log.warning(
                "这条 %r 消息既无 event_id 也无 message_id，**无法去重**；"
                "若它被飞书重投，会重复收下（event_id=%r message_id=%r）",
                msg.unsupported_type, msg.event_id, msg.message_id,
            )
        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，%r 消息不收下：%s（event_id=%s）",
                msg.unsupported_type,
                self.channel.allowlist_mismatch(msg.sender_ids),
                msg.event_id,
            )
            return
        note = self._receive_attachment(msg, key)
        if note is None:
            # 富文本等抽不出可下载附件：仍回提示，但**不丢**—— 没东西可收。
            log.info(
                "收到 %r 消息（发送者 %s），无可下载附件，回提示而不丢",
                msg.unsupported_type, msg.sender_label,
            )
            self.sender.send_text(
                msg.chat_id,
                f"我只处理文字消息，这条收到的是 {msg.unsupported_type}。"
                "图片、文件请直接用文字说，或发原图/原文件我会收下。",
            )
            return
        # **图片：先交给视觉能力**（V1.227）。这条路径就是「用户直接发一张图、
        # 一个字都没打」的地方 —— 收下 ≠ 看不懂。没配视觉时返回 False，
        # 落回原来那句「已收下」：那道承诺没变，只是从「只知道收到了」多走
        # 一步「还知道图里有什么」。
        if self._answer_with_image(msg, note):
            return
        body = note.note
        # 语音没转成文字时，别让「已收下」这一句被当成「我听懂了」（V1.511）。
        # 「收下」与「听出内容」是两件事，混起来用户会以为那件事已经交代过了。
        if msg.attachment is not None and msg.attachment.type == "audio":
            body += (
                "\n\n（这台机器没配语音转写，我听不出这段说了什么。"
                "在输入框右下角选「语音转文字」说一句，发过来的就是字；"
                "或者给 llm.transcribe 填一个模型名，让我自己转。）"
            )
        self.sender.send_text(msg.chat_id, body)

    def _receive_attachment(
        self, msg: IncomingMessage, key: str
    ) -> "ReceivedAttachment | None":
        """收下一条消息里的附件，返回**说明 + 读到的正文**；无附件返回 ``None``。

        抽成独立方法是为了让三条路共用一份实现（设计文档 12.1.3 的
        「一份真源」）：① 纯附件消息（``_capture_unsupported``）；② 图文
        一起发的消息（post 带正文，V1.224）；③ 文件+一句话要直接答
        （V1.225，:meth:`_answer_with_document`）。

        **只收下、不发送**：说明交给调用方，它才知道该单独发一条、还是
        拼在派发回复前面。白名单与去重也由调用方先过 —— 在这里判就会
        重复消费去重键。

        返回 ``None`` 特指「这条消息没有可下载附件」，与「下载失败」不同：
        后者仍返回一段说明（记了引用、不丢），别混成一类。

        ## 说明里为什么不再报字节数 / 本机路径 / media_key

        那三样是**机器话**：用户关心的是「你收到没、能不能用」，
        而不是 ``1234 字节`` 和 ``C:\\Users\\…\\attachments\\xxx__报表.pdf``。
        （V1.224 之前的回执就是那样，用户当场吐槽过。）路径与 key 进日志 ——
        排查时一样看得到，而日志是给维护者看的，不是给用户看的。
        """
        att = msg.attachment
        if att is None:
            return None
        is_image = att.type == "image"
        # 语音与图片同属「没有文字层」（V1.511）：硬对它调文本抽取只会得到
        # 一句「没找到文字」，而那句话说的是抽取器的事，不是用户的事。
        is_audio = att.type == "audio"
        # 图片说「这条图片」，文件直接点名 —— 「这条文件（报表.pdf）」是病句。
        label = "这条图片" if is_image else ("这条语音" if is_audio else f"「{att.name}」")
        # 收下：下载字节落盘；失败则记引用，都不丢。
        home = self._home if self._home is not None else state_home(None)
        attach_dir = home / "attachments"
        try:
            attach_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # 目录都建不出就不该往下走
            log.exception("建附件目录失败（%s）", attach_dir)
            return ReceivedAttachment(
                note=f"{label}收不下：附件目录建不了（{exc}）。"
            )
        stamp = key or msg.message_id or uuid.uuid4().hex
        safe = _safe_attachment_name(att.name) or att.type
        try:
            data = self.sender.download_media(
                att.key, media_type=att.type, message_id=msg.message_id,
            )
        except Exception as exc:
            # 下载失败：记引用不丢，真机里仍能看到原文件。引用里带上
            # ``message_id``（V1.233）—— 重试下载必须走消息资源端点，
            # 没有它就只能落到会 400 的全局端点上，重试等于重错。
            meta = attach_dir / f"{stamp}__{safe}.meta.json"
            meta.write_text(
                json.dumps(
                    {"key": att.key, "type": att.type, "name": att.name,
                     "size": att.size, "message_id": msg.message_id},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            log.exception("下载附件失败（key=%s），已记引用", att.key)
            # 回执说**真实原因**，不再猜「多半没联网或没权限」—— 真机那次
            # 是端点用错（HTTP 400），猜的话用户会去查自家网络。
            why = _download_fail_reason(exc)
            state = self._enqueue_capture(
                source="feishu", kind=att.type, key=att.key,
                name=att.name, size=att.size, path=str(meta),
            )
            tail = "联网后在飞书里仍能看到原文件。要处理时告诉我。"
            if state == "queued":
                return ReceivedAttachment(
                    note=f"{label}暂时下载不下来（{why}），"
                         f"已记下引用并放进待处理队列；{tail}"
                )
            if state == "unwired":
                return ReceivedAttachment(
                    note=f"{label}暂时下载不下来（{why}），"
                         f"已记下引用；{tail}"
                )
            return ReceivedAttachment(
                note=f"{label}暂时下载不下来（{why}），"
                     f"已记下引用；但待处理队列没记上（详见日志）。{tail}"
            )
        dest = attach_dir / f"{stamp}__{safe}"
        dest.write_bytes(data)
        # 日志把「不建事务」钉在这里：排查时看得见收下了什么、以及为什么
        # 它没变成事务（11.18.3：建事务只由用户显式澄清触发）。
        log.info(
            "收下 %r 附件（发送者 %s）：%s（%d 字节）—— 不建事务，等用户显式澄清",
            att.type, msg.sender_label, dest, len(data),
        )
        # 读正文（V1.225）。**图片不读**：它没有文字层，那是视觉能力的活；
        # 硬对图片调文本抽取只会得到「没找到文字」这种误导性的说明。
        doc = None
        if not is_image and not is_audio:
            from ..services import doc_text

            doc = doc_text.extract(dest)
            if doc.ok:
                log.info(
                    "读出附件正文：%s（%s，%d 字%s）",
                    att.name, doc.kind, doc.chars,
                    "，已截断" if doc.truncated else "",
                )
            else:
                log.info("附件没能读成文字：%s —— %s", att.name, doc.reason)
        if doc is not None and doc.ok:
            head = f"已收下{label}，读出 {doc.chars:,} 字"
            if doc.truncated:
                head += "（全文更长，这次只读了前面这些）"
        elif doc is not None:
            head = f"已收下{label}，但没读出文字：{doc.reason}"
        else:
            head = f"已收下{label}"
        # 入待处理队列（11.18）。落盘只是「收下」，入队才是「等着被澄清」——
        # 少了这一步，attachments/ 就是 write-only 的垃圾场：用户根本
        # 不知道那里躺着东西，而 GTD 的 capture → clarify 在中间断掉。
        state = self._enqueue_capture(
            source="feishu", kind=att.type, key=att.key,
            name=att.name, size=len(data), path=str(dest),
        )
        if state == "queued":
            # 情境建议按钮（V1.235）：以前这句教人手打 ``/pending <序号>``，
            # 现在说人话 + 一枚「看待处理」按钮（内部合成 /pending，用户
            # 永远不见命令）。澄清本身仍靠说话 —— 按钮只负责免打字。
            try:
                send_suggestion_card(
                    self.sender,
                    open_id=msg.sender_open_id,
                    note="接下来：",
                    items=(("看待处理清单", "/pending", ""),),
                    chat_id=msg.chat_id,
                )
            except Exception:  # noqa: BLE001 - 发卡失败不该让回执变没反应
                log.warning("发「看待处理」按钮失败，正文照旧", exc_info=True)
            return ReceivedAttachment(
                note=f"{head}。\n已放进待处理清单 —— 直接说这条是干嘛的，"
                     "我就把它记成事务；想先过一遍清单，点下面按钮。",
                doc=doc, path=dest,
            )
        if state == "unwired":
            # 没接队列：不提「待处理队列」四个字 —— 提了就是撒谎，
            # 用户会去 /pending 找个不存在的条目（_enqueue_capture 文档）。
            return ReceivedAttachment(
                note=f"{head}。\n要基于它建事务，直接跟我说一声。",
                doc=doc, path=dest,
            )
        return ReceivedAttachment(
            note=f"{head}。\n但待处理队列没记上（详见日志）—— "
                 "要基于它建事务，直接跟我说一声。",
            doc=doc, path=dest,
        )

    def _answer_with_document(
        self, msg: IncomingMessage, received: "ReceivedAttachment"
    ) -> None:
        """文件 + 一句话：把读到的正文交给模型，**按那句话回答**（V1.225）。

        ## 为什么要单开一条路，而不是把正文塞进 ``channel.handle``

        派发入口（:meth:`Repl.handle` → ``_natural``）先做**意图分类**：
        「帮我总结这份文件」会被判成「记一条事务」，于是库里多出一条叫
        「帮我总结这份文件」的待办 —— 用户以为文件被读了，其实只记了一行字。
        把两万字正文拼进那句话更糟：分类器会拿正文当主语，判出来的东西
        完全不可预测。

        所以这条路的语义是明确的：**有文件、有指令 → 对着文件办那件事**。
        它与「发文件不建事务」不冲突 —— 这条路**也不建事务**，只回答。

        ## 答不出来时说什么

        没配模型 / 调用失败时 ``read_document`` 返回 ``None``。这时**不许**
        回一句「好的，我看过了」：文件里有什么我们一个字都不知道。
        如实说「读得出字、没法替你读」，并给下一步（配模型后重发）。
        """
        doc = received.doc
        name = msg.attachment.name if msg.attachment is not None else "文件"
        instruction = msg.text.strip()
        llm = getattr(getattr(self.channel, "app", None), "llm", None)
        # ``getattr`` 而非直接取属性：测试替身与旧实现没有这个方法，而
        # 「替身缺一个方法」不该把整条消息带崩 —— 退化成「读得出字但没法
        # 替你读」，与「没配模型」是同一句话，用户看到的行为一致。
        reader = getattr(llm, "read_document", None)
        answer = None
        if reader is not None:
            try:
                answer = reader(name=name, text=doc.text, instruction=instruction)
            except Exception:  # noqa: BLE001 - 模型调用失败不得把消息带崩
                log.exception("按文件回答失败（%s）", name)
        if not answer:
            body = (
                f"{received.note}\n\n"
                "这台机器现在没有可用的模型，我读得出字、但没法替你读内容。"
                "配好模型后把文件和那句话再发一次就行。"
            )
            log.info("文件读到了但没模型可答：%s（正文 %d 字）", name, doc.chars)
        else:
            body = f"{received.note}\n\n{answer}"
            log.info(
                "已按文件回答：%s（正文 %d 字，回复 %d 字）",
                name, doc.chars, len(answer),
            )
        self.sender.send_text(msg.chat_id, body)

    def _answer_with_image(
        self, msg: IncomingMessage, received: "ReceivedAttachment"
    ) -> bool:
        """图片：交给视觉能力读，**读成就直接答**（V1.227）。返回「是否已回话」。

        ## 为什么要单开一条路

        文件靠「抽正文」（:mod:`services.doc_text`），而图片**没有文字层**。
        「抽不出字」和「看不懂」是两件事：一张对账单截图里全是字，只是它们
        是像素。V1.225/226 把两者合在一条路上，结果是用户发截图问「这个月
        对不对」，收到的回答是「已收下这条图片」—— 文件能读、图片不能，
        是最别扭的缺口。

        ## 什么时候**不**走这条路（返回 ``False``，交回原路）

        - **没配视觉模型**（或替身没有 ``read_image``）：原路回「已收下」，
          绝不假装看过；
        - **这句话是命令**（``/pending`` 等）：命令优先，用户不是要你读图；
        - **下载就没成**（``received.path is None``）：盘上没有字节，
          ``note`` 已经说清是联网还是权限问题。

        这三种「不读」必须各自说得出理由 —— 它们对用户的下一步完全不同
        （配 Key / 不用配 / 重发一次）。
        """
        att = msg.attachment
        if att is None or att.type != "image" or received.path is None:
            return False
        instruction = msg.text.strip()
        if instruction.startswith("/"):
            return False
        reader = getattr(getattr(self.channel, "app", None), "vision", None)
        read_image = getattr(reader, "read_image", None)
        if read_image is None:
            # **没配视觉 ≠ 图读不出。** 前者要配 Key，后者要重发一张更清楚的。
            log.info("收到图片但没有视觉能力，按原路收下：%s", att.name)
            return False
        # 本文件第 N 处运行期 import services（与 ``doc_text`` 同款）：
        # 图片校验（魔数 + 8 MB）的价值就在「只有一份」，抄一份进来才是
        # 真的把边界弄坏了。
        from ..services.vision import image_input

        try:
            image = image_input(received.path.read_bytes(), name=att.name)
        except Exception as exc:  # noqa: BLE001 - 图坏了不该把消息带崩
            log.info("图片读不了（%s）：%s", att.name, exc)
            self.sender.send_text(
                msg.chat_id,
                f"{received.note}\n\n这张图我读不了：{exc}",
            )
            return True
        try:
            reading = read_image(image, instruction=instruction)
        except Exception:  # noqa: BLE001 - 模型调用失败不得把消息带崩
            log.exception("看图失败（%s）", att.name)
            self.sender.send_text(
                msg.chat_id,
                f"{received.note}\n\n"
                "这张图我看了但没读成（模型没返回结果）。"
                "图已经收下 —— 你直接说想让我拿它做什么，我按文字办。",
            )
            return True
        if not reading.ok:
            log.info("图没读成（%s）：%s", att.name, reading.note)
            self.sender.send_text(
                msg.chat_id,
                f"{received.note}\n\n"
                f"这张图我没看明白：{reading.note or '模型没给出结果'}。"
                "换一张更清楚的、或者把关键内容打成文字发我。",
            )
            return True
        # 有指令：只回答案（用户问的是图，不是「收没收到」）；
        # 只有图：答案 + 收下说明 —— 那种场景多半是「先拍下来待会儿处理」，
        # 待处理队列对他有用，而答案本身已经证明了「收到了」。
        body = (
            f"{reading.answer}\n\n{received.note}"
            if not instruction
            else reading.answer
        )
        log.info(
            "已按图回答：%s（指令 %r，回复 %d 字）",
            att.name, instruction[:30], len(reading.answer),
        )
        self.sender.send_text(msg.chat_id, body)
        return True

    def _answer_with_voice(self, msg: IncomingMessage) -> bool:
        """语音：转成文字后**当成打了一行字派发**（V1.511）。返回「是否已处理」。

        ## 为什么它不该走「收下」那条路

        图片和文件是**要带进来处理**的东西（进待处理队列），而一句语音就是
        一句话 —— 用户说「明天下午三点提醒我交周报」，他要的是那件事被记下，
        不是那个 .ogg 被存起来。所以转写成功后**重入 ``_process``**：
        后面那些闸（菜单 / 起手 / 简报 / 派发）一条都不用改，走的就是文字那条路。

        重入而不在这里手动调 ``channel.handle``：文字那条路不止 handle 一家，
        还有菜单、起手追问、简报。这里再分一遍流，等于把五条路由抄成两份。

        ## 三种「没转成」各自说得出下一步

        - **没配转写**（返回 ``False``）：落回 ``_capture_unsupported``，
          语音照旧收下、进待处理清单，回执说「已收下」而不是「听不出」；
        - **下载失败**：说清原因（``_download_fail_reason`` 已经在用同一把尺子）；
        - **转写报错**：``stt`` 抛的是一句人话（没接口 / Key 被拒 / 超时），
          原样转给用户 —— 自己再编一句「转写失败」只会把原因盖掉。
        """
        att = msg.attachment
        if att is None or att.type != "audio":
            return False
        # 白名单**先于花钱**：转写是按量计费的，对陌生人转一段等于替他付费。
        if not self.channel.is_allowed(msg.sender_ids):
            log.info(
                "发送者不在白名单，语音不转写：%s（event_id=%s）",
                self.channel.allowlist_mismatch(msg.sender_ids), msg.event_id,
            )
            return True
        stt = getattr(getattr(self.channel, "app", None), "stt", None)
        if stt is None:
            log.info("收到语音但没有转写能力，按原路收下：%s", att.key)
            return False
        try:
            # 资源端点的 type 只有 image / file 两种，语音走 file。
            data = self.sender.download_media(
                att.key, media_type="file", message_id=msg.message_id,
            )
        except Exception as exc:  # noqa: BLE001 - 下载失败不得把消息带崩
            why = _download_fail_reason(exc)
            log.exception("语音下载失败（key=%s）", att.key)
            self.sender.send_text(
                msg.chat_id,
                f"这条语音没能下载下来（{why}），所以没转成文字。"
                "联网后再发一次就行。",
            )
            return True
        # 分钟数写进日志：判断「转写是不是变慢了」只能靠这个数。
        log.info(
            "收到语音（%s、%.1f 秒、%d 字节），开始转写",
            msg.sender_label, att.seconds, len(data),
        )
        try:
            heard = stt.transcribe(data)
        except Exception as exc:  # noqa: BLE001 - 转写失败要说，不能让消息哑掉
            log.exception("语音转写失败（%s）", msg.sender_label)
            self.sender.send_text(
                msg.chat_id,
                f"这条语音没转成文字：{exc}\n"
                "也可以直接把那句话打出来，我照它办。",
            )
            return True
        text = (heard.text or "").strip()
        if not text:
            log.info("语音转出来是空的（%.1f 秒）—— 不猜，如实说", att.seconds)
            self.sender.send_text(
                msg.chat_id,
                "这条语音里我没听出字。"
                "可能太短或太吵 —— 再说一遍，或者直接打字。",
            )
            return True
        log.info("语音已转写（%d 字），按文字派发：%s", len(text), text[:40])
        # 重入：一个字段之差，后面完全是文字那条路（含去重、菜单、派发）。
        #
        # ``attachment=None`` 是**必须的**，不是顺手：留着它，文字那条路会把
        # 这条语音当「文件 + 一句话」处理（type != image），于是去读一个
        # .ogg 的正文（读不出）、回一句「看不见内容」、**不派发** ——
        # 症状是「转写成功了，但我的话没人理」。
        # 语音也不落盘：它已经变成文字进了流水，留一份听不出内容更全的
        # 二进制只会让 ``attachments/`` 越积越多。
        self._process(replace(msg, text=text, unsupported_type="", attachment=None))
        return True

    # -- 身份恢复 ------------------------------------------------------------ #
    def start_identity_recovery(self, sender, home=None) -> None:
        """身份探测失败后，**后台按退避重试**，成功即让群聊门控生效。

        没有这条时的表现：启动那一瞬网络抖了一下（或飞书临时故障），
        探测失败 → 群里 @ 永远不回 → 用户以为配置坏了，去查权限、查网络、
        查白名单 —— 而真正原因是「你运气不好，重启一下就好了」。

        成功后直接写 ``self.bot_open_id``：``on_message`` 每条消息都现读这个
        属性，所以**下一次消息就按新身份判**，不用重启、不用重新订阅。
        赋值是原子的（``str | None`` 单引用），而读取方只会拿到「旧值或新值」，
        不会出现半截字符串。

        退避用 ``self._stop.wait(delay)`` 而不是 ``time.sleep(delay)``：
        前者被 ``stop()`` 立刻唤醒，桥接退出时不用干等完整个退避周期。
        """
        def _retry() -> None:
            for i, delay in enumerate(_IDENTITY_RETRY_DELAYS, 1):
                if self._stop.wait(delay):
                    return                     # 桥接在等退避期间关了，别再探
                try:
                    identity, note = resolve_identity(sender, home=home)
                except Exception:
                    # 探测本身不该把重试线程带走 —— 一次意外就放弃等于白做。
                    log.exception("身份后台重试 %d 出了意外", i)
                    continue
                if identity is not None:
                    self.bot_open_id = identity.open_id
                    log.warning(
                        "bot 身份已在后台探到（%s，%s）。"
                        "**群里 @ 门控现在生效了**，不用重启。",
                        identity.open_id, note,
                    )
                    return
                log.warning(
                    "身份后台重试 %d/%d 仍失败：%s",
                    i, len(_IDENTITY_RETRY_DELAYS), note,
                )
            log.warning(
                "身份后台重试用尽，群里 @ 门控保持失败关闭直到下次启动。"
                "跑 `python -m freeagent.feishu.doctor` 查这一项 —— "
                "如果每次都失败，多半是凭据或权限配错了，不是网络问题。"
            )

        threading.Thread(
            target=_retry, name="feishu-identity-retry", daemon=True
        ).start()

    # -- 提醒推送 ----------------------------------------------------------- #
    def start_reminders(self) -> None:
        """定时把到期提醒推进「home chat」。

        刻意由通道自己推：若靠用户发消息顺带触发，一条无关消息就能把
        提醒吞掉。
        """
        if self.config.reminder_poll <= 0:
            return
        self._reminder = threading.Thread(
            target=self._run_reminders, name="feishu-reminder", daemon=True
        )
        self._reminder.start()

    def _run_reminders(self) -> None:
        while not self._stop.wait(self.config.reminder_poll):
            try:
                batch = self.channel.due_reminders()
                # 占坑在 due_reminders 里已完成（V1.234）：送达成功补审计，
                # 失败退坑，下一轮再占再推 —— 宁可晚推，不吞也不重。
                if batch.text and self._notify_operators(batch.text):
                    self.channel.confirm_reminders(batch)
                elif batch.text:
                    self.channel.release_reminders(batch)
            except Exception:
                log.exception("推送提醒时出错")
            # 每日「该看总览」（V1.60）：与到点提醒同一轮询，各推各的。
            # 每天一次（day 令牌先占坑，V1.233）、只在有事时推、安静窗口外。
            # 占坑发生在 due_daily 返回之前：只要没送到一个人就退坑，下一轮
            # 再占再推 —— 「宁可晚推，不吞也不重」。
            daily = None
            try:
                daily = self.channel.due_daily(hints=False)
            except Exception:
                log.exception("取每日总览时出错")
            if daily is not None and daily.text:
                try:
                    delivered = self._notify_operators(
                        daily.text, suggestions=self._daily_buttons(daily)
                    )
                except Exception:
                    log.exception("推送每日总览时出错")
                    delivered = False
                if not delivered:
                    try:
                        self.channel.release_daily(daily)
                    except Exception:
                        log.exception("退每日总览坑位时出错")

    def _daily_buttons(self, daily) -> tuple[tuple[str, str, str], ...]:
        """总览底下那几颗按钮（V1.511）：**只按有数的项摆**。

        以前这几行是正文里的「/pending 或 Web 待处理看」—— 推送通道上教人
        打命令，正是 V1.231 说的「把能力入口写成拼写课」。现在命令留在按钮
        的 ``value`` 里，用户永远看不见它长什么样。

        文案必须说它做什么（``TestButtonSaysWhatItDoes``）：写「看待处理 5 条」
        而不是「了解更多」。一件都没有就返回空 —— 空卡比没有卡更费解。
        """
        items: list[tuple[str, str, str]] = []
        if daily.pending_count:
            items.append((f"看待处理 {daily.pending_count} 条", "/pending", ""))
        if daily.nudge_count:
            items.append((f"看该催的 {daily.nudge_count} 件", "/nudge", ""))
        if daily.overdue_count:
            items.append((f"看承诺逾期 {daily.overdue_count} 条", "/promise", ""))
        return tuple(items)

    def _notify_operators(self, text: str, suggestions=()) -> bool:
        """推给每个白名单用户。**返回是否至少有一个送达。**

        这里推**私聊**而不是某个群：提醒是给「你」的，落到工作群里
        等于把私事广播出去。要在群里收提醒，得用 bot 私聊。

        空文本直接返回 ``False``：``FakeSender`` 之类的替身不会像真 sender
        那样自己跳过空消息，那样它们就会收到一条空消息 —— 而真实用户看到的
        是一次毫无意义的「对方发来一条空白」。

        ## 为什么必须返回送达与否
        以前这里把每个用户的发送异常各自吞掉、且不报结果，于是调用方
        无论如何都当成功 —— 全部失败时提醒被永久标记成已送达，用户从没收到。
        一个人收到了就算送达：提醒是私事，转告给白名单里另一个人也算到了。

        ## 为什么发送前要按人去重（V1.233）
        同一个人常在白名单里出现两次 —— ``open_id``（``ou_…``）和租户级
        ``user_id``（``2d1b7bec``）各一条，飞书侧解析后是**同一个人**
        （真机实测：两条都解析到范里 ``ou_f4f16…``）。不去重的话每一条
        推送（总览、到点提醒）都是双份刷屏。发送前先
        :meth:`FeishuSender.resolve_open_id` 归一，解析出同一个
        ``open_id`` 的条目只发第一条；解析不动（无缓存也无权限）照发
        原条目 —— 宁可万一多一份，不因解析失败吞掉推送。
        """
        text = (text or "").strip()
        if not text:
            return False
        delivered = False
        sent_to: set[str] = set()
        for user in self.config.allowed_users:
            try:
                open_id = self.sender.resolve_open_id(user)
            except Exception:
                # 解析出错也不拦推送：白名单条目本身还是能发的。
                log.exception("解析白名单条目 %s 失败，按原条目发送", user)
                open_id = None
            if open_id and open_id in sent_to:
                log.info(
                    "推送去重：%s 与已发条目是同一个人（%s），跳过", user, open_id
                )
                continue
            try:
                # 按条目形状选 receive_id_type：白名单现在同时接受
                # ou_ 开头的 open_id 和裸的租户级 user_id，写死成 open_id
                # 会让后者永远发不出去（见 send_to_allowlist_entry）。
                self.sender.send_to_allowlist_entry(user, text)
            except Exception:
                log.exception("推送给 %s 失败", user)
            else:
                delivered = True
                if open_id:
                    sent_to.add(open_id)
                # 按钮紧跟正文（V1.511）：正文说「待处理 5 条」，按钮就是那
                # 五条的去处。发卡失败只少一个捷径 —— 正文已经说清了数目，
                # 不为一张附属卡让整条总览看起来没送到。
                if suggestions:
                    try:
                        send_suggestion_card(
                            self.sender,
                            # 解析得动就用解析出的 open_id（一定是人 id），
                            # 解析不动退回原条目，按它的形状选 id 类型。
                            open_id=open_id or user,
                            note="要看哪一块（点一下就行）：",
                            items=suggestions,
                            # 推送是私聊，这里没有 ``oc_`` 会话 id；
                            # 空串 = 不挂话题，与发送器那边的空值语义一致。
                            chat_id="",
                        )
                    except Exception:  # noqa: BLE001 - 卡丢了不是事故
                        log.warning("发总览建议卡失败，正文照旧", exc_info=True)
        return delivered


# --------------------------------------------------------------------------- #
# 单实例守卫
# --------------------------------------------------------------------------- #

#: 默认锁端口。刻意避开 Web 的 8770 —— 两个进程撞端口会互相误杀。
DEFAULT_LOCK_PORT = 8771
ENV_LOCK_PORT = "FEISHU_LOCK_PORT"


class AlreadyRunning(RuntimeError):
    """已经有桥接在跑。"""


class PortLock:
    """bind 一个回环端口当单实例锁。

    ## 为什么必须单实例

    同一个 ``app_id`` 上跑两个长连接，飞书只会把事件投给其中一个，
    另一个静默失效。现场表现是「bot 时好时坏」，而且极难定位 ——
    两边日志都正常，没有报错。

    ## 为什么用端口而不是锁文件

    锁文件在进程被强杀时会留下残骸，下次启动就得人工清理；
    端口由操作系统在进程退出（含崩溃）时**自动释放**。
    端口的生命周期就是进程的生命周期，不需要额外的判断逻辑。
    """

    def __init__(self, port: int) -> None:
        self.port = int(port)
        self._sock: socket.socket | None = None

    def acquire(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", self.port))
        except OSError as exc:
            sock.close()
            raise AlreadyRunning(
                f"端口 {self.port} 已被占用 —— 大概率已经有一个桥接在跑了。"
                f"（{exc.strerror}）"
                f"确实要开第二个的话，换一个端口：set {ENV_LOCK_PORT}=8781"
            ) from exc
        # 刻意**不** listen。占端口只需要 bind：第二次 bind 会拿到
        # WSAEADDRINUSE / EADDRINUSE，排他性就已经建立了（``TestPortLock``
        # 逐条锁住这个行为）。listen 只会多开一个毫无用途的监听套接字 ——
        # 别人还能 connect 上来，虽然绑在回环地址不外露，但没必要留着。
        self._sock = sock

    def release(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def __enter__(self) -> "PortLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def lock_port_from_env() -> int:
    """锁端口。默认 8771；``FEISHU_LOCK_PORT`` 可改。

    给 doctor 复用 —— 「端口被占」这条诊断结论必须和桥接实际用的是
    **同一个**解析逻辑，否则会出现「doctor 说没占、桥接说占了」。

    走 :func:`merged_env` 而不是直接读 ``os.environ``：锁端口也在
    ``feishu.env`` 的白名单里，而界面存进去的值要是读不到，那这半个功能
    就是假的（见 12.7）。
    """
    raw = merged_env().get(ENV_LOCK_PORT, "").strip()
    if not raw:
        return DEFAULT_LOCK_PORT
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{ENV_LOCK_PORT} 必须是整数，收到 {raw!r}") from exc


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
def bootstrap_principals(app: Any, allowed_users: Iterable[str]) -> tuple[str, ...]:
    """把白名单里的每张脸登记成「一个人」，返回**新建**的 user id。

    ## 为什么建人只发生在启动这一处

    白名单里的 open_id 是**人写进配置的、确定的值** —— 拼错在启动时就能看出来，
    所以「这张脸从今天起是一个新的人」这个断言有依据可写进 ``evidence``。
    消息处理路径**不建人**：那里拿到的标识可能来自任意输入，
    「不认识就建」会让每拼错一次都静默多出一个查不到的人。

    ## 为什么在启动时做，而不是第一次收到消息时

    启动时做，表里的数据来自配置、可复现；等第一条消息再做，表里有什么就
    取决于「谁先来打招呼」—— 同一份配置重装之后长出不同的表。而且启动时
    出错会当场抛（配置坏了就起不来），不会静默跑出半截状态。

    ## 已存在的不动

    ``PrincipalService.ensure`` 幂等：同一个人重启多少次也只有一行。
    这个方法因此**不用记「上次建到哪」** —— 那会变成第二个真源。
    """

    created: list[str] = []
    for raw in allowed_users:
        alias = (raw or "").strip()
        if not alias:
            continue
        # 裸 open_id 补上通道前缀；已经带前缀的原样交给 split_alias 校验
        # （未知前缀在那里报错，不在这里猜）。
        if ":" not in alias:
            alias = f"feishu:{alias}"
        user, is_new = app.principal.ensure(
            alias, evidence="飞书白名单（config.allowed_users）"
        )
        if is_new:
            created.append(user.id)
    return tuple(created)


def _build_handler(bridge: FeishuBridge) -> Any:
    """注册消息回调。**这里才 import SDK**，所以不装也不影响其它模块。"""
    import lark_oapi as lark

    builder = lark.EventDispatcherHandler.builder("", "")
    builder.register_p2_im_message_receive_v1(bridge.on_message)
    builder.register_p2_card_action_trigger(_card_action_sdk)
    return builder.build()


#: 卡片动作事件名。SDK 报的错里就是这个串（实测：「processor not found,
#: type: card.action.trigger」），记下来做交叉核对。
CARD_ACTION_EVENT = "card.action.trigger"


#: 卡片处理器用的连接。**由 :func:`main` 显式注入**。
#:
#: 为什么是模块级：SDK 的回调是**零参可调用对象**，不接受额外参数，
#: 而我们要往里传数据库连接。用模块全局是这个 SDK 形状下的常规做法，
#: 但**必须显式设、且未设时明确降级** —— 不能偷偷新建连接，那会开第二个
#: 连接去写同一个库，绕开 app.lock。
#:
#: 踩过的坑（实测）：它挂在**函数**上时，``def`` 语句还没执行完，
#: 同一处的 ``_card_action.conn: Any = None`` 会在名字绑定之前就求值，
#: 直接 ``NameError`` 把整个模块打挂。挂函数属性必须**放在 def 之后**。
_card_conn: Any = None
#: 退出通道。以 ``/`` 开头，并被当成答案，所以它不会被当命令。
SKIP_QUESTION = "/skip-question"
#: 跳过时填入槽位的内容。必须让 agent 能区分「本人答了」与「本人跳过了」。
SKIP_ANSWER_TEXT = "（用户跳过了这个问题，没有作答）"


#: 卡片处理器的钟。``None`` = 用真钟。
#:
#: 为什么单独留一个口：处理器会**自己**建 ``ApprovalStore``，而那个类默认
#: 用 ``datetime.now()``。于是测试注入的 FakeClock 只对它自己那个 store 生效，
#: 处理器这边仍看真时间 —— 结果「新卡」被判成过期，decided_by 写成 expired。
#:
#: 踩过的坑（实测）：4 条测试红了，读起来像「决策被翻掉」「卡片颜色错」，
#: 真正的原因只是**两个 store 用了两个钟**。
_card_clock: Any = None


def _no_card_change(why: str) -> dict[str, Any]:
    """**刻意不动卡片**，但给一个 toast。

    只在「我们连这张卡是什么都不知道」时用（载荷不认、处理崩了）。
    那时替换卡片等于凭空编一张卡片出来 —— 用户会以为之前那张真的处理过。
    留 toast 至少让他看到「点了，但没成」。

    刻意**不带** ``card`` 字段：SDK 那个字段为 None 时不替换。
    """
    return {"toast": {"type": "error", "content": f"未处理：{why}"}}


def _card_action(data: Any = None) -> dict[str, Any]:
    """卡片点击 → 把答复落库。**这里不做任何决定**，只写。

    载荷形状是**实测**出来的（前期验证，见 docs 11.9.4）::

        event.action.value = {"action": "allow_once", "id": "<凭据>"}
        event.operator      = {open_id, user_id, union_id, tenant_key}
        event.context       = {open_message_id, open_chat_id, ...}
        header.event_id     = 去重键

    三个刻意的决定：

    1. **凭据查不到就丢弃，不报错。** 那几乎总是「过期后有人点老卡片」，
       属正常。但**要记日志** —— 否则「我点了没反应」无从排查。
    2. **点击者身份要记下来**（``decided_by``），哪怕不做白名单校验。
       凭据是 uuid4 不可猜，真正要防的是「谁能发起请求」，那在 ask 之前
       就卡住了；而「谁批的」必须在事后查得到。
    3. **不吞异常**，但也不让它掀翻桥接 —— 卡片处理失败不该影响
       消息处理。返回 ``{}`` 表示「不更新卡片」，是最安全的应答。
    """
    import json

    log = logging.getLogger("freeagent.feishu")

    def _plain(obj: Any, depth: int = 0) -> Any:
        """把 SDK 的 model 对象**逐层拆成普通结构**。

        第一版用 ``json.dumps(default=str)``，结果 ``action`` 被打成
        ``<CallBackAction object at 0x...>`` —— 形状拿到了，**值没拿到**，
        于是凭据串在日志里 0 处。所以这里必须真的去读属性。
        """
        if depth > 4:
            return "…"
        if isinstance(obj, (str, int, float, bool)) or obj is None:
            return obj
        if isinstance(obj, dict):
            return {str(k): _plain(v, depth + 1) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_plain(v, depth + 1) for v in obj]
        if hasattr(obj, "__dict__"):
            return {k: _plain(v, depth + 1) for k, v in vars(obj).items()
                    if not k.startswith("_")}
        # 没有 __dict__ 的 model 对象：按 dir() 试读公开属性
        out: dict[str, Any] = {}
        for name in dir(obj):
            if name.startswith("_"):
                continue
            try:
                v = getattr(obj, name)
            except Exception as exc:
                log.warning("【_card_action】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                continue
            if callable(v):
                continue
            out[name] = _plain(v, depth + 1)
        return out or str(obj)

    try:
        payload = _plain(data)
        # 载荷可能压根不是 dict（None / 列表 / 字符串）。不判一下的话
        # 下面 ``payload.get`` 会抛，而那一抛会被下面的 except 兜住 —— 于是
        # 每来一条乱七八糟的帧就往日志里打一段 traceback。
        # **垃圾输入不该产生堆栈。**
        if not isinstance(payload, dict):
            payload = {}
        event = payload.get("event") or {}
        value = (event.get("action") or {}).get("value") or {}
        operator = event.get("operator") or {}
        who = operator.get("open_id") or operator.get("user_id") or "unknown"
        event_id = (payload.get("header") or {}).get("event_id")

        # **一次点击必须留下痕迹**（V1.213）。
        #
        # 真机实证：卡上点一下，事务状态确实从 ``inbox`` 变成 ``done``（库时间
        # 戳与收到的帧差 9 毫秒），而 ``feishu.log`` 里**一行业务日志都没有**
        # —— 只有 websocket 的二进制 DEBUG 帧。于是「点了没反应」这种最难查的
        # 症状，在日志里分不出是「**事件没到**」还是「**到了没执行**」——
        # 这两件事的排查方向完全相反（前者是客户端/权限，后者是代码）。
        #
        # 写在 ``_card_action`` 这一处、分派之前：卡片有七八种，各分支各写一遍
        # 就是七八个写入口，而「收到点击」本来只该有一个事实（L3）。
        if value:
            log.info(
                "【卡片点击】收到 action=%r choice=%r cmd=%r id=%r who=%s event_id=%s",
                value.get("action"), value.get("choice"), value.get("cmd"),
                value.get("id"), who, event_id,
            )

        # **只读选项**：不需要审批凭据，点了就跑那个视图并回话。
        #
        # 刻意放在最前面、且**不查库** —— 它是纯只读切换，没有副作用，
        # 因此没有东西需要授权（见 ``sender.VIEW_CHOICE_ACTION`` 的说明）。
        # 放进批准流程会是错配：凭空多出「凭据过期」「决策不可篡改」
        # 这些为「授权」设计的机制，却用在一个根本没有授权的动作上。
        if value.get("action") == VIEW_CHOICE_ACTION:
            # 模块级函数，**没有 self** —— 踩过的坑：这里原先写成
            # ``self._run_view_choice(...)``，类型检查直接报
            # 「self is not defined」，而它要等到**真机上点一下按钮**
            # 才会炸成 NameError。
            return _run_view_choice(value, who=who)

        # **菜单**：同样无状态、同样不查库，但它比只读选项多一步 ——
        # 它要**回一句话或另一张卡**到聊天窗口，所以依赖通道而不是就地渲染。
        # 放在只读选项之后、批准流程之前，理由与它相同：菜单没有
        # 「过期即拒」的安全含义，混进凭据流程是错配。
        if value.get("action") == MENU_ACTION:
            return _run_menu(value, who=who)

        # 放在 credential 那段**之前**：确认卡的按钮载荷里**没有** ``id``，
        # 只有 ``choice`` 与 ``chat`` —— 它不是凭据型卡片。
        if value.get("action") == PLAN_CONFIRM_ACTION:
            return _run_plan_confirm(value, who=who)

        # **OpenCode 四段选择**：放在凭据流程之前（它无状态、不查库），
        # 但排在 ``PLAN_CONFIRM_ACTION`` **之后** —— 两者 payload 形状
        # 几乎一样（都是 action/choice/chat），先判更具体的那个。
        if value.get("action") == SELECT_ACTION:
            return _run_oc_select(value, who=who)

        # **简报确认卡**：与 SELECT_ACTION 同族（无状态、不查库），但它
        # **消费**桥接进程内存里的一条待填简报 —— 点完这条简报就没了。
        # 放在凭据流程之前：它的载荷里**没有** ``id``，不是凭据型卡片。
        if value.get("action") == BRIEF_CONFIRM_ACTION:
            return _run_delegate_confirm(value, who=who)

        # **卡片按钮 → 合成命令**（设计文档 11.9.8）。放在凭据流程之前：
        # 它无状态、不查库，与 menu / select 同族。
        #
        # 载荷形状刻意**不是 JSON**：``Repl._command`` 按空白切分，JSON 里的
        # 空格会把一条命令切成好几段 —— 症状是「点了没反应」，且日志干净。
        if value.get("action") == COMMAND_ACTION:
            return _run_card_command(value, who=who)

        credential = value.get("id")
        choice = value.get("action")

        # ``stop_delegation`` 必须在白名单里，否则点了会被这条静默丢弃 ——
        # 而症状是「点了没反应」，那正好是「停止」最不能有的表现。
        if not credential or choice not in (
            "allow_once", "allow_session", "deny", "stop_delegation",
        ):
            log.info("【卡片动作】载荷不认（credential=%r choice=%r）—— 丢弃",
                     credential, choice)
            return _no_card_change("载荷不认，未处理")

        if _card_conn is None:
            # 没注入连接 = 桥接没带着库起来。这条路不能猜：宁可拒，
            # 也不能在没落盘的情况下报「已允许」。
            log.warning("【卡片动作】没有数据库连接，拒绝写入（凭据=%s）",
                        credential)
            return _card_action_response(
                _decided_card("无法处理", "**已拒绝**：助手没连上数据库，"
                                          "没有记录你的选择。", granted=False),
                "error", "没连上数据库，未能记录",
            )

        from ..services.approval import ApprovalStore

        store = ApprovalStore(_card_conn, clock=_card_clock)
        known = store.get(credential)
        if known is None:
            # 过期后点老卡片。正常，但得留痕 —— 而且要**告诉用户**，
            # 否则他点了什么都没发生，只会觉得「这机器人坏了」。
            log.info("【卡片动作】凭据 %s 不在库里（多半已过期）—— "
                     "点击者=%s 丢弃", credential, who)
            return _card_action_response(
                _decided_card("这张卡已过期",
                              "**已过期，未生效。** 过期后点它不会批准任何操作。",
                              granted=False),
                "warning", "这张卡已过期",
            )

        # ── 「停止这条委派」：两件事都要做，缺一不可 ──────────────────────
        #
        # 1) 先把**当前这一次**回掉（按拒绝）—— 否则执行器会一直等它到
        #    TTL（委派档 1800s = 半小时），而 opencode 那边也挂着一个
        #    没人回答的请求。那不是「停止」，那是「都卡住」。
        # 2) 再记下「停整条」—— 只做 1 的话 agent 只会换个方向继续，
        #    而用户点的是「停止这条委派」。
        #
        # 判定**在 resolve 之前**：停止比允许更强，不该让任何人停掉别人的
        # 委派。注意别把它写成「因为 resolve 之后就晚了」—— 实测
        # ``can_answer`` 只判发起人、不看是否已决定，所以晚一点也能过。
        # 真正的理由是**权限**：这一判定属于「谁有权」，必须在动手前做。
        if choice == "stop_delegation":
            if not store.can_answer(credential, who):
                log.info("【卡片动作】停止：点击者 %s 不是发起人（凭据=%s）—— 丢弃",
                         who, credential)
                return _card_action_response(
                    _decided_card("无法停止", "**只有发起人能停止这条委派。**", granted=False),
                    "warning", "你不是这条委派的发起人",
                )
            store.resolve(credential, "deny", decided_by=who, via="stop")
            store.request_stop(credential, by=who)
            log.info("【卡片动作】用户叫停（凭据=%s 点击者=%s）", credential, who)
            return _card_action_response(
                _decided_card("已停止", "**已叫停这条委派。**\n"
                              "agent 不会再动手；已经完成的那几步改动仍然有效。"),
                "success", "已停止这条委派",
            )

        # 「本会话内允许此类」在库里仍是普通的 ``allow`` —— decision 只有
        # allow/deny 两值（写第三值会被 decide() 归一成 deny，动作直接被拒）。
        # 「本会话」这个**范围**信号走 ``decided_via="card_session"``：执行器
        # 侧据此记住同类动作、本会话内不再弹卡（V1.138，不加列、不改判据）。
        decision = "deny" if choice == "deny" else "allow"
        via = "card_session" if choice == "allow_session" else "card"
        wrote = store.resolve(
            credential,
            decision,
            decided_by=who,
            via=via,
        )
        # **不是发起人**要单独判、单独说 —— 它和「已决定过」「已过期」在
        # :meth:`resolve` 里都是 ``False``，但给用户的话**完全不同**。
        #
        # 混成一句「先前已经 X 过了」的后果是：白名单里的另一个人点了
        # 别人发起的委派，屏幕上写「这张卡先前已被允许」—— 他会以为
        # 系统记错了，而实际上**是他自己没权限**。那条规则
        # （只有发起人能批）在 resolve 里强制，这里只负责说清楚。
        if not store.can_answer(credential, who):
            requester = known.requested_by or "(未记录)"
            log.info("【卡片动作】凭据 %s 的发起人是 %s，点击者=%s —— "
                     "非发起人，丢弃", credential, requester, who)
            return _card_action_response(
                _decided_card(
                    known.subject,
                    f"**这次点击没有生效** —— 只有**发起这条委派的人**能批。"
                    f"发起人是 `{requester}`。",
                    granted=False,
                ),
                "warning", "只有发起人能批这条",
            )

        # **不能拿「resolve 没报错」当成「用户点的那个被记下了」。**
        #
        # 踩过的坑（实测）：``resolve()`` 对**两种**情况都返回 True ——
        # 真的记下了 allow，**或者**已过期于是降级成 deny。于是
        # 「写了就 granted=True」会让**过期的卡点「允许」显示成绿头
        # 「已允许」** —— 恰恰与实际相反的那种谎。
        #
        # 所以：**结论一律以库里那个 decision 为准**，不用返回值、
        # 也不用用户点了哪个按钮来推。
        settled = store.get(credential)
        prior = settled.decided_by if settled is not None else None

        # 已决定过 → 这次点击没写入任何东西，必须**如实说没生效**。
        if not wrote:
            already = settled.decision if settled is not None else None
            label = "允许" if already == "allow" else "拒绝"
            log.info("【卡片动作】凭据 %s 已被决定过（%s by %s）—— 本次点击不生效",
                     credential, label, prior)
            return _card_action_response(
                _decided_card(
                    known.subject,
                    f"**这次点击没有生效** —— 这张卡先前已被**{label}**"
                    f"（{prior or '未知'}）。决策只在第一次点击时定下。",
                    granted=(already == "allow"),
                ),
                "warning", f"先前已经{label}过了",
            )

        granted = bool(settled is not None and settled.decision == "allow")
        expired = prior == "expired"

        if expired:
            log.info("【卡片动作】凭据 %s 已过期，点「%s」不生效", credential, choice)
            return _card_action_response(
                _decided_card(
                    known.subject,
                    "**已过期，未生效。** 这张卡过了有效期，"
                    "点它不会批准任何操作。",
                    granted=False,
                ),
                "warning", "这张卡已过期",
            )

        log.info("【卡片动作】%s 凭据=%s 主题=%r 点击者=%s event_id=%s",
                 "允许" if granted else "拒绝",
                 credential, known.subject, prior, event_id)
        # 「本会话内允许此类」点后卡面要说清**范围**：它不只是一次的 allow，
        # 执行器会据此在本次委派内对同类动作免问。不写清，人会以为只批了这一
        # 次，后面同类动作不弹卡反而像「闸门坏了」（V1.138）。
        session_scope = bool(
            settled is not None and settled.decided_via == "card_session"
        )
        allow_text = ("**已允许**（本会话内此类不再问）" if session_scope
                      else "**已允许**")
        return _card_action_response(
            _decided_card(
                known.subject,
                (f"{allow_text}（{prior}）\n\n{known.detail or ''}" if granted else
                 f"**已拒绝**（{prior}）\n\n没有访问任何东西。"),
                granted=granted,
            ),
            "success" if granted else "error",
            "已允许" if granted else "已拒绝",
        )
    except Exception:
        log.exception("【卡片动作】处理失败（不影响消息通道）")
        return _no_card_change("处理时出错")


#: 模块级持有 ChannelService，供 :func:`_run_view_choice` 用。
#: 与 :data:`_card_conn` 同理：卡片回调是**模块级** handler，拿不到实例。
#: 刻意复用**同一个** ChannelService 而不是新建一个 —— 新建会绕开去重表，
#: 而去重是「同一句话重发不会重复回」的唯一保证。
_card_channel: Any = None

#: 模块级持有 sender，供 :func:`_run_view_choice` 把结果发成**聊天消息**。
_card_sender: Any = None


# ── 自然语言 → 状态动作的识别（V1.209）────────────────────────────────── #
#
# 用户不该为了「周报做完了」去记 ``/done <id>``。但**一句话里的动词不是确凿
# 证据**：「帮我把它弄完」是请求、「周报做完了吗」是提问，只有陈述句才该被接；
# 更关键的是「哪一条」。所以这一层只做两件事：认出动作、找出**唯一**像的那条，
# 然后**发一张确认卡让人点**。点之前一个字都不改 —— 与审批链同一把尺子。
#
# 为什么不做成「自动改状态」：错判一条状态迁移改的是用户的真实数据，而漏判
# 只是「这句话没被特殊处理」（照常走建事务 / 问答）。**错判的代价远大于漏判**。

#: 动作词表：命令 → 会被认成「这句在说这件事」的说法。
#: 只收**陈述句**里的说法（「做完了」），不收祈使句（「帮我做完」）—— 后者
#: 由 :data:`ACTION_HINT_REFUSALS` 整句排除，两组配合才成立。
ACTION_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/done", ("做完了", "弄完了", "搞定了", "完成了", "已经做完")),
    ("/start", ("开始做", "开工了", "开始弄", "动手了")),
    ("/pause", ("放一放", "等会再做", "晚点再做", "先缓缓")),
)

#: 出现这些词就整句不接：请求 / 提问 / 命令 / 转述别人。
ACTION_HINT_REFUSALS: tuple[str, ...] = (
    "帮我", "请", "要不要", "能不能", "可以帮", "提醒我", "怎么", "吗", "？", "?",
)

#: 一句话最多多长才可能是「报告一条事务的状态」。再长就该走正常理解。
ACTION_HINT_MAX_CHARS = 40

#: 标题与整句的**最长公共连续片段**至少要这么长才算「像同一条」。
#: 定 2 是因为中文标题里两字词（周报 / 报价 / 门锁）已经是明确指称；
#: 定 3 会把「周报」这种最常见的说法漏掉。
ACTION_HINT_MIN_RUN = 2


def action_hint(text: str) -> tuple[str, str] | None:
    """认出这句话在说「对某条事务做了什么」。``None`` = 不认。

    返回 ``(命令, 命中词)``。命中词只用于日志与卡面措辞，不参与执行。

    纯函数（不读库、不碰网络），所以可以单独测边界：祈使句、问句、命令、
    超长散文都必须原样返回 ``None``。
    """
    body = (text or "").strip()
    if not body or body.startswith("/"):
        return None
    if len(body) > ACTION_HINT_MAX_CHARS:
        return None
    if any(w in body for w in ACTION_HINT_REFUSALS):
        return None
    for cmd, words in ACTION_HINTS:
        for word in words:
            if word in body:
                return cmd, word
    return None


def _longest_common_run(a: str, b: str) -> int:
    """两个字符串的最长公共**连续**片段长度（滚动数组，O(len(a)×len(b))）。"""
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, start=1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def match_open_task(text: str) -> tuple[str, str, str] | None:
    """在**未结束**事务里找唯一最像的一条。找不到、或分不出胜负都返回 ``None``。

    分不出胜负就**不发卡**：两条事务一样像的时候，发哪一条都是猜，而猜错会
    改错数据。这时候退回正常流程（这句话多半是想新建一条）反而更诚实。
    """
    if _card_conn is None:
        return None
    from ..storage.repos import TaskRepo

    try:
        tasks = TaskRepo(_card_conn).list_open()
    except Exception:  # noqa: BLE001 - 读不到就按「认不出」处理
        log.exception("【动作提示】读未结束事务失败")
        return None

    scored: list[tuple[int, Any]] = []
    for task in tasks:
        run = _longest_common_run(task.title, text)
        if run >= ACTION_HINT_MIN_RUN:
            scored.append((run, task))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        log.info("【动作提示】两条事务一样像（run=%d），不猜", scored[0][0])
        return None
    top = scored[0][1]
    return top.id, top.title, top.state.label


#: 选择卡上最多摆几条。再多就变成一张清单 —— 选择卡是「让你点」，不是「让你读」。
ACTION_PICK_LIMIT = 8


def pick_task_candidates(text: str) -> list[tuple[str, str, str]]:
    """这句可能在说的那几条事务：``(id, 标题, 状态文案)``，最多 ``ACTION_PICK_LIMIT`` 条。

    两种情形合并成一个函数，因为**下一步动作是同一个**（发选择卡让人点）：

    - 有明确最像的几条 → 只给**并列最像**的那几条（他就是那几条之一准备好）；
    - 一条都不像 → 给**全部未结束**的事务（他说了「做完了」却没说哪条，
      这时该让他点，而不是替他猜一条）。

    未结束事务为空 → 返回 ``[]``，调用方据此不拦（那句话多半是要新建）。
    """
    if _card_conn is None:
        return []
    from ..storage.repos import TaskRepo

    try:
        tasks = TaskRepo(_card_conn).list_open()
    except Exception:  # noqa: BLE001 - 读不到就当没有候选
        log.exception("【动作提示】读未结束事务失败")
        return []
    if not tasks:
        return []

    scored = [(run, t) for t in tasks
              for run in (_longest_common_run(t.title, text),)
              if run >= ACTION_HINT_MIN_RUN]
    if scored:
        best = max(run for run, _ in scored)
        picked = [t for run, t in scored if run == best]
    else:
        picked = list(tasks)
    return [(t.id, t.title, t.state.label) for t in picked[:ACTION_PICK_LIMIT]]


def _send_task_pick_card(
    sender: Any, *, open_id: str, chat_id: str,
    items: list[tuple[str, str, str]], said: str,
) -> str | None:
    """「哪一条？」—— 把候选事务摆成按钮。``None`` = 已发出。

    按钮 value 只带 ``task:<id>``，由 :func:`_run_menu` 接住再出动作卡。
    **选完不执行任何东西**：点一条只是「你说的可能是这条」，出卡后还要再点
    一次状态按钮。两次点击看着多，但第一下错了不花任何代价。
    """
    if sender is None:
        return "没连上通道，暂时发不了卡，稍后再试。"
    try:
        send_menu_card(
            sender,
            open_id=open_id,
            subject="哪一条？",
            items=[(title[:24], f"task:{task_id}")
                   for task_id, title, _state in items],
            note=f"你说的是「{said}」—— 点一条，再选要做什么。",
            chat_id=chat_id,
        )
    except Exception:  # noqa: BLE001 - 发卡失败要能退回正常流程
        log.warning("【动作提示】发选择卡失败", exc_info=True)
        return "没能把候选事务发到聊天里，稍后再试。"
    return None


def _role_names() -> list[str]:
    """当前角色名（不含已合并的）。**读不到就返回空，不猜。**"""
    if _card_conn is None:
        return []
    from ..storage.repos import RoleRepo

    try:
        return [r.name for r in RoleRepo(_card_conn).list_all(include_inactive=True)]
    except Exception:
        log.exception("【菜单】列角色失败")
        return []


def _intake_prompt() -> str:
    """一句话起手的提示语。

    把「项目」和「做什么」两部分用例子讲清楚 —— 用户第一次用，不知道该
    说多少。例子里**项目名是可说出口的名字**（不是磁盘路径），与
    ``delegate_intake`` 认的授权清单 label 同源。
    """
    return (
        "用一句话说要改什么，例如：\n"
        "「让它改 FreeAgent，把简报确认卡的按钮文案改清楚一点」。\n"
        "说清是哪个项目、做什么就行；没说全我会问你。\n"
        "想自己逐段挑模型和档位的话，点「我能做什么」→「手动选项目改代码」。"
    )


def _menu_entries() -> list[tuple[str, str]]:
    """入口菜单项。

    **刻意只 4 项。**选项越多越没人选**（选择过载），而这四项覆盖了
    「我现在到底想干什么」的全部常见答案。每加一项都要问一句
    「真的会有人点它吗」。
    """
    return [
        # 一句话起手放在第一项（V1.231）：主体是语言 —— 说一句「让它改 X
        # 做 Y」，项目/要做什么都从这句里认，缺了再追问。四段手选降级为
        # 「我能做什么」卡里的后备入口，留给想逐段挑模型/档位的人。
        ("让它改代码（说一句就行）", "intake_start"),
        ("我有哪些角色", "roles"),
        ("今天该做什么", "today"),
        ("我能做什么", "help"),
    ]


#: 「我能做什么」那张卡的动作项：(按钮文案, 回传 choice)。
#:
#: 比入口卡多几项，因为这一次是**用户主动问「你会什么」**——他愿意多看，
#: 而入口卡是打断他、要他现在就选一件，所以必须克制。
#:
#: 每一项都必须落在 :func:`_menu_dispatch` 表里，且**全部是只读视图**：
#: 点一下出结果，不写库、不问审批。带副作用的能力（建事务、改状态）
#: 不放进这张卡 —— 「我能做什么」是看能力清单，不是授权执行。
CAPABILITY_ITEMS: tuple[tuple[str, str], ...] = (
    ("今天该做什么", "today"),
    ("全部事务", "all"),
    ("该催的", "nudge"),
    ("本周回顾", "week"),
    ("我有哪些角色", "roles"),
    # 手动四段仍在，但从入口卡第一项退到这里：默认走一句话起手，
    # 只有想自己逐段挑「模型 / 工作模式 / 推理档位」的人才需要它。
    ("手动选项目改代码", "oc_select"),
)


def _send_capability_card(
    sender: Any, *, open_id: str, chat_id: str,
    items: list[tuple[str, str]] | None = None,
) -> str | None:
    """把能力卡发进聊天窗口。``None`` = 已发出；否则是发不出去的原因。

    返回值形状与 :func:`_send_role_card_via` 一致，好让两条调用路径
    （按钮 / 打字）用同一段收尾逻辑。

    ``items`` 由 :func:`_menu_dispatch` 下发 —— 那张表是唯一真源，
    这里不另存一份清单。
    """
    if sender is None:
        return "没连上通道，暂时发不了卡，稍后再试。"
    try:
        send_menu_card(
            sender,
            open_id=open_id,
            subject="我能做什么",
            items=list(items if items is not None else CAPABILITY_ITEMS),
            note="点一个就行，任何一张都不改数据。",
            chat_id=chat_id,
        )
    except Exception:  # noqa: BLE001 - 发卡失败不该让消息变成没反应
        log.warning("【菜单】发能力卡失败", exc_info=True)
        return "没能把能力清单发到聊天里，稍后再试。"
    return None


def _run_menu(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了菜单项 → 把对应的内容发回聊天窗口，然后把按钮收掉。

    与 :func:`_run_view_choice` 同构（发气泡 + 收按钮），但多一个分支：
    菜单项不全是视图，有些是「给你一段该发的话」。

    「角色」那一支刻意**转手交给** :func:`_run_view_choice`，而不是自己查库
    渲染 —— 角色视图的语义必须与直接打 ``/role <名字>`` 逐字一致，
    另写一套就是第二份实现（设计文档 12.1.1：一份能力一份实现）。
    """
    choice = str(value.get("choice") or "").strip()
    chat_id = str(value.get("chat") or "").strip()
    if not choice:
        return _no_card_change("选项不完整，未处理")
    if _card_sender is None:
        return _no_card_change("没连上通道，未处理")

    # **白名单必须在这里问一次**（这是我自己的漏洞，不是原有代码的问题）。
    #
    # 下面除 ``role:`` 那一支外，其余分支都直接调 ``_card_sender.send_text``，
    # **不经过 :meth:`ChannelService.handle`** —— 而白名单判定住在那里。
    # 于是菜单卡在**群里**是全员可见的，群里非白名单成员点一下「我能做什么」
    # 就收到了回话。
    #
    # 后果不只是体验差：回一句话就等于向白名单外确认「这里有个 bot 在跑」，
    # 那正是白名单要挡的泄露面 —— 与 :meth:`_capture_unsupported` 同一把尺子。
    #
    # ``role:`` 那支转手 :func:`_run_view_choice`，它内部会过 ``handle()``，
    # 所以本来就安全；这里**照样先问**：白名单只在一处判定，将来改分支才
    # 不会漏掉这一处。
    if _card_channel is None:
        return _no_card_change("没连上通道，未处理")
    if not _card_channel.is_allowed(who):
        log.info("【菜单】点击者不在白名单，不回话也不执行（who=%r）", who)
        return _no_card_change("没权限，未处理")

    if choice.startswith("role:"):
        name = choice[len("role:"):].strip()
        if not name:
            return _no_card_change("选项不完整，未处理")
        return _run_view_choice({"view": f"/role {name}", "chat": chat_id}, who=who)

    if choice.startswith("task:"):
        # 选择卡上点了一条 → 出它的**动作卡**（还是什么都不执行）。
        #
        # 与 ``role:`` 同族：前缀表示「选了一个**对象**」，不是「选了要做
        # 什么」。所以这里不能直接把状态改了 —— 用户在第一张卡上只回答了
        # 「哪条」，没回答「做什么」。
        task_id = choice[len("task:"):].strip()
        if not task_id or _card_conn is None:
            return _no_card_change("选项不完整，未处理")
        from ..storage.repos import TaskRepo

        try:
            picked_task = TaskRepo(_card_conn).find(task_id)
        except Exception:  # noqa: BLE001 - 读库出错不该掀翻回调
            log.exception("【菜单】读事务失败（id=%r）", task_id)
            return _no_card_change("读不到那条事务")
        if picked_task is None:
            return _no_card_change("这条事务已不在了")
        try:
            send_task_action_card(
                _card_sender,
                open_id=who,
                title=picked_task.title,
                task_id=picked_task.id,
                chat_id=chat_id,
                state=picked_task.state.label,
                prompt="要对这条做什么？",
            )
        except Exception:  # noqa: BLE001 - 发不出去要说出来，不许静默
            log.warning("【菜单】发动作卡失败（id=%r）", task_id, exc_info=True)
            return _card_action_response(
                _decided_card("没发出去", "**没能把动作卡发到聊天里**，请直接发消息。",
                              granted=False),
                "error", "没发出去",
            )
        # 选完这一下**不改状态**，所以只能在日志里留一句「选了哪条」——
        # 否则事后看库里一片安静，会误判成「他根本没点」。
        log.info("【菜单】选了事务（id=%r who=%s）→ 已出它的动作卡", task_id, who)
        return _card_action_response(
            _decided_card("已打开", "**这条的动作在下面**，点一个就行。",
                          granted=True),
            "success", "已打开",
        )

    if choice == "intake_start":
        # 一句话起手（V1.231）：arm 一份追问会话，让用户用一句话说清
        # 「改哪个项目 + 做什么」。下一句由 _route_intake 接走 —— 它读这份
        # 会话，调 delegate_intake.plan 认字段，缺啥追问啥。
        #
        # arm 要在发提示**之前**：先建好状态再请人说话，否则用户立刻回一句
        # 而状态还没建，那句就被当成普通派发吞掉。
        try:
            intake.arm(who, chat_id=chat_id)
        except ValueError:
            return _no_card_change("没有身份标识，无法起手")
        prompt = _intake_prompt()
        try:
            _card_sender.send_text(chat_id, prompt)
        except Exception:  # noqa: BLE001 - 发不出去要说，不能静默卡住用户
            intake.discard(who)
            log.warning("【起手】提示发不出去（who=%s）", who, exc_info=True)
            return _card_action_response(
                _decided_card("没发出去", f"**{prompt}**", granted=False),
                "error", "没发出去",
            )
        return _card_action_response(
            _decided_card("说话吧", "**用一句话说要改什么**，在下面。", granted=True),
            "success", "说话吧",
        )

    if choice == "oc_select":
        # 发第一段卡。**成功就一个字都不再说** —— 新卡就在下面，
        # 再补一句「点一下就行」既教用户操作、又指向他已经在看的那张卡。
        try:
            _oc_send_stage("project", who=who, chat_id=chat_id, page=0)
        except _NoOptions as exc:
            return _card_action_response(
                _decided_card("没有可选项", f"**{exc}**", granted=False),
                "error", "没有可选项",
            )
        return _card_action_response(
            _decided_card("已打开", "**选项目在下面**，选完会自动往下走。",
                          granted=True),
            "success", "已打开",
        )

    # **从这一行往下，查的是 :func:`_menu_dispatch` 那张表**——
    # 与打字路径同一个来源（设计文档 12.1.3）。第一版这里写的是自己的
    # if/else，于是「我有哪些角色」在两条路上长成两副面孔。
    plan = _menu_dispatch(choice)
    if not plan:
        return _no_card_change(f"未知的菜单项：{choice[:20]}")

    if plan.get("menu"):
        # 「我能做什么」：发一张按钮卡，**不再给一屏命令**。
        # 发出去就一个字都不再说 —— 新卡就在下面。
        problem = _send_capability_card(
            _card_sender, open_id=who, chat_id=chat_id, items=plan["menu"],
        )
        if problem is None:
            return _card_action_response(
                _decided_card("已打开", "**能力清单在下面**，点一个就行。",
                              granted=True),
                "success", "已打开",
            )
        return _card_action_response(
            _decided_card("没发出去", f"**{problem}**", granted=False),
            "error", "没发出去",
        )

    if plan.get("roles"):
        # 发角色卡需要 sender，而这里只有模块级的 ``_card_sender``。
        # **不新建第二个发卡实现**——复用 :func:`_send_role_card_via`。
        # 第一版就是在这里「没有卡片能力可用」而退回文本的，代价是同一个
        # 动作两种行为。
        #
        # 返回 ``None`` = 卡已发出。这时候**一个字都不再说**：新卡就在下面，
        # 再补一句「点一下就行」既教用户操作、又指向他已经在看的那张卡。
        # 卡面照旧回写成「已打开」，让点击有反馈、按钮不再可点。
        problem = _send_role_card_via(open_id=who, chat_id=chat_id)
        if problem is None:
            return _card_action_response(
                _decided_card("已打开", "**已收到**，角色列表在下面。",
                              granted=True),
                "success", "已打开",
            )
        text = problem                      # 发卡失败：把原因回给用户
    elif plan.get("view"):
        # 有现成只读渲染的一律转手 _run_view_choice，菜单只是把它送进去 ——
        # 于是输出与「直接打那条命令」逐字一致（12.1.1 的硬约束）。
        return _run_view_choice(
            {"view": plan["view"], "chat": chat_id}, who=who,
        )
    else:
        text = plan.get("text") or ""

    if not text:
        # 表里这一项既没有可点角色也没有正文：说明它该给的是卡片而不是文字，
        # 而卡片已经在上面发过了。刻意**不说话**，别用一句废话填掉。
        return _card_action_response(
            _decided_card("已打开", "**这一项没有可显示的内容。**",
                          granted=True),
            "success", "已打开",
        )

    try:
        _card_sender.send_text(chat_id, text)
    except Exception:
        # 气泡发不出去**不能**掀翻整个点击：卡面回写照旧，用户至少看得见。
        log.warning("【菜单】内容发不进聊天（choice=%r）", choice, exc_info=True)
        return _card_action_response(
            _decided_card("没发出去", "**没能把内容发到聊天里**，请直接发消息。",
                          granted=False),
            "error", "没发出去",
        )
    return _card_action_response(
        _decided_card("已打开", "**已发在上面**，照着做就行。", granted=True),
        "success", "已打开",
    )


def _send_role_card_via(*, open_id: str, chat_id: str, sender=None) -> str | None:
    """发「选一个角色」卡。**唯一一份发卡实现**（设计文档 12.1.3）。

    两条入口都调它：打字路径经 :meth:`FeishuBridge._send_role_card` 转手，
    按钮路径直接调。第一版没有这个函数——发卡逻辑长在 :class:`FeishuBridge`
    上、只能用 ``self.sender``，而按钮路径是模块级函数、手里只有模块级的
    ``_card_sender``，于是那一支「没有卡片能力可用」就退回了纯文本。

    结构性差异值得说明白：``self.sender`` 与模块级 ``_card_sender`` 是**两个
    实例**（第一个进程里由 bridge 注入，第二个由 ``_card_action`` 侧注入）。
    所以这个函数**必须显式收 sender**，不能自己去摸某个全局 —— 否则又变成
    「谁先跑谁说了算」，而那种分叉只在特定启动顺序下出现，极难查。

    返回值刻意用 ``str | None`` **在类型上区分两件事**：

    - ``None`` —— 卡片**已发出**，调用方不该再回任何文字
    - ``str``  —— 发卡失败，这句是要回给用户的话

    ## 为什么不用空串当「成功」

    第一版返回 ``""`` 表示「卡已发出、不用回话」，而调用方写的是
    ``if not text: 回一句兜底``。于是 ``""`` 既是成功哨兵、又被当成
    「意外为空」——**一个值两种含义**，成功路径和处理失败长得一模一样。

    真机上的表现：点「我有哪些角色」后，入口卡回绿并写「卡已经发在上面了，
    点一下就行」，而下面就是那张角色卡。**教用户去点一张他已经在看的卡。**

    而且它违反了本项目自己定的两条规范：菜单不教用户操作、菜单不许把人踢回
    打字。写成 ``None`` 之后，「卡已发出」这件事**根本没法**被误当成需要
    回话的情况。

    两处的约定不同，这里刻意保持清楚：按钮路径要 ``None``（不发言），
    打字路径的 :meth:`FeishuBridge._send_role_card` 转成 ``""``——
    那个位置用 ``""`` 表示「不用回话」是**既有**约定，不是同一层语义。
    """
    target = sender if sender is not None else _card_sender
    if target is None:
        return "没连上通道，暂时发不了卡，稍后再试。"
    names = _role_names()
    if not names:
        return "读不到角色（助手可能没连上数据库），稍后再试。"
    try:
        send_menu_card(
            target,
            open_id=open_id,
            subject="选一个角色",
            items=[(n, f"role:{n}") for n in names[:20]],
            note="按角色看它下面的事务。",
            chat_id=chat_id,
        )
    except Exception:  # noqa: BLE001 - 发卡失败不该让消息变没反应
        log.warning("【菜单】发角色卡失败", exc_info=True)
        return "你的角色：" + "、".join(names[:20])
    return None


def _menu_dispatch(choice: str) -> dict[str, Any]:
    """菜单动作 → **行为**的唯一分派表（规范性，设计文档 12.1.3）。

    打字路径（:meth:`FeishuBridge._route_menu`）与按钮路径
    (:func:`_run_menu`) **查同一张表**。加一个菜单项 = 加一行，不是加两处。

    第一版没有这张表，于是「我有哪些角色」有两副面孔：打字问得到**卡片**，
    点按钮得到**文本 + 一句「发 /role <名字>」**。两条路的单测各自都绿——
    因为各自的测试只覆盖自己那条路。这正是 12.1.1「入口不得自建第二份判流
    逻辑」要防的东西。

    形态只有三种，因为它们对应三件本质不同的事：

    - ``{"view": ...}`` —— 有现成只读渲染，走 :func:`_run_view_choice`。
      菜单只是把它送进去，于是输出与「直接打那条命令」逐字一致。
    - ``{"roles": True}`` / ``{"oc": True}`` —— 需要在发卡时现查数据的
      按钮卡，各自有既有实现。
    - ``{"menu": ...}`` —— **发一张按钮卡**，项就是括号里那份清单。
      ``help`` 走这一支：原来它返回 ``{"text": _menu_help_text()}``，
      也就是「照着一行行打命令」—— 那正是 V1.207 要拆掉的东西。
    """
    if choice == "today":
        return {"view": "/today"}
    if choice == "all":
        return {"view": "/all"}
    if choice == "nudge":
        return {"view": "/nudge"}
    if choice == "week":
        return {"view": "/week"}
    if choice == "help":
        # 「我能做什么」**不再给命令**，改为给一张能点的能力卡。
        # 命令表仍然存在（``/help``），但退回「进阶」：只有明确要看命令的人
        # 才会去要它。认得「我能做什么」这句话的人，要的是按钮。
        return {"menu": list(CAPABILITY_ITEMS)}
    if choice == "roles":
        # 角色**列表**没有现成视图（/roles 的渲染在 ChannelService 里），
        # 所以给按钮而不是文字：点角色名 → /role <名字> → 走只读视图。
        # 12.1.3 明确不做「角色少就发文本」的自适应——那会让「点角色」这个
        # 能力随数据量时有时无，而那次突变不会被任何测试撞到。
        return {"roles": True}
    if choice == "sessions":
        # 「接着上次那条」（V1.251）：不再给命令，而是把 `/session` 那一屏
        # 送进只读视图 —— 正文列会话、下面跟一张按钮卡（Repl 在推送通道
        # 上会给每一行挂一枚「切到这条」）。于是「切回去」从「要背一个
        # 子命令」变成「看一眼、点一下」。
        return {"view": "/session"}
    if choice == "intake_start":
        # 一句话起手：与按钮路径同一真源（12.1.3）。具体的 arm + 提示由
        # 两条路各自做（都要发消息、都依赖通道），但「这个 choice 是起手」
        # 这一判定只在表里写一次。
        return {"intake": True}
    if choice == "oc_select":
        return {"oc": True}
    return {}


# ── OpenCode 四段选择（项目 / 工作模式 / 模型 / 推理档）───────────────── #
#
# 飞书**没有下拉框**，所以 Desktop 那三个下拉只能拆成四段按钮卡。
# 拆分带来三件事，全在这一段里：
#   1. 查选项      → :mod:`services.oc_selection`（**唯一的过滤真源**）
#   2. 发下一张卡  → :func:`sender.send_select_card`
#   3. 记住选了什么 → :func:`services.oc_selection.save_selection`
#
# 刻意**不**查库、不发审批凭据 —— 与 :data:`VIEW_CHOICE_ACTION` /
# :data:`MENU_ACTION` 同族：选择是「点一下就生效」的即时动作，没有
# 「过期即拒」的安全含义。混进凭据流程是错配（那套机制是为**授权**设计的）。


def _oc_options(stage: str) -> tuple[list[Any], str]:
    """某一阶段的选项 —— **转手** :func:`services.oc_discovery.stage_options`。

    这里**不再自己查 OpenCode**：Web 的委派总览页也要同一份选项，而那段
    逻辑原先住在这个飞书模块里，于是让 Web 去 import 飞书桥接 ——
    一个 Web 端点依赖一个通道模块，方向是倒的，换掉飞书就连服务层一起删。

    现在两个前端都只依赖 :mod:`services.oc_discovery`，所以「在 Web 里
    验过的」就是「飞书在跑的」。

    本函数保留是为了让下面那些调用点不必改 import —— 真正的原因是
    **改动面小**：卡片、白名单判定、回写旧卡那些逻辑都在这一段里，
    连带重写只会把 diff 撑大而看不出行为变化。
    """
    from ..services.oc_discovery import stage_options

    return stage_options(stage)


def _oc_snapshot() -> Any:
    """快照 —— 转手 :mod:`services.oc_discovery`。

    只为兼容既有调用点（测试会 monkeypatch 它）。真实快照只有一个，
    在 :mod:`services.oc_discovery` 里。
    """
    from ..services.oc_discovery import snapshot

    return snapshot()


@dataclass(slots=True)
class _OcSnapshot:
    """一次 discovery 的三份结果。字段为 ``None`` = 那次查询失败。"""

    at: float
    projects: list[dict[str, Any]] | None = None
    agents: list[dict[str, Any]] | None = None
    providers: dict[str, Any] | None = None


def _oc_discovery() -> Any:
    """一个**只读发现**客户端。

    刻意用 :meth:`OpenCodeServer.discovery` 而不是自己写 HTTP：认证、错误
    处理、形状校验都在那个类里，这里复制的每一行都会漂移。

    关键是它 **不隔离**（``isolate=False``）：项目注册表与 provider 的登录
    状态都在你真实的配置目录里，而隔离实例把 ``HOME``/``XDG_*`` 全指向
    一次性目录，于是它看到的是一个**空世界** —— ``/project`` 空、
    ``connected`` 空。症状是「明明有 3 个项目、一个模型都没有」，而那会被
    误读成「白名单没配 / 没登录」，于是往错的方向查。

    只用于 GET。绝不用它发 prompt：那会让委派读到你的真实配置，而
    :mod:`services.delegate` 的全部安全声明都建立在隔离之上。
    """
    from ..services.opencode_server import OpenCodeServer

    return OpenCodeServer.discovery()


def _oc_load_selection() -> Any:
    from ..services.oc_selection import load_selection
    return load_selection()


def _oc_store(selection: Any) -> None:
    from ..services.oc_selection import save_selection
    try:
        save_selection(selection)
    except OSError:
        log.warning("【选择】写选择失败", exc_info=True)


class _NoOptions(Exception):
    """这一段没有可选项。**带一句给用户看的原因**。"""


def _oc_send_stage(stage: str, *, who: str, chat_id: str, page: int) -> str:
    """发某一阶段的选择卡。**返回 message_id**（给上层回写旧卡）。"""
    from ..services import oc_selection as sel
    from .sender import send_select_card

    options, note = _oc_options(stage)
    if not options:
        # 没有选项**不发明一张卡** —— 空卡让人以为「点了没反应」。
        # 直接发文字说清原因。
        raise _NoOptions(note or "这一段没有可选项。")
    current = _oc_load_selection()
    msg_id = send_select_card(
        _card_sender, open_id=who, stage=stage, options=options,
        chat_id=chat_id, page=page, page_size=sel.MODEL_PAGE_SIZE,
        selected={
            "project": current.project, "agent": current.agent,
            "model": current.model, "variant": current.variant,
        },
        note=note,
    )
    return msg_id


def _run_oc_select(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了选择项 / 翻页 → 更新选择，发下一张卡。

    与 :func:`_run_menu` 同构（发内容 + 收旧卡），但状态是**有**的：
    选过的段落在 :class:`Selection` 里，于是「翻回去改前面那段」能工作
    （改 project 会 :meth:`Selection.clear_from` 清掉下游）。

    ## 为什么翻页不落状态

    载荷里带了 ``page``，所以点「下一页」时桥接**不需要**知道「谁翻到第几页」。
    落状态的做法在桥接重启、多端同时点、同会话两人操作时会错位，
    而错位的表现是「点了 A 结果选了 B」。
    """
    from ..services import oc_selection as sel
    from .sender import SELECT_STAGES

    stage = str(value.get("stage") or "").strip()
    chat_id = str(value.get("chat") or "").strip()
    picked = value.get("value")
    picked = "" if picked is None else str(picked)
    try:
        page = int(value.get("page") or 0)
    except (TypeError, ValueError) as exc:
        log.warning("【_run_oc_select】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        page = 0
    nav = bool(value.get("nav"))

    if stage not in SELECT_STAGES:
        return _no_card_change("不认识的选择步骤，未处理")
    if _card_sender is None or _card_channel is None:
        return _no_card_change("没连上通道，未处理")
    # 白名单：**同一把尺子**，理由见 :func:`_run_menu` 里那段注释。
    # 选择卡在群里也是全员可见的，不判就会向白名单外确认这里有个 bot。
    if not _card_channel.is_allowed(who):
        log.info("【选择】点击者不在白名单，不回话也不执行（who=%r）", who)
        return _no_card_change("没权限，未处理")

    selection = _oc_load_selection()

    if nav:
        # 翻页：**不改任何选择**，只重发那一页。
        try:
            _oc_send_stage(stage, who=who, chat_id=chat_id, page=page)
        except _NoOptions as exc:
            return _card_action_response(
                _decided_card("没有可选项", f"**{exc}**", granted=False),
                "error", "没有可选项",
            )
        return _card_action_response(
            _decided_card("翻页", f"**第 {page + 1} 页在下面。**", granted=True),
            "success", "翻页",
        )

    if not picked and stage != "variant":
        # 值为空 = 用户想「这一段不选」。variant 段的空值是**合法选项**
        # （「不指定，用模型基线」），所以那里不拦。
        setattr(selection, stage, "")
        selection.clear_from(stage)

    elif picked:
        # **必须校验值真的在选项里**。
        # 载荷来自飞书，而飞书载荷**用户可以伪造**（转发卡片、手改 JSON）。
        # 不校验就等于「任何人都能让机器人往任意目录委派」。
        options, _ = _oc_options(stage)
        allowed = {str(getattr(o, "value", "")) for o in options}
        if picked not in allowed:
            log.info("【选择】回传值不在选项内，丢弃（stage=%s value=%r）",
                     stage, picked[:40])
            return _no_card_change("这个选项已不可用，未处理")
        setattr(selection, stage, picked)
        selection.clear_from(stage)

    _oc_store(selection)

    # 下一步：variant 之后**没有下一段** —— 进入第 5 步「等你交简报」。
    #
    # 为什么不再让用户直接说「要做的事」：那句话会被意图分类误判 ——
    # 例如含「进度」二字会被当成「查询某条事务的进展」，而用户当天没排
    # 事务，于是回了「没找到你说的是哪一条」。改成 arm 一份选型快照 +
    # 发提示卡，用户下一句纯文字**必然**是简报，不再过意图分类。
    idx = SELECT_STAGES.index(stage)
    if idx + 1 >= len(SELECT_STAGES):
        from .sender import send_brief_prompt_card

        # 先 arm 再发卡：arm 失败（open_id 为空）不该发一张点了没用的卡。
        # ``who`` 是点击者 open_id，正是确认卡要按人取态的键 —— 按人键控
        # 才能防「群里另一个人点一下就用别人的简报建事务」。
        brief_pending.arm(
            who, project=selection.project, model=selection.model,
            agent=selection.agent, variant=selection.variant, chat_id=chat_id,
        )
        try:
            send_brief_prompt_card(
                _card_sender, open_id=who, subject="要做的事？", chat_id=chat_id,
            )
        except Exception:
            log.warning("【选择】简报提示卡发不出去（chat=%s）", chat_id,
                        exc_info=True)
        return _card_action_response(
            _decided_card("已选好", "**四段都选完了。**", granted=True),
            "success", "已选好",
        )

    next_stage = SELECT_STAGES[idx + 1]
    try:
        _oc_send_stage(next_stage, who=who, chat_id=chat_id, page=0)
    except _NoOptions as exc:
        return _card_action_response(
            _decided_card("没有可选项", f"**{exc}**", granted=False),
            "error", "没有可选项",
        )
    return _card_action_response(
        _decided_card("已记下", "**选好了，下面选下一项。**", granted=True),
        "success", "已记下",
    )


def _run_plan_confirm(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了确认卡 → 路由成 ``/mode-build <choice>``，结果发回窗口并收掉按钮。

    ## 为什么路由回命令，而不是在这里直接建事务

    12.1.1「一份能力一份实现」。这里若自己读计划、自己调
    ``tasks.create``，那就成了**第二份** Plan→Build 实现，而分叉的表现极
    隐蔽（飞书正常、终端对，而两边各自都测过）。

    路由成命令的另一个好处是**白送**：``ChannelService`` 会做白名单判定、
    去重、``_clip`` 截断、追问状态 —— 这些在命令路径上已经是对的，
    在这里重写一遍只会漏。

    ## 「取消」也走同一条路

    ``cancel`` 同样路由成 ``/mode-build cancel``，由 :class:`Repl` 决定
    「计划留着」。**不在这里判断** —— 「取消之后计划还在」是那条命令的
    语义，不该在桥接里复制一份。
    """
    choice = str(value.get("choice") or "").strip().lower()
    chat_id = str(value.get("chat") or "").strip()
    if not choice or not chat_id:
        return _no_card_change("确认卡载荷不完整，未处理")
    if choice not in ("ok", "cancel", "discard"):
        # 不猜。认不出的 choice **只把卡收掉**，不发话 ——
        # 说「已确认」而实际没做，比什么都不说糟得多。
        log.info("【确认卡】认不出的 choice=%r（chat=%s）—— 只收卡", choice, chat_id)
        return _no_card_change("不认识这个操作")
    if _card_channel is None or _card_sender is None:
        # 没有通道 = 没人能执行。**不猜**：绝不报「已确认」。
        log.warning("【确认卡】没连上通道，不处理（choice=%r chat=%r）",
                    choice, chat_id)
        return _card_action_response(
            _decided_card("没法确认", "**没连上，确认不了。**", granted=False),
            "error", "没连上",
        )

    try:
        with _card_channel.app.lock:
            reply = _card_channel.handle(chat_id, who, f"/mode-build {choice}")
    except Exception:  # noqa: BLE001 - 点卡不该把桥接带崩
        log.exception("【确认卡】执行失败（choice=%r chat=%r）", choice, chat_id)
        return _card_action_response(
            _decided_card("没能执行", "**没能执行。** 计划还在，稍后再试。",
                          granted=False),
            "error", "没能执行",
        )

    # 1) 聊天气泡 —— 用户在窗口里等的就是这个。
    #    只靠卡片回写的话，他得自己发现「刚才那张卡变了」。
    try:
        _card_sender.send_text(chat_id, reply.text)
    except Exception:  # noqa: BLE001 - 发不出去不该让「已执行」变成假的
        log.warning("【确认卡】回话失败（chat=%s）", chat_id, exc_info=True)

    # 2) 卡片回写把按钮**收掉** —— 留着可点的按钮等于骗人（实测过的坑）。
    #
    # 三个 choice 各自的终态文案（V1.91 加 ``discard``）：**每条都要说清
    # 「计划还在不在」**，因为这三个按钮的区别恰恰只有这一件事，而用户
    # 点完之后最想知道的就是它。
    heading, body, granted = {
        "ok": ("已确认执行", "**已按你确认的计划建好事务。**", True),
        "cancel": ("已取消", "**好，先留着。** 计划还在，随时可以再确认。", False),
        "discard": ("已丢弃", "**计划已经丢掉了，一条都没建。**"
                              "现在是正常模式，直接说要做什么就行。", False),
    }[choice]
    return _card_action_response(
        _decided_card(heading, body, granted=granted),
        "success", heading,
    )


def _say_and_card(
    chat_id: str,
    heading: str,
    body: str,
    *,
    granted: bool,
    toast: str,
    toast_type: str,
    text: str | None = None,
) -> dict[str, Any]:
    """**发聊天气泡 + 回写卡片**，两件事一起做完。

    本仓纪律（见 :func:`_run_plan_confirm` 里那段注释）：聊天气泡是用户在
    窗口里**等的**那个；只靠卡片回写的话，他得自己发现「刚才那张卡变了」。
    所以凡是给出一个用户可见的结论（已建 / 没建 / 已过期 / 被拒），都要在
    窗口里说一句。

    ## 为什么把两件事收进一个 helper

    这些分支各写一遍 ``try/except send_text`` 就是好几份会各自漂移的实现 ——
    漏一处不会报错，只会在那一刻**静默少一句**。收进来之后，「发气泡」的
    失败策略只有一份：**发不出去不该让结论变成假的**，记日志后照常回写卡片。

    ## 为什么 ``text`` 可以单独给

    卡片正文与气泡文案并不总是同一句：建委派成功时气泡里是命令的完整回话
    （含 ``/start`` 提示），卡片正文是短摘要。不给就退回用 ``body``。
    """
    if text is None:
        text = body
    try:
        _card_sender.send_text(chat_id, text)
    except Exception:  # noqa: BLE001 - 发不出去不该让结论变成假的
        log.warning("【简报确认】回话失败（chat=%s）", chat_id, exc_info=True)
    return _card_action_response(
        _decided_card(heading, body, granted=granted),
        toast_type, toast,
    )


def _run_delegate_confirm(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了简报确认卡 → 按点击者取态，路由成 ``/delegate`` 命令。

    ## 为什么按**点击者**取态（``claim(who)``）

    确认卡发在**群**里，全员可见 —— 谁都能点。若按 ``chat_id`` 或全局单槽
    取态，群里的另一个白名单成员点一下「建这条委派」，取到的就是**上一个人
    的**简报。而 ``tasks.delegate_requested_by`` 取的是**点击者**，于是这条
    委派记成了他的名、内容却是别人的 —— 一次张冠李戴的建事务。
    按 ``open_id`` 键控让每个人**只可能**取到自己的那一份。

    ## 为什么路由回命令，而不是在这里直接建事务

    12.1.1「一份能力一份实现」。这里若自己调 ``tasks.create``，就成了
    **第二份**委派实现，而分叉的表现极隐蔽（飞书正常、终端对，而两边各自
    都测过）。路由成 ``/delegate`` 让白名单闸门、脉络归属、
    ``delegate_chat_id`` / ``delegate_requested_by`` 的来源全都白送。

    ## 清态**按分支做**

    :func:`_run_oc_select` 的第四段点击负责**设**态、这里负责**读**态。若在
    ``_card_action`` 开头一律 ``discard``，会在设的同一帧把它擦掉。所以
    这里逐分支处理：``create`` 用 ``claim``（取即删），``retry`` / ``cancel``
    用 ``discard``。
    """
    from .sender import send_brief_prompt_card

    auto_role_note = ""                  # 自动建默认脉络时，成功回执要说清归到哪条
    choice = str(value.get("choice") or "").strip().lower()
    chat_id = str(value.get("chat") or "").strip()
    if choice not in ("create", "retry", "cancel"):
        # 不猜。认不出的 choice **只把卡收掉**，不发话 ——
        # 说「已确认」而实际没做，比什么都不说糟得多（照 _run_plan_confirm）。
        log.info("【简报确认】认不出的 choice=%r（who=%s）—— 只收卡", choice, who)
        return _no_card_change("不认识这个操作")

    if _card_channel is None or _card_sender is None:
        log.warning("【简报确认】没连上通道，不处理（choice=%r）", choice)
        return _card_action_response(
            _decided_card("没法处理", "**没连上，处理不了。**", granted=False),
            "error", "没连上",
        )

    # 白名单：同一把尺子。确认卡在群里全员可见，不判就会向白名单外确认
    # 这里有个 bot，而且会消费别人的简报。
    if not _card_channel.is_allowed(who):
        log.info("【简报确认】点击者不在白名单，不回话也不执行（who=%r）", who)
        return _no_card_change("没权限，未处理")

    if choice == "cancel":
        had = brief_pending.discard(who)
        log.info("【简报确认】用户取消（who=%s，原有=%s）", who, had)
        return _say_and_card(
            chat_id, "好，先不做了", "**好，先不做了。**",
            granted=False, toast="已取消", toast_type="success",
        )

    if choice == "retry":
        brief_pending.discard(who)
        try:
            send_brief_prompt_card(
                _card_sender, open_id=who, subject="要做的事？", chat_id=chat_id,
            )
        except Exception:  # noqa: BLE001 - 发卡失败不该掀翻点击
            log.warning("【简报确认】重发提示卡失败（who=%s）", who, exc_info=True)
            return _say_and_card(
                chat_id, "没发出去", "**没能重发提示卡**，请直接发消息。",
                granted=False, toast="没发出去", toast_type="error",
            )
        return _say_and_card(
            chat_id, "改一下", "**好，重新说一遍要做的事。**",
            granted=True, toast="改一下", toast_type="success",
        )

    # choice == "create"
    entry = brief_pending.claim(who)
    if entry is None:
        # 取不到 = 已过期 / 重启后点老卡 / 别人点的。**绝不执行**。
        log.info("【简报确认】取不到待填简报（who=%s）—— 已过期", who)
        return _say_and_card(
            chat_id, "已过期",
            "**这条简报已过期**（或不是你的）。请重新选一遍项目 / 模型。",
            granted=False, toast="已过期，重做一遍", toast_type="warning",
        )

    # 核对快照：重新读 oc_selection.json，若与快照不一致（例如用户在 Web
    # 委派总览页改了），就提示重选、**不建委派**。这是「回显与实际派发同源」
    # 的另一半 —— 回显用快照，派发前再核对一次，防止快照与当前选择漂移。
    current = _oc_load_selection()
    if (current.project, current.model, current.agent, current.variant) != (
        entry.project, entry.model, entry.agent, entry.variant,
    ):
        log.info("【简报确认】快照与当前选择不一致（who=%s）—— 提示重选", who)
        return _say_and_card(
            chat_id, "选择已变", "**选择已在别处被改动**，请重选一遍。",
            granted=False, toast="选择已变，请重选", toast_type="warning",
        )

    # 脉络：读第一条角色名，与自然语言那条路的 ``_default_role_name`` 同一
    # 做法 —— 不在这里复制角色判定，只是把预览过的名字原样交给
    # ``_create_delegation`` 这个唯一入口。
    #
    # ⚠️ 设计稿写的是「role 传空串，让 _create_delegation 决定归属」，但
    # 那条路走不通：``parse_delegate_args`` 会**丢掉空段**，于是
    # ``/delegate P |  | brief`` 解析成 ``(P, "brief", "")`` —— 角色变成
    # 简报、需求变空，``_cmd_delegate`` 的 ``not requirement`` 直接回用法。
    # 所以这里传**第一条角色名**（= ``_default_role_name`` 的结果），
    # 效果与「让它决定」等价，且命令真能建出委派。
    role = ""
    try:
        roles = _card_channel.app.roles.list_roles()
        role = roles[0].name if roles else ""
    except Exception:  # noqa: BLE001 - 读角色失败不该让点击崩掉
        log.warning("【简报确认】读角色失败，按空脉络路由", exc_info=True)
    if not role:
        # 没有脉络：**自动建默认脉络**，不把人顶回命令行。
        #
        # 真机截图 2026-12-08：四段选完、简报也交了，最后回一句
        # 「先 /role-add 建一个」—— 用户按这套交互走到最后一步，却被告知
        # 要再去打一条命令。这与「项目/模型/档位都是选择、正文才是语言」
        # 的交互分工正面冲突：脉络既没做成选择，也不该逼人打命令。
        #
        # 项目早有同一约定：``services/chat.py`` 的 ``_record`` 与
        # ``cli/app.py`` 的自然语言委派，在没有脉络时都直接建
        # ``DEFAULT_ROLE_NAME``（「说一件事我就给你建第一条」）。这里只是
        # 把飞书这条弯路补齐 —— 同一个约定四条路径不许有第五条尺子。
        from ..domain import DEFAULT_ROLE_NAME
        try:
            created = _card_channel.app.roles.create(DEFAULT_ROLE_NAME)
            role = created.name
        except Exception:  # noqa: BLE001 - 建不出来就如实说，不假装成功
            log.warning("【简报确认】自动建默认脉络失败（who=%s）", who,
                        exc_info=True)
            return _say_and_card(
                chat_id, "没能建脉络",
                "**没能建脉络**，委派还没建。稍后再试，或先 /role-add 建一条。",
                granted=False, toast="没能建脉络", toast_type="error",
            )
        log.info("【简报确认】自动建默认脉络（who=%s，role=%s）", who, role)
        # 回执里说清归到哪条 —— 自动归类是**推断**，不是用户选的，
        # 藏起来等于替用户背书；说清楚他才知道要不要改。
        auto_role_note = f"（还没有脉络，已自动建「{role}」；要归位用 /role-add）"

    # 路由成命令。⚠️ 已知边界：``parse_delegate_args`` 会把裸 ``|`` 当分段符，
    # 所以简报里若含带空格的 ``|``（如表格），它会被吞掉、两侧拼成一个空格。
    # 这是**优雅降级**：不崩、不注入，``/delegate`` 照常被调用。
    cmd = f"/delegate {entry.project} | {role} | {entry.brief}"
    try:
        with _card_channel.app.lock:
            reply = _card_channel.handle(chat_id, who, cmd)
    except Exception:  # noqa: BLE001 - 点卡不该把桥接带崩
        log.exception("【简报确认】执行失败（who=%s）", who)
        return _say_and_card(
            chat_id, "没能执行", "**没能执行。** 稍后再试。",
            granted=False, toast="没能执行", toast_type="error",
        )

    if reply.denied:
        # 沉默即拒绝的同一条纪律：被拒就**如实说没建**。
        log.info("【简报确认】被拒（who=%s）：%s", who, reply.text[:40])
        return _say_and_card(
            chat_id, "没有建", f"**没有建**：{reply.text}",
            granted=False, toast="没建", toast_type="error",
            text=reply.text,
        )

    # ✱ 命令**没被拒，却也没建出委派**：`_cmd_delegate` 只对白名单外的项目
    # ``_say("[拒绝] …")`` 就 return，**没有**把它标成 ``denied``
    # （cli/app.py:1535-1537）。所以「denied 为假」不是成功的充分条件 ——
    # 一路落到下面会**无条件**报绿头「已建委派」，而库里 0 条事务。用户瞥一眼
    # 卡片就以为成了，这比什么都不说糟得多。
    #
    # 判据用 ``reply.task_action``：它是 ``_create_delegation`` 成功时**唯一**
    # 置位的信号（cli/app.py:1549），每轮 ``_run`` 开头清空
    # （channel.py:441）、跑完读回（channel.py:474）。为 None ⇒ 没建出来。
    #
    # ⚠️ 刻意**不**去匹配回话里有没有「已建委派事务」字样 —— 见
    # ``sender._decided_card`` 的 docstring：从渲染好的文案里反推语义，
    # 格式一改就悄悄错，且测试只查文案查不出来。
    if reply.task_action is None:
        log.info("【简报确认】命令没被拒却没建出委派（who=%s）：%s",
                 who, reply.text[:40])
        return _say_and_card(
            chat_id, "没有建", f"**没有建**：{reply.text}",
            granted=False, toast="没建", toast_type="error",
            text=reply.text,
        )

    # ✱ 建成功了 → 补发「事务动作卡」（带 /start /done /pause 按钮）。
    #
    # 这张卡在终端 REPL 路径上一直有（bridge.py:795-818），但飞书第 5 步
    # 建委派走的是 _card_channel.handle(...) → ChannelService.handle → Repl，
    # reply.task_action 同样会被 _cmd_delegate 设置（app.py:1549）。
    #
    # 漏发的后果：用户在飞书里只能看到文字「确认要派的话：/start <id>」，
    # 必须手打这条命令。Web 页签有「开始」按钮，飞书没有 —— 两处不对称。
    #
    # 按钮走 _run_card_command，它有自己的窄白名单（只放 /start /done /pause），
    # 所以补发是安全的：即使 reply.task_action 被伪造，也只能触发这三个状态迁移。
    if reply.task_action:
        task_id, title, _state_label = reply.task_action
        try:
            send_task_action_card(
                _card_sender,
                open_id=who,
                title=title,
                task_id=task_id,
                chat_id=chat_id,
                state="待办（执行器不会碰它）",
            )
            log.info("【简报确认】已补发事务动作卡：chat=%s，task=%s",
                     chat_id, task_id[:8])
        except Exception:  # noqa: BLE001 - 发卡失败不该让「已建」变成假的
            log.warning("【简报确认】动作卡发不出去，正文已说过 /start",
                        exc_info=True)

    return _say_and_card(
        chat_id, "已建委派", f"**{reply.text}**{auto_role_note}",
        granted=True, toast="已建委派", toast_type="success",
        text=reply.text + auto_role_note,
    )


def _run_card_command(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了事务动作卡 → 路由成 ``<命令> <id>``，结果发回窗口并收掉按钮。

    与 :func:`_run_plan_confirm` **同一套做法**：路由回命令而不是在这里直接
    改状态，这样白名单判定、去重、截断、状态迁移表全都白送（12.1.1
    「一份能力一份实现」）。

    ## 为什么必须**窄白名单**（这是本函数最要紧的一行）

    按钮 ``value`` 是**客户端回传**的，而 :meth:`ChannelService.handle`
    按 ``/`` 开头就当命令派发。所以若照单全收，一个伪造的点击载荷就能
    借桥接执行**任意**命令 —— 包括 ``/merge``、``/role-del``、
    ``/delegate`` 这些会改组织结构或触发本地代码执行的。

    白名单里的 ``who`` 校验挡的是「**谁**在点」，而这里挡的是「**能点什么**」——
    两件事。设计文档 11.8.1 引的官方警告是同一件事：
    *不要试图枚举所有危险命令，要用**窄白名单***。

    所以只放三个状态迁移 ＋ 一个采纳，且**刻意不含**任何会触发本地代码
    执行或改组织结构的命令 —— ``/done`` / ``/pause`` 走
    :meth:`TaskService.set_state`，它自己会校验 ``ALLOWED_TRANSITIONS``
    与不变式，非法迁移会报错；``/accept`` 只改 artifact 状态，
    由 :meth:`ArtifactService.accept` 保证「一个任务最多一个 ACCEPTED」。
    """
    cmd = str(value.get("cmd") or "").strip()
    task_id = str(value.get("id") or "").strip()
    chat_id = str(value.get("chat") or "").strip()
    # 形状校验拆两步（V1.235）：先判「有命令」，再按命令是否需要对象
    # 判 id —— ``/pending`` 天生无参，其余白名单命令缺 id 直接拒。
    if not cmd or not chat_id:
        return _no_card_change("载荷不完整，未处理")

    # 窄白名单。**先判白名单再判别的** —— 一个不认识的动作不该先被追问细节。
    if cmd not in _CARD_COMMAND_ALLOWLIST:
        log.info("【动作卡】命令不在窄白名单内（cmd=%r who=%s）—— 丢弃", cmd, who)
        return _no_card_change(f"不接受这个操作：{cmd}")

    # 需要对象的命令缺 id 直接拒（V1.235）：没有对象的 ``/done`` 是噪声；
    # ``/pending`` 在 _CARD_IDLESS_COMMANDS 里，天生无参。
    if cmd not in _CARD_IDLESS_COMMANDS and not task_id:
        return _no_card_change("载荷不完整，未处理")

    if _card_channel is None or _card_sender is None:
        # 没有通道 = 没人能执行。**不猜**：绝不报「已做」。
        log.warning("【动作卡】没连上通道，不处理（cmd=%r chat=%r）", cmd, chat_id)
        return _card_action_response(
            _decided_card("没法执行", "**没连上，执行不了。**", granted=False),
            "error", "没连上",
        )

    try:
        # 白名单判定在 ``handle`` 内部就有 —— 与 plan_confirm 同一条路，
        # 所以**不必**在这里自己比一遍 allowed 列表（两份逻辑迟早漂移）。
        with _card_channel.app.lock:
            reply = _card_channel.handle(chat_id, who, f"{cmd} {task_id}")
    except Exception:  # noqa: BLE001 - 点卡不该把桥接带崩
        log.exception("【动作卡】执行失败（cmd=%r id=%r chat=%r）",
                      cmd, task_id, chat_id)
        return _card_action_response(
            _decided_card("没能执行", "**没能执行。** 稍后再试。", granted=False),
            "error", "没能执行",
        )

    if reply.denied:
        # 沉默即拒绝的同一条纪律：被拒就**如实说没做**，
        # 绝不能回一句「已完成」—— 那比不做更糟。
        log.info("【动作卡】被拒（cmd=%r who=%s）：%s", cmd, who, reply.text[:40])
        return _card_action_response(
            _decided_card("没有执行", f"**没有执行**：{reply.text}", granted=False),
            "error", "没执行",
        )

    try:
        _card_sender.send_text(chat_id, reply.text)
    except Exception:  # noqa: BLE001 - 发不出去不该让「已执行」变成假的
        log.warning("【动作卡】回话失败（chat=%s）", chat_id, exc_info=True)

    heading = f"已{cmd.lstrip('/')}"
    # 「收到」那行只证明**事件到了**；**执行结果**要有自己的一行。
    # 少了它，仍然有一种查不出来的症状：「点了、事件也到了、但什么也没做」。
    # 这一行与上面几条「被拒 / 失败」凑成完整的三态：执行了 / 被拒 / 出错。
    log.info("【动作卡】已执行（cmd=%r id=%r who=%s）→ %s",
             cmd, task_id, who, reply.text[:40])
    return _card_action_response(
        _decided_card(heading, f"**{reply.text}**", granted=True),
        "success", heading,
    )


def _run_view_choice(value: dict[str, Any], *, who: str) -> dict[str, Any]:
    """点了只读选项 → 跑那个视图，结果发回聊天窗口，然后把按钮收掉。

    结果走**两条路**，缺一不可：

    1. ``send_text`` 发一个**聊天气泡** —— 用户在窗口里等的就是这个。
       只靠卡片回写的话，他得自己发现「刚才那张卡变了」。
    2. 卡片回写把按钮**收掉** —— 留着按钮等于骗人，他会以为还能再点，
       而第二次点只会得到同一份数据（实测过的坑：留着可点的按钮＝骗人）。

    复用**同一个** :class:`ChannelService`：只读视图的语义必须与「你直接
    在飞书里打『今天该做什么』」**逐字一致**。另写一套渲染就是第二份实现，
    而设计文档 12.1.1 明写「一份能力一份实现」—— 分叉的表现极隐蔽
    （Web 正常、飞书错，而两边各自都测过）。
    """
    view = str(value.get("view") or "").strip()
    chat_id = str(value.get("chat") or "").strip()
    if not view or not chat_id:
        return _no_card_change("选项不完整，未处理")
    if _card_channel is None or _card_sender is None:
        # 没有通道 = 没人能执行。**不猜**、不发话：只把卡收掉。
        log.warning("【选项卡】没连上通道，不处理（view=%r chat=%r）", view, chat_id)
        return _card_action_response(
            _decided_card("看不了", "**没连上，暂时看不到数据。**", granted=False),
            "error", "没连上",
        )

    try:
        with _card_channel.app.lock:
            reply = _card_channel.handle(chat_id, who, view)
    except Exception:
        log.exception("【选项卡】执行视图失败（view=%r）", view)
        return _card_action_response(
            _decided_card("看不了", f"**没能跑成**「{view}」。稍后再试。",
                          granted=False),
            "error", "没跑成",
        )

    if reply.denied:
        # 拒了（不在白名单/去重）。**不当成成功**回写 ——
        # 那会让卡面显示「已切换」而用户什么都没收到。
        log.info("【选项卡】通道拒了（view=%r denied=True）", view)
        return _no_card_change("没权限，未处理")

    try:
        _card_sender.send_text(chat_id, reply.text)
    except Exception:
        # 气泡发不出去**不能**掀翻整个点击：卡面回写照旧，用户至少看得见。
        log.warning("【选项卡】结果发不进聊天（view=%r）", view, exc_info=True)

    # 视图自带的按钮卡（V1.251）：`/session` 这一屏会挂「切到这条」，
    # 而只读视图这条路此前把它丢了 —— 于是「接着上次说」点下去只得到
    # 一屏文字，按钮全不见了（用户以为卡片坏了）。
    if reply.suggestions and _card_sender is not None:
        try:
            send_suggestion_card(
                _card_sender,
                # 发到**同一个窗口**（与上面那句气泡同一处）：点卡的人就在
                # 这个窗口里，按钮卡落到别处等于让它凭空消失。
                open_id=chat_id,
                note=reply.suggestions_note or "点一下就行：",
                items=reply.suggestions,
                chat_id=chat_id,
            )
        except Exception:  # noqa: BLE001 - 卡丢了只是少个捷径
            log.warning("【选项卡】发按钮卡失败（view=%r）", view, exc_info=True)

    return _card_action_response(
        _decided_card("已切换", f"**{view}** —— 结果已发在上面。", granted=True),
        "success", "已切换",
    )


def _card_action_sdk(data: Any = None) -> Any:
    """把 :func:`_card_action` 的 dict 答复包成 SDK 声明的类型。

    ``register_p2_card_action_trigger`` 的签名要求 handler 返回
    ``P2CardActionTriggerResponse``，而 :func:`_card_action` 返回
    ``dict[str, Any]`` —— **运行时没事**（SDK 的 Encoder 照样能把 dict
    序列化出去，这也是之前能收到 1226 字节应答的原因），但类型上是违约的。

    为什么不直接让 ``_card_action`` 返回模型：那 30+ 个 ``return
    _card_action_response(...)`` 全都要包一层，测试也跟着全要改成读
    ``.toast``/``.card`` 属性，可读性反而变差。**在这一层包一次**就够了。

    为什么不 ``cast`` 蒙过去：``cast`` 是对类型系统说谎 —— 声称是模型，
    实际是 dict；哪天 SDK 真的去读模型属性就会炸。这里是真的构造一个模型。

    包一层安不安全？实测过（``tests/test_card_sdk_envelope.py``）：
    SDK 的 ``Encoder`` 对每个 model 做 ``filter_null(vars(o))``，逐层剥掉
    ``None``，所以模型多出来的 ``toast.i18n=None`` **不会**发出去。
    同一个测试断言 ``JSON.marshal(model) == JSON.marshal(dict)``，
    JSON 形状逐字节相同 —— 不是"应该没问题"，是"证明了没问题"。
    """
    from lark_oapi.event.callback.model.p2_card_action_trigger import (
        P2CardActionTriggerResponse,
    )

    return P2CardActionTriggerResponse(_card_action(data))



#: SDK 在真正连上 / 断开时打的日志片段（``lark_oapi/ws/client.py``）。
#:
#: 为什么盯日志而不自己推断：``WSClient`` **没有**「连上了」的回调。它只有
#: ``on_reconnecting`` / ``on_reconnected`` 两个**重连**钩子，而初次连接
#: 不走它们。唯一确证的信号是它自己打出来的日志。
#:
#: logger 名字是 ``"Lark"``（实测，不是我猜的模块路径）。
_SDK_LOGGER_NAME = "Lark"
_SDK_CONNECTED = "connected to "
_SDK_DISCONNECTED = "disconnected to "


class _ConnectionWatcher(logging.Handler):
    """把 SDK 的连接日志翻译成状态上报。

    **只报确证**：没看到「connected to」就报 `connected=False`。宁可让界面
    显示「正在连接」，也不要显示一个假的「已连接」—— 后者比没有状态更坏，
    因为它给出虚假的安心（见 :mod:`freeagent.feishu.status` 的模块说明）。
    """

    def __init__(self, reporter: StatusReporter, ready_state: str) -> None:
        super().__init__(level=logging.INFO)
        self._reporter = reporter
        self._ready_state = ready_state

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        # ⚠️ 顺序是**故意的**：`disconnected to` 里含 `connected to` 子串。
        # 先判断开，否则一次断线会被当成重新连上 —— 正好是这个 bug 的翻版。
        if _SDK_DISCONNECTED in msg:
            self._report(connected=False, state="starting")
        elif _SDK_CONNECTED in msg:
            self._report(connected=True, state=self._ready_state)

    def _report(self, *, connected: bool, state: str) -> None:
        try:
            self._reporter.update(state=state, connected=connected)
        except Exception as exc:            # noqa: BLE001
            # 这是第三方事件循环里的日志回调。这里抛出去只会让 logging 往
            # stderr 刷一串 "--- Logging error ---"，把真正的日志淹掉。
            log.warning("【_report】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass


def _run_connection(
    client: Any,
    reporter: StatusReporter | None,
    bot_open_id: str | None,
) -> None:
    """跑长连接，**在真正连上之后**才把状态报成 ready。

    踩过的坑（会造成假健康）：原实现是在 ``client.start()`` **之前**就
    ``connected=True`` + 打「长连接已建立」，而文档还声称有个「短延时确认
    start() 没抛异常」的机制——代码里根本没有。于是凭据错误时 start() 立刻
    抛出，状态文件却仍写着 ready/connected，心跳照旧，界面就一直显示
    「已连接」，对着一个压根没连上的进程报健康。

    ``client.start()`` 的实际形状是：先 ``await self._connect()``（此刻
    连上了才会打 ``connected to``），**然后**才进阻塞的 ``_select()``。
    所以确证信号只能从日志里拿，见 :class:`_ConnectionWatcher`。
    """
    if reporter is None:
        client.start()
        return

    # 还没开始连。先落一个「连着吗还不知道」的状态，而不是先宣布就绪。
    reporter.update(state="starting", connected=False)

    watcher = _ConnectionWatcher(
        reporter, "ready" if bot_open_id else "degraded"
    )
    sdk_log = logging.getLogger(_SDK_LOGGER_NAME)
    # 状态**依赖**这一条日志，所以必须保证 level 放得过 INFO。
    #
    # 踩过的坑：原先指望 SDK 构造 Client 时会把级别设成调用方给的那个值
    # （bridge 传的是 INFO，于是碰巧能用）。可一旦有人把日志级别调成
    # WARN/ERROR，「connected to」就不打了，状态会**永远**停在「正在连接」——
    # 一个自己引入的静默失效，而且只在改日志级别时才发作。
    #
    # 只在会挡住时**调低到** INFO；调用方主动要更啰嗦的（DEBUG）时不按回去。
    if sdk_log.level == logging.NOTSET or sdk_log.level > logging.INFO:
        sdk_log.setLevel(logging.INFO)
    sdk_log.addHandler(watcher)
    try:
        client.start()                      # 连上时 watcher 会翻成 ready
    except Exception as exc:                # noqa: BLE001 - 报出去再照旧抛出
        # 启动就失败时必须说清，别留一个 ready 的假状态在盘上。
        try:
            reporter.update(
                state="down", connected=False, last_error=f"连接失败：{exc}"
            )
        except Exception as exc:                   # noqa: BLE001
            log.warning("【_run_connection】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass
        raise
    finally:
        # start() 正常返回意味着事件循环结束了；一直阻塞时不会走到这。
        sdk_log.removeHandler(watcher)


def _log_path(db: str | None) -> Path:
    """日志文件放哪：与身份缓存、事件去重表**同源**。

    复用 :func:`state_home`（而不是自己拼 ``~/.freeagent``）：它已经处理了
    ``FREEAGENT_HOME`` 与 ``--db`` 跟随，且明确禁止另写一份路径解析 ——
    复制粘贴的解析迟早漂移，而漂移的表现是「缓存写在 A、读取去 B 找」，
    于是缓存永远命中不了，**且没有任何报错**。

    契约见设计文档 11.9.5。
    """
    return state_home(Path(db).parent if db else None) / "feishu.log"


def _log_handlers(args: argparse.Namespace) -> list[logging.Handler]:
    """stderr + **UTF-8** 文件。

    踩过的坑（实测）：原先这里只写 ``logging.basicConfig(level=..., format=...)``，
    它只建 ``StreamHandler(stderr)``，**没有 FileHandler**。于是
    ``feishu.log`` 的内容是**启动器把 stderr 重定向**进去的 ——
    而重定向的编码取决于**启动那个 shell 的代码页**：

    ====================  ==========
    启动方式                写出的中文
    ====================  ==========
    UTF-8 终端              UTF-8
    中文 Windows 的 cmd(936)  **GBK**
    ====================  ==========

    后果不是「日志不好看」，是**排障会被骗**：实测 9826 行合法 UTF-8 里
    混着 4 行 GBK，而那 4 行恰好是两次真实点击（``【卡片动作】允许`` /
    ``【卡片动作】拒绝``）。用 UTF-8 grep「卡片动作」**一条都搜不到** ——
    险些反过来断定「实机证据是假的」。

    所以编码**必须显式钉死** ``utf-8``，且**不许依赖任何隐式默认**。

    ``encoding`` 写死而不是跟随 locale：跟随 locale 等于把这个 bug 换个
    地方复现。日志是给人（和工具）读的，跨机器可读比「合本地口味」重要。

    **stderr 保留**：控制台仍要看得到日志。文件是为了**事后**能查。

    建文件失败**不许炸桥接** —— 记一条 stderr 告警然后只留 stderr。
    日志是诊断手段，为了写日志而拒绝启动是本末倒置。
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    path = _log_path(getattr(args, "db", None))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
    except OSError as exc:
        # 此时 logging 还没配好，print/stderr 是唯一能说话的地方。
        log.warning("【_log_handlers】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        print(f"⚠ 日志文件开不了（{path}：{exc}），日志只走 stderr", file=sys.stderr)
    return handlers


def _interrupt_on_break(signum: int, frame: object) -> None:
    """把 SIGBREAK 变成 ``KeyboardInterrupt``（与 ``web/serve.py`` 同一修法）。

    Windows 上 Ctrl+Break 触发的是 SIGBREAK，而 CPython 默认不给它装
    handler —— 结果是 ``TerminateProcess``：``finally`` 不跑，
    ``app.close()`` 不执行（它管着的 opencode 引擎子进程成孤儿），
    ``lock.release()`` 也不走。开发监督进程 ``tools/dev_server.py`` 重启
    桥接时发的正是 CTRL_BREAK，没有这一行，改一次 feishu/ 代码就孤儿
    一批引擎进程 —— ``web/serve.py`` 在 V1.221 装了同一修法，这里补齐。
    """
    raise KeyboardInterrupt


def _import_sdk() -> tuple[Any, Any]:
    """导入飞书 SDK，返回 ``(lark, ws_client)``。

    单独抽出来是为了**能被替身顶掉**（测试里不装 ``lark_oapi`` 也要能验
    :class:`_SdkLoad` 的行为）。真实导入的耗时见它的说明。
    """
    import lark_oapi as lark
    from lark_oapi.ws import client as ws_client

    return lark, ws_client


class _SdkLoad:
    """在后台线程里 ``import lark_oapi``，与建库/探身份**并行**。

    为什么值一个类（实测数据，不是猜测）：

    ==========  ==========
    场合          ``import lark_oapi`` 耗时
    ==========  ==========
    冷启（首次）   **101.1 秒**
    热启          9.2–13.4 秒
    ==========  ==========

    这台机器上冷启要 101 秒（上千个 ``api/*/v1`` 子模块，每个 .pyc 都要过
    一遍文件系统扫描）。而它原先写在 ``main()`` 末尾「建 Client」那一行，
    于是这 100 秒里：**stderr 一个字都没有、状态文件停在 ``starting``、
    进程没有任何外连** —— 与「卡死」在证据上完全一样。

    代价是真实的：V1.513 之前我就是被这个假象带到「进程僵死」的结论上，
    杀掉重启、重启再杀，前后白等三轮。所以这里做两件事 ——
    **挪到最前面**（与那几秒的建库/探身份并行），以及**进入和退出都打日志**
    （打不出日志的长等待，与死掉无法区分）。
    """

    def __init__(self, importer: Any = None) -> None:
        self._importer = importer or _import_sdk
        self._mods: tuple[Any, Any] | None = None
        self._error: BaseException | None = None
        #: 导入本身花了多久（不是「等了多久」——两者差着并行的那几秒）
        self.elapsed: float = 0.0
        self._thread = threading.Thread(
            target=self._run, name="feishu-sdk-load", daemon=True
        )

    def _run(self) -> None:
        started = time.perf_counter()
        try:
            self._mods = self._importer()
        except BaseException as exc:  # 含 ImportError：交给 join() 那边按原路径处理
            self._error = exc
            # 仍要打一行（V1.514 补）：audit_silent 不许「except 块只赋值、不
            # 说话」—— 那条规矩是有道理的，这里两件事正是靠这一行分开的：
            # **导入失败**（有这行、紧跟 join 抛出的安装话术）与 **导入很慢**
            # （没有这行、只有稍后那行「已就绪」带耗时）。刻意用 INFO 而不是
            # ERROR：失败会由 join() 原样抛出并按缺依赖的话术收尾，这里只是
            # 「这一支先知道了」。
            log.info(
                "飞书 SDK 导入失败（%.1f 秒）：%s: %s",
                time.perf_counter() - started,
                type(exc).__name__,
                exc,
            )
        self.elapsed = time.perf_counter() - started

    def start(self) -> "_SdkLoad":
        self._thread.start()
        return self

    def join(self) -> tuple[Any, Any]:
        """等导入结束；导入失败就把**原异常**抛出去。

        原样抛出而不是包一层：``main()`` 里 ``except ImportError`` 那段
        「缺依赖 → 给 ``pip install ".[feishu]"``」的话术要认得出它是
        ``ImportError``，包一层就变成「意外异常 + traceback」。
        """
        self._thread.join()
        if self._error is not None:
            raise self._error
        assert self._mods is not None
        return self._mods


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="freeagent-feishu",
        description="把本地助手接到飞书/Lark（长连接，无需公网 IP）",
    )
    parser.add_argument("--db", default=None,
                        help="数据库路径（默认 ~/.steward；旧 ~/.freeagent 有库则沿用）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=_log_handlers(args),
        # ``force=True`` **不是**为了覆盖别人的配置，而是为了不漏句柄。
        #
        # ``basicConfig`` 在 root logger 已有 handler 时是**静默 no-op** ——
        # 于是 :func:`_log_handlers` 建出来的 ``FileHandler`` 既没被装上、
        # 也没人关，``ResourceWarning: unclosed file`` 就漏出来了。
        # 表现很误导：报的是「文件没关」，根因却是「配置压根没生效」。
        # 本函数是进程入口（CLI/被 supervisor 拉起），本就**该**由它决定日志。
        force=True,
    )

    # 越早注册越好：后面任何一步卡住时 Ctrl+Break 都该能优雅停（见
    # :func:`_interrupt_on_break` 的 docstring）。非主线程/受限环境装不上
    # 就退回原行为——硬终止，只是孤儿进程的老代价。
    if hasattr(signal, "SIGBREAK"):
        try:
            signal.signal(signal.SIGBREAK, _interrupt_on_break)
        except (ValueError, OSError) as exc:
            log.warning("【main】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            pass

    try:
        config = load_config()
        config.check_ready()
        lock_port = lock_port_from_env()
    except ConfigError as exc:
        print(f"配置有问题：{exc}", file=sys.stderr)
        return 2

    # 单实例守卫放在最前面：连库都不必打开就能发现「已经有一个在跑」。
    lock = PortLock(lock_port)
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        print(f"起不来：{exc}", file=sys.stderr)
        return 4

    # 飞书 SDK 的导入在这里**先开一支线程跑起来**，与下面建库、探身份并行
    # （冷启 101 秒的理由见 :class:`_SdkLoad`）。两个理由都写成日志：
    # 「开始加载」让用户知道那 100 秒在干什么，「加载完成 + 耗时」让事后
    # 分得清「慢」与「卡死」—— 没有这两行，长等待与死掉在日志里长得一样。
    sdk = _SdkLoad().start()
    log.info("正在加载飞书 SDK（冷启实测约 100 秒，热启约 10 秒；此间还没有长连接）")

    # 资源清理集中在一个 ``finally``。此前有两条出错路径会漏：
    # 第二个 ``ImportError``（SDK 装了一半、``lark_oapi.ws`` 缺失时）没放锁，
    # 而非 ``ImportError`` 的异常连 ``app.close()`` 都不走。漏放锁的后果很
    # 难查 —— 「桥接起不来，但看不出为什么」，而这正是这道守卫唯一的作用。
    #
    # 意外的异常**不吞**：让它带着 traceback 冒出来，只是资源照样收干净。
    app = None
    bridge = None
    reporter = None
    try:
        from ..app import build_app
        from ..services.channel import ChannelService
        from .dedup import SeenEventStore, default_path
        from .sender import FeishuSender

        app = build_app(args.db)
        sender = FeishuSender(config)

        # 卡片处理器要用**同一个**库连接 —— 不新建第二个。
        # 新建会绕开 app.lock，于是「桥接写答复 / 执行器读答复」变成两个
        # 连接各写各的，锁形同虚设（实测会撞 SQLite 的 busy）。
        #
        # 必须放在 ``build_app`` **之后**：原来写在前面，于是「假装缺 SDK」
        # 那条测试直接 ``AttributeError: 'NoneType' has no attribute 'conn'``
        # —— 而它本该验的是「缺依赖时要给安装提示」。
        global _card_conn
        _card_conn = app.conn
        # 选项卡（只读视图切换）要用**同一个** ChannelService 与 sender。
        # 与 _card_conn 同理：卡片回调是模块级 handler，拿不到实例。
        global _card_channel, _card_sender
        _card_channel = ChannelService(app, allowed_senders=config.allowed_users)
        _card_sender = sender

        # 身份（V1.218）：白名单里每张脸登记成一个人。放在这、放在任何消息
        # 之前 —— 表要先于消息存在，否则第一条消息到达时「谁在说话」无从查。
        # 失败就抛（配置里的标识不合法 = 配置错），不带着半截身份继续跑。
        new_users = bootstrap_principals(app, config.allowed_users)
        if new_users:
            log.info("白名单登记了 %d 个新的人", len(new_users))

        # 状态文件跟着 ``--db`` 走：改了库的位置，去重记录和身份缓存也跟着走，
        # 不会「换了一套数据却还记着旧的事件 id」。
        home = state_home(Path(args.db).parent if args.db else None)

        seen = SeenEventStore(default_path(home))
        if seen.last_error:
            log.warning("事件去重表：%s", seen.last_error)

        # bot 身份：群里「只认 @ 自己」的唯一依据。探不到就失败关闭，
        # 所以下面必须**显著告警**——否则用户只见群里静默，无从判断原因。
        #
        # 踩过的坑（类型检查抓出来的，1076 个测试全都漏了）：
        # ``resolve_identity`` 返回的是 ``BotIdentity`` **对象**，而
        # ``FeishuBridge`` 要的是 ``str``。之前直接把对象传进去，
        # ``self.bot_open_id`` 存下的是对象，于是 events.py 里
        # ``mention_open_id == bot_open_id`` 恒为 False ——
        # **真实环境里 bot 在群里永远不会被 @ 叫醒，而且一声不吭**。
        # 测试抓不到是因为每条测试都直接注入 ``"ou_bot"`` 这样的裸字符串，
        # 从没走过 ``main()`` 这段真实装配。
        identity, note = resolve_identity(sender, home=home)
        bot_open_id = identity.open_id if identity is not None else None
        if bot_open_id is None:
            log.warning(
                "⚠ %s\n"
                "  私聊不受影响，但**群里 @ 它也不会回**，直到探测成功。\n"
                "  我会在后台按退避重试（最多约 33 分钟），探到就自动恢复，"
                "不用你重启。若每次都失败，跑 "
                "`python -m freeagent.feishu.doctor` 看这一项 —— "
                "那通常是凭据或权限配错，不是网络问题。",
                note,
            )
        else:
            log.info("bot 身份 %s（%s）", bot_open_id, note)

        channel = ChannelService(
            app, allowed_senders=config.allowed_users, dedup=seen
        )

        # 运行状态上报（设计方案 12.7）。先报「还没连上」—— 用户在控制面
        # 看到 starting 比看到一片空白好，那片空白会被当成「界面坏了」。
        #
        # 刻意**建在桥接之前**：桥接要把「最近见过谁」写进状态文件，需要
        # 拿着 reporter 的引用（见 record_sender 的说明）。先后反了就得回头
        # 补一个 setter，那比挪两行更啰嗦。
        reporter = StatusReporter(status_path(home))
        reporter.update(
            state="starting",
            connected=False,
            bot_open_id=bot_open_id or "",
            bot_name=identity.app_name if identity is not None else "",
            allowed_users_count=len(config.allowed_users),
            lock_port=lock_port,
            dedup_entries=len(seen),
            last_error="",
            # 记下「这个进程是照着哪份配置起来的」。界面拿它跟盘上现在的
            # 配置比，就知道要不要提示重启（12.7）—— 少了它，界面只能显示
            # 「已保存」，而那可能根本没生效。
            config_revision=config_revision(home),
        )
        reporter.start()

        bridge = FeishuBridge(
            channel, sender, config,
            bot_open_id=bot_open_id, reporter=reporter, home=home,
            # 待处理收集器（11.18）：捕获侧与澄清侧（/pending）共用同一个
            # 服务实例与同一个库连接 —— 不新建第二个连接，那会绕开 app.lock
            # （同 _card_conn 那条注释的理由）。
            pending=app.pending,
            # 身份表（架构文档 §10 Step 0）：只用来「认人」写审计，
            # 「谁能指挥本机」仍是白名单的活。
            principal=app.principal,
        )
        if bot_open_id is None:
            # 探到了就不起这个线程：没得可重试，白白挂个线程只增加出错面。
            bridge.start_identity_recovery(sender, home=home)

        bridge.start_worker()
        bridge.start_reminders()

        # 到这里才等那支导入线程 —— 上面建库/登记身份/装状态上报的几秒它
        # 一直在并行跑。缺依赖（没装 ``[feishu]`` extra）就在这一行抛
        # ``ImportError``，落到下面那段「装它：pip install ".[feishu]"」。
        waited = time.perf_counter()
        lark, ws_client = sdk.join()
        log.info(
            "飞书 SDK 已就绪（导入 %.1f 秒，本进程又等了 %.1f 秒；"
            "这一段过去之后才开始连）",
            sdk.elapsed, time.perf_counter() - waited,
        )

        client = ws_client.Client(
            config.app_id,
            config.app_secret.use(),      # SDK 要裸字符串
            log_level=lark.LogLevel.INFO,
            event_handler=_build_handler(bridge),
            domain=config.base_url,
        )
        # 注意：**「Client 对象造好了」不等于「连上了」**。真正握手在
        # ``client.start()`` 里面，而它是阻塞的。所以这里先报 degraded，
        # 连上之后再报 ready —— 反过来做的话，控制面会在根本没连上时
        # 傻傻地显示「已连接」。
        reporter.update(
            state="degraded" if bot_open_id is None else "starting",
            connected=False,
        )
        log.info(
            "正在建立飞书长连接（域名 %s，授权 %d 人，提醒轮询 %s，"
            "跨重启去重已记住 %d 条，@ 门控 %s）",
            config.base_url, len(config.allowed_users),
            f"{config.reminder_poll}s" if config.reminder_poll else "关",
            len(seen),
            "按 open_id 判定" if bot_open_id else "失败关闭（身份未知）",
        )
        _run_connection(client, reporter, bot_open_id)
        return 0
    except ImportError as exc:
        print(
            f"缺少飞书依赖：{exc}\n"
            '装它：pip install ".[feishu]"',
            file=sys.stderr,
        )
        return 3
    except KeyboardInterrupt:
        log.info("收到 Ctrl+C，正在退出")
    finally:
        # 每一步都自己兜住：清理抛异常会把原始异常盖掉，还会连带跳过
        # 后面的关库和放锁 —— 那比不清理更糟。
        if reporter is not None:
            try:
                reporter.stop()
            except Exception:
                log.warning("停状态上报出错（已忽略）", exc_info=True)
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                log.warning("停桥接出错（已忽略）", exc_info=True)
        if app is not None:
            try:
                app.close()
            except Exception:
                log.warning("关库出错（已忽略）", exc_info=True)
        lock.release()
    return 0


#: 踩过的坑：一开始漏了这个守卫，于是 ``python -m freeagent.feishu.bridge``
#: 只是导入模块、什么都不做、**退出码 0 且没有任何输出** ——
#: 看起来「启动成功了」，其实一条命令都没执行。控制台脚本
#: （``freeagent-feishu``）走的是另一条路，所以它是对的，``-m`` 这条却是哑的。
#: 联调时白等一轮才发现。
if __name__ == "__main__":
    raise SystemExit(main())
