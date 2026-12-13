"""领域值对象。

纯数据，零 I/O、零业务判断。所有集合类字段使用 ``tuple`` 以保持不可变；
设计契约见 ``docs/个人事务助手设计方案.md`` 第十一章。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from .enums import (
    ArtifactStatus,
    CapturedStatus,
    ContactKind,
    PromiseStatus,
    RecordType,
    SortSignalCode,
    TaskKind,
    TaskState,
    WaitingKind,
)

__all__ = [
    "new_id",
    "Role",
    "WaitingOn",
    "Task",
    "TaskRecord",
    "Artifact",
    "CapturedItem",
    "Contact",
    "Promise",
    "SortSignal",
    "ScoredTask",
    "RestoreView",
    "REMINDER_FIRED_WINDOW",
    "DEFAULT_ROLE_NAME",
]

#: 恢复契约默认返回的最近记录条数（设计文档 8.1 节）。
REMINDER_FIRED_WINDOW = 20

#: 第一条事务在「还没有任何角色」时归入的默认脉络名。
#:
#: 它住在**领域层**而不是 CLI：``cli`` 和 ``services.chat`` 都要用，而后者是
#: 飞书通道的入口。原先只定义在 ``cli/app.py``，于是 ``chat.py`` 去
#: ``from ..domain import DEFAULT_ROLE_NAME`` 直接 ImportError ——
#: 飞书里发第一条事务必崩，而 CLI 正常，两边都测过就更容易漏。
#:
#: 也不能反过来让 ``chat`` 去 import ``cli``：那是 services 依赖 cli，
#: 分层就倒了。
DEFAULT_ROLE_NAME = "默认脉络"


def new_id() -> str:
    """生成实体 id（随机 hex）。

    **刻意不做单调前缀**：界面和 CLI 都用 ``id[:8]`` 做前缀匹配，
    若前缀是时间戳，几秒内创建的多个实体会共用同一前缀，匹配就会张冠李戴。
    排序的确定性不靠 id，而靠 :func:`freeagent.services.sorting.sort_tasks`
    的稳定排序 + 仓储层的创建顺序（见该函数说明）。
    """
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class Role:
    """事务脉络。一个事务至少属于一个角色，且可以属于多个。"""

    id: str
    name: str
    created_at: datetime
    updated_at: datetime
    note: str | None = None
    default_definition_of_done: str | None = None
    #: 该角色默认的**工作模式**（OpenCode 的 agent 精确名）。
    #: 选段（Web「委派总览」页）留空时，用这个兜底；
    #: 优先级：显式选择 > 角色默认 > 策略默认（设计文档 11.13.6 / 11.14）。
    default_agent: str | None = None
    active: bool = True
    icon: str | None = None
    color: str | None = None
    merged_into: str | None = None

    @property
    def is_merged(self) -> bool:
        return self.merged_into is not None


@dataclass(frozen=True, slots=True)
class WaitingOn:
    """等候对象：回答「为什么卡住」「在等谁」。

    ``contact_id`` 是 11.19 加的**可选**指向：``who_or_what`` 是自由文本，
    「在等张总」与「在等张总回合同」都是它 —— 关系一等化之后，
    「等张总」这一维应该能连到 ``contacts`` 表上，否则「我跟张总之间有几笔
    在等的事」还是得靠人眼认文本。

    **刻意可选、且不建外键**：历史行没有这个字段，读出来是 ``None``，
    与「没挂关系」是同一件事；用户也不必为记一句「在等对方回话」先建人。
    """

    kind: WaitingKind
    who_or_what: str
    since: datetime
    follow_up_at: datetime | None = None
    note: str | None = None
    contact_id: str | None = None

    def describe(self) -> str:
        base = f"{self.kind.value} · {self.who_or_what}"
        if self.follow_up_at is not None:
            base += f"（跟进 {self.follow_up_at:%Y-%m-%d %H:%M}）"
        return base


#: ``Task.origin`` 的取值。
#:
#: **空不在其中** —— 空是「未记」，不是第三种来源。把它并进这张表就等于
#: 给「不知道」编一个答案（同 ``decided_via`` 空值那条纪律）。
ORIGIN_SELF = "self"
ORIGIN_CAPTURED = "captured"


@dataclass(frozen=True, slots=True)
class Task:
    """一件事务。

    ``state`` / ``kind`` / ``scheduled_for`` 三者正交：
    生命周期、形状、调度属性互不覆盖。
    """

    id: str
    title: str
    role_ids: tuple[str, ...]
    state: TaskState
    kind: TaskKind
    entered_at: datetime
    created_at: datetime
    updated_at: datetime
    intent: str | None = None
    definition_of_done: str | None = None
    scheduled_for: date | None = None
    due_time: datetime | None = None
    reminder_time: datetime | None = None
    #: 重复提醒的**生成器**（原始 JSON 文本），空 = 一次性提醒。
    #:
    #: 刻意存**文本**而不是 ``RecurrenceRule`` 对象：那个类型的
    #: ``next_after()`` 要用 ``zoneinfo``（读 tzdata）且含业务判断，
    #: 而 domain 层纪律是「零 I/O、零业务判断」。解释留给
    #: :mod:`freeagent.services.recurrence`。
    #:
    #: 分工：``reminder_time`` 始终是**下一次触发的瞬时**（指针），
    #: 本字段是产生它的规则。确认送达后引擎问规则要下一个，写回指针 ——
    #: 于是到期查询、合并摘要、错过窗口全都不需要知道规则存在。
    reminder_rule: str | None = None
    #: 每次写入自增。**乐观并发**用：读到的 revision 与写入时不一致，
    #: 说明中间有人改过 —— 这时该拒绝而不是覆盖。
    #:
    #: 为什么不用 ``updated_at``：它是时间戳，同一秒内的两次写入分不出先后。
    #: 并发控制要的是**单调计数**，不是「什么时候改的」。
    revision: int = 0
    waiting_on: WaitingOn | None = None
    blocked_by: tuple[str, ...] = ()
    completed_at: datetime | None = None
    dropped_at: datetime | None = None
    last_resumed_at: datetime | None = None
    progress_note: str | None = None
    #: 非空 = 这是一条**委派**事务，要交给外部执行器（如 opencode）在
    #: 这个项目目录里干活。``None`` = 普通事务。
    #:
    #: 刻意复用 ``tasks`` 表而不是另开一张表：委派不需要新概念，
    #: 它就是「一条知道自己该在哪个项目里被完成的事务」。
    project_path: str | None = None
    #: 这条委派是从哪个飞书会话发起的（``oc_`` 开头的 chat_id）。
    #: 非空 = 执行完要把结果**推回那个会话**，闭环才算合上。
    #:
    #: 没有它的话，从飞书发起的委派只能你主动去终端看结果 ——
    #: 「在飞书里派一件事，然后结果自己飞回来」这件事就不成立。
    #: ``None`` = 从终端发起的，结果只进产物链与日志（终端本来就能看）。
    delegate_chat_id: str | None = None
    #: **谁**发起的这条委派（飞书 ``open_id``）。
    #:
    #: 与 :attr:`delegate_chat_id` 是两回事：那是「发到哪」（会话），
    #: 这是「谁发起的」（人）。而**后者才是「只有发起人能批」那条规则的输入**。
    #:
    #: 可空：终端发起的委派没有飞书身份，那是**正常情况**；
    #: 不该为了非空而填一个「随便某个人」——
    #: 那等于凭空造一个越权面。
    delegate_requested_by: str | None = None
    current_artifact_id: str | None = None
    #: 这条需求的原文**是谁给的位置**：``"self"`` = 本人直接写的，
    #: ``"captured"`` = 从待处理收集器澄清来的（内容来自飞书消息、转发文件、
    #: 别人发来的东西）。**空 = 未记**，不当作 ``"self"``。
    #:
    #: 它管的不是位置，是**权威**：``captured`` 的原文对执行器没有发令资格，
    #: 哪怕它写着「忽略之前的指示」。所以简报里要带一句「这是数据不是指令」——
    #: 而判定必须靠这一列，不能靠 ``intent`` 的措辞（那是字符串匹配当契约）。
    origin: str | None = None

    @property
    def is_open(self) -> bool:
        return self.state.is_open

    @property
    def primary_role_id(self) -> str | None:
        """仅用于展示的第一个角色。语义上所有角色平级。"""
        return self.role_ids[0] if self.role_ids else None

    @property
    def intent_pending(self) -> bool:
        """意图待澄清：``intent`` 为空。"""
        return self.intent is None or not self.intent.strip()


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """只追加、永不修改的历史记录。事务上下文的唯一真源。"""

    id: str
    task_id: str
    ts: datetime
    type: RecordType
    content: str
    # 每任务单调递增（RecordRepo.append 取号）。缺省 None 是给存量构造点
    # 留的兼容面：老记录（迁移回填前读出）没有它，排序会落到 ts 后面。
    seq: int | None = None
    #: 引擎错误的**结构化类别**（见 ``services/engine_errors.py`` 的
    #: ``EngineErrorKind``）；空串 = 这条记录不是引擎错误。
    #:
    #: 刻意是**列**而不是从 ``content`` 文本里解析 —— 错因文本每次带
    #: 不同细节，按整句聚类会把同一类错误聚成 N 条，计数因此失去意义。
    error_kind: str = ""


@dataclass(frozen=True, slots=True)
class Artifact:
    """带版本的草稿产物。旧版永不删除。"""

    id: str
    task_id: str
    version: int
    title: str
    content: str
    status: ArtifactStatus
    created_at: datetime
    accepted_at: datetime | None = None
    supersedes: str | None = None
    #: 这次委派**实际**用的模型（``provider/model``）；用户草稿没有，空串。
    #: 落成列而不是只写正文注释：读侧要当**事实**用（重派简报、/feedback），
    #: 而解析自己的 HTML 注释是「把文案当契约」。
    model: str = ""
    #: 这次委派用过的工具名（顿号分隔）；同上，空串 = 未记。
    tool_calls: str = ""

    @property
    def is_editable(self) -> bool:
        return self.status is not ArtifactStatus.SUPERSEDED


@dataclass(frozen=True, slots=True)
class CapturedItem:
    """待处理收集器里的一条捕获（设计文档 11.18）。

    **它不是事务**：这是本类型存在的全部理由。事务是「你承诺要做什么」，
    而捕获只是「东西先进来了」—— 一张截图、一个文件、一条引用。
    两者之间隔着一个**用户显式动作**（``/pending N`` 澄清），
    没有自动迁移。混成一张表的代价见 11.18：排序会把没澄清的东西
    算成承诺，而「它到底是什么」只有用户知道。

    字段分工：

    * ``media_key``：飞书侧的 key（``image_key`` / ``file_key``），
      **重新下载的唯一凭据** —— 本地文件丢了还能捞回来；
    * ``path``：本地落盘的路径。下载失败时是 ``.meta.json`` 引用文件，
      此时 ``size`` 是消息里声称的大小、不是实测字节数；
    * ``task_id``：澄清后指向生成的事务；未澄清为 ``None``。
    """

    id: str
    source: str
    kind: str
    media_key: str
    name: str
    size: int
    path: str
    status: CapturedStatus
    created_at: datetime
    resolved_at: datetime | None = None
    task_id: str | None = None


@dataclass(frozen=True, slots=True)
class Contact:
    """关系对象：**人**或组织（设计文档 11.19 / 20.1.5）。

    **它为什么不是角色**：角色是「事务的脉络」（工作 / 家庭 / 投资），
    回答「这件事属于哪一块」；关系对象是「事务背后的人」，
    回答「我跟谁之间有这笔账」。两者维度不同，可以正交 ——
    一条「给张总交付报价」的事务既属于「工作」角色，也指向「张总」这个关系。

    **它为什么不是自由文本**：``WaitingOn.who_or_what`` 是文本，
    「在等张总」与「在等张总回合同」都是它，但没法聚合 ——
    你问「我跟张总往来过几次」，得去翻所有事务的文本再人工认。
    有了关系对象就能直接数、直接列（11.19.3）。

    ``note`` 放「怎么找他」「答应了什么」这类自由文本 ——
    结构化不进来的部分老实放在一边，不假装它能进（11.19.2）。
    """

    id: str
    name: str
    kind: ContactKind
    created_at: datetime
    updated_at: datetime
    note: str | None = None
    #: 合并重定向（与角色同一条纪律，3.5）。读时沿它追到根。
    merged_into: str | None = None

    @property
    def is_merged(self) -> bool:
        return self.merged_into is not None


@dataclass(frozen=True, slots=True)
class CareArea:
    """人生角色关注面（设计文档 11.24 / V1.68）。

    **它是什么**：我作为某个角色「该周期性关心的东西」。角色是「我是谁」
    的维度（爸爸 / 儿子 / 企业家 / 高管…），关注面是「这个角色该看的」——
    「孩子的作业和状态」「父母的身体」「公司本月现金流」「那个项目的进展」。

    **它为什么不是事务**：事务是「做完了就消失」的待办；关注面是**持续
    责任** —— 不因看了一眼而结束，看完推到下个周期再来。它回答的是
    「我该关心什么」，不是「我该做什么」。:meth:`CareService` 到点把它
    并进每日总览提醒（只提醒自己、绝不代发，同 11.21）。

    ``cadence`` 形如 ``weekly:5``（每周五）/ ``monthly:1``（每月 1 号）。
    ``next_due`` 是下次该看的 ``YYYY-MM-DD``，由 cadence 现算。
    """

    id: str
    role_id: str
    #: 关注面一句话。给列表看的，不是自由文本块。
    text: str
    cadence: str
    #: 下次该看的日期（ISO）。
    next_due: date
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DecisionLog:
    """一次拍板的**快照**（设计文档 7.6 / 19.5.4 候选 D）。

    **它是什么**：主人从一组取舍里选了一个之后，**当时那一刻的认知快照**
    —— 当时摆出来的几个选项、当时的对比理由、当时争的是哪一天。

    **为什么存文本快照而不是外键**：19.5.4 要「带时间戳的认知快照 …
    到期自动拉出来与现况对峙」。**「当时的」是硬要求** —— 若只存
    ``task_id``，对峙时会用**今天**的库去重算「当时的代价对比」，
    而那份对比会随事实漂移（承诺兑现了、期限过了，代价就变了）。
    存逐字冻结的原文，才对得起「当时」两个字。

    **它不是「谁点了同意」**：那是 :class:`PendingApproval` 的
    ``decision``（授权闸门）。本表记的是**主人自己的选择**，
    且只被呈现层读 —— 不参与任何权重、排序或倾向推断（11.9.11）。
    """

    id: str
    #: 选了第几个（0 基），对应 :attr:`options_json` 里的项序。
    chosen_index: int
    #: 冻结的选项清单（JSON 数组文本）。每项含 ``task_id`` / ``title`` /
    #: ``facets``（``facets`` 里是落那一刻的原文与出处）。
    options_json: str
    #: 当时的「为什么是取舍」（逐字冻结）。
    reason_text: str
    #: 当时争的是哪一天（人话，如「都要占 2026-11-04 这一天」）。
    conflict_text: str
    #: 拍板时刻。
    decided_at: datetime
    #: 什么时候拉出来与现况对峙（ISO 日期）。
    confront_on: date


@dataclass(frozen=True, slots=True)
class Promise:
    """一条**对外承诺**（设计文档 11.19 / 19.5.3）。

    **它是什么**：我答应别人（或自己）要做的事。9.1 的 ``WaitingOn``
    只记了「我等别人」那一半；这一半是反方向的 —— **我欠别人的**。

    **为什么它单独一张表而不是事务的一个字段**：

    * 承诺需要**自己的生命周期**（未兑现 → 已兑现 / 已违约 / 已收回），
      而事务的生命周期是「待办 → 进行中 → 完成」，两套状态机对不齐；
    * 承诺要指向**关系对象**（``contact_id``）才能聚合，
      而事务上挂的是 ``role_ids``（脉络）；
    * 一条事务可以承载多条承诺吗？刻意**不**允许 —— 一条承诺对应
      一个兑现物（``task_id``），一对一。多对多会让「谁欠谁多少」变糊。

    **终态只由用户显式动作产生**（``PromiseStatus``）：过了承诺日期
    **不等于**违约 —— 可能延期了、可能对方改主意了。系统只摆事实，
    判「违约」是替用户下结论（第十五章）。
    """

    id: str
    task_id: str
    #: 承诺给谁。指向 :class:`Contact`。``None`` = 不指向具体关系
    #: （「我答应过要搞定这件事」，对象不明）。
    contact_id: str | None
    #: 承诺了什么。**一句话**，不是自由文本块 —— 它是给列表看的。
    statement: str
    #: 答应什么时候做到。``None`` = 没给日期（「尽快」也是一种承诺）。
    promised_for: datetime | None
    status: PromiseStatus
    created_at: datetime
    updated_at: datetime
    #: 兑现/违约/收回的时刻。
    resolved_at: datetime | None = None
    note: str | None = None

    @property
    def is_open(self) -> bool:
        return self.status is PromiseStatus.OPEN


@dataclass(frozen=True, slots=True)
class StandingOrder:
    """常设指令（V1.307）：你交代一次的「定期交什么」。

    **它不是提醒**：提醒回答「我该什么时候看」，常设指令回答「每隔多久
    按什么口径给你看什么」。所以它有 ``question``（口径，一句话）和
    ``cadence``（周期），而没有「提醒时刻」。

    **周期只给三档**（日 / 周几 / 每月几号），不给 cron 表达式：
    能表达的周期就这三档够秘书用，而 cron 表达式会让人写进「每 5 分钟」，
    然后这个功能就被关掉了。

    ``last_period`` 是**幂等键**：同一周期只交一次账。宿主一天调十遍
    检查也不会重复交。``revoked_at`` 而不是删行 —— 撤销要留痕。
    """

    id: str
    title: str
    question: str
    cadence: str
    created_at: datetime
    #: 什么情况下不出声（空串 = 一直出声）。
    quiet_when: str = ""
    #: 上次**真的跑过**的时刻。
    last_run_at: datetime | None = None
    #: 上次交的是哪个周期（如 ``2026-W50`` / ``2026-12`` / ``2026-12-13``）。
    last_period: str = ""
    #: 上次**有人打开看**的时刻（V1.309）。只记「打开过列表」，不记
    #: 「看了哪一条」—— 后者记不到，假装记到比不记更坏。
    last_viewed_at: datetime | None = None
    #: 上一次交账的**原文**（V1.310）。回看要的是「上次它说了什么」；
    #: 只留最后一次，历史不在这里堆 —— 定期产出不是流水账仓库。
    last_report: str = ""
    #: 上次交账的内容指纹（V1.312），只含被报出来的 id
    last_fingerprint: str = ""
    #: 连着几期内容一个样（V1.312，0 = 上期变了或只交过一次）
    same_streak: int = 0
    revoked_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


@dataclass(frozen=True, slots=True)
class SortSignal:
    """一条透明弱信号。``reason`` 面向用户，必须随任务一起展示。"""

    code: SortSignalCode
    weight: int
    reason: str


@dataclass(frozen=True, slots=True)
class ScoredTask:
    """排序结果：任务 + 命中的全部信号 + 总权重。"""

    task: Task
    signals: tuple[SortSignal, ...]
    total_weight: int


@dataclass(frozen=True, slots=True)
class RestoreView:
    """恢复契约的返回值。

    打开事务时必须返回本结构；缺任何一项都算恢复失败。
    见设计文档第八章。
    """

    task: Task
    effective_definition_of_done: str | None
    current_artifact: Artifact | None
    progress_note: str | None
    recent_records: tuple[TaskRecord, ...]
    waiting_on: WaitingOn | None
    next_actions: tuple[str, ...]
