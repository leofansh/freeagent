"""应用组装：把仓储、时钟、LLM、服务一次性接起来。

CLI 与测试都从这里取依赖，保证两边行为一致。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import subject
from .config import Config, load_config
from .services.artifacts import ArtifactService
from .services.away import AwayRepo, AwayService
from .services.approval import ApprovalStore
from .services.capability import CapabilityRouter, CapabilityView
from .services.care import CareService
from .services.chat import ChatService
from .services.clock import Clock, SystemClock
from .services.conversation_log import ConversationLog
from .services.corrections import CorrectionLedger
from .services.decision import DecisionService
from .services.principal import PrincipalService
from .services.knowledge import KnowledgeService
from .services.learning import LearningService
from .services.memory import MemoryService
from .services.nudge import NudgeService
from .services.advisor import AdvisorService
from .services.llm import LLMProvider, build_provider
from .services.llm.vision import VisionProvider
from .services.pending import PendingService
from .services.promise import PromiseService
from .services.reminders import QuietHours, ReminderEngine
from .services.restore import RestoreService
from .services.roles import RoleService
from .services.sorting import EnergyWindows
from .services.standing import StandingService
from .services.tasks import TaskService
from .services.today import TodayService
from .services.week import WeekService
from .services.personal_model import PersonalModelService
from .storage.db import connect, migrate, resolve_db_path
from .storage.repos import (
    ArtifactRepo,
    CapturedRepo,
    CareRepo,
    ChatSessionRepo,
    ContactRepo,
    DailyDigestRepo,
    DecisionLogRepo,
    LearningItemRepo,
    LeaseRepo,
    ReminderSendsRepo,
    ReminderSnoozeRepo,
    PromiseRepo,
    RecordRepo,
    RoleRepo,
    ScorecardRepo,
    StandingOrderRepo,
    TaskRepo,
    WorkbenchProjectRepo,
    WorkbenchTurnRepo,
)

__all__ = ["App", "build_app"]

log = logging.getLogger(__name__)


@dataclass(slots=True)
class App:
    """组装好的应用。所有服务共享一个连接与一个时钟。

    **刻意不是 frozen**：设置页要能在运行期换掉智能层和精力档位并立即生效。
    每次请求都持有 ``lock``，所以替换是原子的（换指针 + 换 provider 一起）。
    """

    conn: sqlite3.Connection
    clock: Clock
    llm: LLMProvider
    roles: RoleService
    tasks: TaskService
    artifacts: ArtifactService
    today: TodayService
    week: WeekService
    personal_model: PersonalModelService
    #: 待处理收集器（11.18）。捕获侧（飞书）与澄清侧（/pending）共用这一个
    #: 服务层与同一写入口 —— 不许为第二个通道复制逻辑（12.1.1）。
    pending: PendingService
    #: 关系对象与对外承诺（11.19）。承诺要建兑现物，所以它拿 TaskService
    #: （唯一写入口）；关系对象只是记账层，不碰事务。
    promise: PromiseService
    #: 催办草稿（20.1.4）。**只读 + 拼文本**：不持有任何发送通道，
    #: 想代发的人找不到那条路 —— 见模块纪律 1。
    nudge: NudgeService
    #: 综合参谋聚合（P2.1）：只读聚今日 / 等候承诺逾期 / 本周回顾，带出处不拍板。
    advisor: AdvisorService
    #: 人生角色关注面（11.24）。给角色定义「该周期性关心的东西」，
    #: 到点并进每日总览提醒 —— 持续责任，不是待办。
    care: CareService
    #: 决策日志（7.6 / V1.112）。记一次拍板当时的快照，到期与现况对峙。
    #: **只被呈现层读** —— 不参与任何权重、排序或倾向推断。
    decision: DecisionService
    restore: RestoreService
    reminders: ReminderEngine

    chat: ChatService
    #: 聊天流水（V1.238）：说过的每一句话，按 `channel + 外部键` 归堆。
    #:
    #: **不是** ``chat_sessions``（那是 Web 派活页的工作单位）；这里回答的是
    #: 「刚才聊到哪了」。两个入口共用一份 —— 会话成为对象，才谈得上
    #: 「电脑上问一半、手机上接着看」。
    conversations: ConversationLog
    #: 角色脉络知识。检索结果**自带来源说明**（关键词命中 / 近期回落 / 被截断）——
    #: 见 :class:`~freeagent.services.knowledge.RetrievalResult`。
    knowledge: KnowledgeService
    #: core 记忆（3.7）。跨角色的偏好 / 约定 / 修正，检索同样**自带来源**。
    memory: MemoryService
    task_repo: TaskRepo
    role_repo: RoleRepo
    record_repo: RecordRepo
    artifact_repo: ArtifactRepo
    daily_digests: DailyDigestRepo
    energy_windows: EnergyWindows | None
    #: 待批/待答（12.8）。装配里只有一个实例，``has_pending`` 与自评**共用它**：
    #: 「桌上几件等你点头」必须只有一份读取口径（V1.302）。
    approvals: ApprovalStore | None = None
    #: 秘书自评的日快照（V1.303）。一天一行，只存数字 —— 见
    #: :class:`~freeagent.storage.repos.ScorecardRepo`。
    scorecard_repo: ScorecardRepo | None = None
    #: 「被改动」台账（V1.305）。**一本账两个写入口**：记忆层（`memory.edit`
    #: / `delete`）与事务字段（`set_due_time` / `set_followup`）各写各的，
    #: 但自评要合成一个数 —— 所以装配在这里共用一个实例，不在各服务里自建。
    corrections: "CorrectionLedger | None" = None
    #: 常设指令（V1.307）：定期交什么。**只由 CLI 装配**，不用就留 None。
    standing: "StandingService | None" = None
    #: 安静窗口（9.8）。``None`` = 不启用。与 ``energy_windows`` **并列而不嵌套**——
    #: 见 :class:`~freeagent.config.Config` 与设计文档 9.8 的「为什么不复用」。
    quiet_hours: QuietHours | None = None
    #: 「哪天不在」（V1.421）：出差 / 请假。空闲回答与记事回执都读它 ——
    #: ``None`` = 没注入（老测试），答案形状与从前一致。
    away: AwayService | None = None
    config: Config | None = None
    #: 视觉能力。**没配 Key 时是 None** —— 那就是「没有这个能力」，
    #: 不是「有个能力返回失败」。界面据此直接说清原因，不假装试过了。
    vision: VisionProvider | None = None
    #: 语音转写（V1.511）。**没配就是 None** —— 飞书语音照旧收下，只是
    #: 读不出说了什么。与 ``vision`` 同一种形状：能力缺席不是「调用失败」。
    stt: Any = None
    #: Web 表面的 :class:`~freeagent.cli.app.Repl`，**懒建**（见
    #: :func:`freeagent.web.endpoints_read._web_repl`）。
    #:
    #: 为什么放在这里：``App`` 是 ``slots=True``，挂不了任意属性；而命令层
    #: 必须在请求之间**保持同一个 Repl** —— 否则角色追问的半截输入会被切断，
    #: 而 ``/mode-plan`` 攒计划、``/mode-build`` 确认本来就是多轮的。
    #:
    #: 声明成 ``Any`` 而不是 ``Repl``：``cli`` 层较重，而 ``app`` 不该为
    #: 某一层通道的会话对象付导入代价。实际类型由使用方保证。
    #:
    #: **位置在默认字段区** —— dataclass 要求带默认值的字段排在无默认值的
    #: 之后。我第一版把它放在 ``chat`` 前面，于是整个包 import 就炸
    #: （``TypeError: non-default argument 'chat' follows default argument``）。
    web_repl: Any = None
    #: 串行化所有服务访问。SQLite 连接不能被两个线程同时使用
    #: （``check_same_thread=False`` 只解除了线程归属检查，不提供并发安全）。
    #: CLI 单线程用不到它；Web UI 的每个请求都必须持有它。
    lock: threading.RLock = field(default_factory=threading.RLock)
    #: 常驻 OpenCode 宿主（21.1 / V1.114）。**懒建**：没打开工作台就不起引擎，
    #: 打开网页不等于同意起一个会改文件的子进程。
    #:
    #: 声明成 ``Any`` 与 ``web_repl`` 同一个理由：``services`` 层不该为某个
    #: 通道的会话对象付导入代价，实际类型由使用方（``web.endpoints_agent``）
    #: 保证。
    engine: Any = None
    #: 工作台的一轮执行（21.3）。与 ``engine`` 同生 —— 它只驱动那个宿主。
    agent_turns: Any = None
    #: 工作台每一轮的行（21.4 / V1.115）。传给 ``agent_turns`` 做落库与回读；
    #: 也是「重启之后还能点回去看」的唯一来源。声明成 ``Any`` 同 ``engine``。
    turn_repo: Any = None
    #: 工作台项目档案（V1.124）：命名目录 + 备注。声明成 ``Any`` 同 ``turn_repo``。
    project_repo: Any = None
    #: 对话会话（V1.176 / 多会话）：一个会话 = 对话消息 + 该会话的委派轮次。
    #: 声明成 ``Any`` 同上：端点负责类型，装配只保证建一次。
    chat_session_repo: Any = None
    #: 学习单元与到期抽测（P1 / V1.203 / schema v37）。**写入口只有
    #: ``services.learning.LearningService`` 一处**；端点只做参数清洗。
    learning: Any = None
    #: 身份表（V1.217 / schema v38）：一个人有几张脸，只有这一处答案。
    #: 写入口只有 ``services.principal.PrincipalService`` 一处；端点只做参数清洗。
    principal: Any = None
    #: 与 OpenMOS 的 REST 边界（架构文档 §5.1 / §8）。**不配就是 None** ——
    #: 「这个部署没接业务系统」是正常状态，不是错误，不该让 ``build_app`` 抛。
    #:
    #: 但**配了一半（只给 URL 或只给 token）必须抛**：半个客户端会发出无鉴权
    #: 请求，而对面的默认行为可能是放行 —— 那等于把「没配好」变成「没防护」，
    #: 两边都看不出来（见 ``services.openmos`` 模块文档）。判据在
    #: :func:`_build_openmos_client` 里，只有一处。
    openmos: Any = None

    @property
    def llm_name(self) -> str:
        """当前智能层实现名，用于如实告知用户。"""
        return type(self.llm).__name__

    def apply_config(self, config: Config) -> None:
        """换用新配置，**立即生效**，不必重启。

        调用方必须持有 ``lock``。
        """
        self.config = config
        self.llm = build_provider(config)
        # 视觉层也要随配置重建（V1.147）：以前只换文本层，设置页存完 Key 后
        # llm 已是 DeepSeek，vision 却还是启动时那个 None，页面继续说「没有
        # DEEPSEEK_API_KEY」—— 配置声称立即生效，视觉这一半却要重启才生效。
        self.vision = build_vision_provider(config)
        # 转写同理（V1.511）：改完 ``llm.transcribe`` 却要重启才生效，
        # 表现是「配好了还是说没配」。
        self.stt = build_transcriber(config)
        self.energy_windows = config.energy_windows
        self.today.set_energy_windows(config.energy_windows)
        self.quiet_hours = config.quiet_hours
        self.reminders.set_quiet_hours(config.quiet_hours)

    def close(self) -> None:
        # 引擎是**子进程 + 项目级配置覆盖层**两件都要收口的东西（21.1）。
        # 放在这里而不是让调用方记得：漏一次，用户的项目里就留下一份
        # ``opencode.jsonc`` 覆盖层，他自己在那个目录里跑 opencode 会莫名
        # 被问授权 —— 而且没人会想到是 FreeAgent 留下的。
        engine = self.engine
        if engine is not None:
            try:
                engine.close()
            except Exception as exc:  # noqa: BLE001 - 收口失败不该挡住关库
                log.warning("【close】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
                pass
            self.engine = None
            self.agent_turns = None
        self.conn.close()


def _build_openmos_client() -> Any:
    """按环境变量装配 OpenMOS 客户端。**两个都没设才返回 None。**

    「没配」与「配错」必须分开：

    - 两个都没设 —— 这个部署没接业务系统，正常。返回 ``None``，调用方按
      「没有这个能力」回答，而不是抛。
    - **只设了一个 —— 配置错了，必须抛。** 半个客户端会发出无鉴权请求，
      而对面的默认行为可能是放行；那就把「没配好」变成了「没防护」，
      而两边都没有症状。所以这里**不写 try/except**：吞掉
      ``from_env`` 的异常，正好就是让「配了一半」静默降级成「没配」。

    判据只在这里。别处再判一次「环境变量齐不齐」，就是第二份真源
    （``BASE_URL_ENV`` / ``TOKEN_ENV`` 的名字只在 ``services.openmos`` 里）。
    """
    from .services import openmos as _openmos

    base = (os.environ.get(_openmos.BASE_URL_ENV) or "").strip()
    token = (os.environ.get(_openmos.TOKEN_ENV) or "").strip()
    if not base and not token:
        return None
    cfg = _openmos.OpenMosConfig.from_env()
    return _openmos.OpenMosClient(cfg.base_url, cfg.token, timeout_s=cfg.timeout_s)


def build_vision_provider(config: Config | None) -> VisionProvider | None:
    """按配置建视觉能力。**没 Key 就返回 None**，不返回一个失败的实现。

    有意和 :func:`freeagent.services.llm.build_provider` 不同：文本层没 Key 时
    退回规则层（还能用），视觉层没 Key 时是真的什么都不剩。
    """
    if config is None or not config.has_credentials:
        return None
    from .services.llm.deepseek_vision import (
        DeepSeekVisionConfig,
        DeepSeekVisionProvider,
    )

    return DeepSeekVisionProvider(
        DeepSeekVisionConfig(
            model=config.vision_model,
            base_url=config.base_url,
            timeout=max(config.timeout, 30.0),   # 图比文慢，超时给得宽松些
        ),
        config.api_key.use() if config.api_key else "",
    )


def build_transcriber(config: Config | None):
    """按配置建语音转写（V1.511）。**没配模型就返回 None**。

    与 :func:`build_vision_provider` 同一条规矩：能力缺席说「没配」，
    不要返回一个「每次都失败」的实现 —— 后者在界面上与「服务挂了」分不开。

    凭据先找 ``FREEAGENT_TRANSCRIBE_KEY``，没有再退回主 provider 的 Key：
    同一家的对话与转写往往共用一把钥匙，为这件事逼人配两次是白收一道门槛。
    """
    if config is None or not config.transcribe_model:
        return None
    from .llm_env import resolve_key
    from .services.stt import TRANSCRIBE_KEY_ENV, SttConfig, Transcriber

    key, _source = resolve_key(TRANSCRIBE_KEY_ENV, home=config.home)
    secret = key.use() if key is not None else ""
    if not secret and config.api_key is not None:
        secret = config.api_key.use()
    return Transcriber(
        SttConfig(
            model=config.transcribe_model,
            base_url=config.transcribe_base_url or config.base_url,
            api_key=secret,
            # 转写比对话慢得多（一两分钟的语音要几十秒），超时给宽些。
            timeout=max(config.timeout, 60.0),
        )
    )


def _capability_view(config: Config | None) -> CapabilityView:
    """从配置装配「助手自己有哪些能力」。

    刻意在这里做、而不是让 :class:`ChatService` 自己读盘：那样
    ChatService 就得知道 ``Config`` 的形状，边界也就糊了。

    ## 项目名优先用 OpenCode 注册过的显示名

    用户嘴里的项目是「FreeAgent」，磁盘上是 ``D:/PycharmProjects/freeagent``。
    回答「有哪些项目」时给他一串路径是没用的 —— 他要的是**能说出口的名字**，
    好让他下一句直接说「让 opencode 改 FreeAgent」。

    取不到显示名时**退回路径本身**，不静默变空：空列表会让
    「有哪些项目」回答成「没有授权任何项目」，那是在**撒谎**。
    """
    if config is None:
        return CapabilityView()

    projects = tuple(config.delegate_projects)
    names: tuple[str, ...] = ()
    executors = ("opencode",) if projects else ()

    # 没有项目就没有名字可查 —— 跳过查询不是省事，是别顺手踩上它的副作用：
    # ``list_projects()`` 会经 ``OpenCodeServer.discovery().start()`` 把
    # **进程级**协议适配器采纳为本机版本（``_adopt_installed_adapter``，
    # 本机装了 V2 就翻成 V2）。那对长驻进程是有意为之，但「建库装配」阶段
    # 本不该碰它 —— 测试里它会越过用例边界发作（单跑绿、全量红，2026-10-16）。
    if projects:
        # 显示名来自 OpenCode 的注册表；查不到不是错，走回退路径即可。
        try:
            from .services.opencode_projects import list_projects

            known = list_projects()
            by_norm = {_norm_path(p.worktree): p.display for p in known if p.display}
            names = tuple(
                by_norm.get(_norm_path(p), "") or p for p in projects
            )
        except Exception as exc:
            log.warning("【_capability_view】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
            names = ()

    return CapabilityView(
        projects=projects,
        project_names=names,
        executors=executors,
    )


def _norm_path(path: str) -> str:
    return str(path).replace("\\", "/").rstrip("/").casefold()


def build_app(
    db_path: Path | None = None,
    *,
    clock: Clock | None = None,
    llm: LLMProvider | None = None,
    vision: VisionProvider | None = None,
    energy_windows: EnergyWindows | None = None,
    quiet_hours: QuietHours | None = None,
    config: Config | None = None,
) -> App:
    """建库并组装服务。``db_path`` 为空时按 ``FREEAGENT_HOME`` 解析。

    ``llm`` / ``energy_windows`` / ``config`` 都不传时，**从配置推导**：
    有 API Key 就用真实模型，没配就用规则层 —— 两种情况都能跑。

    显式给了 ``db_path`` 时，配置目录取它的父目录 —— 这样
    ``--db ./data/agent.db`` 会读 ``./data/config.json``，
    而不是远处的 ``~/.steward/config.json``（那种行为会让人以为配置没生效）。
    """
    if db_path is not None:
        path = Path(db_path)
        # 显式路径也要保证父目录存在，否则 `--db ./data/agent.db` 会直接崩
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        path = resolve_db_path()
        # 非默认对象是**另一份库**。启动时把这件事说出来：否则「换了个环境变量、
        # 数据全没了」会被当成丢数据，而它其实是被隔离到了另一个对象名下。
        name = subject.current()
        if name != subject.DEFAULT_SUBJECT:
            log.info("【对象】当前对象 %s（库：%s）", name, path)
    conn = connect(path)
    # **必须 migrate，不能只 init_schema。** 踩过的坑：``init_schema`` 全是
    # ``CREATE TABLE IF NOT EXISTS``，所以它对**已存在**的旧表完全不起作用 ——
    # 新加的列在旧库里永远不会出现，于是用户升级后一读就崩，而且不报错、
    # 只在 ``row["project_path"]`` 取不到时才炸，排查起来极难。
    # ``migrate`` 内部会先判断版本，新库走 ``init_schema``，旧库逐版本 ``ALTER``。
    migrate(conn)

    the_clock = clock or SystemClock()
    if config is None and (llm is None or energy_windows is None):
        config = load_config(path.parent)
    the_config = config
    if energy_windows is None and the_config is not None:
        energy_windows = the_config.energy_windows
    if quiet_hours is None and the_config is not None:
        quiet_hours = the_config.quiet_hours
    the_llm = llm if llm is not None else build_provider(the_config)

    task_repo = TaskRepo(conn)
    role_repo = RoleRepo(conn)
    record_repo = RecordRepo(conn)
    artifact_repo = ArtifactRepo(conn)
    captured_repo = CapturedRepo(conn)
    contact_repo = ContactRepo(conn)
    promise_repo = PromiseRepo(conn)
    daily_digest_repo = DailyDigestRepo(conn)
    # 秘书自评的日快照（V1.303）：纯存取，没有业务判断，装配在这里就够。
    scorecard_repo = ScorecardRepo(conn)
    # 到点提醒的去重令牌（V1.234，表 reminder_sends）：与 daily_digests
    # 同一条占坑语义的另一半。跨进程去重必须原子占坑 —— V1.233 真机
    # 事故（同一天总览连推四条）的根因就是先查后写，这一类到此铲完。
    reminder_sends_repo = ReminderSendsRepo(conn)
    #: 「这一次延后到什么时候」（V1.365）。与去重令牌表分开：那张回答
    #: 「送没送过」，这张回答「他要晚点再看」。
    reminder_snooze_repo = ReminderSnoozeRepo(conn)
    #: 「哪天不在」（V1.421，表 away_days）：出差 / 请假是**日子的属性**，
    #: 不是一件事 —— 记成待办会让那天凭空多一件、还会算进逾期。
    away_service = AwayService(AwayRepo(conn), the_clock)
    care_repo = CareRepo(conn)
    decision_repo = DecisionLogRepo(conn)
    #: 工作台每一轮（21.4 / V1.115）。它**只在这里建一次**：服务层拿它
    #: 落库与回读，重启后的「收口」（残留 running → failed）也由它做。
    turn_repo = WorkbenchTurnRepo(conn)
    project_repo = WorkbenchProjectRepo(conn)
    chat_session_repo = ChatSessionRepo(conn)
    #: 学习单元（P1 / V1.203）。装配只保证建一次、共用同一个 clock ——
    #: 到期判断用真时间，测试用 FrozenClock 注入（同其余服务）。
    learning_service = LearningService(LearningItemRepo(conn), the_clock)
    #: 身份表（V1.217）。**先于一切**：以后委派、可见范围、审计都以它为准，
    #: 所以装配里它排在最前，且与其余服务共用同一个 clock（同其余服务）。
    principal_service = PrincipalService(conn, the_clock)

    role_service = RoleService(conn, role_repo, task_repo, record_repo, the_clock)
    # has_pending 只给一个「有没有未决待批项」的答案：待批行的过滤口径
    # （未决、未过期、提问要答完）全在 ApprovalStore.pending_for_web 里，
    # 这里不再写第二份。TaskService 只删事务，不直接依赖那边的 store。
    #
    # 同一个 store 也交给 App（V1.302）：秘书自评要报「桌上几件等你点头」，
    # 必须与这里的 has_pending **同一份读取口径**，不能自己再写一条 SQL ——
    # 两条口径漂移的症状就是「自评说有 1 件待批，任务却说没有」。
    approval_store = ApprovalStore(conn, clock=the_clock.now)

    # 「被改动」台账（V1.305）。**先于两个写入口建**：记忆层与事务字段各写
    # 各的，但记的是同一本账 —— 自评要合成一个数，两本账迟早漂移。
    # 构造失败就让装配失败：这一版之后，账是自评的一部分，不是可选装饰。
    correction_ledger = CorrectionLedger(conn, the_clock)

    def _has_pending(task_id: str) -> bool:
        return any(p.task_id == task_id for p in approval_store.pending_for_web())

    task_service = TaskService(
        task_repo, record_repo, the_clock, has_pending=_has_pending,
        # 租约（12.11.3 / V1.94）：只用来判断一条「在跑」形状的事务是不是
        # **失联**。装配在这里，是因为判定要读墙上时钟，而时钟属于 app。
        leases=LeaseRepo(conn),
        # 「被改动」台账（V1.305）：改到期时间 / 跟进时间时记一笔。
        # **只记人改** —— 系统侧的调用必须显式传 ``by_system=True``。
        corrections=correction_ledger,
        # 延后（V1.365）：「这一次十分钟后再叫我」。与提醒引擎共用同一张表
        # —— 写入在对话层、读取在引擎，两个方向一个真源。
        snoozes=reminder_snooze_repo,
    )
    artifact_service = ArtifactService(
        artifact_repo, task_repo, record_repo, the_clock
    )
    # 待处理收集器（11.18）。澄清要建事务，所以它拿 TaskService（唯一写入口）
    # 与 RoleService（默认脉络）；不自己拼 INSERT —— 一份能力一份实现。
    # attachments_dir = 状态目录下的 attachments/：文本捕获（批量倾倒/邮件）
    # 落盘到它，与飞书收图片落盘同一条惯例（原件在盘上）。
    pending_service = PendingService(
        captured_repo, task_service, role_service, the_clock,
        attachments_dir=path.parent / "attachments",
    )
    # 关系对象与对外承诺（11.19）。承诺要挂兑现物，所以拿 TaskService
    # （唯一写入口）；关系对象只做记账，不碰事务。
    promise_service = PromiseService(
        conn, contact_repo, promise_repo, task_service, role_service, the_clock
    )
    # 催办草稿（20.1.4）。**只读**：拿任务服务（列未结束）、承诺与关系仓储
    # （读事实），一个写仓储都不碰 —— 草稿生成不该留下痕迹。
    nudge_service = NudgeService(
        task_service, promise_repo, contact_repo, the_clock
    )
    # 常设指令（V1.307）：口令解析与口径都在服务里，这里只接线。
    standing_service = StandingService(
        StandingOrderRepo(conn), nudge_service, promise_service, the_clock
    )
    # 人生角色关注面（11.24 / V1.68）。拿角色仓储（校验角色存在 + 翻名字），
    # 不碰任务 —— 关注面不是事务。care_repo 只做存储，到期现算在服务里。
    care_service = CareService(care_repo, role_repo, the_clock)
    # 决策日志（7.6 / V1.112）。拿任务仓储只是为了「现在」那一侧查现况 ——
    # 「当时」那一侧是冻结快照，不查库。刻意不接审批服务：
    # 本模块不读人的审批决策（11.9.11 第 ② 条）。
    decision_service = DecisionService(decision_repo, task_repo, the_clock)
    # 今天视图**排在**承诺服务之后建：它要用承诺算「逾期未兑现」的权重
    # （11.19），所以得先有承诺服务才能给出那个查找回调。
    # 回调而不是直接依赖仓储 —— 见 TodayService.__init__ 的注释。
    today_service = TodayService(
        task_repo, record_repo, the_clock,
        energy_windows=energy_windows,
        promise_of=promise_service.promise_of,
    )
    # 周回顾复用今天视图的顺延实现（不复制）。见 services/week.py 模块文档。
    restore_service = RestoreService(
        task_service, artifact_service, record_repo, role_service, the_clock
    )
    reminder_engine = ReminderEngine(
        task_repo, record_repo, the_clock, quiet_hours=quiet_hours,
        sends=reminder_sends_repo,
        snoozes=reminder_snooze_repo,
    )
    # 角色知识只需要连接与角色仓储（要校验 role_id 存在），不碰任务仓储 ——
    # 知识是**角色的**，不是事务的。
    knowledge_service = KnowledgeService(conn, role_repo, the_clock)
    # 记忆（3.7）与角色知识**共用同一套检索机制**（bigram + BM25 + tail +
    # 来源自报），但作用域不同：知识按角色，记忆分 global / role:<id>。
    # 同样只需要连接与角色仓储（role:<id> 要校验角色存在）。
    memory_service = MemoryService(
        conn, role_repo, the_clock, corrections=correction_ledger
    )
    # 连续性个人模型（11.17 / V1.59）：纯只读聚合，复用既有的 TaskRepo /
    # RecordRepo，不建表、不写库。V1.59 起再并入关系账与承诺/目标，所以
    # 也要拿 PromiseService（读 contacts / open_promises）与 MemoryService
    # （读 约定 / 目标）—— 必须在这两个服务建好之后才建它。role_repo 用于
    # 把 role_id 翻成名字（活跃度展示用）。
    personal_model_service = PersonalModelService(
        task_repo, record_repo, the_clock, role_repo=role_repo,
        promise=promise_service, memory=memory_service,
    )
    # 周回顾（6.5 / V1.71）：成长目标分区读 memory「目标」类 —— 必须在这两个
    # 服务建好之后才建它；memory 可空（空则成长头为空）。
    week_service = WeekService(
        task_repo, record_repo, the_clock,
        today=today_service, memory=memory_service,
        # V1.133：把本周的拍板 / 承诺 / 工作台痕迹带进周回顾。三个 repo 都在这
        # 之前建好（见上），越过后它们才可用。
        decisions=decision_repo, promises=promise_repo, turns=turn_repo,
    )
    # 综合参谋聚合（P2.1）：只读复用 today / nudge / week 三个既有视图，
    # 不建表、不写库；排在这三个服务之后构造。
    advisor_service = AdvisorService(today_service, nudge_service, week_service)
    # 一把锁，两个入口共用（V1.237）：「找角色 + 建事务」是三步写入，
    # 而 Web 的请求是**多线程**的（ThreadingHTTPServer 每个请求一个线程），
    # 飞书桥接是另一个进程。这把锁只管进程内不交错 —— 跨进程仍靠 SQLite
    # 自己，这一点没被这里假装解决。
    the_lock = threading.RLock()
    # 流水在 ``ChatService`` 之前建（V1.449）：「上次跟张总说的那件事是什么」
    # 要翻它 —— 这句的答案只在这本账里，晚建一步就传不进去。
    conversation_log = ConversationLog(conn, the_clock)
    chat_service = ChatService(
        task_service, task_repo, role_service, restore_service,
        today_service, the_clock, the_llm,
        lock=the_lock,
        # 记忆进对话（V1.399）：「以后报价单一律发给财务」这类规矩要能被
        # 每一轮看见，否则「记住」在产品里等于不存在（此前只有 /ask 读它）。
        memory=memory_service,
        # ``the_config`` **可能真是 None**：上面只在「config 没给**且**
        # llm/energy_windows 至少缺一个」时才从盘上读。所以调用方同时
        # 传 llm= 和 energy_windows= 时它会留成 None。
        #
        # 这里必须判空 —— 踩过的坑：直接 ``the_config.llm_view_routing``
        # 会在那条路上抛 AttributeError，而**全部 1440 条测试都绿**
        # （没有任何一条测试同时传那两个参数）。缺省 False 与该字段的
        # 默认值一致，所以判空不会改变语义。
        view_routing=(
            the_config.llm_view_routing if the_config is not None else False
        ),
        intent_routing=(
            the_config.llm_intent_routing if the_config is not None else False
        ),
        # 能力问答**由 LLM 路由**：把 ``the_llm`` 一并给路由器，规则
        # 不参与判断（见 services/capability.py 的模块文档）。
        capabilities=_capability_view(the_config),
        # 显式开：能力路由与 ``view_routing`` 是两次独立测量（见
        # CapabilityRouter.__init__ 的注释）。默认 False 会让能力通道
        # 永远闭嘴，而它恰恰是今天这批投诉的解药。
        capability_router=CapabilityRouter(the_llm, enabled=True),
        # 「我该先做哪件」（V1.376）：顺序来自参谋层（承诺逾期 > 等候超时 >
        # 今天排期），不在这里另排一遍 —— 那是第三套口径。
        advisor=advisor_service,
        # 「哪天不在」（V1.421）：空闲回答与记事回执都要认它 —— 否则
        # 「下周三你在上海出差」这句话在屏上是「那天空着」。
        away=away_service,
        # 「上次跟张总说的那件事是什么」（V1.449）：只读流水，不写。
        conversations=conversation_log,
    )
    vision = (
        vision if vision is not None else build_vision_provider(the_config)
    )

    return App(
        conn=conn,
        clock=the_clock,
        lock=the_lock,
        conversations=conversation_log,
        llm=the_llm,
        roles=role_service,
        tasks=task_service,
        artifacts=artifact_service,
        today=today_service,
        week=week_service,
        personal_model=personal_model_service,
        pending=pending_service,
        promise=promise_service,
        nudge=nudge_service,
        advisor=advisor_service,
        care=care_service,
        decision=decision_service,
        restore=restore_service,
        reminders=reminder_engine,
        chat=chat_service,
        knowledge=knowledge_service,
        memory=memory_service,
        approvals=approval_store,
        task_repo=task_repo,
        role_repo=role_repo,
        record_repo=record_repo,
        artifact_repo=artifact_repo,
        daily_digests=daily_digest_repo,
        away=away_service,
        scorecard_repo=scorecard_repo,
        corrections=correction_ledger,
        standing=standing_service,
        turn_repo=turn_repo,
        project_repo=project_repo,
        chat_session_repo=chat_session_repo,
        learning=learning_service,
        principal=principal_service,
        openmos=_build_openmos_client(),
        energy_windows=energy_windows,
        quiet_hours=quiet_hours,
        config=the_config,
        vision=vision,
        stt=build_transcriber(the_config),
    )
