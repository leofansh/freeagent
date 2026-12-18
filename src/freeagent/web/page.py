"""单页界面。

刻意**零外部资源**（无 CDN、无字体文件、无框架）—— 这是个本地工具，
断网也必须照常能用。

两条不能违反的设计约束：
1. 每条排序信号的**理由**必须显示，且标注「启发式提示，不是评分」；
2. 视图切换只是**换个角度读同一份数据**，不给「筛选掉某些事」的选择权
   （那等于替用户做取舍）。

这个文件只负责**拼装**：HTML 骨架、样式、脚本分块放在同目录的
``markup`` / ``style`` / ``js_*`` 模块里。

刻意用「拼起来」而不是「拆成很多文件再各自维护」—— 单页界面天生是一份
文档，拆得太细反而没人能一眼看完。分块只为单文件别超过 250 行。
拼装结果在 ``tests/test_web.py`` 里有逐字节等价的守卫。
"""

from __future__ import annotations

from .js_boot import JS_BOOT
from .js_chat import JS_CHAT
from .js_chat_scroll import JS_CHAT_SCROLL
from .js_chat_draft import JS_CHAT_DRAFT
from .js_chat_fold import JS_CHAT_FOLD
from .js_chat_select import JS_CHAT_SELECT
from .js_chat_msg_actions import JS_CHAT_MSG_ACTIONS
from .js_chat_ts import JS_CHAT_TS
from .js_chat_store import JS_CHAT_STORE
from .js_core import JS_CORE
from .js_nav import JS_NAV
from .js_chat_search import JS_CHAT_SEARCH
from .js_chat_delegate import JS_CHAT_DELEGATE
from .js_chat_ask import JS_CHAT_ASK
from .js_chat_controls import JS_CHAT_CONTROLS
from .js_chat_shell import JS_CHAT_SHELL
from .js_chat_files import JS_CHAT_FILES
from .js_chat_side import JS_CHAT_SIDE
from .js_chat_sessions import JS_CHAT_SESSIONS
from .js_chat_title import JS_CHAT_TITLE
from .js_chat_projects import JS_CHAT_PROJECTS
from .js_chat_project_edit import JS_CHAT_PROJECT_EDIT
from .js_chat_intake import JS_CHAT_INTAKE
from .js_detail import JS_DETAIL
from .js_task_roles import JS_TASK_ROLES
from .js_roles import JS_ROLES
from .js_contacts import JS_CONTACTS
from .js_promises import JS_PROMISES
from .js_pending import JS_PENDING
from .js_nudge import JS_NUDGE
from .js_model import JS_MODEL
from .js_advisor import JS_ADVISOR
from .js_week import JS_WEEK
from .js_sessions import JS_SESSIONS
from .js_harness import JS_HARNESS
from .js_learning import JS_LEARNING
from .js_chat_probe import JS_CHAT_PROBE
from .js_onboard import JS_ONBOARD
from .js_artifact import JS_ARTIFACT
from .js_feishu import JS_FEISHU
from .js_feishu_config import JS_FEISHU_CONFIG
from .js_delegate_projects import JS_DELEGATE_PROJECTS
from .js_delegate_live import JS_DELEGATE_LIVE
from .js_delegate_live_poll import JS_DELEGATE_LIVE_POLL
from .js_services import JS_SERVICES
from .js_chat_empty import JS_CHAT_EMPTY
from .js_nav_groups import JS_NAV_GROUPS
from .js_settings import JS_SETTINGS
from .js_settings_curated import JS_SETTINGS_CURATED
from .js_settings_llm import JS_SETTINGS_LLM
from .js_settings_groups import JS_SETTINGS_GROUPS
from .js_vision import JS_VISION
from .js_pwa import JS_PWA
from .markup import PAGE_MARKUP
from .style import STYLE_CSS
from .style_contrast import STYLE_CONTRAST_CSS
from .style_layout import STYLE_LAYOUT_CSS
from .style_nav import STYLE_NAV_CSS
from .style_usability import STYLE_USABILITY_CSS
from .style_settings import STYLE_SETTINGS_CSS
from .style_roles import STYLE_ROLES_CSS
from .style_learning import STYLE_LEARNING_CSS
from .style_advisor import STYLE_ADVISOR_CSS
from .style_chat import STYLE_CHAT_CSS
from .style_chat_start import STYLE_CHAT_START_CSS
from .style_chat_bar import STYLE_CHAT_BAR_CSS
from .style_chat_fold import STYLE_CHAT_FOLD_CSS
from .style_chat_ask import STYLE_CHAT_ASK_CSS
from .style_chat_steps import STYLE_CHAT_STEPS_CSS
from .style_chat_rail import STYLE_CHAT_RAIL_CSS
from .style_chat_plain import STYLE_CHAT_PLAIN_CSS
from .style_mobile import STYLE_MOBILE_CSS

__all__ = ["INDEX_HTML"]

INDEX_HTML = (
    PAGE_MARKUP
    + "<style>\n" + STYLE_CSS + "\n" + STYLE_CONTRAST_CSS + "\n" + STYLE_LAYOUT_CSS + "\n" + STYLE_NAV_CSS + "\n"
    + STYLE_USABILITY_CSS + "\n" + STYLE_SETTINGS_CSS + "\n" + STYLE_ROLES_CSS + "\n"
    + STYLE_LEARNING_CSS + "\n"
    + STYLE_ADVISOR_CSS + "\n"
    + STYLE_CHAT_CSS + "\n" + STYLE_CHAT_BAR_CSS + "\n" + STYLE_CHAT_FOLD_CSS + "\n" + STYLE_CHAT_RAIL_CSS + "\n" + STYLE_CHAT_ASK_CSS + "\n"
    + STYLE_CHAT_STEPS_CSS + "\n"
    # 首屏任务稿卡（V1.194）跟在 chat 之后：它们是 chat 欢迎区里的元素。
    + STYLE_CHAT_START_CSS + "\n"
    # 简约覆盖层（V1.192）必须拼在最后：它改的是前面几份已经声明过观感的
    # 同一批元素，靠「后声明者胜」生效（顺序反了等于没改）。
    + STYLE_CHAT_PLAIN_CSS + "\n"
    # 窄屏覆盖层（V1.511）拼在最后：它只调布局与尺寸，靠「后声明者胜」压住
    # 上面几份的桌面尺寸；顺序反了等于没改。
    + STYLE_MOBILE_CSS + "\n</style>\n"
    + "<script>\n"
    # 顺序要紧：core 提供 helper，vision/chat 依赖它，boot 最后接线并启动。
    + "\n\n".join(
        (
            # pwa（V1.511）第一段：注册 service worker 与任何逻辑无关，
            # 越早注册越好 —— 但它只在 http(s) 下动作，file:// 打开时静默跳过。
            JS_PWA,
            JS_CORE,
            # nav 提供「更多」下拉开合与 MENU_VIEWS；boot 的 load() 引用
            # closeMore / MENU_VIEWS，所以排在 boot 之前（同一块脚本内运行期调用）。
            JS_NAV,
            # nav_groups（V1.193）提供 NAV_GROUPS / loadGroup / groupIsActive /
            # hideGroupBar —— 它把「更多」里原本 12 个平级入口收成三个组页，
            # 段仍是各自的 render 函数（不复制页面）。boot 的 load() 直接用，
            # 所以排在 boot 之前。段函数靠声明提升，拼在哪都行。
            JS_NAV_GROUPS,
            JS_VISION,
            # chat_store 提供 chatDay/chatLoad/chatSave/clearHistory 与
            # lastItemIds —— JS_CHAT 与 JS_CHAT_SELECT 都直接用它们，
            # 所以排在 chat 之前。
            JS_CHAT_STORE,
            JS_CHAT,
            # chat_empty（V1.192）提供 renderChatEmpty：空对话摆欢迎区，或
            # 在 /api/chat 回来之前先摆一行「正在读取…」。JS_CHAT 直接调它。
            JS_CHAT_EMPTY,
            # chat_scroll（V1.189）在 chat 之后拼：它用同名 chatScroll 覆盖上一份，
            # 把「无条件滚到底」改成「黏在底部才跟随 + 浮标」，顺带补「回到最新」。
            JS_CHAT_SCROLL,
            # chat_draft（V1.191）也在 chat 之后：它包 buildBar（建栏后填回草稿）
            # 与 sendChat（真发出去前清草稿），都在 js_chat.py 里且那边贴 250 行。
            JS_CHAT_DRAFT,
            # chat_search 提供 chatSearchOpen（buildBar 的搜索按钮 onclick 用），
            # 依赖 JS_CHAT 建立的 #chatlog / .msg .bubble 结构。
            JS_CHAT_SEARCH,
            # chat_delegate 提供 chatDelegate 与派活确认卡（V1.183）：从 chat_search
            # 搬出来，因为确认卡改成能放「带不带私人记录」勾选的自建弹窗。
            # intake 的 await chatDelegate() 靠声明提升即可，顺序仍按依赖放在
            # chat_search 之后、intake 之前。
            JS_CHAT_DELEGATE,
            JS_CHAT_SHELL,
            # chat_ask（V1.184）提供 chatAskMount / chatAskPaint：授权卡、提问卡、
            # 停止摆进对话页，与工作台、飞书同一套端点（decide / stop）。
            # chatShellMount 与派活轮询会调它，声明提升让顺序无关。
            JS_CHAT_ASK,
            # chat_controls 提供 chatBarControls（V1.184 从 chat_shell 拆出）：
            # 项目 / 工作模式 / 模型 / 推理档 / 授权档五个选择器，配置写入口
            # 按分工分到 prefs 与 oc_selection 两处。挂载时调 chatProjMount /
            # chatIntakeMount，声明提升让顺序无关，仍按依赖写在 shell 之后。
            JS_CHAT_CONTROLS,
            # chat_side 提供 chatSidePaint（V1.179）：从 /api/agent/state 摆引擎 /
            # 定位 / 变更账三块只读事实，不摆动作控件。定位调用工作台的 wbReveal
            # （同脚本后段拼入、函数声明提升），不另起一个受控端点。
            # chat_files（V1.185）提供 chatSideFilesPaint：工作区文件一层清单，
            # 从工作台右栏搬来（端点未动）。chat_side 末尾会 await 它，
            # 声明提升让顺序无关，写成依赖序。
            JS_CHAT_FILES,
            JS_CHAT_SIDE,
            # chat_sessions 提供 chatSessionsPaint/chatSessionsBoot（两级会话栏与
            # 历史迁移），chatRailPaint 转调它；只依赖 core helper 与会话端点，
            # 声明提升让顺序无关，仍按依赖写在 chat_shell 之后。
            JS_CHAT_SESSIONS,
            # chat_title（V1.187）提供 chatAutoTitle：会话没名字时用第一句人话命名，
            # 被 chatSessionsBoot / chatDelegate 调用（声明提升，顺序无关，仍写在
            # 调用方之后，读起来是「先有栏、再补名字」）。
            JS_CHAT_TITLE,
            # chat_projects 提供 chatProjMount（chatBarControls 挂载项目按钮时调），
            # 与工作台共用端点、只另画视图层；声明提升让顺序无关，仍按依赖写。
            JS_CHAT_PROJECTS,
            # chat_project_edit（V1.185）提供 chatProjEditOpen：项目名 / 备注 /
            # 移出档案的表单。从工作台档案搬来，写入口仍是 project_update /
            # project_delete；拆成独立模块只因 chat_projects 已贴 250 行上限。
            JS_CHAT_PROJECT_EDIT,
            # chat_intake 提供 chatIntakeMount（chatBarControls 挂派活按钮时调），
            # 复用 /api/agent/intake 认项目+brief，确认闸门仍交 chatDelegate。
            JS_CHAT_INTAKE,
            # onboard 提供 renderChatWelcome（renderChatShell 空对话时调）。
            # 只依赖 core 的 $/el/esc 与 chat 建立的 #chatlog；声明提升让
            # 顺序无关，仍按依赖写在 chat 之后。
            JS_ONBOARD,
            # chat_select 只依赖 JS_CHAT 的 history_/chatSave 与 JS_CORE 的
            # el/toast/load；loadChat 末尾会调它的 chatPickPaint，所以必须
            # 在 JS_BOOT 之前进页面。
            JS_CHAT_SELECT,
            # chat_msg_actions 的删除 / 编辑复用 chat_select 的 chatPickDelete
            # （history_ 截断只此一份），顶层事件委托覆盖所有渲染时机；
            # 放在它之后是声明依赖，函数提声明本身让运行期顺序无关。
            JS_CHAT_MSG_ACTIONS,
            # chat_ts（V1.190）在 msg_actions 之后：用同一个 chatMsgRowIndex 取下标，
            # 覆盖 addMsg 只为了给「刚进历史的那条」补 ts（addMsg 在 js_chat.py 里
            # 贴 250 行，改不了；chatSave 又会在切会话时碰到旧消息，补了就是撒谎）。
            JS_CHAT_TS,
            # chat_fold（V1.191）提供 chatFoldPaint：超长答复先折起来 + 「展开全文」。
            # 由 chatScroll 调用（函数声明提升，顺序无关，按依赖写在 ts 之后）。
            JS_CHAT_FOLD,
            # settings_llm 在 settings 之前：后者要调前者的 renderLlmSection。
            # （函数声明会提升，所以其实反了也能跑，但顺序按依赖写，别让人猜。）
            JS_SETTINGS_LLM,
            # settings_groups 提供分组标题 helper（renderSettings 里调）。
            JS_SETTINGS_GROUPS,
            # settings_curated（V1.186）提供 curatedSection：renderSettings 末尾
            # 挂「日常可选模型」清单（从委派总览搬来），必须在 JS_SETTINGS 之前。
            JS_SETTINGS_CURATED,
            JS_SETTINGS,
            JS_DETAIL,
            # task_roles（V1.199）提供 mountTaskRoles（详情页脉络归属切换），
            # 由 JS_DETAIL 的 renderTask 调用；依赖 js_detail 的 post/openTask。
            JS_TASK_ROLES,
            # roles（V1.198）提供 renderRoles（角色脉络管理页），boot 分发
            # data-view=roles 用。只用 JS_CORE helper + js_detail 的 post，
            # 必须在 JS_BOOT 之前进页面。
            JS_ROLES,
            # contacts 提供 renderContacts/openContact（关系视图，boot 分发
            # data-view=contacts 用）。只用 JS_CORE 的 el/esc/api/toast/load，
            # 但必须在 JS_BOOT 之前进页面。
            JS_CONTACTS,
            # promises 提供 renderPromises/settle（承诺视图，boot 分发
            # data-view=promises 用）。只用 JS_CORE 的 helper + js_detail 的
            # post，但必须在 JS_BOOT 之前进页面。
            JS_PROMISES,
            # pending 提供 renderPending/openClarify/clarify（待处理视图，
            # boot 分发 data-view=pending 用）。只用 JS_CORE helper + js_detail
            # 的 post，但必须在 JS_BOOT 之前进页面。
            JS_PENDING,
            # nudge 提供 renderNudge/openDraft/copyDraft（催办视图，boot
            # 分发 data-view=nudge 用）。只用 JS_CORE helper + js_detail 的
            # api，但必须在 JS_BOOT 之前进页面。
            JS_NUDGE,
            # model 提供 renderModel（画像视图，boot 分发 data-view=model 用）。
            # 只用 JS_CORE 的 helper + js_contacts 的 openContact，必须在
            # JS_BOOT 之前进页面。
            JS_MODEL,
            # advisor 提供 renderAdvisor/mountAdvisor（today 视图顶部参谋块，
            # boot 的 today 分支调用）。只用 JS_CORE 的 el/esc/api + js_detail
            # 的 openTask，必须在 JS_BOOT 之前进页面。
            JS_ADVISOR,
            # week 提供 renderWeek（boot 分发 data-view=week 用）。只用 JS_CORE
            # 的 el/esc/api，但必须在 JS_BOOT 之前进页面。
            JS_WEEK,
            # harness（V1.143）提供 renderHarness（boot 分发 data-view=harness
            # 用）。只依赖 JS_CORE 的 el/esc/api，必须在 JS_BOOT 之前进页面。
            JS_HARNESS,
            # learning（V1.204）提供 renderLearning（组页「学会了什么」那段 +
            # 深链 data-view=learning）。只用 JS_CORE 的 el/esc/api/post/toast
            # 与 js_boot 的 load/view，必须在 JS_BOOT 之前进页面。
            JS_LEARNING,
            # sessions（V1.243）提供 renderSessions（「回顾」组里那段 +
            # 深链 data-view=sessions）。只用 JS_CORE 的 el/esc/api，
            # 必须在 JS_BOOT 之前进页面。
            JS_SESSIONS,
            # chat_probe（V1.205）提供 chatProbe（对话页进门出抽认卡），由
            # JS_CHAT 的 loadChat 末尾调用；用 JS_CORE 的 el/api/post/toast
            # 与 chatKey，必须在 JS_CHAT 之后、JS_BOOT 之前进页面。
            JS_CHAT_PROBE,
            # artifact 提供 artifactBar（验收按钮），由 JS_DETAIL 的
            # renderTask 调用 —— 用的是 js_detail 里的 post/toast/openTask。
            # 声明提升让顺序无关，写成依赖序。
            JS_ARTIFACT,
            JS_FEISHU,
            JS_FEISHU_CONFIG,
            # delegate_projects 提供 delegateProjectsView / delegateRestartBanner
            # （设置页「委派与项目」组的面板本体，组外壳在 JS_SETTINGS_GROUPS 的
            # delegateProjectsGroup）。函数声明提升，顺序无关；都必须在 JS_BOOT 前。
            JS_DELEGATE_PROJECTS,
            # V1.186：委派总览页整页删除（js_oc_cards / js_oc_selection 一并删）。
            # 那块实时面板（执行器接的委派：进度 / 授权卡 / 提问）还在，宿主
            # 换成「后台服务」页 —— 它跑的就是那几张服务卡里的进程。
            # delegate_live 提供 mountLivePanel；delegate_live_poll 是「什么时候
            # 画」那一半（轮询/签名/不重建 DOM），调 delegate_live 的 liveItemView ——
            # 声明提升让顺序无关，这里按依赖写。services 的 loadServices 会调
            # mountLivePanel，所以这两个块必须排在 JS_SERVICES 之前。
            JS_DELEGATE_LIVE,
            JS_DELEGATE_LIVE_POLL,
            # services 提供 loadServices（boot 分发 data-view=services 用），
            # 必须在 JS_BOOT 之前进页面。
            JS_SERVICES,
            JS_BOOT,
        )
    )
    + "\n</script>\n"
)
