"""远程通道（飞书等）共用的消息路由层 —— **不含任何传输代码**。

这个模块刻意**不碰飞书**：不 import 飞书 SDK、不做 WebSocket、不发 HTTP。
它只回答一个问题 ——「一条聊天消息进来，应该回什么文字」。

传输层（长连接、事件解析、卡片、去重投递）由外面接上。这样分层的好处是
核心包继续保持零依赖：装不装飞书都不影响 ``freeagent`` 本身。

## 为什么不重写一套命令，而是包住终端那一套

本项目的核心承诺是「共用服务层，规则不会漂移」。如果通道另写一套命令解析，
那么终端能做的事和飞书能做的事迟早分叉 —— 而且分叉的方向通常是**权限悄悄变大**：
终端上要敲 `/accept` 才能采纳的草稿，通道里可能就顺手接了。

所以这里把 :class:`~freeagent.cli.app.Repl` 的 ``out`` 换成缓冲区，
直接复用它的全部派发逻辑。**业务规则只有一份**，通道只是换了个输出目的地。

## 四条从实测/事故里学来的约束

1. **提醒不能顺带渲染。** ``reminders.due()`` 是**纯查询**（不落去重令牌），
   所以一条普通消息不会再把提醒**消费掉**；但沿用终端 ``handle()`` 仍会
   把到期提醒**渲染进不相干的回复里** —— 用户问「今天该做什么」却收到
   一坨提醒，答非所问。所以这里一律 ``check_reminders=False``，
   提醒改由 :meth:`due_reminders` 按节奏推送。
2. **白名单默认为空 = 全部拒绝。** 和 ``delegate.projects`` 同一个原则：
   链路终点是「在你机器上执行代码」，所以默认必须是**关**的，不是开的。
3. **按 chat 保留对话状态。** 终端的「这是放到哪个脉络里？」追问是**有状态**的；
   聊天天然是持久会话，所以每个 chat 保留一个 ``Repl``，而不是每次新建。
4. **白名单检查必须排在去重之前。** 反过来的话，未授权者的 ``event_id``
   会先进去重表 —— 陌生人只要狂发消息就能把表撑大。生产里那张表是落盘的，
   那等于让别人消耗你的磁盘。顺序见 :meth:`handle`。
"""

from __future__ import annotations

import threading

import io
import time
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable
import logging

log = logging.getLogger(__name__)

if TYPE_CHECKING:  # 避免运行期导入 app（app 会导入 services，会成环）
    from ..app import App

__all__ = [
    "ChannelReply",
    "ChannelService",
    "Deduplicator",
    "InMemoryDeduplicator",
    "DEFAULT_CHANNEL",
]

#: 回复里明确告知「这条没生效」时的统一措辞。宁可啰嗦也不能让用户
#: 以为操作成功了 —— 通道是异步的，没有终端那声回车给他确认。
DENIED = "这条没有执行。"

#: 超过这个长度就截断。飞书单条消息有上限，而「静默截断」比「说被截断了」
#: 危险得多：用户会以为看到的是全部。
MAX_REPLY_CHARS = 3500

#: 内存去重表的默认参数。与 ``feishu/dedup.py`` 的同名常量**必须一致** ——
#: 两份数值是刻意重复的：``services`` 层不能 import ``feishu``（那是唯一
#: 依赖 SDK 的一层），所以这里复制一份，并由
#: ``tests/test_feishu_dedup.py`` 断言两者相等，防止悄悄漂移。
DEFAULT_DEDUP_TTL_SECONDS = 24 * 3600
DEFAULT_DEDUP_MAX_ENTRIES = 2048

#: 本服务默认服务的通道。**与** :data:`freeagent.cli.app.CHANNEL_FEISHU`
#: **刻意重复**，理由同上面那对去重常量：本模块不能 import ``cli``
#: （:mod:`freeagent.cli.app` 很重，且它的通道常量住在那里只是因为
#: :class:`~freeagent.cli.app._ChannelCtx` 住在那里）。两份值由
#: ``tests/test_channel_channels.py`` 断言相等，防止悄悄漂移。
#:
#: 加微信时**不要**在这里改默认值 —— 默认值说的是「本类当前服务谁」，
#: 而新通道应该**新构造一个实例**并显式传 ``channel="wechat"``。
DEFAULT_CHANNEL = "feishu"


#: ``@runtime_checkable`` 是刻意的：``isinstance`` 只校验方法**存在**，
#: 不校验签名 —— 签名靠类型检查器。于是这个协议有了一个可执行的形状断言
#: （见 ``tests/test_channel.py``），而落盘实现和内存实现的签名漂移由
#: LSP 兜住。两者配合才完整，只靠其中一个都会漏。
@runtime_checkable
class Deduplicator(Protocol):
    """「这个事件见过吗」。

    刻意做成协议而不是具体类：落盘实现在 ``feishu/dedup.py``，而本模块
    **不能** import 它（那会顺着 SDK 依赖爬进核心包）。默认给内存实现，
    桥接再把落盘那个注入进来。见设计方案 11.9.2 与 12.3 分层纪律。
    """

    def is_duplicate(self, event_id: str) -> bool:
        """见过（含本次）返回 ``True``。"""
        ...


class InMemoryDeduplicator:
    """进程内去重。**默认实现**，也是测试用的那个。

    和 ``feishu/dedup.py`` 的落盘版**同语义**（同样有 TTL 与条数上限），
    只差持久性。这样两条路径的行为不会因为「换了实现」而悄悄变宽或变严。
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_DEDUP_TTL_SECONDS,
        max_entries: int = DEFAULT_DEDUP_MAX_ENTRIES,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._ttl = float(ttl_seconds)
        self._max = int(max_entries)
        self._now = now
        self._seen: dict[str, float] = {}

    def is_duplicate(self, event_id: str) -> bool:
        if not event_id:
            return False
        now = self._now()
        cutoff = now - self._ttl
        # 顺带剪掉过期的：只留一个 dict 就会随时间单调增长
        for key in [k for k, t in self._seen.items() if t < cutoff]:
            del self._seen[key]
        if event_id in self._seen:
            self._seen[event_id] = now
            return True
        self._seen[event_id] = now
        overflow = len(self._seen) - self._max
        if overflow > 0:
            for key in sorted(self._seen, key=self._seen.get)[:overflow]:
                del self._seen[key]
        return False

    def __len__(self) -> int:
        return len(self._seen)


@dataclass(frozen=True, slots=True)
class ChannelReply:
    """一条消息的回复。"""

    text: str
    #: 是否被拒（不在白名单 / 被去重丢弃）。用于日志与测试。
    denied: bool = False

    #: **为什么**被拒。空串 = 不给理由（默认）；非空时是一句面向调用方的
    #: 短标签，如 ``"allowlist"``。
    #:
    #: 为什么需要它：``denied=True`` 之前把**三种完全不同的东西**混在一起 ——
    #: 白名单拒绝、重复事件（要静默）、空消息（要回「说点什么吧」）。
    #: 传输层只能靠 ``text`` 是否为空去猜，而那个启发式在
    #: 「白名单拒绝恰好回空串」时会误判成重复事件，于是**陌生人被静默**。
    #: 给一个可枚举的理由，各条路径自己认自己的那种。
    #:
    #: 刻意**只放标签不放文案**：文案属于呈现，是桥接的事；
    #: 这一层不能碰传输，也不该替用户决定他看到什么。
    deny_reason: str = ""
    #: **只读视图选项**。非空时，飞书侧应渲染成**按钮卡**而不是纯文字。
    #:
    #: 为什么需要它：低置信度时 :class:`ChatService` 返回 ``CLARIFY``
    #: （见设计文档 12.1.1「写侧兜底：默认问，不默认记」），而那个 kind
    #: 在这一层被丢掉了 —— 桥接拿到的只有一串文字，于是**只能回纯文本**，
    #: A 方案（点一下就好）就没法做。
    #:
    #: 只装**只读**视图。只读没有副作用，因此**不需要审批凭据** ——
    #: 按钮的 value 直接带视图名即可，那张卡是**无状态**的。
    choices: tuple[str, ...] = ()

    #: Plan 模式要确认的计划行（设计文档 12.7.2）。**空 = 本轮不需要确认卡**。
    #:
    #: 刻意与 :attr:`choices` 分开而不合并成「带凭据的选项卡」：那张卡的
    #: 语义是「我没把握，请选一个」—— **只读、无副作用**。而这里点了会
    #: **建事务**，是写操作。把两者塞进同一个字段，桥接就没法区分该不该
    #: 走审批凭据，而漏判的后果是「点一下就建了事务」。
    plan_confirm: tuple[str, ...] = ()

    #: 本轮要发的**事务动作卡**（``(task_id, title, state_label)``）。空 = 本轮不发。
    #:
    #: 与 :attr:`choices` / :attr:`plan_confirm` 分开而不合并：那张卡回答的是
    #: 「我选哪个」（读），这张卡回答的是「对这条事务做什么」（写）。混在一个
    #: 字段里桥接就得猜「点了要不要落库」，而漏判的后果是「点一下就改了状态」。
    #:
    #: 非空的两个来源（V1.61 起）：**委派建好**（:meth:`Repl._cmd_delegate`，
    #: 文本里让人手打 ``/start <id>``，这张卡就是那句话的按钮版）与
    #: **today 最高优先事务**（:meth:`Repl._cmd_today`，今天排期第一条附
    #: 开始做 / 做完啦 / 等会再做按钮）。第三项 ``state_label`` 是卡上「当前状态」
    #: 文案 —— 委派卡是「待办（执行器不会碰它）」，today 卡是事务实际状态。
    task_action: tuple[str, str, str] | None = None

    #: **情境建议按钮**（V1.235）：``(按钮文案, 命令, 任务id)`` 元组。
    #: 空 = 本轮不发。记完事务后附「拆步骤 / 出个骨架」—— 那句话以前
    #: 是回执里的一行 ``/draft xxx`` 命令教学，与「主体是语言，选择是
    #: 辅助」（V1.231）相抵触；现在由桥接渲染成按钮卡，用户点一下就执行，
    #: 永远不见命令。
    #:
    #: 与 :attr:`task_action` 分开而不合并：动作卡改的是**这条事务的状态**
    #: （写、需窄白名单），建议按钮做的是**下一步加工**（/steps、/draft），
    #: 两族的按钮语义、允许集、出现时机都不同 —— 合并就得让一个字段
    #: 同时装两种契约。
    suggestions: tuple[tuple[str, str, str], ...] = ()

    #: 建议卡的**抬头**（V1.251）。空串 = 由桥接用默认那句。
    #:
    #: 抬头必须跟着场景走：记完事务那一屏是「下一步」，会话抽屉那一屏
    #: 是「会话」—— 写死一句放在另一边，卡面就在说一句与它做的事无关的话。
    #: 只是措辞、不改任何行为，所以另起一个字段，而不是把元组撑成四元组
    #: （那会把一批测试替身的形状一起改掉）。
    suggestions_note: str = ""


@dataclass(frozen=True, slots=True)
class ReminderBatch:
    """一次推送的**两半**：要发的话，和还没落库的凭据。

    刻意不把确认藏在取提醒里面 —— 传输层拿到文字时才刚开始发，
    发没发成功只有它知道。取的时候就把令牌落了，失败那条就永远丢了
    （设计文档 9.2）。

    这是**纯数据**，不持有任何协作者也不自己落库。确认走
    :meth:`ChannelService.confirm_reminders`，与 :meth:`due_reminders`
    对称 —— 两个方法都在这一层碰 reminders，调用方只管发。
    """

    #: 合并摘要正文；空串表示这轮没有到期提醒。
    text: str
    #: 确认用的凭据；``text`` 为空时为 ``None``。
    digest: ReminderDigest | None = None


@dataclass(frozen=True, slots=True)
class DailyBatch:
    """每日「该看总览」推送的两半（V1.60）：要发的话 + 去重日。

    与 :class:`ReminderBatch` 同一模式 —— 取与发送分开，纯数据不自落库。
    V1.233 起 ``day`` 非空即表示**令牌已占下**（``due_daily`` 返回前就落了
    ``daily_digests``）：发送成功无须再确认，失败调
    :meth:`ChannelService.release_daily` 退坑。
    """

    #: 总览正文；空串表示今天无需推送（没事 / 已推过 / 窗口内）。
    text: str
    #: 去重日；``text`` 为空时为 ``None``。
    day: str | None = None
    #: 三个计数（V1.511）。推送侧要拿它们**摆按钮**：正文里不再写
    #: 「/pending」这类命令（V1.231），而按钮该有哪几颗只能由这三个数决定。
    #: 让桥接自己再读一遍库会得到第二份数字，且可能与正文对不上。
    pending_count: int = 0
    nudge_count: int = 0
    overdue_count: int = 0


class ChannelService:
    """把聊天消息路由到与终端**完全一致**的命令语义。"""

    def __init__(
        self,
        app: App,
        *,
        allowed_senders: frozenset[str] = frozenset(),
        max_chats: int = 64,
        dedup: Deduplicator | None = None,
        channel: str = DEFAULT_CHANNEL,
    ) -> None:
        """``allowed_senders`` 是飞书 ``open_id`` 集合。

        **留空 = 谁都不许指挥。** 这是有意的：白名单是「谁能触发本地执行」
        的信任边界，默认必须朝关的方向。往里加人要显式，不能靠漏配。

        ``dedup`` 默认内存表；桥接会注入落盘版（跨重启记得住）。
        刻意允许替换 —— 跨重启去重要落盘，可本模块不能碰文件系统与 SDK。

        ``channel`` 是这条通道的标识（设计文档 11.11）。它会被写进
        :class:`~freeagent.cli.app._ChannelCtx`，用来回答一个二值问题：
        **这条通道能不能主动推送**（11.11.2）。此前那个问题不需要问 ——
        因为飞书是唯一的远程通道；多一个 WEB 通道之后，把 ``"web"`` 当成
        「回推目的地」写进库里就会让执行器发错地方（实测过）。

        它**不是**授权判据：那在 :meth:`is_allowed`，看的是
        ``allowed_senders``。两者是不同的东西，别合并 ——
        「谁能指挥本机」和「结果往哪儿送」是两件事。
        """
        self.app = app
        self.allowed = allowed_senders
        self.max_chats = max_chats
        self.channel = channel
        self.dedup: Deduplicator = dedup if dedup is not None else InMemoryDeduplicator()
        # 标注成 ``Any`` 而不是 ``object``：这里存的是 :class:`Repl` 实例，
        # 而 ``object`` 会让下面每一次 ``repl.out = …`` / ``repl.handle(…)``
        # 都变成类型错误（``object`` 上没有那些属性）。类型标注写窄一点，
        # 换来的是**真实**的检查而不是一堆假错误。
        self._repls: OrderedDict[str, Any] = OrderedDict()
        #: **每个会话一把锁** —— 只给自由文本用（设计文档 12.7.2 的 R1）。
        #:
        #: 为什么要按会话：``app.lock`` 是**进程级**的，而一次飞书往返含网络
        #: 等待（``classify``、``refine_title``；配置 20s，两次连着来最坏
        #: 40s）。于是 A 在思考时，B 的 ``/today``、卡片点击回执全排在同一把
        #: 锁后面 —— 实测 B 至少等了 0.6s，而它只是跑了个本地查询。
        #:
        #: 为什么**写入序列**不靠它：``TaskService.create`` 是三条语句，而
        #: ``sqlite3.threadsafety == 3`` 只保证**语句级**串行。我曾试过把整
        #: 把锁换成按会话的，结果并发直接炸
        #: ``sqlite3.IntegrityError: FOREIGN KEY constraint failed``。
        #: 所以现在**两道锁各管一段**：
        #:
        #: - 这里（按会话）：护住 Repl 的**内存可变状态** ——
        #:   ``_pending`` / ``_plan`` / ``_mode`` / ``_last_items``。
        #:   同一会话两条消息交错会把答案对错号、把计划搅乱。
        #: - ``Repl._create`` 内部（进程级）：护住**写入序列**的原子性。
        self._chat_locks: dict[str, threading.Lock] = {}
        #: 上一条消息附带的只读视图选项。飞书侧据此渲染按钮卡。
        self._last_choices: tuple[str, ...] = ()
        #: 本轮要请人确认的计划行（Plan → Build）。空 = 不发确认卡。
        self._last_plan_confirm: tuple[str, ...] = ()
        #: 本轮要发的**事务动作卡**（``(task_id, title)``）。``None`` = 不发。
        #: 只有 ``/delegate`` 建好委派那一轮会非空（设计文档 11.9.8）。
        self._last_task_action: tuple[str, str] | None = None
        #: 情境建议按钮（V1.235）。与 ``_last_choices`` 同归属 —— 属于
        #: 「那一条回复」的卡，每条消息清空（见下方重置点）。
        self._last_suggestions: tuple[tuple[str, str, str], ...] = ()
        #: 建议卡的抬头（V1.251）。空 = 桥接用默认那句「下一步…」。
        self._last_suggestions_note: str = ""

    # -- 白名单 ------------------------------------------------------------- #
    def is_allowed(self, sender_ids: str | Iterable[str]) -> bool:
        """这个发送者在白名单里吗。

        收**一个或多个**标识，逐一比对。理由：飞书同一个人有三层 ID
        （``open_id`` 应用级 / ``user_id`` 租户级 / ``union_id`` 开发者级），
        事件**实际带了哪几层**取决于应用申请了哪些权限。白名单只认一层的话，
        「配了却不灵」就只能靠翻代码定位 —— 这正是换飞书应用后 ``open_id``
        变化、白名单静默失效的那次。

        事件带了什么就用什么：**不**降级到名字匹配（名字可重名、可冒用，
        不能作为「谁能指挥本机执行代码」的判据）。
        """
        if isinstance(sender_ids, str):
            candidates = {sender_ids}
        else:
            candidates = {i for i in sender_ids if i}
        return bool(candidates & self.allowed)

    def allowlist_mismatch(self, sender_ids: str | Iterable[str]) -> str:
        """给日志/提示用的一句话：双方各是什么。

        「不在白名单」这四个字是排查的死路 —— 用户不知道自己那个 ID 变没变。
        所以把**事件里的每一层**和**白名单内容**都摆出来。
        """
        if isinstance(sender_ids, str):
            seen = {sender_ids}
        else:
            seen = {i for i in sender_ids if i}
        seen_text = ", ".join(sorted(seen)) or "空"
        allow_text = ", ".join(sorted(self.allowed)) or "空"
        return f"事件侧=[{seen_text}]，白名单=[{allow_text}]"

    def _chat_lock(self, chat_id: str) -> threading.Lock:
        lock = self._chat_locks.get(chat_id)
        if lock is None:
            lock = self._chat_locks[chat_id] = threading.Lock()
        return lock

    def _has_pending(self, conversation_key: str) -> bool:
        """这个会话正等着用户回答吗？（见上面「追问期走全局锁」的理由）"""
        repl = self._repls.get(conversation_key)
        return repl is not None and getattr(repl, "_pending", None) is not None

    # -- 会话键（V1.241 / 设计文档 §〇.10）------------------------------------ #
    def conversation_key(
        self, chat_id: str, root_id: str = "", *, root_sender: str = "",
        sender_open_id: str = "",
    ) -> str:
        """这句话属于哪条会话。

        四条规则，顺序即优先级（§〇.10.4）：

        1. 根消息**是我们发的**（在 `sent_roots` 里）→ 归它记着的那条会话。
           机器人自己开的话题不新开线 —— 这是整件事的地基；
        2. 这个 `root_id` 已经是一条会话的键（我们认过它是用户话题）→ 就它；
        3. `root_id` 不认识，但它**是说话人自己发的** → 用户新建的话题 →
           新会话，键 = `root_id`；
        4. 其余（含查不出发送者）→ 该 chat 的主线，键就是 `chat_id`。

        **第 3 条的判据是「根消息也是这个人发的」，不是「我们不认识它」。**
        差别至关重要：V1.90 起我们发出去的每张卡都是一个话题根，而
        **升级前那些卡没有登记过**。若把「不认识」等同于「用户建的」，
        用户在任意一张老卡下面回一句就会掉进一条新会话 —— 那正是 V1.238
        记下的坑（`_last_items` 空、指代全断），比不做更坏。

        第 4 条的键用**裸 chat_id** 而不是 `chat:<id>`：V1.238 起落库的
        会话键就是这个形状，改格式等于让所有老流水「对不上号」—— 而那
        不会报错，只会让用户觉得「昨天聊的没了」。root_id 是 `om_` 开头、
        chat_id 是 `oc_` 开头，天然不撞。
        """
        root = (root_id or "").strip()
        if not root:
            return chat_id
        log = getattr(self.app, "conversations", None)
        if log is None:
            return chat_id
        owner = log.owner_of_root(root)
        if owner is not None:
            return owner.external_key
        if log.by_key(self.channel, root) is not None:
            return root
        if root_sender and sender_open_id and root_sender == sender_open_id:
            return root
        return chat_id

    def remember_card_root(self, message_id: str, chat_id: str) -> None:
        """记下「这张卡是我们发的」，发卡之后调（V1.241 / 钩子在 V1.245）。

        登记在**发出去之后**：`message_id` 是响应里回来的。漏登记的后果
        不是报错，而是「用户在卡下面回一句，那句话掉进一条新会话」——
        所以它挂在 `FeishuSender.on_sent` 上由发送器统一回调，而不是每个
        发卡点各写一行（漏一处不会报错，只会在某天突然指代全断）。

        **不知道 chat 就不登记**：私聊发到 `open_id` 的那几条卡（授权 /
        提问 / 进度）拿不到 `chat_id`，登记了会把根记到一条空键的会话上。
        那几条继续走 `conversation_key` 第 ③ 条（问一句根消息的发送者），
        行为对、多一次接口 —— 这是已知且写明的代价。
        """
        if not (chat_id or "").strip():
            return
        log = getattr(self.app, "conversations", None)
        if log is None or not (message_id or "").strip():
            return
        with self.app.lock:
            conv = log.open(self.channel, chat_id)
            log.remember_root(message_id, conv.id, chat_id)

    # -- 路由 --------------------------------------------------------------- #
    def handle(
        self,
        chat_id: str,
        sender_ids: str | Iterable[str],
        text: str,
        *,
        event_id: str | None = None,
        conversation_key: str | None = None,
    ) -> ChannelReply:
        """处理一条消息，返回要回给用户的内容。

        ``sender_ids`` 收一个或多个标识，见 :meth:`is_allowed`。

        ``conversation_key`` 是「这句话属于哪条会话」（由传输层用
        :meth:`conversation_key` 算好）。**默认退回 ``chat_id``**：老调用方
        与老测试一条都不用改，且行为与 V1.238 逐字相同 —— 没有这个话题，
        一个 chat 就是一条线。
        """
        if not self.is_allowed(sender_ids):
            # 回给对方的仍然只有「没有权限」—— 说清「你差哪个 ID」等于给
            # 陌生人一个可探测的开关。详细对照只进日志（见 allowlist_mismatch）。
            #
            # ``deny_reason`` 让传输层能认出「这是白名单拒绝」并**只**在私聊
            # 里发配对卡（设计文档 11.9.8）。它是标签不是文案：文案由桥接决定。
            #
            # ⚠️ 这条**不削弱白名单**：配对解决的是「怎么拿到 open_id」，
            # 拿不到仍然拒绝启动（``feishu/config.py::check_ready``），
            # 而且这里的判定本身一个字都没变。
            return ChannelReply(text="没有权限。", denied=True, deny_reason="allowlist")

        if event_id is not None and self._is_duplicate(event_id):
            return ChannelReply(text="", denied=True)

        text = text.strip()
        if not text:
            return ChannelReply(text="说点什么吧。", denied=True)

        # 通道没有「会话结束」这回事，/quit 在这里是噪音。
        if text in ("/quit", "/exit", "/q"):
            return ChannelReply(
                text="这里退不出我 —— 想收尾去终端敲 /quit。", denied=True
            )

        sender = self._canonical(sender_ids)
        # 「哪条会话」与「发回哪个 chat」是两件事（V1.241）：前者是桶
        # （`_repls` / 锁 / 流水），后者永远是飞书的 chat_id。
        key = conversation_key or chat_id
        if text.startswith("/") or self._has_pending(key):
            # 命令与追问期仍走**进程级**锁：
            # - 命令是读-改-写的高发区（``/role-rename``、``/merge`` 改的是
            #   组织结构），交错会真的把数据搞坏；
            # - 追问期是在接续**上一条**的半截对话。
            # 而它们通常很快 —— 真正慢的是自由文本里的模型调用。
            with self.app.lock:
                reply = self._run(chat_id, sender, text, key)
        else:
            with self._chat_lock(key):
                reply = self._run(chat_id, sender, text, key)
        # 记流水必须持**进程级**锁（不要改回锁外）：它虽然只是追加两行，
        # 但结尾会 ``commit()``，而这条 sqlite 连接是所有线程共用的 ——
        # 别人正写到「INSERT tasks 写完、task_roles 还没写」时被这一次
        # commit 提交掉，库里就留下一条没有角色的事务。加压实测（8 线程
        # × 20 轮）必现 ``InvariantViolation: 事务 … 没有关联角色``，
        # 而按会话分的锁挡不住它：两条消息落在不同 chat 上，锁根本不相遇。
        # 追加很快、也不含网络，占进程级锁的代价可以忽略。
        with self.app.lock:
            self._note(key, text, reply)
        return ChannelReply(
            text=self._clip(reply),
            choices=self._last_choices,
            plan_confirm=self._last_plan_confirm,
            task_action=self._last_task_action,
            suggestions=self._last_suggestions,
            suggestions_note=self._last_suggestions_note,
        )

    def _note(self, conversation_key: str, said: str, reply: str) -> None:
        """把这一问一答记进聊天流水（V1.238）。

        **记在服务层，不记在桥接**：桥接是传输层，Web 与终端不经过它，
        记在那里就只有飞书有流水。而「电脑上问一半、手机上接着看」要求
        的是**一条线有两个使用者**。

        V1.241 起键是**会话键**（`ChannelService.conversation_key` 算出来的
        那个），不再是裸 `chat_id`：话题里说的话进那条话题的流水，主聊天流
        说的话进主线的流水。两个位置的守卫在 `conversation_key` 里，这里
        只管记。
        """
        log = getattr(self.app, "conversations", None)
        if log is None:  # 直接构造 App 的旧测试：没有流水就照旧跑
            return
        log.exchange(self.channel, conversation_key, said, reply)

    @staticmethod
    def _canonical(sender_ids: str | Iterable[str]) -> str:
        """记进 ``_ChannelCtx`` 的那一个标识。

        取值顺序 ``open_id`` → ``user_id`` → ``union_id``：优先用**应用级**
        的那个，因为它一定是飞书发的消息里最权威、最常用的标识；实在没有才
        退化。这里只影响「结果推回哪个会话」的记账，**不是**授权判据 ——
        授权在 :meth:`is_allowed`，那边看全部三层。
        """
        if isinstance(sender_ids, str):
            return sender_ids
        ids = [i for i in sender_ids if i]
        for wanted in ("ou_",):
            for candidate in ids:
                if candidate.startswith(wanted):
                    return candidate
        return ids[0] if ids else ""

    def _run(self, chat_id: str, sender_id: str, text: str, key: str | None = None) -> str:
        from ..cli.app import Repl, _ChannelCtx  # 局部导入：cli 层较重

        # `key` 缺省退回 chat_id：老调用方（含测试里直接调 `_run` 的那几处）
        # 与「这个 chat 只有一条线」的情况逐字等价。
        key = key or chat_id
        buffer = io.StringIO()
        repl = self._repls.get(key)
        if repl is None:
            repl = Repl(self.app, out=buffer)
            # **新建就意味着旧的刚被 LRU 淘汰掉**（``popitem(last=False)``）。
            # 那份被丢掉的 Repl 里可能带着一个进行中的 Plan，所以这里必须
            # 从盘上读回来 —— 否则症状是**静默丢失**：用户以为还在规划，
            # 实际 ``_plan`` 已空、模式已退回 build，且没有任何提示。
            # 实测过，不是假想。
            #
            # 恢复失败（没存过 / 已过期）不是错误：那就是「本来就没在规划」，
            # 属于正常状态。restore_plan 自己吞异常正是为此。
            repl.channel_ctx = _ChannelCtx(
                chat_id=chat_id, sender_open_id="", channel=self.channel,
                conversation_key=key,
            )
            try:
                repl.restore_plan()
            except Exception as exc:  # noqa: BLE001 - 恢复不了就当没在规划
                log.warning("【_run】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                pass
            self._repls[key] = repl
            while len(self._repls) > self.max_chats:
                # 会话锁跟 Repl **一起淘汰**，否则这个字典只增不减。
                # 刻意不在删除时解锁：可能还有别的线程正持有它。
                self._chat_locks.pop(next(iter(self._repls)), None)
                self._repls.popitem(last=False)   # 丢最久没用的那个会话
        else:
            self._repls.move_to_end(key)

        # **每条消息都要重绑 out**。踩过的坑（真在飞书里撞出来的）：
        # 上面只在**首次**创建 Repl 时把 ``buffer`` 传进构造函数，而 Repl 把它
        # 存成 ``self.out``。于是复用的 Repl 仍然往**第一次那个** buffer 写 ——
        # 那个对象早就没人引用了 —— 而本条消息新建的 buffer 永远是空的。
        # 后果不是「偶尔丢一句」，而是「**同一个会话只有第一条有回复，之后全沉默**」。
        #
        # 复用 Repl 本身是对的：每个 chat 保留一个 Repl 才有连续对话（待追问的
        # 半截输入、命令历史都在里面）。所以修法是重绑输出目标，而不是每次新建。
        repl.out = buffer
        # 清空上一轮的选项：每条消息都要重设，否则上一句触发的按钮卡
        # 会**粘**到这一句上 —— 而这两句可能毫无关系。
        repl._last_choices = ()
        # 事务动作卡与 ``_last_choices`` **同归属**（「那一条回复的卡片」），
        # 所以同样每条消息清空 —— 粘住的后果是「下一句无关的话也长出一张
        # 动作卡」，而那张卡上的按钮会真的去改状态。
        repl._last_task_action = None
        # 情境建议按钮（V1.235）与 ``_last_choices`` **同归属**：「那一条
        # 回复」附带的下一步加工按钮 —— 粘住的后果是「下一句无关的话
        # 也长出『拆步骤』按钮」，而那个 id 早已不属于当前话题。
        repl._last_suggestions = ()
        # 抬头跟着一起清（V1.251）：留着上一轮的抬头，下一轮的卡会用
        # 「会话」去描述一组「拆步骤」按钮。
        repl._last_suggestions_note = ""
        # ⚠️ **刻意不重置** ``_last_plan_confirm``（与 ``_last_choices`` 相反）。
        #
        # 我第一版把它和 ``_last_choices`` 一样每条消息清掉，**结果是确认永远
        # 失效**：卡片在第 N 条消息发出，点击在第 N+2 条才到 —— 快照先被清空了，
        # 于是 ``/mode-build ok`` 每次都走「没有待确认的计划」，计划原地不动。
        #
        # 区别在**归属**：
        # - ``_last_choices`` 属于「那一条回复」的按钮卡 —— 粘住就是错的
        # - ``_last_plan_confirm`` 是「待确认」的**状态** —— 必须活到用户
        #   点了确认或取消为止，否则「点一下就好」这个设计根本不成立
        #
        # 过期由 ``_confirm_plan`` 的快照比对兜底：计划变了就要求重新确认，
        # 所以「粘住一个过时快照」这个风险已经被覆盖了。
        # 每条消息都重设来源：一个群里多个被授权的人，发送者是会变的。
        # 有了它，``/delegate`` 才能把「结果推回哪个会话」记在事务上 ——
        # 闭环靠的就是这个。
        repl.channel_ctx = _ChannelCtx(
            chat_id=chat_id, sender_open_id=sender_id, channel=self.channel,
            # 位置键（话题根 / 主线），与 `chat_id` 是两件事（V1.247）：
            # `/session` 一族与状态落盘要的是「哪条线」，不是「回哪儿」。
            conversation_key=key,
        )

        # check_reminders=False：提醒由 due_reminders() 单独推。
        # 顺带消费的话，一条无关消息就能把提醒吞掉（见模块 docstring）。
        repl.handle(text, check_reminders=False)
        # `/session new` / `/session use` 改了「这个位置指着哪条会话」，
        # 那么这个桶里的 Repl 就该换人：它的 `_last_items` / `_pending`
        # 属于**上一条线**。留着不会报错 —— 只会让新会话的第一句「第二个」
        # 指到旧会话的事务上，而那种错用户只能靠「它怎么答非所问」察觉。
        # 旗子由 Repl 立（它自己知道刚切过会话），回收只能在这里做。
        if getattr(repl, "_session_reset", False):
            repl._session_reset = False
            self._repls.pop(key, None)
        self._last_choices = tuple(getattr(repl, "_last_choices", ()) or ())
        self._last_plan_confirm = tuple(
            getattr(repl, "_last_plan_confirm", ()) or ())
        # 用 getattr 兜底，与上面两项同一写法：旧 Repl 或替身缺这个属性时
        # 退化成「本轮不发卡」，而**不是** AttributeError 把整条消息带崩。
        # 这里的兜底是安全的 —— 与 ``plan_confirm`` 不同，卡片缺失只是「少张
        # 卡」，而 :meth:`_cmd_delegate` 的**文本**已经说了要 ``/start``，
        # 所以功能并没有因此消失。
        action = getattr(repl, "_last_task_action", None)
        # V1.61 起是三元组 (task_id, title, state_label)：桥接用第三项做卡上
        # 「当前状态」文案。老替身/旧形态若只有两项，缺第三项退化成空串，
        # 与「少张卡」同一条安全兜底 —— 不该把整条消息带崩。
        if action:
            self._last_task_action = (
                str(action[0]), str(action[1]),
                str(action[2]) if len(action) > 2 else "",
            )
        else:
            self._last_task_action = None
        # 情境建议按钮（V1.235）：getattr 兜底与上面两项同一写法 ——
        # 旧 Repl 或替身缺这个属性时退化成「本轮不发卡」，而不是
        # AttributeError 把整条消息带崩。
        self._last_suggestions = tuple(
            getattr(repl, "_last_suggestions", ()) or ()
        )
        # 抬头同一条兜底：缺属性 = 用默认那句（V1.251）。
        self._last_suggestions_note = str(
            getattr(repl, "_last_suggestions_note", "") or ""
        )
        return buffer.getvalue().strip()

    @staticmethod
    def _clip(text: str) -> str:
        if len(text) <= MAX_REPLY_CHARS:
            return text
        dropped = len(text) - MAX_REPLY_CHARS
        return text[:MAX_REPLY_CHARS] + f"\n…（还有 {dropped} 字被截断）"

    # -- 提醒推送 ----------------------------------------------------------- #
    def due_reminders(self) -> ReminderBatch:
        """取出当前所有到期提醒（引擎内部**先占坑**，V1.234）。

        **由传输层按节奏调用**（比如每分钟一次）。送达成功后调
        :meth:`confirm_reminders` 补审计；失败调 :meth:`release_reminders`
        退坑，下一轮还会来。

        V1.233 之前这里是「纯查询、送达后确认」两步走 —— 与每日总览同款
        的跨进程竞态：两个桥接进程同时轮询时都会过了检查、都没落令牌，
        同一条提醒推两遍。V1.234 起占坑移进引擎（``due()`` 内原子
        ``INSERT OR IGNORE``），与 :meth:`due_daily` 同一条占坑语义。
        """
        from ..cli import render

        with self.app.lock:
            digest = self.app.reminders.due()
            text = render.render_digest(digest)
            if digest.is_quiet:
                # 安静窗口（9.8）：把「已压后」说出来，但**不**把 digest 交出去
                # 确认 —— 窗口内不占坑，窗口过后这条提醒必须原样再来。
                note = digest.quiet_note()
                return ReminderBatch(text=note, digest=None)
        return ReminderBatch(text=text, digest=digest if text else None)

    def confirm_reminders(self, batch: ReminderBatch) -> None:
        """确认这批提醒已送达，补审计记录。**送达成功之后才调。**"""
        if batch.digest is None:
            return
        with self.app.lock:
            self.app.reminders.acknowledge(batch.digest)

    def release_reminders(self, batch: ReminderBatch) -> None:
        """这批提醒没送达，退坑（V1.234）。下一轮自然再推 —— 不吞也不重。"""
        if batch.digest is None:
            return
        with self.app.lock:
            self.app.reminders.release(batch.digest)

    # -- 每日「该看总览」 ----------------------------------------------------- #
    def due_daily(self, *, hints: bool = True) -> DailyBatch:
        """每天一次的「该看总览」（V1.60；V1.233 改**占坑式**）。

        由传输层按节奏调用（与 ``due_reminders`` 同一轮询）。**返回非空正文
        就意味着今天的令牌已被本进程占下**，发送成功后什么都不用再做；
        发送失败必须调 :meth:`release_daily` 退坑 —— 失败退坑，下一轮自然
        再推，宁可晚推也不吞。

        三条纪律（设计文档 11.21 / V1.60 / V1.233）：

        * **只在有事时推**：今天有排期 / 待处理 >0 / 该催 >0 / 承诺逾期 >0
          至少其一才推；全空返回空串 —— 不推「今天没事」的噪音。
        * **每天一次，坑先占**：以 ``day``（``YYYY-MM-DD``）为去重令牌，
          表 ``daily_digests`` 记已推。V1.233 起**先 ``claim`` 落令牌再返回
          正文** —— 「先检查、送达后再确认」的两步写在两个桥接进程同时
          轮询时会双双过检查、同一天推两遍（真机 2026-12-09 实测四条同文）。
          ``INSERT OR IGNORE`` 一条语句查 + 落，跨进程原子。
        * **quiet_hours**：窗口内返回说明、**不占坑** —— 窗口过后自然再推
          （复用 9.8 的「压后」语义）。
        * **只摆事实**：报数 + 关键标题，不替用户决定先做哪个。
        """
        from ..cli import render

        now = self.app.clock.now()
        day = now.date().isoformat()
        with self.app.lock:
            # 窗口内压后：不占坑，说明里带 quiet_until。
            if self.app.quiet_hours is not None and self.app.quiet_hours.contains(now):
                note = self.app.quiet_hours.quiet_note(now)
                return DailyBatch(text=note, day=None)
            today = self.app.today.view()
            pending_count = self.app.pending.count()
            nudge_count = self.app.nudge.count()
            overdue_count = sum(
                1
                for p in self.app.promise.open_promises()
                if p.promised_for is not None and p.promised_for <= now
            )
            # 人生角色关注面（V1.68）：今天到期的「该看看」。它也是「有事」
            # 的判据之一 —— 哪怕今天没有排期/待处理/该催/逾期，只要有关注面
            # 到期就该推（关心父母健康不该被「今天没任务」压掉）。
            care_due = self.app.care.due(now.date())
            if (
                not today.items
                and pending_count == 0
                and nudge_count == 0
                and overdue_count == 0
                and not care_due
            ):
                return DailyBatch(text="", day=None)
            # 有事 → 先占坑再出正文。占不上 = 别的进程已占（今天推过了）。
            if not self.app.daily_digests.claim(day, now):
                return DailyBatch(text="", day=None)
            text = render.render_daily_digest(
                day,
                today_items=today.items,
                today_count=len(today.items),
                pending_count=pending_count,
                nudge_count=nudge_count,
                overdue_count=overdue_count,
                cares=care_due,
                # 推送通道不给命令提示（V1.511）：那几行改成按钮发。
                hints=hints,
            )
        return DailyBatch(
            text=text,
            day=day,
            pending_count=pending_count,
            nudge_count=nudge_count,
            overdue_count=overdue_count,
        )

    def release_daily(self, batch: DailyBatch) -> None:
        """总览没送达，退掉今天占的坑（V1.233）。下一轮 :meth:`due_daily`
        会再占再推。**只在确认一个收件人都没送到时调** —— 送达即成功，
        令牌该留着。
        """
        if batch.day is None:
            return
        with self.app.lock:
            self.app.daily_digests.release(batch.day)

    # -- 事件去重 ----------------------------------------------------------- #
    def _is_duplicate(self, event_id: str) -> bool:
        """飞书会重投事件。不去重的话「记一下买牛奶」会变成两条事务。

        委托给注入进来的 :class:`Deduplicator`。**白名单检查必须排在它前面**
        （见 :meth:`handle`）—— 否则陌生人可以用垃圾事件把去重表撑爆，
        而这张表在生产里是落盘的，那是别人家的磁盘。

        默认实现只在本进程内有效，重启就忘；桥接注入的是 ``feishu/dedup.py``，
        跨重启记得住 —— 因为长连接重连会重投近期事件。详见设计方案 11.9.2。
        """
        return self.dedup.is_duplicate(event_id)
