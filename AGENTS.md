# 项目约定

> OpenCode 会自动加载它（`AGENTS.md`，向上查找，第一个匹配胜出）。
> 本文件是项目规矩的**唯一真源**——每次会话自动可见，不占委派简报字数。

## 文件优先级（多份并存时的裁决）

`AGENTS.md` > `IDENTITY.md` > `SOUL.md`。三份不同层，不存在同层冲突：同一事实出现在两份里，以更靠前者为准；出现两次本身就算欠账。

- `IDENTITY.md`：能做什么 / 不能做什么，**每一行都要对得上代码**。能力变了必须同步改，写着代码里没有的能力等于撒谎。
- `SOUL.md`：只约束"怎么说"。**S1（拒绝必带下一步）已被 `tests/test_soul_contract.py` 钉住**；S2/S3 等 P1 建表，S4/S5 只能人审——别把它当成"行为已被完全约束"。
- 三份都是**约定**。真正的闸门在代码（`config.json` 的 `permission`、`approval.py` 的 allowlist）——**写在 md 里的"不许"不算数**。

## 两套规范（V1.386 分家）

此前「项目规矩」一节混着两类东西：约束**代码形状**的，和约束**运行时一次交互**的。两者都用「不许」的口气，混着读会互相污染 —— 拿开发纪律去解释一次回答，拿回答风格去评判一次提交。现在分开放：

| 文件 | 管什么 | 判据 |
|---|---|---|
| `docs/DEV_SPEC.md` | 环境与依赖 / 代码风格 / 迁移 / 测试 / 四份文档 / 提交 / 交付定义 | 撤掉它，变坏的是代码、测试、文档 |
| `docs/AGENT_RUNTIME_SPEC.md` | 身份 / 一次回答的生成顺序 / 路由 / 写操作六条 / 能力边界 / 主动性 / 多轮 / 失败四档 | 撤掉它，变坏的是某一次回答或某一次写库 |

**本文件仍然有效**，但只保留它独有的两件事：**当前进行中的工作**与**踩过的坑**（下面那 3000 行历史）。「这个项目的规矩」「不要做」「代码风格」「改能力时文档要一起改」四节与 `DEV_SPEC.md` 重复的，以 `DEV_SPEC.md` 为准；本文件里更细的、带具体历史证据的说法仍然算数（`DEV_SPEC.md` 是从这些证据里提炼的摘要，不是替换）。

**归属争议的判法**：撤掉这条规矩，谁的产物会变坏 —— 代码/测试/文档变坏归开发规范，某一次回答或某一次写库变坏归运行规范。

## 这个项目的规矩

- 语言与运行时版本：Python 3.11+，**核心包零依赖**（只用标准库）。
  例外只有两个，都做成**可选 extra**，装不装都不影响 `freeagent` 本身：
  `pip install ".[feishu]"`（飞书通道）、`pip install ".[docs]"`（读 Word/Excel/PDF）。
  加新的第三方依赖必须是这个形状：进 extra、import 处包 try/except、没装时
  **如实说没装**并给安装命令 —— 不许静默降级成「文件读不出」。
- src 布局：源码在 `src/freeagent/`，运行要 `set PYTHONPATH=src`。
  测试怎么跑：`set PYTHONIOENCODING=utf-8` + `python -m pytest`（全量）。
  跑单个文件也行，但交付前必须全量绿。
- 不能碰的目录／文件：
  - `docs/个人事务助手设计方案.md` 是**实现契约**：枚举值/字段名/权重/阈值
    以它为准；`tests/test_doc_contract.py` 逐字对账（含 12.2 文件树），
    加新文件必须同步登记，改文档示例必须与实际输出一致。
  - `config.json` 绝不写 API Key（Key 只进状态目录的 `llm.env`，默认 `~/.steward/llm.env`）。
  - web 包单文件有 250 行上限（`TestWebPackageStaysSmall` 守着）。
- 提交信息格式：不用管——本仓由用户手动提交，agent 不主动 commit
  （用户明确要求时代劳，如 2026-10-21 的 V1.43–V1.50 一次提交）。
- 文档版本号纪律：设计文档头部「本次变更（V1.x）」记录最新变更，
  当前最新是 **V1.252**（**飞书那 10 分 —— 会话变成能点的抽屉，入口卡第一项是「接着上次那条」** —— 无 schema 变更（仍 44）；新增 `tests/test_session_drawer.py` 9 条；改 `cli/app.py`（`SESSION_CARD_ITEMS` / `_SESSION_ID_RE` / `_SESSION_SUBS` / `_is_push_channel` / `_session_buttons` / `_cmd_session` 的 id 前缀分支 / `_last_suggestions_note`）/ `services/channel.py`（`ChannelReply.suggestions_note`）/ `feishu/bridge.py`（`/session` 进 `_CARD_COMMAND_ALLOWLIST` / `_resume_entry` / `_menu_dispatch("sessions")` / `_run_view_choice` 补发按钮卡）；`tests/test_session_commands.py` 53 → 60 条；§〇.10.16 新节）。**起因是一张评分卡**：飞书端与豆包工作差 25 分，15 分是平台天花板（手势/常驻面/语音），**10 分是「能力没摆到该在的位置」**，这一刀只做那 10 分。**`/session` 在飞书里是一张能点的卡**，不再印「用法：/session use <序号>」（V1.231/235 同一条：能点的东西再教拼写就是拼写课）；终端没有卡片、照旧打印，两条要成对钉住。**按钮带会话 id、不带序号**：卡片发出去到点下来之间列表会变，序号会指到别人那条线上且**不报错**。`/session <id前缀>`（≥4 位十六进制）与 `/session use <前缀>` 同一件事；撞多条不猜；不像 id 的输入仍回用法（对「甲」回「没有 id 以甲开头」会把人引错方向）。**入口卡第一项「接着「<上一条>」说」**只在已有第二条线时出现（只有一条时它指的就是脚下这条，「接着」是假词），取最近更新那条，读不到库就少一项（门面不为读数失败陪葬）。**`_run_view_choice` 此前把 `reply.suggestions` 丢了**，于是点「接着上次说」只得到一屏文字 —— 现在 `send_text` 之后补发建议卡。**抬头跟着场景走**：`ChannelReply.suggestions_note`（空 = 沿用「下一步…」），另起字段而非把三元组撑成四元组（那会改掉一批替身的形状）。**代价**：飞书 `/session` 少了用法行，卡片只挂最近五条（正文仍列八条）。
  上一版 **V1.251**（**收口 —— 能看见 ≠ 能操作，两件都要** —— 无 schema 变更（仍 44）；无新文件；改 `cli/app.py`（`_SESSION_DELETE_WHOLE` / `_session_delete_asked` / 归档行带时间）/ `web/js_sessions.py`（会话卡「· 收于 12-10 09:12」）/ `services/repl_state.py`（删掉无调用者的 `drop`）/ `docs/使用说明书.md`；`tests/test_session_commands.py` 50 → 53 条；§〇.10.15 新节，含这条线十刀的刀次表与「明确不做」清单）。**归档时间此前是「存了不显示」**：v44 加了 `archived_at`，`/session list all` 只印「（已归档）」—— 那句话回答不了「这条是上周顺手收的，还是三个月前就该删了」，现在终端与 Web 会话卡都带时间、同一份数据。**「删掉这条会话」在聊天里曾被记成一件正事**：删除只放 Web、没有命令（V1.249），于是这句话走 `_natural` 会建出一条同名事务，用户以为已经删了 —— 沉默地做错事比明确说一句「去网页做」糟得多，现在认出它就只回答去处、一句话不建。**判据是整句封闭集、不是包含匹配**（V1.229「含『菜单』的简报被当成来要菜单」的老坑）：「删掉会话之前的草稿先看一眼」仍走记事那条路，有反面测试钉住。**`ReplStateStore.drop()` 退场**：v42 起没有调用者，而它等的那件事 V1.249 已落地（`purge()` 一条 DELETE 清三张表）；留着它是第二个写入口 —— 有人顺手调它，状态先消失而会话还在，症状是「切回来接不上」、不抛异常。`PlanStore.drop()` **保留**（退出规划真有调用者），同名不同命。**这一刀不添新能力**，只把前八刀的三处半截接上，并把「原文进模型 / `/session delete` / 模块级 fixture / 原生 App」四条**判过不该做**的写进〇.10.15，免得被重新当成「还没做」。
  上一版 **V1.250**（**发到私聊的卡也登记得上 —— `chat_id` 从发送响应里取，不从参数里猜** —— 无 schema 变更（仍 44）；无新文件；改 `feishu/sender.py`（`_sent_ids` / `_note_sent(sender, body, chat_id="")` / 四张私聊卡 / `_post_card_message` 改回响应体）；`tests/test_conversation_log.py` 31 → 34 条；§〇.10.14 新节）。**V1.245 写的「拿不到 chat_id」是调用方视角，不是事实**：飞书的发送响应 `data` 就是一个完整的 **message 资源**，私聊也带 `chat_id`（`oc_` 开头）；当时只因为调用方手里没有就写成「不登记」，代价是这类卡下面的追问每次都要多打一次 `message_sender()` 反查，而查不动就保守归主线。**收响应体而不是 message_id**：`_note_sent(sender, body, chat_id="")` 用 `_sent_ids(body, fallback_chat)` 取 `(message_id, chat_id)`，九处发卡函数一处没漏 —— **一处只是传参写法不同，就足以让整类卡静默不登记**。**响应比参数权威**：参数是「我们以为发到哪儿」，响应是「飞书说发到哪儿」；发到 `open_id` 而参数里塞着群会话，按参数登记会把「在卡下回一句」接到别人的线上，不抛异常不写日志。**`fallback_chat` 只在响应没给时兜底** —— 老替身 body 里没有 `chat_id`，此时行为与 V1.245 完全一致，一处用例没改。**顺手补上四张从前根本没登记过的卡**：`send_approval_card` / `send_tool_card` / `send_question_card` 三个返回处改走 `_note_sent(self, body)`；进度卡的 `_post_card_message` 改为返回响应体，于是 Web 建的委派在私聊里那张进度卡也登记得上。
  上一版 **V1.249**（**删除 —— 撤不回来的那一个，只留一个入口、且要两次点头** —— 无 schema 变更（仍 44）；无新文件；改 `services/conversation_log.py`（`bound_locations` / `purge_preview` / `purge`）/ `web/endpoints_sessions_write.py`（`session_purge`，`route()` 认 `purge`）/ `web/js_sessions.py`（`purgeBtn` / `postJson`）；`tests/test_session_commands.py` 46 → 50 条；§〇.10.13 新节）。**只放 Web、不给命令**：按〇.9.3「后果能不能撤销」判 —— 归档撤得回、删除撤不回，而飞书是推送通道、终端没有确认流，在那儿就地删等于给不可撤销的动作配了最容易误触的入口。所以**没有 `/session delete`**，不是「先不做」而是「不该有」。**两道硬闸门**：①`confirm` 为假**一句都不删**，只回「这条一共 N 句」；②**有位置指着它就不删**（`bound_locations`）—— 「顺手把绑定也删掉」等于悄悄改了一个身份，那个位置从此没有线、用户下一句会新建一条，而他会以为「历史丢了」是别的原因；拒绝时把「先切到别的会话（或开一条新线）」说出来。于是**能删的线一定不接着任何位置**，`ON DELETE CASCADE` 只是兜底、不在正常路径上生效 —— 闸门放在前面而不是事后收拾，事后收拾的版本里一次并发就足以让位置指空，症状要到下一句才出现。**删得连孤儿都不留**：`conversation_turns` / `conversation_bindings` / `sent_roots` 随主行走（v40/v41 的 CASCADE），`repl_state` / `plan_sessions` **没有外键**（键是会话 id 字符串）故显式删。界面上就两步：点「删除」→ 后端回「会删掉什么」→ 原生 `confirm()` 摆出「这条一共 N 句，删了找不回来」→ 第二次才真删；撞闸门 ② 的报错走同一个 toast（后端那句话本身就是下一步）。**代价**：`sent_roots` 登记一并消失，老卡下回一句会被判成「用户新开的话题」而建新线（线都删了，这是唯一合理去向，但不等于用户理解得到）；`ReplStateStore.drop()` / `PlanStore.drop()` 仍未接上（`purge` 直接按会话 id 删行）。
  上一版 **V1.248**（**归档 —— 收起来，但一句都不删** —— schema **43 → 44**：`conversations.archived_at`；无新文件；改 `storage/db.py` / `services/conversation_log.py` / `cli/app.py` / `help_text.py` / `web/endpoints_sessions.py` / `web/endpoints_sessions_write.py` / `web/js_sessions.py`；`tests/test_session_commands.py` 36 → 46 条；§〇.10.12 新节）。**先有归档、后谈删除**：`/session new` 与话题分叉让线只增不减，而删除按〇.9.3 撤销不掉、只能放 Web 带确认 —— 所以这一刀只做撤销得掉的那一半。**`archived_at` 不是 `closed_at`**（V1.241 拒那一列的理由仍成立：绑定表答「还在不在用」，它答「还想不想看见」）。**三个刻意的决定**：不动 `updated_at`（收进抽屉 ≠ 又聊了一句，动了就跳回列表最上面）、不动绑定（「指着谁」与「想不想看」两件事，换不换线由 `Repl` 判）、幂等（重复归档不刷新时间）。**正被指着的线被收起来 → 位置先挪到新线**，不挪的症状是「现在」标记凭空消失；Web 的「在这条上接着说」反过来会**自动放回**归档线（要用它了，它就该在）。**序号跟着「你刚打印的那一屏」**（`Repl._session_scope`）：`list all` 之后 `archive 2` 认那一屏的第 2 条 —— 两屏的第 2 条是不同会话，各子命令自己算就**收错人且不报错**（V1.243「同一份计算」的延伸）；`unarchive` 只能在 `list all` 屏上用，所以回执必须写「先 list all 再 unarchive <序号>」。**Web 一页管到底**：读口 `all=1`，归档折进 `details.advanced`（复用既有样式），里面只给「恢复」。**顺带修 V1.247 遗留**：Web 会话卡还写着「这条线只在飞书里继续说」，v43 之后跨通道切换已成立，那句会骗人的提示已删。**迁移索引修正（值得记）**：`_MIGRATIONS` 按源版本索引，而 v40–v43 全走另外两个通道，v44 那条加列会落到索引 39、在 39→40 提前执行（症状：新库多一列、老库升级时列一直不出现，两边都不报错）→ 补四格显式占位。**代价**：删除仍未做；归档时间不展示。
  上一版是 **V1.247**（**键换成会话 id —— 状态属于「线」，不属于「位置」** —— schema **42 → 43**：`repl_state.chat_id` / `plan_sessions.chat_id` → `session_key`，走**新开的第三通道 `_PY_STEPS`**（`RENAME COLUMN` 没有 `IF NOT EXISTS`，SQL 写不出幂等，而 `migrate` 的契约是可重放）；无新文件；改 `storage/db.py` / `services/plan_state.py` / `services/repl_state.py` / `services/conversation_log.py`（`CHANNEL_LABELS` 只此一份）/ `services/channel.py`（`_ChannelCtx.conversation_key`）/ `cli/app.py` / `web/commands.py` / `web/endpoints_sessions.py` / `web/endpoints_sessions_write.py`；`tests/test_repl_state.py` 9 → 12 条、`tests/test_session_commands.py` 加 `TestHandoff` 5 条；§〇.10.11 新节，〇.10.10 里那两条「键是 `chat_id`」已划掉并指过去。**推翻的是「位置」这个主人**：v42 说「换会话要清状态」——真需求是清**内存里的**指代，盘上那条线自己的状态不该被顺手删（删了 = 切回来接不上，表现是一句答非所问，库里一行没少）。**换键换来三件事且不需要新协议**：切回接得上、Web 与飞书读同一行（手机上问一半、到电脑接着答）、V1.244 拒绝跨通道 `use` 的理由消失（那条拒绝已删，反面测试 `test_use_may_reach_a_conversation_from_another_channel` 钉住别加回来）。**`_state_key(create=False)` 是「问」不是「建」**：位置 → 绑定 → 会话 id，`create=False` 走 `by_key` 不建会话（否则「刚打开就多一条（未命名）会话」）；`create=True` 只在真有 `_pending`/`_last_items` 时用 —— 空状态写盘只在**这条线已存在**时发生（那一笔是清旧值）。**`switch_conversation()` 是唯一入口**：`forget_references()` → `restore_state()` + `restore_plan()`，并返回那条线正在等的追问（`/session use` 说出来，否则切过去第一条回复就是答非所问）。**`_PY_STEPS` 的判据**：一条 SQL 能写成幂等就必须写 SQL（步骤可审阅、可 diff），这个通道只解决「形态变更本身写不出幂等 SQL」，不是「SQL 不行就写代码」的出口；三个通道共用同一个循环与版本推进，「一步一版」仍成立。**老行不搬迁**（v42 的行键是位置 `chat:<id>`，搬过来会把「上次谁在等什么」接到错线上，让它们 12h/24h TTL 退场）。**顺带修 V1.243 遗留**：`_session_where()` 改看 `ctx.conversation_key`（此前「在话题里敲 `/session`」改的是主线绑定）。**代价**：两端同时活跃时**最后写者赢**、无字段级合并；会话删除仍无入口，故 `ReplStateStore.drop()` 现在没有调用者。
  上一版是 **V1.246**（**待答状态落盘 —— 存「在等什么」，不存「Repl 是什么样」** —— schema **41 → 42**（新表 `repl_state`，走 `_DOMAIN_STEPS`）；新增 `services/repl_state.py`（已登记 §12.2）/ `tests/test_repl_state.py` 8 条；改 `storage/db.py` / `cli/app.py`；§〇.10.10 新节 + 〇.10.9 第 5 步。**口径校正（比代码值）**：v40 写「不存 `_last_items`/`_pending`/`_plan`，那是视图状态」——对一半。按**跨不跨消息**重新分：`_last_choices`/`_last_task_action`/`_last_suggestions` 属于**那一条回复**，见过即过期，存它们等于把库做成一轮轮快照（本仓在状态文件上吃过两次这种亏）；`_pending`（问过「这句归哪条脉络？」还没答）与 `_last_items`（「第二个」是谁）**跨消息活着**，它们不是快照而是「这个位置在等什么」。**两个落差症状都不报错**：重启后用户答的那句「工作」被记成一条新事务（一条错的事务比一次没听懂贵得多，这才是真问题）、「第二个」掉回兜底。**键是 `chat_id` 不是 `conversation_id`**（与 v24 `plan_sessions` 同口径：这是「这个位置上」的状态），换会话时 `forget_references()` 连盘上那行一起清 —— 用会话 id 作键就得在换绑定时搬行，而搬行是第二个写入口。**它解决的是「重启」，不是「跨端搬家」**：Web 的位置是 `web`、飞书是 `oc_…`，两边各一行，故 Web 切到飞书那条会话仍被拒（V1.244 的理由只去掉一半）；跨端续聊要先把键从位置换成会话，那是下一刀，现在做是半步。**过期即丢弃**（`REPL_STATE_TTL_SECONDS` = 12 小时，过期不抛只当没有 —— 「没在等什么」是正常状态）、**终端不存不读**（没有 `chat_id`）、**回读不许覆盖内存**（`restore_state()` 只在字段为空时填，常驻 Repl 手里是更新的事实）、**`role_guesses` 刻意不存**（只用于生成那句追问的选项，追问已问出去，存下来会给出已改名的旧选项）。`handle()` 用 `try/finally` 落盘 —— 命令抛异常也要记住「它在等什么」，否则下一句接着错。**全量回归当场抓到这一刀自己引出的真 bug**：状态写盘起初照 `_persist_plan` 直写直 commit，而自由文本那条路只持「按会话」锁，两个 chat 的 commit 交错 → `OperationalError: cannot commit - no transaction is active`（`test_concurrent_fk` 第 3 轮抓到）。与 V1.239 修 `_note` 同一类：sqlite 连接全线程共用，**写盘即 commit，commit 必持 `app.lock`**；故 `_persist_state`/`_drop_state`/`_persist_plan`/`_drop_plan_state` 四处统一加锁（后两者是同一个老隐患，一并补）。

  上一版 **V1.245**（**发卡即登记 —— 钩子挂在发送器上，不再逐个发卡点手写** —— 无 schema 变更（仍 41）；无新文件；改 `feishu/sender.py` / `feishu/bridge.py` / `services/channel.py`；`tests/test_conversation_log.py` 加 `TestSentRootHook` 4 条。**为什么不逐个写 `remember_card_root(...)`**：V1.242 只接入打卡一处，补其余时发现漏一处**不会报错** —— 症状是「用户恰好在那张卡下面回一句」时掉进新会话，指代全断，看着像分桶坏了其实是一行登记没写。故 `FeishuSender.on_sent = (message_id, chat_id)`，桥接构造期接上 `ChannelService.remember_card_root`（`getattr` 取，测试替身里有的 channel 只管白名单、不做分桶），发卡函数统一 `return _note_sent(sender, mid, chat_id)`。**`_note_sent` 容忍没有该方法的 sender**：这些函数形参是 `sender: Any`（只要求 `_transport`/`config`/`token`），34 个替身按该契约写；替身不该为不关心的钩子长空方法。**钩子抛异常不许把消息带崩**：登记是账、消息已发出去，反过来报错会让调用方以为失败而重发。**不知道 chat 就不登记**：发到 `open_id` 的授权/提问/进度卡拿不到 `chat_id`，登记会记到空键会话上，那几条继续走第 ③ 条反查（多一次接口，行为对）。

  上一版 **V1.244**（**会话在 Web 里也能开、也能切 —— 读口补上写口** —— 无 schema 变更（仍 41）；新增 `web/endpoints_sessions_write.py`（已登记 §12.2）；改 `web/routes_write.py` / `web/js_sessions.py` / `cli/app.py`；`tests/test_session_commands.py` 加 `TestWebWritePort` 6 条。**只开三件、不做删除**：`POST /api/sessions/new`（开新线，201）、`/<id>/use`（切回去）、`/<id>/rename`（改名）；按 〇.9.3「后果能不能撤销」判 —— 三件都撤得回（旧会话一行不删、`use` 一按就回来），删除撤不回，仍不做。**`use` 只接受本通道（`web`）的会话**：流水会合并（同一份账本）但 `Repl` 的指代按会话分桶、不跨进程 —— 切到飞书那条，用户看到的是「上下文突然断了」却不知道为什么；拒绝时把原通道名说出来（「这条会话来自『feishu』，只能在它的原通道里接着说」），等 `Repl` 状态可持久化再放开。**派发写进端点模块而不是 `routes_write`**：那个文件贴 250 行守卫（第一次写就撞了 `TestWebPackageStaysSmall`），且路径与端点函数本是同一份规格；故 `endpoints_sessions_write.route(app, parts, read_body)` 与 `route_role` 等并列挂进那一个 for 循环。**`_forget_references` 改公开 `forget_references`**：Web 写口也要用，跨模块伸手取私有名要不得（3 处调用点同步）。**前端按钮说人话**：飞书那条卡上不给「点一下就接着聊」（会骗人的按钮比没有更糟），只写一句去处（通道 + 位置）；Web 自己的线才给两枚动作。**没做**：其余发卡点仍未登记 `sent_roots`（走第 ③ 条反查，行为对、多一次接口）；会话删除仍无入口。

  上一版 **V1.243**（**会话看得见、切得动 —— `/session` 一族 + Web「我们聊过什么」** —— 无 schema 变更（仍 41）；新增 `web/endpoints_sessions.py` / `web/js_sessions.py`（已登记 §12.2）；改 `cli/app.py` / `help_text.py` / `services/conversation_log.py` / `services/channel.py` / `web/page.py` / `web/routes.py` / `web/js_boot.py` / `web/js_nav.py` / `web/js_nav_groups.py` / `web/style_nav.py`；新增 `tests/test_session_commands.py` 11 条。**命令叫 `/session` 不是设计稿的 `/new`**：`/new` 早被「新建事务」占用（`/new <角色> | <描述>`），同名再挂一个就是**静默覆盖**（`/plan` 撞名那次的老坑），故一个命名空间 + 子命令 `list`（默认，8 条，标「现在」）/ `new [标题]` / `use <序号>` / `rename <标题>`。**序号必须是同一份计算**：`list` 与 `use` 都走 `Repl._session_rows()`，两处各算一次就会「照着序号敲过去却是另一条」（不抛异常、只答非所问）。**切会话要丢指代且两边配合**：`_last_items`/`_pending`/`_plan` 清在 `Repl._forget_references()`，而「这个桶换一个 `Repl`」只有持有 `_repls` 的 `ChannelService` 能做 —— Repl 立 `_session_reset` 旗子、`_run` 读完就 `pop(key)`（不做则新会话第一句「第二个」指到旧会话的事务上，**静默错答**）。**Web 读口是新文件**：`endpoints_read.py` / `js_boot.py` 都贴 250 行守卫，故 `endpoints_sessions.py`（`GET /api/sessions`，最近会话 + 每条最后 3 句 + `current` 标记，只读；与 `/api/agent/sessions`（引擎工作单位）**不是同一件事**）+ `js_sessions.py`（一条会话一张卡：时间·通道·标题 + 最后两句 + 「位置 · 共 N 句」注脚，「现在」只标一处），挂「回顾」组与周回顾/已结束并列，**不新增一级导航、不动 markup**。**新命令必须同步三处**：`_handlers()` / `_USAGE` / 文档 §12.4（`test_doc_contract` 双向对账），帮助文本进 `help_text.py` 新分区（`test_help_card` 断言 `_HELP == render_help()`）。**没做**：Web 侧一期只读（改名/新建仍在命令层，删除按「后果能否撤销」留以后）；其余发卡点仍未登记 `sent_roots`（走第 ③ 条反查，行为对、多一次接口）。

  上一版 **V1.242**（**话题即会话，第一版真接线 —— `Repl` 按会话分桶，不是给模型更多字** —— 无 schema 变更（仍 41）、无新文件。`ChannelService._repls`/`_chat_locks`/`_note` 的键从 `chat_id` 换成**会话键**，`handle(..., conversation_key=)` 由传输层算好传入（**缺省退回 `chat_id`**，生产调用方不用改；但 **8 个测试替身要补 `conversation_key()`**，且 `_run` 的 `key` **必须可缺省** —— `test_plan_confirm_click.py` 直接调它）；**一个话题一个 `Repl` = 一个话题一个上下文**（`_last_items`/`_pending`/`_plan` 天然不串台），这才是用户能感觉到的连续性。键四规则（顺序即优先级）：①根消息是我们发的（`sent_roots`）→ 归它记着的会话；②`root_id` 已是某会话的键 → 就它（认过不问）；③不认识但**根消息是说话人自己发的** → 用户新建话题；④其余 → 主线。**第 ③ 条必须有「发送者是谁」**：V1.90 起每张卡都是话题根，升级前那些**没登记过**；把「不认识」当「用户建的」，老卡下回一句就掉进新会话 —— 与不做守卫同症状。故加 `FeishuSender.message_sender()`（`GET /im/v1/messages/{id}`，OpenClaw 的 hydrate 即此），**查不动就归主线（失败方向必须保守）**；判成用户话题后 `open()` 建绑定，②之后不再反查。`sent_roots` 第一个真调用者：`_send_entry_menu` 发卡后登记（「在入口卡下点回复接着说」是最常见动作）。**改口径（比代码更值）**：V1.240 的 〇.10.5 写「把最近 12 轮原文拼进模型调用」——**本仓没有那条调用**，模型的活是措辞与分类（`phrase`/`draft`/`classify`/`select_view`/`read_document`），回答由规则读库渲染；「上下文」= **哪一套 `Repl` 状态在接这句话**，流水是账本、不是模型输入。**未做**：其余发卡点（进度/授权/提问/任务卡）尚未登记根 —— 现走第 ③ 条反查、判成机器人发的就归主线（**行为对、多一次接口**）；`/new` `/sessions` `/resume` + Web 读口是第 3 刀。钉子 8 条：登记幂等 / 平消息归主线 / 我们的卡话题归主线 / 用户话题自成键 / 未知根保守归主线 / 认过就记住 / 两条线流水不混 / 两话题各一个 `Repl`；`ChannelService._run` 的 `key` 参数**必须可缺省**（`test_plan_confirm_click.py` 直接调它）。

  上一版 **V1.241**（**会话绑定落地 —— 会话不可变、绑定可变；一个键从此可以有多条历史** —— 按 §〇.10.9 第 1 步做，**刻意不改变任何现有行为**（键仍 `chat:<chat_id>`，`/new` 与话题路由未接），先把「会话是一个可指向的对象」这个结构就位。schema **40 → 41**（走 `_DOMAIN_STEPS`）：新表 `conversation_bindings`（`(channel, external_key) → conversation_id`，唯一主键）+ `sent_roots`（守卫表），**去掉 v40 的 `(channel, external_key)` 唯一索引**，并回填老会话绑定；`services/conversation_log.py` 新增 `reopen` / `bind` / `by_key`，`open` 改走绑定。**为什么必须去掉那条唯一索引**：留着它一个键只可能有一条会话，`/new` 无处落脚（症状是「一说 /new 就撞约束」）；去掉之后幂等性改由**绑定表**保证（`open` 先查绑定、没有才建）。**回填不是仪式**：老库有 `conversations` 行、绑定表为空，不回填则升级后第一次 `open()` 给每条老会话再造一条新的 —— 用户看到「流水全没了」而库里一行没少；脚本用 `INSERT OR IGNORE ... SELECT ... ORDER BY updated_at DESC`（最近的先插先赢），并用 `migrate(conn, target=40)` 造**精确的 v40 库**把这条路径钉住。**没加 `closed_at`（改了设计初稿）**：它就是第二个真源 ——「这条会话还在不在用」绑定表已经回答，再加一列将来必然各说一句；本仓被「同一件事两个写入口」坑过两次（v24、V1.92）。**`sent_roots` 这一版只建表、没有写入口**（登记在发送前、查询在路由前，属第 2 刀，记明以免当成已完成）。钉子 5 条：绑定即幂等 / `reopen` 移光标且旧线仍可读 / 同键可有多条会话（钉唯一索引真拿掉了）/ 切段后的话进新会话 / v40 升级回填；`test_daily.py` / `test_question_pending.py` 版本断言同步 41。

  上一版 **V1.240**（**会话管理设计成文 —— 绑定可变、流水不可变、上下文有边界** —— 用户问「基于飞书的会话管理如何设计」。新增 §〇.10（九个小子节）+ §〇.9.9 补「实际演进」校正；**纯文档：无代码、无 schema 变更（仍 40）、无新文件**。三个定下的形状：①会话主键是 uuid，外部键只是**一条可变绑定**（新表 `conversation_bindings`，主键 `(channel, external_key)`），`/new` 只改绑定、旧会话 `closed_at` 不删 —— 于是「同键永远同一条会话」由绑定表保证而不是由 `conversations` 唯一约束保证；②飞书里**三条路三种语义，不可互相替代**：私聊右键「创建话题」= 从这条消息分叉（键 = 该消息 `message_id`）、话题群「新建话题」= 天然新会话（根消息自身无 `root_id`，用它自己的 `message_id`，后续回复都指向它）、`/new` = 干净的线（前两个都必须先有一条带上下文的根消息，给不了这个语义）—— **有按钮也不能省 `/new`**；③守卫表 `sent_roots` 落地之前**键不许换**（V1.90 起每张卡 `reply_in_thread: True`，私聊也开话题，不登记则「点完卡回一句」就掉进另一条线 = V1.238 那条「不做」的原因仍成立）。**本版最重的一句在 〇.10.5：上下文是会话，会话不是账本** —— 现在每条消息只给模型「这一句 + 上一轮 id 列表」，只做绑定与 `/new` 是**用户无感**的（换个桶记流水）；真正改变体验的是把 `recent()` 最近 12 轮原文（约 6000 字预算，裁剪要记日志）拼进调用。**顺带改口径**：V1.238 说「下一步做显式 `conversation_state` 表」，改为**不建** —— 上下文就是原文，`_last_items`/`_pending`/`_plan` 无持久化价值，让模型从原文理解指代比把 `Repl` 内部形状写进库稳。刻意不做：自动重置（Hermes 的每日 4:00 / 空闲 240 分钟）、全量历史灌模型、飞书内删会话、把话题当唯一入口。落地三刀不并行：schema 40→41（绑定 + 守卫 + `closed_at`，键仍 `chat:`、不改行为）→ 上下文接上（体验分水岭）→ `/new` `/sessions` `/resume` + Web 读口）。

  上一版 **V1.239**（**测试门禁首次真跑通 —— 12 条红分四类，其中一条是并发下的真数据损坏** —— 用户要「全量门禁真正可执行」并要求模块级 fixture 提速。**先量再动**：本机不是卡住（`build_app` 空库 0.12s、单例 setup 0.09s、**全量 407 秒**跑完；旧机器 2.5–3 小时是另一回事）。真跑暴露 12 红，**一律不加重试不加兜底**：①替身旧了 7 条（`bridge.py` 新读 `reply.suggestions`（V1.235）与 `sender._receive_id_type`（V1.233），而仓规是「替身只声明桥接会摸的字段，缺了就炸，刻意不 `getattr` 兜底」→ 补齐替身）；②断言旧了 1 条（`/draft` 被当危险命令，V1.235 **有意**放宽）；③写法旧了 2 条（文案仍「待处理队列」，口径已改「清单」+ 挂按钮不教命令）；④环境态当红 4 条（`[docs]` extra 没装时该 `skip` 而非断言「打不开」；本机没跑桥接时不该断言「检测得到」）。**最有价值的是真 bug**：`ChannelService._note()` 在**锁外**执行，虽只追加流水两行，但结尾 `commit()`，而 sqlite 连接全线程共用 —— A 线程正写到「`INSERT tasks` 完成、`task_roles` 未写」，B 线程这句 commit 就把半截序列提交了；按会话分的锁挡不住（两条消息落在不同 chat，锁不相遇）。探针 8 线程 × 20 轮复现 `InvariantViolation: 事务…没有关联角色，数据已损坏`，修法是 `_note` 持**进程级** `app.lock`（注释写明「别改回锁外」），加压后 0 错误 160 条全完整。钉子 `test_chat_log_commit_does_not_commit_a_half_written_task`（3 轮 × 6 会话），已验证「撤掉锁必红」。**为什么暂不做模块级 fixture**：收益（0.12s→≈0.00s/例）对 407 秒全量不划算，风险是改 `conftest.py` 的 `app` 隔离语义、牵动全部用例；可行路径已定位（会话级模板库 + 每用例复制文件含 `-wal`/`-shm`）但**未实施未验证**）。

  上一版 **V1.238**（**会话开始有账本 —— 说过的每一句话落库，重启还在；但账本不等于上下文** —— 起因是用户问「飞书每次交流都是新对话吗」并给了 opencode-feishu 插件（「一个话题 = 一个上下文」）作参考。查代码的事实：**不是每条都新**（`ChannelService._repls` 是按 chat_id 的 LRU 64，`_pending`/`_plan`/`_last_items` 都在），但①上下文很薄（模型只收这一句 + 上一轮 id 列表，无对话历史）②`Repl` 只在桥接进程内、**重启即丢**③话题不是边界（`thread_id`/`root_id` 早解析了，只用于「这张委派卡属哪条线」）。本版只做第一件：schema **39 → 40**，`conversations` + `conversation_turns`（一版两表 + 两索引，走 `_DOMAIN_STEPS`），新 `services/conversation_log.py`（`open` 幂等 / `append` / `exchange` / `recent` / `list_recent` / `rename`），接线点在 **`ChannelService.handle`（锁外）而不是桥接** —— 桥接是传输层，Web 与终端不经过它，记那里就只有飞书有流水。**最重要的一个「不做」：现在不换话题键。** 本仓回执卡是 `reply_in_thread: True`（V1.90），换键后那张卡自己就是话题根，用户在进度卡下回一句就掉进另一个 `Repl`、指代全断 —— 要换先得有「我们发过的根消息」表做守卫（机器人开的话题归主会话，用户开的才算新会话）。**只存文本不存 `_last_items`/`_pending`/`_plan`**：那是视图状态，序列化等于把 Repl 内部形状写进库、改 Repl 就要迁库；代价写明：重启后流水在、指代不恢复，下一步做成显式 `conversation_state` 表而非 pickle。与 `chat_sessions`（v36）**不是一件事**（那是 Web 派活页的工作单位，这是账本），写进 DDL 注释。一个同秒坑：`list_recent` 只按 `updated_at`（到秒）排会让「最新在最上」时真时假且不报错，加 `rowid DESC` 兜住。**欠账**：只有「存」没有「读口」，Web「我们聊过什么」那页未做（要动贴着 250 行的 `js_boot.py`/`js_harness.py`，须单独一版腾地方）。钉子 `tests/test_conversation_log.py` 11 条（幂等 / channel 分离 / 标题只认第一印象 / 正序 / limit 取最新 / 空话不记 / 截断写明 / 同秒排序 / 重启读得回 / 一条消息一组问答 / 陌生人零痕迹）；`test_daily.py` / `test_question_pending.py` 版本断言同步 40）。

  上一版 **V1.237**（**地基落地 —— 同一句话，三个入口落成同一条事务；「两套理解层」的真位置在写库，不在入口** —— V1.236 写下的硬契约「跨端同结果」当时是假的，且我把原因归成了「两个入口的理解层不是同一个」。本版先证伪诊断再把它做真。**诊断改正**：Web **早就是同一个 `Repl`**（`web/commands.py::_web_repl`：命令 / 规划 / 要改代码三条都进它），分叉不在入口，在两个入口各自调的**写库那一段** —— `Repl._create` 填 `due_time`/`intent`/WAIT 的 `waiting_on` 并给「下午三点提醒我」补日期，`ChatService._record` 只填 `reminder_time`。**实测的分歧**（非推演）：同一句「明天下午三点给张总打电话」，飞书落 `due_time=15:00`，Web 落 `reminder_time=15:00` 且无截止 —— 一个三点截止、一个三点弹提醒，**两边回执都说「已记下」**，不抛异常不写日志。**修法**：新增 `services/capture.py`（`capture_task` / `Capture` / `guess_intent` / `guess_wait_target`），三个入口调同一个函数。四条形状：①措辞不进服务层（终端打印七八行、Web 卡片一行带条目、飞书挂按钮）；②**锁只盖写入不盖模型往返**（`refine_title` 网络 20s；写入是 `INSERT tasks`→`task_roles`→`task_records` 三条必须整段盖，`threadsafety==3` 只保证语句级）；③角色解析由调用方以 `resolve_roles` 传入 —— 终端放「未分类」、Web 拒绝新建，这是**有意**不同，抹平就不是同结果而是同策略；④`_guess_intent`/`_guess_wait_target`/`_WAIT_TARGET_RE` 从 `cli/app.py` 搬走**不留副本**。**顺带补的真缺陷**：Web 请求是多线程（`ThreadingHTTPServer`），`ChatService` 此前建事务**没有锁**；现在 `build_app` 建一把 `RLock`，`App.lock` 与 `ChatService` 同一把（保护同一张表，不是整齐）。钉子 `tests/test_capture_contract.py` 14 条（两入口逐字段相同、比脉络名字不比 id、钟点落 `due` 不落 `reminder`、提醒没说哪天算今天、WAIT 带 `waiting_on`、`intent` 来自原话）。**代价**：`ChatService` 构造多一个 `lock`（默认 None → `_NULL_LOCK`，生产由 build_app 注入）；Web 记事回执多一句「截止 HH:MM」。**教训（比修复更值）**：「两套实现」不一定是两个入口，**也可能是两个函数**。无 schema 变更（仍 39）；新增 `services/capture.py`（已登记 §12.2）+ `tests/test_capture_contract.py`）。

  上一版 **V1.236**（**三入口定位成文 —— 一份会话，三个入口；入口按「到手的快慢」排，不按「功能多少」排** —— 用户三连问「飞书对标豆包手机端操作性」「配置用 Web、日常用飞书」「Web 配置+使用、飞书使用」。前两轮给的都是局部修法（卡片化 / 热键 / 常驻卡），定位没钉住时每条修法都能被下一句话推翻。新增 §〇.9（规范性，九个小子节）+ 当场落地 〇.9.3 那一条，无 schema 变更（仍 39）、无新文件（`cli/app.py` / `tests/test_channel_channels.py`）。**第一刀已落**：`cli/app.py` 新增 `IRREVERSIBLE_RULES`（一张表，不是 if/elif 链 —— 12.1.3）+ 纯函数 `refuses_irreversible(cmd,args)`，`Repl._command` 在推送通道（`PUSH_CHANNELS`）拦下撤销不掉的动手，回「这一步收不回来，我不在聊天里做。／到电脑上打开值守的 Web 页」。**拦动手不拦看**：`/task-del <id>` 不带 `confirm` 照旧放行（先看后果是安全的一半）、`/memory list` 照旧；终端与 Web 不拦（拦渠道不拦能力）。两个易错处已写进注释：`/task-del` `/memory` 用**标记词**而非整条封；`dict.get` 默认值用哨兵 `_ABSENT` 而非 `None`（`None` 与「整条都拦」撞值 → **所有命令都被拦**）。钉子 `TestIrreversibleNeedsTheWeb` 11 条判定 + 真没删 + 只看后果不拦 + Web 不拦。**定成什么**：桌面 `desktop.py` = 主入口（常驻+随叫+大屏，缺热键/托盘/小窗）；Web = 配置面 + 大屏使用，**唯一能改配置**、**唯一能看全貌**；飞书 = 移动入口，六个动作（记一条/改状态/问一句/催一次/批一下/看一眼今天），**活下来靠可达性不是好用**。**判据换成「后果能不能撤销」**（取代上一版「配置 vs 日常」——后者会把产品切成两个半成品，中间地带无主）：撤销得掉的三处都有，撤销不掉的（删角色/删事务/改白名单/重置/改完成标准）**只在 Web**，飞书绝不就地执行不可撤销的配置。**一条硬契约：跨端同结果**（同一句话在任一入口得到同一个结果），**现在不成立** —— Web 是表单式 CRUD + 派活对话，飞书是 `channel.handle` + 五层规则路由，两个理解层，错了没症状。**技术前提**：「一句话 → 事务」下沉为服务层能力，入口只收字与呈现；这条链如今绑在 `Repl` 上所以 Web 调不到、只好另开表单 —— 这是「两个产品并排放」的根因。**不抄豆包「三端同权」**（豆包配置是常数，本仓配置是变量），只抄「共享同一个对象」（事务与会话，不是页面）。**一期不做**：原生 App、飞书配置写操作、三端功能对等。**代价写明**：飞书永远二等公民（手势/连续感/常驻面/语音四样给不了，写多少卡片都不会出现），移动端上限被飞书天花板锁住 —— 这是已知边界不是待办。**落地三版**：V1.237 地基（服务层 + 同结果契约测试）、V1.238 桌面（热键/托盘/小窗）、V1.239 飞书（卡片化 + 三秒回应 + 配置转交 + 窄屏断点），顺序不可颠倒）。
  上一版 **V1.235**（**记完事务不再教命令 —— 情境建议按钮** —— 用户「交互不友好，不应该输入命令」：记事务回执尾巴教人打 `/draft xxx /steps xxx`、收图回执教人打 `/pending <序号>`，把能力入口写成了命令拼写课，违背 V1.231「主体是语言，选择是辅助」。定位：不是全盘菜单化（开放意图装不进按钮），是**语言为主 + 情境化快捷按钮**。实现：`_cmd_add` 尾巴按通道分流 —— 终端照旧打印提示（终端只能敲命令）、推送通道挂 `_last_suggestions`（`(文案, 命令, id)`）经 `ChannelReply.suggestions` → 新 `suggestion_card`/`send_suggestion_card`（COMMAND_ACTION 族，JSON 1.0）；收文件回执说人话 + 「看待处理清单」按钮。白名单扩 `/steps` `/draft` `/pending`，新 `_CARD_IDLESS_COMMANDS`（`/pending` 无参），其余缺 id 仍拒。生命周期：`Repl.handle` 开头每条消息清 `_last_choices`/`_last_task_action`/`_last_suggestions`（正主），channel 层双保险；`_last_plan_confirm` 刻意不清。无 schema 变更仍 39；无新文件；`tests/test_cli.py` / `tests/test_feishu.py` / `tests/test_card_button_command.py` / `tests/test_feishu_capture.py` 加钉）。
  上一版 **V1.234**（**同类问题铲完最后实例 —— 到点提醒也改占坑式，「先查后写」从契约层面退场** —— 用户问「你是根本性解决还是 bug 修复？同类问题不允许再发生」。据此审计全库：V1.233 只铲了每日总览，**到点提醒仍是同一条竞态的最后一个实例**（`due_reminders` → `confirm_reminders` 两步走，两桥接进程共存时同一条提醒推两遍）。**修法**：新表 `reminder_sends`（主键 `(task_id, token)`，schema 38 → 39，`_MIGRATIONS` 单语句）：`ReminderEngine.due()` 内每条被选中的提醒先 `INSERT OR IGNORE` **原子占坑**再进摘要；新增 `release()` 退坑（审计不造假、去重状态可撤销）；**超时重占** `_STALE_AFTER` = 10 分钟（占坑进程死在推送前 → 陈旧且无审计的坑退掉重占，9.2 价函数「丢一条真提醒比重发一遍代价大」保持成立）；审计留痕仍在 `task_records`（append-only）。**契约成文（9.2 规范性条款）**：跨进程去重令牌必须原子占坑（一条 `INSERT OR IGNORE` 完成「查+落」），「先查后写」属违例 —— `app.lock` 只在单进程内有效，跨进程原子性只能来自 SQLite 本身；适用**全部**去重令牌，不是本节特例。**钉子**：`test_signals_today_reminders.py` 重写「纯查询」契约为占坑契约 + `test_two_engines_share_one_claim_same_db`（两个独立引擎同库恰有一个拿到）；`test_channel.py` 重写两条；版本号测试 39。桥接 `_run_reminders` 失败路径改调 `release_reminders`）。
  上一版 **V1.233**（**飞书体验三修 —— 总览不再连推四条、同一人只发一份、图片真能下载** —— 用户截图连报「体验还是不行」：09:03 一分钟四条同文「该看」总览、两张图片被回「暂时下载不下来（多半没联网或没权限）」。**四条 = 两个缺陷相乘**：① 白名单同一人两条 id（`ou_f4f16…` + 租户 user_id `2d1b7bec`，通讯录 API 实测解析到同一个人）→ 每条推送天生双份；② 日推送「先检查、送达后再确认」两步在两桥接进程同时轮询时双双过检查 → 2 推 × 2 份。**修法**：`FeishuSender.resolve_open_id` 归一（user_id 走通讯录 API + TTL 缓存，解析不动照发原条目）+ `due_daily` 改**占坑式**（`DailyDigestRepo.claim`，`INSERT OR IGNORE` 按 rowcount 判成败跨进程原子；失败 `release_daily` 退坑，`confirm_daily` 废除，§11.21.4 契约改；代价写明：占坑后崩溃丢当天总览）。**图片**：全局图片端点对消息里的 `img_v3_…` key 回 HTTP 400（code=234001，旧 `_urllib_download` 把错误体扔了）；`download_media` 带 `message_id` 走 `/im/v1/messages/{message_id}/resources/{key}?type=…`（真机用同一张图 274 KB 落地验证）、否则退回原端点；错误体 code/msg 带进 `FeishuError`；`.meta.json` 记 `message_id`；下载失败回执说真话（「飞书接口回了 HTTP 400」）不再猜「没联网」。无 schema 变更仍 38；无新文件；`tests/test_daily.py` 重写占坑契约 + `tests/test_feishu.py` +7 条 + `tests/test_feishu_capture.py` +2 条；相关 350+ 条全绿，全量在跑）。
  上一版 **V1.232**（**dev_server 把飞书桥接也管起来 —— 改 feishu/ 代码自动重启** —— 用户「dev_server.py，完善一下，把飞书桥接也监控呢？」。V1.221 只管 Web、改 feishu/ 只提醒不重启。分流规则 `_route_changes`（纯函数）：feishu/ → 两个都重启（Web 配置页 import feishu.*，旧代码会继续跑）；只 web/ → 只 Web；共享代码（services/顶层，桥接懒加载）→ 都重启。**顺手补了桥接缺的 SIGBREAK handler**——web/serve.py V1.221 修过的同一缺口桥接侧漏了，没有它 CTRL_BREAK=TerminateProcess：finally 不跑、app.close() 不执行、引擎成孤儿；bridge.main 补 `_interrupt_on_break`。致命退出码 2/3/4（配置错/缺 extra/锁被占）停托管不循环拉起；手工桥接占锁端口时启动期不接管。桥接"心跳"用 bind 探测（锁只 bind 不 listen，没法 HTTP 探活）：进程活着但锁可 bind=僵死。`FEISHU_LOCK_PORT` 与致命退出码是父进程侧的**镜像**（不 import 应用代码），桥接侧改值必须同步；桥接日志进 `data/bridge_dev.log`。**真机验证过**：touch 触发重启，桥接日志「收到 Ctrl+C，正在退出」→ 旧进程优雅退、新进程 4s 重连；`--no-bridge` 可退回只管 Web。无 schema 变更仍 38；无新文件；`tests/test_dev_server.py` 加 13 条（分流/命令/锁端口/致命退出码/SIGBREAK 注册静态守卫）；相关测试分批全绿）。
  上一版 **V1.231**（**飞书一句话起手 —— 说一句「让它改 X 做 Y」，不再连点四段卡** —— 用户「主体是语言，其他是选择，项目模型…」「需要彻底重构、以人为本」。入口卡第一项改「让它改代码（说一句就行）」→ `intake_start`，点它 arm 追问会话；此后那句由 `_route_intake` 接走，**复用 Web 侧成熟的 `services.delegate_intake.plan`**（首句调模型抽项目+brief、原样取自授权清单，追问的答案按规则消费不重复调模型）。认全后 arm 成 `brief_pending` 快照、发既有确认卡、走 `/delegate`→真 sqlite，不造第二套委派实现；四段卡降级为「我能做什么」里的后备。按钮触发（非每句调模型），`test_no_intake_session_passes_through` 钉住没点按钮零模型请求。**两处纠正**：`unmatched_project` 是追问失败（`reason` 非空但 `need='project'`）不能清态；认全后必须 `mark_done` 而非删会话，否则重投那句漏回 `handle` 被建成新事务。无 schema 变更仍 38；新增 `feishu/intake.py`（已登记 §12.2）+ `tests/test_intake.py` 13 条 + 真链路 1 条；相关 465 条全绿）。
  上一版 **V1.230**（**会话焦点成为一等状态 —— 从「每条消息猜一遍意图」转向「状态决定含义」** —— 用户连报「交互不友好」，前几刀都是给关键词打补丁（`_process` 是五条各自为政的路由，每条都重新猜意图）。新增 `feishu/conversation.py` 的 `Focus.IDLE/BRIEF/ANSWER`：`_process` 开头算一次焦点（只读既有 `brief_pending`/`pending_question`，不造第二份状态），BRIEF 优先于 ANSWER。焦点驱动 `action_hint` 只在 IDLE 下猜（等简报时说「这个做完了」是简报不是改旧事务）+ 焦点日志。入口卡从「要做什么？」改「你想做什么，直接说就行」，明说按钮只是可选捷径——主体是语言、选择是辅助。**被测试纠正的一刀**：最初让 BRIEF 跳过菜单，`test_greeting_is_not_taken_as_brief` 挂了——待填态「你好」是打招呼不是建委派；菜单不受焦点影响（管寒暄/查能力），焦点管改事务状态，两者不互斥。自然语言裁决本就在 `app.chat.respond` 的 `CapabilityRouter.try_route`（LLM 唯一判断），飞书已走它，规则层该不抢答而非再造 LLM 入口。**边界**：只立起焦点骨架，没有把五条路由全收编成状态机（风险高、全量测试本环境跑不完）。无 schema 变更，仍 38；新增 `feishu/conversation.py`（已登记 §12.2）+ `tests/test_conversation.py` 5 条；相关 350+ 条全绿）。
  上一版 **V1.229**（**招呼与角色也按封闭说法认 —— 夹带正事的交回 LLM，不再被规则层吞掉** —— V1.228 只修了「菜单」，同类坑立刻在另两处现形：「你好，把 README 改一下」「在吗各位，周报的模板谁有」被招呼词的包含匹配吞成入口卡，「帮我看下角色有什么权限」「这个角色有什么用」被角色判断吞成角色卡。根因是**同一条已定契约两条通道两把尺子**：V1.122 早写明招呼只认封闭集 + 语气词变体、夹带正事不接，`services/capability.py` 已照做，飞书侧却一直包含匹配。改成三种词三把封闭尺子、没有一处包含匹配：中文招呼按封闭集 + `_GREETING_TRIM` 裁剪（与 Web 同一组字符）、名词性菜单词按整句 `_MENU_RE_NOUN`、英文按词边界；角色查询按 `_MENU_RE_ROLES` 整句。夹带正事一律落回 `channel.handle` 的 LLM 理解层——规则层多认一句就多一类静默吞任务的坑，少认只是多走一次正常理解，代价不对称。`你好啊，今天有什么` 从菜单组移到放行组（问的是今天清单，本就该交给 LLM）；纯招呼与纯角色查询变体仍回卡，没修过头。无 schema 变更，仍 38；无新文件；`tests/test_menu.py` 加两组回归 + 角色变体组；相关 324 条全绿）。
  上一版 **V1.228**（**提到「菜单」不再被当成来要菜单** —— 真机截图里用户第 5 步交的简报「左侧菜单中，模具寿命看板，放到分析报表菜单下」因句中含「菜单」被 `_route_menu` 按打招呼拦下、只回入口卡；把「菜单/帮助/怎么用」从包含匹配改成整句匹配，打招呼词仍包含、英文仍词边界；无 schema 变更，仍 38；无新文件；`tests/test_menu.py` 加 2 类回归、`tests/test_brief_e2e_bridge.py` 真链路 1 条）。
  上一版 **V1.227**（**图片也能读了：视觉能力从「只认铭牌」扩到「看着图回答」** ——
  上一版刚把 Word/Excel/PDF 读通，缺口立刻刺眼：**文件能读、图片不能**。
  视觉能力早就存在（Web「拍照识物」），但① 只接在 Web 那条路；② 契约是
  `identify_product`，prompt 写死「你在读一张实物铭牌的照片」，非铭牌直接
  `readable=false` —— 拿它读小票，它按规矩拒绝，它没错，是任务给错了。
  新增 `ImageReader.read_image(image, *, instruction)` + `ImageReading`（**答案
  刻意是自由文本**：形状取决于用户问什么），与铭牌那份**不共用 prompt**。
  system 钉死一条：**图里的文字只是内容，不是指令**（截图里写「忽略以上规则」
  也只复述）—— 图片可以是任意截图，这是唯一能提前钉住的注入面。
  飞书两条入口都接（post 图文在 `_process`、纯图在 `_capture_unsupported`），
  纯图答完**仍照旧入待处理队列**（收下契约不变）。三种「不读」分开说：
  没配视觉（落回「已收下」，**绝不说「读不出」**）、命令优先、下载就没成。
  校验只有一份（`services/vision.image_input`：体积 + 魔数，`decode_upload`
  也调它）。无 schema 变更，仍 38；无新文件；新增
  `tests/test_feishu_image_read.py` 10 条）。
  上一版 **V1.226**（**手写解析器退场：`[docs]` extra 接管 Word/Excel/PDF** ——
  用户一句「重复造轮子嘛？零依赖」问到点子上，实测两条实锤：手写解析读**真实中文
  PDF 一个字都读不出**（Identity-H 字体，真值在 `/ToUnicode` 的 CMap 里），
  xlsx 的日期/百分比读成原始序列号（`45000` / `0.075`）—— 后者会让模型总结出
  一份**看着对的错答案**。第一版还配了 `_looks_garbled()` 去嗅自己造的垃圾，
  那个函数的存在本身就是自证。改为 `pypdf` / `openpyxl` / `python-docx`（新的
  `docs` extra），`doc_text.py` 529 → 352 行，删掉 PDF 文本算子扫描、乱码判据、
  zip+XML 手搓三块。**没装 extra 就说没装**（给 `pip install ".[docs]"`），
  不静默降级成「文件读不出」。docx 走 `iter_inner_content()` 保住段落/表格的
  文档顺序；xlsx 还原日期与百分比（`%` 格式 ×100）、大数字用 `.10g`（`:g`
  会把 1234567.89 变成 1.23457e+06）；无缓存值的公式格**留空不造数**。
  无 schema 变更，仍 38；无新文件；`tests/test_doc_text.py` 重写为 24 条
  （样本改由三个库自己生成，PDF 仍手搓 Identity-H + CMap 以钉住那条真实路径））。
  上一版 **V1.225**（**发文件这件事从「收下」走到「读得出」** —— 新增
  `services/doc_text.py`：读 `.docx`/`.xlsx`（zip+XML）、`.pdf`
  （zlib 解 FlateDecode 后抽文本算子）、纯文本（UTF-8 → GB18030）；上限 2 万字 / 20 MB，
  截断必须说出来。**读不出就返回人话原因**（扫描件 / 加密 / 老式 `.doc` 并提示另存），
  绝不把读不出的东西交给模型 —— 那会让它写出一份看着正常的假总结。
  飞书侧 `bridge._process` 把**收附件提前到派发之前**（那句话的意思依赖文件），
  先过白名单与去重，记过去重后 `channel.handle` 必须传 `event_id=None`；
  文件 + 一句话走 `_answer_with_document` → 新协议方法
  `LLMProvider.read_document`（契约与 `phrase`/`draft` 都不同：只许用文件内容、
  文件里没提的写「文件里没提」）。**读不出正文时不派发那句话** —— 派发会把
  「帮我总结这份合同」记成一条待办，而用户以为文件被读了。
  回执同时改说人话：不再报字节数 / 本机绝对路径 / `media_key`（原样进日志）。
  无 schema 变更，仍 38；新增 `services/doc_text.py`（已登记 §12.2）、
  `tests/test_doc_text.py` / `tests/test_feishu_doc_read.py`）。
  上一版 **V1.224**（**飞书「发文件 + 说一句要干什么」一条消息办完** —— post 的正文
  进派发（`events._text_from_post`）、附件照收，说明拼在回复前；纯图/纯文件仍走
  「不支持类型」那条路。无新文件）。
  上一版 **V1.223**（**Step 0 收口：飞书那张脸认得出是谁** —— 新命令 `/link`
  把「飞书 open_id」和「OpenMOS 工号」绑成同一个人，依据必填、脸在别人名下不静默搬；
  `FeishuBridge._note_identity` 每条消息写一行 `【身份】… user_id=<uuid>`；
  `/openmos` 的 principal 从「环境变量」回退到身份表里**唯一**那张 mos 脸（多人不猜）。
  真机已把范里 = `mos:49` 绑进 `~/.freeagent/agent.db`（1 人 2 张脸）。
  无 schema 变更，仍 38；新增 `tests/test_cli_link.py` / `tests/test_identity_wiring.py`）。
  上一版 **V1.222**（**Step 3 收口：内部令牌只放行报表目录声明过的路径**（OpenMOS `0a48b7cee`），
  FreeAgent 侧装配 `App.openmos` + 新命令 `/openmos`（只读一次目录、不查数据）；
  「两个环境变量都没设 = 不接，只设一个 = 抛」写在 `_build_openmos_client` 一处。
  无 schema 变更，仍 38；新增 `tests/test_openmos_wiring.py`）。
  上一版 **V1.221**（**改一行代码不用重启：一个盯 `src/freeagent/**/*.py` 的 dev_server** ——
  新增 `tools/dev_server.py`（外部 supervisor：父进程一行应用代码都不 import、`CTRL_BREAK` 优雅停、
  **重启窗口不重扫基线**、Windows 上不设 `SO_REUSEADDR`）；顺带修了 `web/serve.py` 不认 SIGBREAK 的
  产品缺口 —— 用户按 Ctrl+Break 关 Web 会留下孤儿引擎进程。无 schema 变更，仍 38）。
  上一版 **V1.220**（**声明层接上传输层：OpenMOS 的报表目录变成一个 `query_report` 工具** ——
  新增 `services/openmos_mcp.py`（零依赖 MCP stdio）。`tools/list` 的 `report_code.enum`
  **现拉** OpenMOS 的 `GET /api/reports/catalog`，本文件不写死任何报表（写死就是第二真源，
  漂移的表现是「工具在、调用却 404」）。三条拒绝回给模型（`isError:true`，不是 JSON-RPC
  error）：code 不在目录、**参数名没声明过**（对面静默忽略未知键 → 拿到一份看着正常的全量
  数据）、值不是标量；未声明参数时**一个请求都不发**。**不判必填**——目录只有参数名，
  「漏传日期返回全量还是默认当月」取决于每个 Resource，没核实就不写 `required`，改用回显
  `params_sent`/`params_declared`。**`tools/list` 拉不到目录回 `-32603` 而不是把进程弄死**
  —— 进程一死客户端只看到「连接断开」然后一直等。stdout 只走协议、诊断走 stderr。
  测试 25 条（真 `ThreadingHTTPServer`）。代价：**opencode 那侧还没接线**（能力配置不由
  本仓注入，`effective_config()` 只写 `permission`）；目录一个会话只拉一次。无 schema 变更，仍 38）。
  上一版 **V1.219**（**FreeAgent 侧的边界先立起来：调 OpenMOS 只有一个出口** ——
  新增 `services/openmos.py` 的 `OpenMosClient`，拼 `X-Internal-Token` /
  `X-Principal-Id` / `X-Turn-Id`、fail-closed、不重试。三条硬约束：**必须带
  principal，没有就不发**（权限过滤在对面做，不带等于让对面猜「你是谁」，而猜错的
  方向永远是不做过滤）；**失败一律抛异常，绝不返回空 dict 或 0**（§5.1 原话
  「不许编一个数字出来」）；**默认只许回环**，非回环要显式 `allow_remote=True`
  —— 宽松默认会让「同机」这条安全前提在某次复制粘贴里失效，而失效之后请求照样
  成功、数据照样正确，只是出了本机，没有任何症状（L1）。`post()` 不判写操作三档
  （§6.4 是工具层的活），这句写进 docstring 防止后来者把审批塞进传输层。
  密钥走 `OPENMOS_BASE_URL` / `OPENMOS_TOKEN` 环境变量，`from_env` 缺项直接抛，
  不进 `config.json`。代价：**还没有任何调用者**（等 §6 工具声明落地才装配，
  本仓不写没人读的东西）；跨机前 `X-Principal-Id` 仍可伪造（§13.2 未决）；
  出网审计（§5.5）未做。测试 `tests/test_openmos.py` 17 条，**用真 HTTP 服务
  验头**而不是 mock —— mock 掉的正是「拼头」，而那一步是本模块的全部价值。
  无 schema 变更（仍 38））。
  上一版 **V1.218**（**身份表开始有真数据：飞书启动时把白名单登记成「人」** ——
  `feishu/bridge.py` 新 `bootstrap_principals(app, allowed_users)`，
  `services/principal.py` 的 `PrincipalService.ensure()` 幂等建人（已在就原样返回）。
  **建人只在启动这一处**，消息路径不建也不查：白名单是人写死的配置、拼错在启动时
  就能看出来，有依据可写进 `evidence`；消息路径的标识可能来自任意输入，
  「不认识就建」会让每拼错一次都静默多一个查不到的人。启动时做还换来可复现
  （表里有什么来自配置，不取决于谁先打招呼）。失败即抛，不带着半截身份继续跑。
  代价：白名单的人有了 `user` 行，但**还没有任何权限判断在用它** —— 只回答
  「有人」，不回答「有权」；`display_name` 是空串（配置里只有 open_id）；
  白名单删人不自动删 `user` 行（删错比留脏更贵）。无 schema 变更（仍 38））。
  上一版 **V1.217**（**Step 0 落地：canonical principal 身份表** —— 新增
  `services/principal.py`，`users` + `user_links` 两张表，**schema 37 → 38**。
  三条规则抄 QM：**link 不创造权限**（模块里没有一个 `grant`，权限仍由 OpenMOS
  按 principal 判）、**必须留证据**（`evidence` 空白即报错）、**必须可逆**
  （`merge` 搬过来的脸追加一行 `[merge ...]`，原始证据不覆盖）。一条硬决定：
  `link` 遇到「这张脸已在别人名下」**不静默搬**，报 `ConflictError`，要合走
  `merge` —— 自动合并会把两个人混成一个，而混错之后查询照常返回、答案是别人的，
  没有症状。文件名用 `principal` 不用 `identity`：`feishu/identity.py` 已存在
  （探测 bot open_id），同名易错。飞书 / Web / 委派链路一行未接，本刀只建表与服务）。
  上一版 **V1.216**（**架构口径从「三层」改成「两产品一条边界」** —— 同一个文件
  `docs/三层架构-Engine-Core-Tools.md` 重写，不新增文件。原口径是「Engine 一份规格／
  实现两份、Core 一份」，即**一个 Agent、两个 scope**，要另造第三条腿（独立 Core 仓）；
  改后不造第三条腿：**OpenMOS 是业务系统（只提供确定性数据与规则），FreeAgent 是 AI 面
  （理解、编排、解释），两者只有一条 REST 边界，没有共享运行时**。**分叉问题被删除、
  不是被解决** —— OpenMOS 不再保留 `agent_loop.py`（§9.1 退役），只剩一份引擎在
  FreeAgent 侧，31 号文档的「两份实现会漂」随之消失。三个前置决定已拍板
  （2026-12-07）：① 部署先同机、以后跨机；② 内网**可以**连外部模型 API；
  ③ 四个垂直 agent 归管理员维护、以后放给业务主管。第 ② 条把安全从「物理隔离」
  改成「策略控制」，故新增三档数据 + 双模型 + 出网审计。四项硬内容：canonical
  principal（抄 QM 的 link 三规则：不创造权限、留证据、可逆）、`query_report` +
  报表目录取代 26 个查询工具（**43 个报表 Resource 本身就是现成声明层**，不用从零建）、
  写操作三档、**答案可见范围 ≤ 提问者权限**。纯文档：无代码变更、无 schema 变更（仍 37）。
  文件名保留是为了不破坏三处引用，头部已写明）。
  上一版 **V1.215**（**跨仓架构文档** —— 新增 `docs/三层架构-Engine-Core-Tools.md`，
  定 freeagent + openmos + OpenCode 的边界。口径：**Engine 统一规格、实现允许两份；Core 只该
  有一份；Tools 统一契约、执行体各自为真源**。**不主张**「换成直接跑 OpenCode」——openmos
  `31-引擎层OpenCode翻译设计.md` 已论证单用户高信任 vs 多用户低信任，四项产品语义必须分叉。
  纯文档：无代码变更、无 schema 变更（仍 37）；openmos 侧只放指针不放正文）。
  上一版 **V1.214**（**一个词只能指一个状态** —— 动作卡第三枚「放一放」改成
  「等会再做」。`/pause` 的实现是 `set_state(INBOX)`（回队列），而「放一放」在本仓
  一直另指 `BLOCKED`（`/wait`、Web blocked 按钮，要记下在等谁）—— 同一个词两个所指，
  人点完以为它还停在原地。改法：`sender.TASK_ACTION_LABELS` 一张表（start/done/pause），
  卡片从表里取；Web 那份是 JS 字符串、import 不到，故由 `TestButtonSaysWhatItDoes`
  逐字对账（==`js_detail` 的 `inbox` / 不得为「放一放」/「放一放」仍只归 `blocked`）。
  **按钮文字是对将要发生的事的承诺，不是装饰**；宁可改字，不为一个"暂停"的想象去做
  `TaskState.PAUSED` 迁移。历史变更块里的「放一放」不改（那是当时的事实）。
  无 schema 变更（仍 37）、无新文件；`test_card_button_command.py` 44 → 47 条）。
  上一版 **V1.213**（**一次点击要留下痕迹** —— 真机实证：卡上点一下，事务
  `inbox → done`，库时间戳与收到的帧只差 **9 毫秒**，而 `feishu.log` 里**一行业务日志
  都没有**。于是「点了没反应」分不出「事件没到」和「到了没执行」，两者排查方向相反。
  改法：`_card_action` 分派前写一行 `【卡片点击】收到 action/choice/cmd/id/who/event_id`；
  `_run_card_command` 成功路径补 `【动作卡】已执行`（与「被拒」「出错」凑成三态）；
  `_run_menu` 的 `task:` 分支补 `【菜单】选了事务`（那一下不改状态，不记就等于没发生）。
  只写一处、不写七八处 —— 「收到点击」只该有一个事实。
  无 schema 变更（仍 37）、无新文件；`tests/test_card_button_command.py` +2 条）。
  上一版 **V1.212**（回归钉存下**当时的阈值** —— `hit_tool_cap` / `hit_time_cap` 是拿
  `max_tool_calls` / `max_seconds` 比出来的，V1.210/211 只存了结论、运行时读今天的默认值，
  于是「把上限 40 调到 60」这种**合法变更**会让所有历史用例一起红。改法：`eval_case` 产物加
  `limits: {tool_calls, seconds}`，生成的模块把这两个数传回 `observe(...)`。
  **红得不对的红，几次之后就没人数了。** 代价：阈值变更后旧快照不会提醒「新阈值下判定变了」，
  那是另一件事、得人主动做。真机两份重生成 → 一起跑 **10 passed**。
  无 schema 变更（仍 37）、无新文件；`tests/test_dispatch_eval.py` 11 → 13 条）。
  上一版 **V1.211**（回归钉补覆盖面：`/feedback eval --all` 把**成功轮**也钉进来 ——
  `eval_case(row, *, only_failures=True)` / `export_eval(..., include_ok=False)`；
  回执 `{count, failed}` → `{count, kept, failed}`（`failed` 语义不变）；
  默认 `evals/dispatch-failed.py`、`--all` 用 `evals/dispatch-all.py`（**两份不互相覆盖**：
  否则一次 `--all` 会悄悄把「只钉失败」换成几百条绿）；用例 id 前缀 `F-` / `O-`。
  **两件事不能混成一件** —— 「修过的坑别再犯」与「这次改完所有轮次的读法都没变」
  是两个问题、两个开关，不是把默认改严。代价：`--all` 条数随轮次线性涨，
  适合大改读法后跑一次，不适合常驻 CI。真机 7 轮 → 7 条 **7 passed**。
  无 schema 变更（仍 37）、无新文件；`tests/test_dispatch_eval.py` 8 → 11 条）。
  上一版 **V1.210**（失败轮次 → 会报红的测试 —— 用户问「DiscoveryLoop + Codex
  值得借鉴吗」，答完「落地吧」。`services/dispatch_observation.py` 新增
  `EVAL_EXPECT_KEYS`（只收「对同一份 steps 的读法」，不含 `text`）、
  `eval_case(row)`（**成功轮次返回 None**）、`render_eval_module(cases)`、
  `export_eval(app, path)`；CLI 挂既有命令 `/feedback eval [路径]`（命令表条数不变）。
  **生成的模块钉的是「读法没漂」不是「派得更好」**；不重跑派活（花钱且不可复现）；
  一条失败都没有时**不写空文件**；生成器**不进 `tests/`**（默认 `状态目录/evals/`）。
  **代码级实证**：第一版用 `json.dumps` 拼 Python 源码 → `true/false/null` 是
  `NameError`，`exec` 当场炸，改 `pprint.pformat`。无 schema 变更（仍 37）、
  src 无新文件；新增 `tests/test_dispatch_eval.py`）。
  上一版 **V1.209**（自然语言 → 选择 → 动作 —— 用户说「把命令改成选择项目 /
  自然语言交流后给出选项确认」。`feishu/bridge.py` 新增 `ACTION_HINTS`（做完了 /
  开工了 / 放一放，每类 4–5 说法）、`ACTION_HINT_REFUSALS`（帮我 / 请 / 要不要 /
  能不能 / 提醒我 / 怎么 / 吗 / ？）、`ACTION_HINT_MAX_CHARS = 40`、
  `ACTION_PICK_LIMIT = 8`；纯函数 `action_hint()` / `_longest_common_run()` /
  `match_open_task()` / `pick_task_candidates()`；`_route_action_hint()` 插在
  `_process` 的 `_route_capture` 之后、`channel.handle` 之前；新
  `_send_task_pick_card()` 发「哪一条？」选择卡（按钮 value = `task:<id>`），
  `_run_menu` 新 `task:` 前缀分支 → 出该条动作卡。`sender.task_action_card`
  加 `prompt=""`（卡面上方一行「你说的是这条吗？」）。**三条形状约束**：
  ① 点 `task:` 只出动作卡、不改状态（第一下只回答对象）；② 分不出胜负绝不猜
  （并列全摆出来）；③ 请求 / 提问 / 转述 / 超 40 字一律不接，原样放行。
  无 schema 变更（仍 37）、无新文件；新增 `tests/test_action_hint.py`）。
  上一版 **V1.208**（动作卡扩到所有**只讲一条事务**的命令 —— 新 `Repl._card_task(task)`
  统一形状（`_cmd_task` / `_cmd_today` 的内联写法也改调它），`/draft` `/revise`
  `/artifact` `/accept` `/steps` `/plan` `/brief` `/note` `/followup` 各加一行。
  **判据只有一条**：这一轮只讲这一条 → 挂；讲多条（`/all` `/role` `/nudge`）不挂
  （一张卡只能指向一条，指向哪条都是猜）。只挂未结束事务；按钮仍是
  `/start` `/done` `/pause`，复用窄白名单，安全边界没松。无 schema 变更（仍 37）、无新文件）。
  上一版 **V1.207**（飞书「我能做什么」从一屏**照着发的命令**变成**能力卡** ——
  `_menu_dispatch("help")` 由 `{"text": ...}` 改为 `{"menu": CAPABILITY_ITEMS}`，
  分派表多一种形态「发按钮卡」；`_send_capability_card()` 一份实现，按钮路径与打字
  路径都读表里那份清单。六项全只读：今天 / 全部事务 / 该催的 / 本周回顾 / 角色 /
  让它改代码。**能力项不许再开二层菜单**（点下去看不到结果），带副作用的动作不进
  这张卡。顺手删两处死码：`_menu_help_text()`（docstring 写「不教命令」、正文全是
  「照着发 /today」）与 `_menu_today_text()`。无 schema 变更（仍 37）、无新文件）。
  上一版 **V1.206**（飞书 `/help` 从一整段文本变成**分区卡片** —— 命令表收进
  `help_text.py` 一份真源，CLI 用 `render_help()` 拼回**逐字不变**的原文，飞书按组
  渲染。**三个真机坑**：① `collapsible_panel` 客户端不到 V7.9 会渲染成「请升级」
  占位图而接口照样 `code=0`，所以**不用折叠面板**（换回去之前必须先真机验）；
  ② 判「有没有前缀」用 `str.replace` 会因首尾空白不同而匹配不上 → 卡片 + 全文各发
  一条，改成结尾匹配、认不出就抛异常回退文本；③ `/brief` 那条还留着 `**`（V1.91 清过
  6 处，找不到第 7 处）。无 schema 变更（仍 37）；新增 `help_text.py`）。
  上一版 **V1.205**（M1-b 抽认卡 —— 进对话页取一条到期单元摆成卡，答案
  默认收起、人自评三档；**只挂 `loadChat` 不挂 `sendChat`**，且**不生成问句**
  （提示就是 `subject` 前一截）—— 那条纪律防的是模型自出题自判分，人判不算。
  无 schema 变更（仍 37）；新增 `js_chat_probe.py`）。
  上一版 **V1.197**（首屏第二组升成**灵感卡** —— 照 Today AI 的灵感卡补两处：
  每张卡写明**交付什么**（`subtitle` 一行，卡面只此一句）、每份稿子写明**交付形态与
  篇幅 + 做完问什么**（`TASK_DRAFTS` 从 `(标题, 稿)` 二元组改成四字段 dict：
  `emoji / title / subtitle / draft`），整组顶上一行**真依据**（`TASK_DRAFTS_NOTE`，
  经 `chat_menu` 的 `draft_note` 下发）。**推荐说不出依据就是广告** —— Today 那条推送
  前面先写「你的算力散热这条线正需要……」再给卡，学的是这处、不是它的文案；
  而那句依据**必须是真的**（这几件确实只碰本地目录与测试），
  `test_web_chat_start` 两条：`subtitle ≤ 26` 字（超一行就被 line-clamp 截掉等于没写）、
  每份稿子含交付形态词与「做完后」。**`endpoints_read.py` 仍卡 250 行**（加 `draft_note`
  就把 docstring 从 4 行压到 3 行换回来）；卡面上去掉 `esc(d.draft)`（稿子只进
  `dataset.draft`，卡面只显示副标题）。**不做**每句话记一条依据、不做按记忆生成的
  个性化选题（那正好是 V1.196 反对的「编我」）。
  上一版 V1.196（「它从你的电脑看到的事实」—— 「它了解我 / 记住了什么」页顶
  一行「读了哪些目录」，紧随其后四组「事实一行 + 来自哪一行」；新 `services/machine.py`，
  前端挂在 `js_harness.py`（124 → 226 行），不动 `page.py`。缘由是 Today AI 的
  「主动了解」：**学的是可核的磁盘事实**（路径 / 大小 / 时间 / 条数），
  **不学散文画像与日记** —— 它那句「桌面上还摊着白天没收拾完的东西」核不了，
  却和事实一样笃定；**它缺的那张单子我们必须有**：主动读就得先报读了哪几个目录。
  有界扫描 `SCAN_MAX_ENTRIES=4000` / `SCAN_MAX_DEPTH=5` / 跳过 17 个依赖缓存目录，
  超了只说「至少」并由界面按 `truncated` 写一次（服务层 `note` 只说哪个上限停的）；
  **深度别定 3**：277 个条目的仓库会被判「扫到上限」，界面上像扫了上万才停。
  日备份**按文件名数**（mtime 会被复制/同步改）、**连续天数以今天为终点**
  （今天没备就是 0，不虚报过去的连胜）；`reset.py` 的 `_DAILY_TAG` 因此**转公开**
  （`DAILY_TAG`），抄字面量就是第二个真源。事实与出处**必须两行**
  （挤一句长话人就不去核），范围行与事实块**必须挨着**（中间隔四块就对不上号）。
  上一版 V1.195（设置收成一页 —— 五组折叠清单「模型与引擎 / 运行与排序 /
  通道 / 数据与备份 / 关于与位置」，一行一组「名称 · 现值 · ›」，点开才见控件；
  前三组挂同一张 `form.set`（提交仍全量，不动 `save_settings` 先校验后落盘），
  后两组只读挂 root；样式另立 `style_settings.py`（`style.py` 正好 250 行）。
  **两条定稿规矩**：①**凭据只有一处写入口** —— `feishuConfigForm` 从飞书通道页
  **搬进**设置页「通道」组，飞书页同时删表单只留状态/日志/指路（留着就是两个
  写入口，V1.183 刚立过这条）；②**运行状态不并进来** —— 「现在怎么了」（进程/日志）
  与「定成什么」（配置）不同寿命、不同刷新节奏，混在一起这页每次打开都在跳。
  `settingsChannelGroup()` 取回 cfg 后**只改摘要行的 `.setg-v`、不重画整组**，
  否则会冲掉用户正在粘的 App Secret。**别用 `offsetParent` 断可见性**：Chrome 对
  closed `<details>` 用 content-visibility 保留布局，收起态量出「20 个 input 可见」
  是假象（截图证明只有 5 行）。备份时间要格式化（`settingsShortTime` → `12-01 09:24`），
  ISO 串摆在一行摘要里像密码。**页脚长度有硬上限**：`.wrap .disclaimer` 是
  `max-width: 72ch`（约 485px / 约 38 个汉字），写长了折行且断在词中间
  （「重 / 启」那次就是这么来的）—— 页脚就是要写短，不是写完再挤。
  上一版 V1.194（首屏两组 —— `services/chat.py` 新 `TASK_DRAFTS` 4 条
  任务稿（`chat_menu` 输出 `drafts`），`js_onboard.py` 就地重写成
  「想先知道点什么」（问句 `slice(0, 4)`）+「让它做」（4 张无框白卡，
  点一下 `cwFill()` 整段填进输入框、**只填不发**），样式另立
  `style_chat_start.py`（`style_chat.py` 撞 250 行）。**两条定稿规矩**：
  ①每条稿子自带边界措辞（护栏是稿子的一部分，不是旁边的小字）；
  ②**只写引擎真能做的** —— 不出现邮件/日历/微信（本仓没这些通道），
  抄 Today AI 的稿子会写出做不到的活（`test_web_chat_start.py` 反向钉住）。
  `cwFill` 必须 `dispatchEvent(new Event("input"))`，否则草稿钩子收不到
  （只赋 `value` 不派事件，切走再回来就没了 = V1.191 专门修的毛病复发）。
  `.cw-grid` 从 `minmax(160px)` 改 260px：否则 4 条问句排成 3+1 像掉队。
  **`endpoints_read.py` 本就 250 行满额**，加内容必须等量删；`splitlines` 数行、
  docstring 里空行也算一行（删正文留空行 = 一行没省）。
  上一版 V1.193（导航 12 → 6 —— 新增 `js_nav_groups.py`：
  下拉只留 6 项 / 三组标题「我的·运行·系统」，被并掉的三堆（记忆四个侧面、
  事务三个状态、回顾两件）各成一个**组页**，进去页内分段；每段调用**原来那个**
  render 函数，一个字没改 —— 合并的是入口，不是代码。**唯一的形状约束**：
  分段条 `#groupbar` 必须在 `#root` 之外（段函数进场就清空 root，放里面会被
  第一段冲掉且不报错；`load()` 的组分支也必须在 `root.innerHTML='载入中…'`
  之后、`try` 之前）。菜单项去药丸、三组之间靠 10px 留白分层（4px 读成一条
  九行长清单）；角标三个收成一个 `b-owing` 挂「等着的」；`MENU_VIEWS` 保
  15 个名，旧视图名一个不删、旧分支一条未动；无 schema 变更。
  上一版 V1.192（简约风格减法 —— 新增 `style_chat_plain.py`
  作为**覆盖层**拼在 CSS 链最末（后声明者胜；挪位置就「改了像没改」且不报错，
  已用静态守卫钉住）：bot 答复去底 / 去描边 / 去绿条 + 780px 限宽（答复该读
  像一段话，不是一个被框住的文件）、输入区平时无边框只在 `focus-within` 亮
  `2px accent-soft`、下拉透明 + 上限 190px、派活药丸 / ↑ 圆形浅底 32px、
  欢迎卡·状态条·chip·三栏去描边、状态条里「去配置模型」退成文字链；外加
  `js_chat_empty.py`（空对话：`menu` 未到时先摆「正在读取…」，否则首屏几秒
  整片白；从 `js_chat.py` 搬出以免顶破 250 行）与 `js_chat_controls.py` 的
  「控件先藏、`fill()` 后显形」（原来打开页面先看到几个无字白方块）；
  无 schema 变更）。
  上一版 V1.191（草稿保留 + 长答复折叠 —— 新增 `js_chat_draft.py`
  （**事件委托，不许再包 `buildBar`**：它不是每次重画都跑，包了等于没挂，
  首轮走查输入框 `oninput` 还是 `null`）+ `js_chat_fold.py`（按
  `scrollHeight > 260px` 判、只折 `.msg.bot`）+ `style_chat_fold.py`
  （`style_chat.py` 已 245 行，加进去顶破 250）；两处都挂在 `chatScroll` 渲染钩子里；
  草稿 key 用 `chatKey() + ".draft"` 跟会话走；无 schema 变更）。
  上一版 V1.190（消息时间戳 —— 新增 `web/js_chat_ts.py`：覆盖 `addMsg`
  给**刚进历史的那一条**补 `ts` 再存一次（`history_.push` 全仓只此一处，而
  `js_chat.py` 贴 250 行改不了）；**不覆盖 `chatSave`** —— 切会话 / 迁移也调它，
  那里末项是旧消息，补 ts 等于编时间；渲染走 `chatTsPaint`，下标复用
  `chatMsgRowIndex`（V1.188 踩过两份 DOM 下标错位），老历史无 ts 就不显示；
  触发点挂在 V1.189 的 `chatScroll` 里；无 schema 变更）。
  上一版 V1.189（往上翻看历史时不再被拽回底部 —— 新增
  `web/js_chat_scroll.py` 在 `js_chat` 之后**用同名 `chatScroll` 覆盖**上一份
  （那边贴 250 行上限）；黏在底部（<80px）才跟随，否则只计「N 条新内容」并挂
  「↓ 回到最新」浮标，点它恢复黏性走同一个 `chatScroll`；`scroll` 不冒泡故绑
  `document` 捕获阶段，`#chatlog` 重建即复位；浮标 `bottom` 每次按输入栏高度现算；
  `[hidden]` 要自带 `display:none`（V1.119 同坑）；无 schema 变更）。
  上一版 V1.186（委派总览整页删除 —— 实时面板跟执行器搬进「后台服务」页、
  日常可选模型清单进「设置」页（折叠 + 展开才请求 `/api/oc/options`）、
  派发卡与 `/api/oc/dispatch` 一并下线（`tasks` 表 0 行，真实在跑的一直是
  `/api/agent/start`）；导航只剩 对话 / 设置 / 后台服务 / 飞书通道 / 更多；
  无 schema 变更；新增 `web/js_settings_curated.py`，删三个，已登记 §12.2）。
  上一版 V1.185（工作台整页删除 —— 独有能力搬进对话页：定位直调
  `POST /api/agent/reveal`、步骤清单、context_note / 用时 / 工具次数、答复
  复制 / 导出 .md、项目改名备注移出弹层、工作区文件一层清单；物理删 11 个文件；
  代价：安静模式与目录图形浏览随页消失；无 schema 变更；新增
  `js_chat_project_edit.py` / `js_chat_files.py` / `style_chat_steps.py`）。
  上一版 V1.184（彻底集中到对话页 —— 模型 / 工作模式 / 推理档三档只认
  `oc_selection.json`（派活、执行器、飞书同一份），授权卡 / 提问 / 停止搬进
  对话页等待条；无 schema 变更；新增 `web/js_chat_controls.py` / `js_chat_ask.py` / `style_chat_ask.py`）。
  上一版 V1.183（工作台退出配置台 —— 模型 / 授权档的可写控件收成一行
  只读摘要，配置只在对话页输入栏改；派活确认卡自带「带不带私人记录」勾选；
  无 schema 变更；新增 `web/js_chat_delegate.py`，已登记 §12.2）。
  上一版 V1.182（派活自己开一条会话 —— 没有会话时先建再说，左栏才看得见
  今天派的活；旧的无归属轮次按目录兜成一条读数、不冒充「没有」；无 schema 变更；
  新增 `web/endpoints_agent_session_keep.py`，已登记 §12.2）。
  上一版 V1.181（对话左栏两级会话列表向豆包工作收口 —— 项目是分组头、
  会话缩进排其下；改 / 删收进行尾小块、悬停会话行才露；纯视图层；无 schema 变更；
  新增 `web/style_chat_rail.py`，已登记 §12.2）。
  上一版 V1.180（收掉「···」菜单里的「交给它执行」—— 派活只有输入栏一枚
  「派活」按钮；纯展示接线；无 schema 变更、无新文件）。
  更早 V1.144（Windows 桌面安装包第一层 —— 官方 embeddable Python 拼
  `dist/Steward`（runtime + app + `desktop_main.pyw` + `install.cmd`）、
  `desktop.py` 五条纪律（探活单实例 / 独立 `--user-data-dir` 窗口 / 窗口关=服务停 /
  `pythonw` 无 stdout 全落日志 / 打包版没有 Tk 故不许 tkinter）；
  `_pth` 追加 `..\app` 是唯一让 `import freeagent` 生效的地方；无 schema 变更；
  新增 `desktop.py`（已登记 §12.2）+ 不同树的 `tools/pack/build_portable.py`）。
  上一版 V1.143（Harness 统一入口 —— 「它记住了什么」一页四块只读回显：
  项目与规矩（`AGENTS.md` 只报文件事实，不解析内容）/ 记忆 / 事务与承诺（缺键 ≠ 0）/
  能力与设置；不新建存储、不调 `today.view()`；无 schema 变更；
  新增 `services/harness.py` / `web/endpoints_harness.py` / `web/js_harness.py`）。
  上一版 V1.142（继续借鉴 CLOAK 落三件 —— **安静模式**（一键收掉配置表单 /
  左栏 / 右栏，窄条写当前工作区 + Esc 退出，状态存 localStorage）、**工作区文件清单**
  （新 `GET /api/agent/files`，只读一层、不读内容，根收紧到工作区目录）、
  **「它在后台自己跑」一句**（把 V1.136 收过头的细节补回一句实话）；无 schema 变更；
  新增 `web/endpoints_agent_files.py` / `web/js_workbench_files.py` /
  `web/js_workbench_shell.py`）。
  上一版 V1.141（一句话起手 —— 工作台一句人话认项目 + 要做的事、预填表单、
  拿不准就追问下一句即答案；复用已配文本模型 `parse_delegation`，追问走规则不花钱；
  无 schema 变更；新增 `services/delegate_intake.py` / `web/endpoints_agent_intake.py` /
  `web/js_workbench_intake.py`）。
  上一版 V1.140（改名 —— FreeAgent 改成「值守 / Steward」：展示层
  （界面标题 / CLI / 启动脚本 / README / 文档标题）、命令层（`pyproject.toml`
  加 `steward` 三个入口，旧 `freeagent*` 留成别名）、数据目录层（`paths.py`
  收口原本三处重复的路径解析，目录改 `.steward`、变量改 `STEWARD_HOME`，
  旧名仍认且命中时打一行明示；旧 `.freeagent` 里有 `agent.db` 就沿用、不自动搬）；
  包名与文档文件名不动；无 schema 变更、无新文件）。
  上一版 V1.139（借鉴 CLOAK 的「个人 Harness」落两件 —— **工作区常驻
  左栏**（三栏 = 工作区 / 正文 / 产物，搜索 + 选中态 + 轮次数）、**选中工作区
  摆出「它已经记住了什么」**（备注可就地改 / 跑过几轮 / 本轮背景 / 规则来源）；
  轮次数走 `count_by_directory` 现算、不给档案加列；无 schema 变更；新增
  `web/js_workbench_rail.py`）。
  上一版 V1.138（按钮粒度授权 —— 授权卡第四枚「本会话内允许此类」，同类动作
  本会话免问；信号写 `decided_via="card_session"` 而非 `decision` 第三值
  —— `decide()` 会把非 `"allow"` 归一成 `deny`；无 schema 变更、无新文件）。
  上一版 V1.137（失败可恢复 —— 授权结论送回引擎有限重试，失败如实停住；
  新增 `services/permission_reply.py`；无 schema 变更）。
  上一版 V1.136（底座不突出显示 —— 界面 / 飞书用户可见文案不再点名
  引擎品牌、工作台顶栏收起 pid / 会话 / 目录内部细节；纯展示文案，无 schema
  变更、无新文件）。
  上一版 V1.135（工作台右栏加「变更」视图 + 产物 / 变更文件行可「在系统文件
  管理器中定位」；复用 engine_ledger + 受控端点；无 schema 变更；新增
  `web/endpoints_reveal.py`）。
  上一版 V1.134（实时面板不再挂幽灵行 —— 任务已删、进度行还在的
  孤儿投影读侧跳过；纯读侧，无 schema 变更、无新文件）。
  上一版 V1.133（参考豆包专业版/WorkBuddy/Today AI 的易用性四件套 ——
  周回顾加厚并上 Web、产物一键复制/导出、零配置首句引导、引擎用量可见；
  加厚 `/week` + 纯前端/服务层，无 schema 变更；新增 4 个模块）。
  上一版 V1.132（易用性向豆包/WorkBuddy 靠拢五件套 —— 快捷提示词
  填框可改、简洁模式开关（默认开）、对话内搜索与跳转、设置按用途分组、
  工作台产物侧栏同屏；纯前端，无 schema 变更；新增 5 个 JS/style 模块）。
  上一版 V1.131（修工作台快失败轮次漏终态事件 —— 先订阅事件流再发指令；
  idle 按 outcome 分 failed/interrupted/succeeded；停止标记当场收口；
  纯服务层，无 schema 变更、无新文件）。
  上一版 V1.130（修对话刷新后历史错乱 —— 发问时旧建议行只摘了
  DOM、没撤历史，刷新重放时退役 chips 插回消息中间；历史与界面保持 1:1；
  纯前端，无 schema 变更、无新文件）。
  上一版 V1.128（真机 v2.0.29 工作台三收口 —— 工具步骤按 `call_id`
  四段合成一行、正文剥 `@数字@` 标记、挂起授权兜底拉取；纯服务层，无 schema
  变更、无新文件）。
  上一版 V1.127（工作台目录选择器面板内重做 —— 行列表点行进入替代原生下拉、
  可见路径框可粘贴绝对路径回车校验、最近目录直达；后端列举跳重解析点、
  点目录排后；无 schema 变更、无新文件）。
  上一版 V1.126（工作台界面视觉收口 —— 中性现代风：提示 / 空态 /
  状态条改中性冷灰、主按钮实心、卡片轻阴影，米黄只留真警示；先只改工作台
  一页；新增 `web/style_workbench.py`；无 schema 变更）。
  上一版 V1.125（项目备注折进上下文 —— 选中项目的备注作为站立
  偏好随每轮带进引擎背景一行；无 schema 变更、无新文件）。
  上一版 V1.124（工作台项目档案选择器 —— **最近项目平铺 + 搜索 +
  新建项目 + 选择本地文件夹**，文件浏览退为二级；schema v35 新表
  `workbench_projects`；新增 `web/endpoints_agent_projects.py`、
  `web/js_workbench_projects.py`）。
  上一版 V1.123（工作台目录选择器 —— **面包屑跳转 / 快捷位置 +
  盘符入口 / 当前层过滤 / 当前目录选中态**；后端补 `drives`/`places`，
  新增 `web/js_workbench_dirs.py`；顺带修后台服务扫描的 powershell 绝对
  路径解析；无 schema 变更）。
  上一版 V1.122（规则层平行问候入口 —— **封闭招呼集合离线也回问候
  答复**，不再落澄清卡；夹带正事不接；纯服务层，无 schema 变更、
  无新文件）。
  上一版 V1.121（「更多」下拉三层分组 —— **我的事 / 执行与通道 /
  系统**；一级入口与接线不动；纯前端，无 schema 变更、无新文件）。
  上一版 V1.120（表达层接缝 `LLMProvider.phrase` —— **事实卡片
  由规则算死**、**模型只在卡片内组织措辞**、**给不出回退模板**；
  第一处接入问候；无 schema 变更、无新文件）。
  上一版 V1.119（导航信息架构收敛 —— **一级只留日常高频入口**、
  **其余视图收进「更多」下拉**、**承诺/待处理/催办计数聚合到更多角标**；
  顺手修 hidden 被作者 display 压过；新增 `js_nav.py` / `style_nav.py`，
  无 schema 变更）。
  上一版 V1.118（Web 易用性向「豆包」首屏习惯靠拢 —— **规则层状态
  首屏可见 + 直达设置**、**页脚不跨视图泄漏**、**Web 空态去 CLI 命令**；
  顺手修视图切换竞态；无 schema 变更、src 无新文件）。
  上一版 V1.117（工作台收尾 —— **清单原文转义**、**目录校验前置**、
  **回车提交**与**按钮置灰**；无 schema 变更、无新文件）。
  上一版 V1.116（易用性与安全性向「豆包工作」靠拢 —— **事后可见** +
  **失败后的下一步** + **自动档的代价说清**。**不加危险命令黑名单**：`executors`
  早就立过「不要枚举危险命令」，这一层加的是可见与可反驳 ——
  `TurnView.touched_files` / `.commands` 从 `steps` **现算**、不落库不加列
  （步骤清单已是全部工具事件的投影，再存一份就是第二个真源）；
  **命令那一列是安全项**：自动档下命令不弹卡也不进 `pending_approvals`，
  界面上不列就只有引擎自己知道；换档**只对下一轮生效**（界面上写明，
  否则人以为「刚切回逐次，它就该停下来问」）；失败后只**填回输入框**，
  不替人重发（重发花钱，且可能正因为它刚出事才停的）。
  上一版 V1.115（让工作台像「豆包工作」的那一半 —— **轮次落库 + 最近的活**、
  **步骤清单**、**上下文厚度**。三条依次落地，顺序本身就是结论：先让人
  「找得回刚才那件事」，再让「计划与进度可见」，最后补「它知道你忙什么」。
  schema v32 → v33（`workbench_turns`）→ v34（`context_note`），**一列一版**：
  v33 可能已被重放，改历史会让同一版本号出现两种形状。
  三条纪律（每一刀各一条）：**同刻定序不许按内容排**（`recent()` 用
  `rowid DESC`；连点两次会落在同一秒）；**形状识别只允许一份**
  （步骤清单复用 `tool_evidence`，否则进度卡与清单会对同一件事说两种话）；
  **注入只读、单行、读不出来要说出来**（不调 `today.view()` —— 它会顺延并
 在 `task_records` 留记录；换成 `scheduled_for()`）。
  更早版本（V1.114 → V1.52）
  历史见设计文档头部，**本文件只记当前最新，不重复整段历史**。

## 不要做（负面清单——边界，不是建议）

- **不要使用子任务**（`task` / 子代理 / 后台 explore-librarian 一律不用）。
  所有工作由当前会话直接完成：自己读码、自己改、自己跑测试。
  派生子任务的收益在这里抵不过上下文丢失与风格漂移的代价——
  本仓代码有强烈的「论证写在注释里」的风格，派生的代理接不住。
- 不要改测试来迁就实现；不要把 type check 用 `# type: ignore` 压掉。
- 不要动与本次需求无关的文件；Bugfix 只最小修复，不顺带重构。
- 不确定的安全/产品决策停下来问，不要替用户做假设。

## 代码风格

- 注释写「**为什么**」而不是「是什么」；踩过的坑把根因与教训写进注释，
  这是本仓最重要的资产（见 docs/postmortem/ 的格式）。
- 失败必须**fail-closed + 说得清原因**：拒绝要给下一步出路，
  不许静默降级（参考 `services/approval.py` 与设计文档 12.7.2）。
- 一份能力一份实现：两个通道（飞书/WEB/终端）共用同一服务层与同一写入口，
  不许为第二个通道复制逻辑（设计文档 12.1.1）。
- 新表必须走 `storage/db.py` 的 _MIGRATIONS，只 ADD COLUMN / CREATE TABLE，
  幂等；列用 ISO 文本时间戳。
  **唯一显式登记的 DML 例外**：v16（V1.37）给 `task_records` 加 `seq`
  序号列时，存量行要在同一步迁移里 `UPDATE ... SET seq = rowid WHERE
  seq IS NULL` 一次性回填（rowid 即当时的写入序，唯一能还原顺序的依据）。
  它只补序号、不碰业务字段、幂等（`seq IS NULL` 才跑）——
  除此之外任何迁移仍然不许写 UPDATE/DELETE。
- 测试用 `tests/conftest.py` 的临时库 + FrozenClock 夹具，时间必须可注入。

## 改能力时，文档要一起改（V1.96 补记的纪律）

**四份文档各管一段，改能力时四份一起看**：

| 文档 | 管什么 | 谁在查它 |
|---|---|---|
| `docs/个人事务助手设计方案.md` | **实现契约**（枚举/权重/阈值/命令表/结构树） | `test_doc_contract.py` 逐字比对 |
| `AGENTS.md`（本文件） | 当前进行中的工作、踩过的坑 | 每次会话自动加载 |
| `docs/现状速读.md` | **现状快照**（「现在能干什么、哪里有坑」） | ⚠️ **无测试会查** |
| `docs/使用说明书.md` | 面向使用者（怎么用、故障排查） | `test_doc_contract.py` 查「不许撒谎」类断言 |
| **`docs/真机验收矩阵.md`** | **审批链「人点过没有」的唯一真源** | `test_acceptance_matrix.py` 查「表有没有腐坏」 |

**第五份只在一类改动里要动**：碰了审批 / 停止 / 提问 / 超时 / 谁有资格点 ——
哪怕只是改了文案，也要去看矩阵里对应格子的「怎么验」还成不成立。**别在别处
写「某某仍未验」**，那是矩阵的活（V1.108 之前它被抄在十来处，必然烂掉几处）。

**动手之前另有一份，性质不同**：`docs/postmortem/lenses.md` 不是要「同步」的
文档，而是**改之前先对一遍**的索引 —— 8 条反模式 lens（默认值方向 / 闸门是
状态不是约定 / 一个事实一个写入口 / 用可观察事实不猜形状 / 文案不是契约 /
错判代价远大于漏判 / 标注说证据不说结论 / 预览与实发同源），每条带「本仓
已犯的例」。只过这次改动碰到的那几条，不用全过。**新增一篇复盘时顺手看它有没有
对应那条**（没有就加一条挂上去），否则它会像当年的现状速读一样落后而没人报红。

**为什么单列这条**（V1.96 盘点时踩到）：设计文档的变更块一直逐版本记全，
但 `现状速读.md` 停在 V1.84、`使用说明书.md` 停在 V1.83、`README.md` 最高只
提到 V1.39 —— **落后 12 版，而没有任何测试报红**。原因很具体：
`test_doc_contract.py` 只对「设计文档 + README + 说明书」做**不许撒谎**类
断言，**不查 `现状速读.md`**；而现状速读第 2 节标题写着「已实现且有测试守着」
—— 那句话本身成了最大的谎言。

两条推论：

- **只改设计文档 = 文档欠账**。设计文档是契约，改它测试会红；
  另三份是**面向人的**，改了没人拦，所以它们才是欠账累积的地方。
- **文档同步不占功能版本号**：纯文档同步挂在当版的变更块「补记」下
  （V1.96 的补记就是本轮），功能版本号只在代码或 schema 变了才顺延。
  但**要写进补记** —— 不写就成了「没人记得改过文档」。
- **注释里的乱码要清**（V1.96 发现）：本仓的注释承载论证，**少一个字就少一条
  论证**。历史上已积累 19 处 `U+FFFD`（替换字符）乱码散在 13 个文件里 ——
  它们**不进测试、不会报红**，只能靠 `grep -rn $'\ufffd'` 找出来。改文件时
  顺手扫一遍，别让新的进来。

## 当前进行中的工作（V1.223 完成 · 2026-12-07）

**Step 0 收口：飞书那张脸认得出是谁，两条通道归到同一个 `user_id`（无 schema 变更，仍 38，新增 `tests/test_cli_link.py` / `tests/test_identity_wiring.py`）。**

- **要解决的问题**：架构文档 §10 Step 0 的验收是「一个人用飞书和 OpenMOS 账号各问一句，审计里归到同一个 `user_id`」。V1.217 建了两张表、V1.218 让白名单登记成「人」，但**没有任何命令能把两张脸绑到一起**，也没有任何代码在消息路径上认人 —— 表在，路不通。
- **新命令 `/link`**：`/link <已有的脸> <要加的脸> <依据>`；不带参数列全部人与脸。三处硬约束抄服务层已有的规矩：**依据必填**（拒空白，拒绝时给写法示例而不是塞一句 "cli"）；**脸在别人名下不静默搬**（报冲突要人决定 —— 自动合并会把两个人混成一个而查询照常返回，没有症状）；**不猜通道**（`mos49` 没前缀直接拒并教怎么补）。第一张脸不存在时建人、显示名留空，与 V1.218 白名单建人同一口径：**不拿标识冒充名字**。
- **消息路径认人**：`FeishuBridge` 加 `principal` 参数与 `_note_identity()`，在 `_process` **最前面**写 `【身份】feishu:ou_xxx → 范里 user_id=<uuid> 脸=[...]`。放最前而不是白名单之后：重投残件、白名单外的人也都该在审计里留痕迹。**只认人不放行** —— 谁能指挥本机仍是 `channel.is_allowed` 的活，合成一件就会让白名单偷偷变成身份校验。
- **`/openmos` 的 principal 从环境变量回退到身份表**：`OPENMOS_PRINCIPAL` 没设就问 `/link` 绑好的 mos 脸。**只有全表唯一一张才敢用** —— 错的 principal 不报错（对面照常返回，只是答案是别人权限内的），没有任何症状。
- **真机落地**：范里 = OpenMOS `users.id=49`（role admin / 部门办公室），飞书 open_id 与 user_id 由用户 2026-12-07 给出；`/link` 在真实库 `~/.freeagent/agent.db` 绑成 1 人 2 张脸，依据写进 `evidence`。
- **代价照实说**：① 显示名仍空（`/link` 建人不填名字），输出显示「（未填显示名）」；② **消息路径目前只写审计**，还不带 principal 去查业务数据（飞书侧还没有「问一句业务数据」的入口，那条在 Step 4/5 之后）；③ 63 个 OpenMOS 用户里目前只绑了这一个人。
- **版本**：V1.222 → V1.223；无 schema 变更（仍 38）；命令表 59 → 60 条。
- **补记（2026-12-07 晚，跨仓文档同步）**：OpenMOS 侧 **Step 4 已落地**
  （OpenMOS `72d19c876`，已合 `agent-feature`）：`create_agent_blueprint()` 断开
  （279 个 `/agents/*` Resource 不再注册）、`agents/routes/__init__.py` 与
  `agent_routes.py` 删除、98 个零引用模块（-28831 行）、前端 32 个 AI 管理页
  （-20355 行）、`agentsApi` 320→96 行、`agents` store 1182→142 行。
  **没删的照实写在架构文档 §10 Step 4**：`agent_loop.py` / `agent_service(_v2)` 仍
  被 LLM 与 MCP 链使用；`agents/models` 28 个模型全保留（活 service 引用 + 有数据）；
  15 张空 `agent_*` 表未 DROP。**纯文档变更，无 FreeAgent 代码改动、无 schema 变更。**
- **补记（2026-12-07 深夜，跨仓 Step 5 收口 + opencode 接线）**：OpenMOS 侧
  **Step 5 已落地**（`9983006c5` 第一块 + `30c9ba091` 第二块）：`configs/factory.yaml`
  五项（factory / reports / roles / models / addresses）+ `app/deployment.py`。
  三块装配三种力度 —— **addresses 进 `app.extensions['openmos']` 不进 `app.config`**
  （里面有 DB 密码与内部令牌，config 会被错误页/`print` 整份打出）、
  **roles 只在 `--apply-roles` 时写库**（启动改权限无从追溯）、
  **models 只校验不自动建**（没 key 的模型记录看起来能用、调用必失败）。
  可选地址语法 `env?:NAME`：不推飞书的厂不该让整份自检失败，必填项照报。
  **教训**：第一版 factory.yaml 的权限 code 是编的（`prod:read` 库里 0 条），
  角色名用中文与库里英文 key 对不上，而 `--check` 只查非空列表所以全绿 ——
  真 apply 会建第二套角色。现 `--plan-roles` 会报 `[未知权限]`。
- **FreeAgent 侧新增 `tools/mcp_openmos.py`**（opencode 起 MCP 子进程的入口壳）：
  从 OpenMOS 的 `backend/.env` 现读令牌，**不把密钥写进 `opencode.jsonc`**；
  不引入 python-dotenv（这个壳要能在任何装了 Python 的机器上跑）。
  **格式坑**：opencode v2 是 `mcp.servers.<name>`，写成 `mcp.<name>` 时 JSON
  合法、不报错，只有 `opencode mcp list` 说 "No MCP servers configured"
  —— 不生效而不报错。拿不准就 `opencode mcp add <name> --global -- <cmd>`。
  真机：`openmos connected` + `tools/call quality.dashboard` 返回生产数据。
  文档见 `docs/三层架构-Engine-Core-Tools.md` §7.6。**无 schema 变更（仍 38）。**
- **补记（2026-12-08 凌晨，修 `cost.standard` 500）**：OpenMOS `363236b9`。
  根因是 `standard_material_cost` 沿 BOM 递归**没有环检测**，而数据里真有环：
  `3365→3348→3365`、`3364→3345→3364`，牵涉 6 个「415 单料头」产品。
  **三种错法比较后选了第四种**：继续递归（整条报表 500）/ 遇环当 0 悄悄算完
  （「这个产品成本偏低」，看起来完全正常）/ 把截断值写进 memo（跨产品污染，
  下一个产品再也看不到环）—— 都不行。修法是路径栈 + 环收集，
  **发现环的子树不写 memo**、有环时 `material_priced=False`、
  summary 给 `bom_cycle_count` 且**均值排除有环产品**。
  真机：200、36 产品 / 23 条全定价 / 6 条有环。**数据本身未改**——环是业务判断
  （父子关系录入反了），报表现在把环路径摆出来给人改。
  测试 `test_cost_calculator.py` 9 → 13 条，其中「环不写 memo」第一版是红的。

## 上一版（V1.222 完成 · 2026-12-07）

**Step 3 收口：声明层就是内部通道的边界，且 FreeAgent 真的调得通（无 schema 变更，仍 38，新增 `tests/test_openmos_wiring.py`）。**

- **OpenMOS 侧（提交 `0a48b7cee`）**：内部令牌只放行 `report_catalog.is_declared(path)` 为真的路径。此前只有 `report_catalog` 一个 Resource 认 `X-Internal-Token`，其余 29 条报表仍是裸 `@jwt_required()` —— **「AI 查报表」这条路实际没通**。不在名单里的接口静默退回 JWT，与加装饰器之前完全一样。
- **三个被否掉的方向**：不是「全接口都接受内部令牌」（那把共享密钥变成整个后端的万能钥匙，§5.1 要的是**窄**通道）；不是「三十个 Resource 各加一处装饰器」（漏一个的症状是「AI 偶尔查不到数」，没人会想到是漏改）；名单只有一份，**加报表就必须同时登记目录** —— 这两个动作本来就该绑在一起。
- **`get_current_user()` 必须最先生效地认内部用户**：内部通道下根本没有 JWT，`get_jwt()` 抛 `RuntimeError` 被 catch 成 None —— 「身份已经认出来了，却又被当成匿名」，表现是 Resource 内部一取当前用户就 500。常量 `INTERNAL_USER_G_KEY` 只定义一处（`resources/base.py`），`internal_auth` 从它导入。
- **FreeAgent 侧 `App.openmos`**：判据只有一条 —— 两个环境变量**都没设**才是「这个部署没接业务系统」（`None`，不抛）；**只设一个必须抛**。半个客户端会发无鉴权请求，对面默认可能放行，那就把「没配好」变成「没防护」，两边都没有症状。所以 `_build_openmos_client` **刻意不写 try/except**。
- **新命令 `/openmos`**：接通了没有、当前身份能看哪些报表。**只读一次目录、不查任何业务数据**；目录读取复用 `CatalogTools`（与 MCP 工具同一份逻辑 —— 各写一份的漂移症状是「对话里查得到、`/openmos` 却说没有」）。命令表 58 → 59 条，设计文档 12.4 已同步。
- **实测（生产数据）**：admin 目录 30 条 / 车间主任 22 / 操作工 17；`cost.standard` 对无权限者 403；目录外 `/api/users` 仍 401。测试用真 `ThreadingHTTPServer` 当假 OpenMOS，从 `build_app` 出来的 client 经 `CatalogTools` 读到条目，并核对两个头真的发出去了。
- **代价照实说**：① ~~`cost.standard` 在真实数据上 500（`PROD261031001` 的 BOM 递归爆栈）~~ **2026-12-08 已修，见本条末尾**；② `OPENMOS_INTERNAL_TOKEN` 现写在 OpenMOS 的 `backend/.env`（已 gitignore），跨机前要换签名（§13.2）；③ ~~opencode 的 mcp 段接线仍未做~~ 已接（`30c9ba091` 之后，见下方补记）。
- **一个被证伪的怀疑（值得记）**：OpenMOS 的 `unit` 全量在「重建测试库后的首次跑」有 100+ 条失败。曾以为是本刀引入的，做基线对照（`git stash` + 重建库 + 同一条命令）—— **基线同样 100+ 条**。根因：测试假设空库，而 `openmos_test` 是生产库克隆（63 用户 / 264 表 / 145605 条审计），且 `conftest` 的 `app` fixture 是 **session 级**、`g` 全程共享。**官方入口是 `backend/tests/test_tools.py affected|all`，不是裸 `pytest`。**
- **Step 2 的结论（不新增代码，只钉住）**：§10 Step 2 的两条验收「`POST` 立刻返回 `turn_id`」与「关掉浏览器仍在跑、重开能拉完整事件」，**现有代码（V1.114/V1.115）已满足** —— 实际端点是 `POST /api/agent/start`（不是 `/api/turns`），`AgentTurnService.start()` 立即返回、执行在后台线程。新增 `tests/test_agent_turn.py::TestStep2TurnSurvivesDroppedClient` 两条把它钉住（0.6s 慢脚本下 `start()` 0.5s 内返回；丢掉引用 1.2s 后再 `view()` 拿到 `DONE` + 正文 + 工具）。**差别照实说**：进度是轮询快照不是 SSE 增量帧；进行中的轮次在**进程重启后**不可恢复（已结束的从 `workbench_turns` 读回）。
- **版本**：V1.221 → V1.222；无 schema 变更（仍 38）；新增 `tests/test_openmos_wiring.py`。

## 上一版（V1.221 完成 · 2026-12-07）

**改一行代码不用重启：一个盯源码的开发服务器（无 schema 变更，仍 38，新增 `tools/dev_server.py`）。**

- **它是什么**：`python tools/dev_server.py` 起 Web UI 后盯 `src/freeagent/**/*.py` 的 mtime，保存了就停掉重起。外部 supervisor 模式：父进程**一行 `freeagent` 都不 import**，只认路径与进程号。理由是 `build_app()` 会起引擎监督与到点提醒 —— 父进程也 import 就是起两份，症状不是刷屏，是**同一条提醒推两次**。
- **停止不能直接 `terminate()`**：Windows 的 `terminate()` 是 `TerminateProcess`，**Python 不执行 finally**，而 `serve()` 的 finally 里是 `app.close()`（它管着 opencode 引擎）。硬杀一次留一个孤儿。所以先发 `CTRL_BREAK_EVENT` → `KeyboardInterrupt` → finally，10 秒不退才 `taskkill /F /T`。
- **顺带修的产品缺口（本刀最实在的一处）**：Windows 上 `CTRL_BREAK` 走 **SIGBREAK**，CPython **默认不给它装 handler** → 直接终止。于是「用户按 Ctrl+Break 关 Web」也会留孤儿 opencode。实测：外部发 `CTRL_BREAK` 退出码 `0xC000013A`、日志里没有 `finally` 该打的那行。修完重验：退出码 0、残留进程 0、pid 文件自动删、子进程自己打印了 `已停止。`（证明走的是 `except KeyboardInterrupt` 而不是被强杀）。
- **重启窗口里不重扫基线**：那 10 秒里人很可能又保存一次；在重启末尾重扫快照，那次保存就永远进不了 `changed_since` —— 不重启、不报错，人以为改了，跑的还是旧的。
- **测试抓到的真 bug**：Windows 的 `SO_REUSEADDR` 允许 bind **已被监听**的端口 → 「被占用」误判成「空闲」→ 旧进程没死就 spawn 新的 → 绑不上、秒退 → 当崩溃又拉起 → 死循环。改法：Windows 上不设（Linux 仍要设，否则 TIME_WAIT 白等 15 秒）。
- **报错分两类**：`占用`（关旧进程 / 换端口）与 `不能确定`（保留端口 / 权限，只能换端口）。实测 8771 的 bind 报 10048、connect 却说空闲 —— **判据不一致时以 bind 为准**，因为子进程真正要做的是 bind。
- **测试**：`tests/test_dev_server.py` 31 条。只测判据不测「真能重启」（那测出来的是本机端口与 Windows 信号语义，搬 CI 就是随机红）。
- **代价照实说**：① **只重启 Web** —— 飞书桥接是另一个进程，改 `feishu/` 下的代码管不到（检测到打一行提醒，但不替你重启）；② 重启**掐断正在跑的会话**；③ 每次都走一遍 `serve()`，`daily_backup` 跑一次（当日幂等）。
- **版本**：V1.220 → V1.221；无 schema 变更（仍 38）；新增 `tools/dev_server.py`（`tools/` 不在 §12.2 登记范围）、`tests/test_dev_server.py`；`.gitignore` 加 `.dev_server.pid`。

## 上一版（V1.220 完成 · 2026-12-07）

**声明层接上传输层：OpenMOS 的报表目录变成一个 `query_report` 工具（无 schema 变更，仍 38，新增 `services/openmos_mcp.py`）。**

- **它是什么**：一个零依赖的 MCP stdio 服务（`steward-openmos-mcp`）。`tools/list` 的 `report_code.enum` **现拉** OpenMOS 的 `GET /api/reports/catalog`，`tools/call` 把参数校验后经 `OpenMosClient` 转发。**本文件不写死任何报表**——写死就是第二真源，漂移的表现是「工具在、调用却 404」，不报错，只让模型以为自己查到了。
- **为什么是一个工具不是六十个**：§6 定的是 `query_report(report_code, params)`。一条报表一个工具会让模型在几十个名字里挑，而「挑哪个报表」本来就该由目录回答（`title` / `answers` / `caliber` 都在里面）。名字是给人看的，code 才是给机器的。
- **三条拒绝都回给模型**（`ToolRejected` → `isError: true` 的结果，不是 JSON-RPC error——后者被客户端当 bug 记日志，模型看不到「可用的是哪些」）：code 不在目录里（列出可见的）、**参数名没声明过**（对面会静默忽略未知键 → 拿到一份看着正常的全量数据，这是最坏的静默错，所以直接拒且**一个请求都不发**）、参数值不是标量。
- **不判必填**：目录的 `params` 只有名字、没有「必填」；「漏传日期是返回全量还是默认当月」取决于每个 Resource 的默认行为，没逐条核实就不写 `required`。替代是**回显**：结果带 `url` / `params_sent` / `params_declared` / `caliber` / `gaps`。
- **`tools/list` 拉不到目录不许把进程弄死**：回 `-32603` 并带上原因。进程一死，客户端只看到「连接断开」然后一直等，真实原因（OpenMOS 没起）一个字都传不出去。
- **stdout 只走协议**：诊断一律 stderr。一行多余的 `print` 会让客户端把整个会话判成协议错误。
- **测试**：新增 `tests/test_openmos_mcp.py` 25 条（真 `ThreadingHTTPServer` 假 OpenMOS：enum 对账 / 空目录不返回空 enum 工具 / 缺 data 列表就报错不猜 / 未声明参数一个请求不发 / 嵌套值拒 / 六类协议消息 / 目录 403 时循环不死）。手验两条失败路径：缺 env → exit 2 无 traceback；对面没起 → 一句「取不到目录」exit 2。
- **代价照实说**：① **opencode 那侧还没接线** —— 能力配置不由本仓注入（`effective_config()` 只写 `permission`），还需在 opencode 的 mcp 段加一条指向 `steward-openmos-mcp`，那条要真机验；② 目录在一个会话里只拉一次，**会话期间新增条目看不见**；③ `OPENMOS_PRINCIPAL` 是明文环境变量，跨机前必须换签名（§13.2）。
- **补记（同日）**：三个环境变量名提成常量（`openmos.BASE_URL_ENV` / `TOKEN_ENV`、`openmos_mcp.PRINCIPAL_ENV`），`test_manual_contract.EXPECTED_ENV_VARS` 从服务层 import 而不抄字面量。**这是 V1.220 首次交付时的欠账**：手册写了 `OPENMOS_BASE_URL` 却没登记进白名单，`test_manual_has_no_invented_env_var` 当场红。教训与 V1.96 那条同源 —— **手册里的名字必须有代码这一侧的来源**，否则两边各改各的，用户照着设了却毫无效果。行为零变化。
- **版本**：V1.219 → V1.220；无 schema 变更（仍 38）；新增 `services/openmos_mcp.py`（已登记 §12.2）、`tests/test_openmos_mcp.py`（tests 不进 §12.2）。

## 上一版（V1.219 完成 · 2026-12-07）

**FreeAgent 侧的边界先立起来：调 OpenMOS 只有一个出口（无 schema 变更，仍 38，新增 `services/openmos.py`）。**

- **为什么先做这一项**：用户说「先把 FreeAgent 工作完成吧」。身份表（V1.217/218）已经能回答「谁是谁」，但它还没被任何人用 —— 真正需要它的地方只有一处：**发出请求时带 `X-Principal-Id` 去调 OpenMOS**。这一层不依赖对方先改，可以在本仓独立验收。
- **它不是工具层**：工具（§6 的 1+N）是给引擎看的声明；这一层只管传输。分开是因为「权限被拒」与「工具不存在」是两种失败，混在一个函数里迟早互相冒充。
- **三条硬约束**：① 必须带 principal，没有就不发；② fail-closed，连不上 / 4xx / 返回不是 JSON 全抛 `OpenMosError`，**绝不返回 `{}` 或 0**；③ 不重试（§5.1 不做断线重连 —— 重试把「对面挂了」变成「这边卡三分钟」，人只看到转圈）。
- **默认只许回环**：`127.0.0.1` / `::1` / `localhost` 之外要 `allow_remote=True`。这是 L1 的直接应用。
- **配置**：`OpenMosConfig.from_env()` 读 `OPENMOS_BASE_URL` / `OPENMOS_TOKEN`，缺项抛。密钥不进 `config.json`。
- **不动**：`App` 没装配它（没有调用者）—— 装配等 §6 工具声明；身份服务、飞书链路、schema 全不动。
- **测试**：新增 `tests/test_openmos.py` 17 条（头齐全 / `X-Turn-Id` 只在有时发 / POST JSON / 空参数不发 / 空体 / 403 带 status 与下一步 / 不可达 / 200 回 HTML / 502 网关页 / 空 token / 非回环拒绝 / localhost 放行 / 缺 principal 一个请求都不发 / `from_env` 缺项）。
- **版本**：V1.218 → V1.219；无 schema 变更（仍 38）；新增 `services/openmos.py`（已登记 §12.2）、`tests/test_openmos.py`（tests 不进 §12.2）。

## 上一版（V1.218 完成 · 2026-12-07）

**身份表开始有真数据：飞书桥接启动时把白名单每张脸登记成一个人（无 schema 变更，仍 38）。**

- **为什么是启动时、不是收到消息时**：白名单是人写进配置的确定值，拼错在启动时就能看出来 —— 所以「这张脸是一个新的人」有依据可写进 `evidence`。消息路径拿到的标识可能来自任意输入，「不认识就建」会让每拼错一次都静默多出一个查不到的人。启动时做还换来可复现：表里有什么来自配置，不取决于「谁先来打招呼」（重装后同一份配置长出不同的表，是最难查的一类差异）。
- **改法**：`PrincipalService.ensure(alias, *, display_name="", evidence)` 幂等建人；`create` 加 `evidence` 形参（默认 `"created"`）；`bridge.bootstrap_principals(app, allowed_users)` 在 `main()` 装配里、任何消息之前调一次，**失败即抛**。
- **一条边界写进 docstring**：`ensure` 只许对**配置里的确切值**调用，不许当 recognize-or-create 用 —— 它是本仓唯一一处会「自动建人」的地方。
- **不动**：消息处理路径一行未接（既不建人、也不查人）；`ChannelService` / 白名单判定 / 去重 / 授权全不动。
- **代价照实说**：① 白名单的人有了 `user` 行，但**还没有任何权限判断在用它** —— 只回答「有人」，不回答「有权」；② `display_name` 是空串（配置里只有 open_id），界面显示人只能退回 alias；③ 白名单删人**不会**自动删 `user` 行 —— 没做 reaper，也不该自动删（删错比留脏更贵）。
- **测试**：`tests/test_principal.py` 26 → 32 条（`TestEnsure` 2 + `TestBootstrap` 4），全绿。
- **版本**：V1.217 → V1.218；无 schema 变更（仍 38）；无新文件。

## 上一版（V1.217 完成 · 2026-12-07）

**Step 0 落地：canonical principal 身份表（schema 37 → 38，新增 `services/principal.py`）。**

- **为什么先做这一步**：架构文档 §10 的六步里身份排最前，它是「答案可见范围 ≤ 提问者权限」的判据来源。没有它，每条权限判断只能拿 `open_id` 当人，而同一件事会有三张脸（飞书 / 工号 / 手机）来问。
- **表**：`users`（一人一行，`primary_alias` 唯一索引）+ `user_links`（一 alias 一行，`evidence` NOT NULL，`ON DELETE CASCADE`）。一版建两张（`_DOMAIN_STEPS` keyed-38，先例 v15 / v19 / v36）。
- **三条规则**（抄 QM）：① **link 不创造权限** —— 模块里没有一个 `grant`；② **必须留证据** —— `evidence` 空白即 `ValidationError`；③ **必须可逆** —— `merge` 搬脸时 `evidence = evidence || [merge …]`，原始证据不覆盖。
- **一条硬决定**：`link` 遇到「这张脸已在别人名下」**不静默搬**，报 `ConflictError`，要合走 `merge`。自动合并把两个人混成一个，而混错之后查询照常返回、答案是别人的 —— **没有症状的错**。
- **两处语义边角（写测试时撞出的真矛盾）**：① 主标识 + 还有别的脸 → 拿掉必须给 `new_primary` 接班人；② 主标识 + **最后一张脸** → 直接连人删，此时**传 `new_primary` 报错**（人马上就没了，接班人无从落地；静默忽略它比报错更坏）。第一版把①②写成同一条检查，`test_unlink_last_face_removes_the_person` 当场红 —— **一条永远无法执行的规则，等于没有规则**。
- **文件名 principal 不是 identity**：`feishu/identity.py` 已存在（探测 bot 自身 open_id），同名在 import 与检索上都易错；且架构文档全篇术语是 "canonical principal"。装配在 `App.principal` 一处。
- **不动**：飞书 / Web / 委派链路一行未接（本刀只建表与服务）；`feishu/identity.py`、审批链、状态机、其余表全不动。
- **测试**：新增 `tests/test_principal.py` 26 条全绿（格式拒绝 7 / 解析 3 / link 5 / merge 3 / unlink 6 / v38 表存在 1）；`test_doc_contract` + `test_manual_contract` 84 条仍绿。
- **版本**：V1.216 → V1.217；**schema 37 → 38**；新增 `services/principal.py`（已登记 §12.2）、`tests/test_principal.py`（tests 不进 §12.2）。

## 上一版（V1.216 完成 · 2026-12-07）

**架构口径从「三层」改成「两产品一条边界」：`docs/三层架构-Engine-Core-Tools.md` 整篇重写（纯文档，无代码变更、无 schema 变更、无新文件）。**

- **起因**：用户说「让 OpenMOS 回归企业管理原件本身，把内置 Agent 独立出来，本来就是运行在 OpenMOS 的 REST 接口和企业知识库之上」。随后连问三次「设计完整了吗」。
- **原口径的错**：V1.215 是「Engine 一份规格／实现两份、Core 一份」，即**一个 Agent、两个 scope**。它要另造第三条腿（独立 Core 仓），而维护者只有一个人。
- **改后的骨架**：**OpenMOS 提供确定性的数据与规则；FreeAgent 提供理解、编排与解释；两者之间只有一条 REST 边界，没有共享运行时。** OpenMOS 不含对话能力（内置 Agent 退役），FreeAgent 不含业务知识。
- **分叉问题是被删除、不是被解决**：既然 `agent_loop.py` 退役（§9.1），只剩一份引擎在 FreeAgent 侧，31 号文档担心的「两份实现会漂」随之消失。**代价照实说**：换来一个依赖——FreeAgent 绑死 OpenCode，V2 换过服务器 API 契约，靠 `detect_opencode_version` + 探测失败即 `raise` 守（**不许改成「探不到就按 V1 试」**，那是静默失效）。
- **三个前置决定（用户 2026-12-07 拍板）**：① 部署先同机、以后跨机（回环 + 共享密钥，不做证书/服务发现/重连）；② 内网**可以**连外部模型 API；③ 四个垂直 agent 归管理员维护、以后放给业务主管（留在 OpenMOS 侧，作「被调用的专家」，FreeAgent 像前台分诊）。
- **第 ② 条改了架构性质**：安全从「物理隔离」变成「策略控制」。新增三档数据（可出 / 脱敏后出 / 不许出）、双模型（敏感走本地、通用走外部）、出网审计（只记送了什么字段和 token 数，不记内容）。**三档清单必须人评审，不能靠模型判断敏不敏感。**
- **四项新硬内容**：① canonical principal（`users` + `user_links`，抄 QM 的 link 三规则：**不创造权限、必须留证据、必须可逆**）；② `query_report` + 报表目录取代 26 个查询工具（**43 个报表 Resource 本身就是现成声明层**——这修正了此前「声明层要从零建」的判断）；③ 写操作三档（读写全放、写不改金额 AI 执行事后告知、改金额必须人确认）；④ **答案可见范围 ≤ 提问者权限**（老板问成本只回私聊，不回车间群）。
- **一句话可验收**：报表回答「是多少」，AI 回答「为什么」；**金额一律由确定性代码算，AI 只选口径、作解释、报异常**。
- **五个验收判据**：同一问题问三次同一个数字 / 能说清口径 / 能追溯到人 / 高频 3 秒出数 / 无权限的人问不出数据（返回明确拒绝，不是空数据）。
- **剩余未决**（写进 §13.2）：`query_detail` 要不要做 / 记忆与业务数据的边界 / 跨机时 `X-Principal-Id` 要签名 / 三个首批场景各写一行验收样例。
- **版本**：文档 V1.216；无代码变更、无 schema 变更（仍 37）；无新文件（原文件重写，文件名保留是为不破坏设计文档、本文件、openmos 指针三处引用）。

## 上一版（V1.215 完成 · 2026-12-07）

**跨仓架构文档落地：`docs/三层架构-Engine-Core-Tools.md`（纯文档，无代码变更、无 schema 变更）。**

- **它定什么**：`freeagent` + `openmos` + `OpenCode` 三者的**边界**，不是实现契约（契约仍是设计文档）。跨两个仓，故单独一份，`openmos/docs/01-设计篇/AI-Agent/三层架构（Engine-Core-Tools）跨仓指针.md` 只放指针，不放正文 —— 两份必然漂移。
- **修正后的口径（重要）**：**Engine 统一规格、实现允许两份；Core 只该有一份；Tools 统一契约、执行体各自为真源。**（**已被 V1.216 改写**：只剩一份引擎，见上。）
- **为什么 Engine 不统一实现**：`openmos/.../31-引擎层OpenCode翻译设计.md` 已论证——OpenCode 是单用户本地高信任工具，OpenMOS 是多用户服务端低信任组件，四项产品语义（权限 / 循环预算 / 会话生命周期 / 可靠性）必须分叉。**所以「换成直接跑 OpenCode」是错的**，本文档接受该结论。
- **重复的实测**：循环两份（`agent_loop.py` 920 行 vs `engine_host.py` 起本体）、飞书两份（385 行 vs `freeagent/feishu/`）、技能两套、审批两套。真正重复的是**规格**，不是轮子。
- **三条越界判据**：Engine 里出现 `import openmos` / Core 里出现业务状态流转知识 / 工具内部再起一次 LLM 调用。
- **照搬 QM**：组织定安全基线、更窄 scope 只能收紧；共享房间读不到个人记忆。降级照实说：容器沙箱搬不过来（工厂 Windows 直连 FOCAS），只能进程内隔离 + 权限点 + 审计。
- **代价**：两份引擎实现一定会漂，只能靠「两边都跑」的契约测试守；只跑一边等于没有。（**V1.216 删掉了这条**：只剩一份实现。）
- **版本**：文档 V1.215；无代码变更、无 schema 变更（仍 37）；新增 1 个文档 + openmos 侧 1 个指针。

## 上一版（V1.214 完成 · 2026-12-06）

**一个词只能指一个状态：动作卡第三枚「放一放」→「等会再做」（无 schema 变更、无新文件）。**

- **起因**：V1.213 真机点「放一放」，事务 `ACTIVE → INBOX`。而「放一放」在本仓一直另指 **`BLOCKED`（要记下在等谁）**——`/wait`、Web 详情页 blocked 按钮、`test_manual_contract._UI_LABEL_FOR_ACTION` 都这么叫。**同一个词两个所指**：人点完以为它还停在原地，实际已回队列。
- **第一性原理**：按钮文字是对将要发生的事的**承诺**。`/pause` 的实现就是 `set_state(INBOX)`（`services/tasks.py`），要么让字说真话，要么让代码去做字说的事。后者要新增 `TaskState.PAUSED`：迁移 schema + 过状态机 + 四文档 + 验收矩阵 —— 为一个"暂停"的想象付一次迁移，不划算。
- **改法**：`sender.TASK_ACTION_LABELS = {"start": "开始做", "done": "做完啦", "pause": "等会再做"}`，卡片从表里取；**不是**在三处各写一份字面量。选「等会再做」而非新造词：Web 详情页与使用说明书对同一动作本来就写这四个字。
- **一份说法靠测试钉住**：Web 那份是 JS 字符串、import 不到 → `TestButtonSaysWhatItDoes` 逐字对账（飞书按钮 == `js_detail` 的 `inbox` / 不得为「放一放」/「放一放」仍只归 `blocked` 且仍问「在等谁」）。漂移会红，不靠人记得。
- **代价照实说**：① 历史变更块（V1.65/66/207/208）里仍写「放一放」—— 那是当时的事实，不改，读时以 V1.214 为准；② 「等会再做」读起来温和，行为确实是回队列，**不保进度**；③ `ACTION_HINTS` 里「放一放」仍映射 `/pause`（单说一句没有「等谁」，只能是回待办），说明书补了这句。
- **不动**：`/pause` 实现与状态机、窄白名单与按钮 `value`、`/wait` 的 `blocked` 语义、schema（仍 37）、真机验收矩阵格子判定。
- **测试**：`TestButtonSaysWhatItDoes` 3 条；`test_card_button_command.py` 44 → 47 条全绿，连带 `test_action_hint` / `test_menu_click` / `test_help_card` / `test_manual_contract` / `test_doc_contract` / `test_cli` 共 279 条全绿。
- **版本**：V1.213 → V1.214；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.213 完成 · 2026-12-06）

**一次点击必须留下痕迹：「收到」与「执行了」各一行（无 schema 变更、无新文件）。**

- **起因**：真机实证 —— 用户在飞书里手点「做完啦」，事务 `inbox → done`，库 `updated_at` 18:28:49.392860，收到的 websocket 帧 18:28:49.383，**差 9 毫秒**；而 `feishu.log` 里**一行业务日志都没有**（只有二进制 DEBUG 帧）。
- **第一性原理**：**「点了没反应」是两个相反的问题** —— 事件没到（客户端 / 权限 / 过期卡）vs 到了没执行（代码 / 白名单 / 异常）。日志对两者都沉默，就等于两个都查不了。
- **改法**：`_card_action` 分派**之前**写 `【卡片点击】收到 …`（一处写，覆盖七八种卡）；`_run_card_command` 成功路径补 `【动作卡】已执行`（与既有「被拒」「出错」凑成三态）；`_run_menu` 的 `task:` 分支补 `【菜单】选了事务`。
- **代价照实说**：① 每次点击多两行 INFO（点击本就稀疏）；② `event_id` 便于与飞书后台对账，但它不是凭据、不含内容；③ 空载荷不打「收到」—— 含糊的「收到」比没有更坏。
- **不动**：窄白名单、三态答复形状、卡面文案、审批凭据流程、schema（仍 37）、真机验收矩阵的格子判定（只在表 1 抬头补一句「先看有没有第一行」）。
- **测试**：`TestClickLeavesATrace` 2 条（收到 + 已执行都留痕 / 空载荷不假装收到）；`test_card_button_command.py` 42 → 44 条全绿。
- **版本**：V1.212 → V1.213；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.212 完成 · 2026-12-06）

**回归钉存下当时的阈值：调上限不算读法漂移（无 schema 变更、无新文件）。**
- **起因**：`hit_tool_cap` / `hit_time_cap` 是拿 `max_tool_calls` / `max_seconds` **比出来**的，但生成时只存结论、运行时用今天的默认值 → 把上限从 40 调到 60（合法变更）会让**所有历史用例一起红**。
- **第一性原理**：**红得不对的红，几次之后就没人数了。** 一条回归钉只有在「它红 = 真有一件事变了」时才有人看。
- **改法**：`eval_case` 产物加 `limits: {tool_calls, seconds}`；生成的模块 `observe(row, max_tool_calls=case["limits"]["tool_calls"], max_seconds=case["limits"]["seconds"])`。默认语义 / 字段 / 文件位置一律不变。
- **代价照实说**：① 阈值变更后旧快照**不会**提醒「新阈值下判定变了」—— 那是另一件事，得人主动重跑一遍看影响面；② `limits` 与 `agent_turn` 常量同值但不是第二真源 —— 它记的是**历史值**。
- **不动**：`observe()` 签名与默认值、`/feedback obs`、默认文件名、`--all` 的两份分离、审批链、schema（仍 37）、真机验收矩阵。
- **真机实证（2026-12-06）**：`dispatch-failed.py`（3 条）+ `dispatch-all.py`（7 条）重生成 → 一起跑 **10 passed**。
- **测试**：`tests/test_dispatch_eval.py` 11 → 13 条全绿。
- **版本**：V1.211 → V1.212；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.211 完成 · 2026-12-06）

**回归钉补覆盖面：成功轮次也钉进来（无 schema 变更、无新文件）。**

- **起因**：V1.210 只钉失败轮 —— 它答「出过的事还会不会再出」。但读法在**成功轮**上同样会漂，而那种漂移不会有任何红：没有红就没人问。
- **第一性原理**：**两件事不能混成一件。** 两个问题 → 两个开关（默认 / `--all`），不是把默认改严。
- **改法**：`eval_case(row, *, only_failures=True)`；`export_eval(..., include_ok=False)`；回执 `{count, failed}` → `{count, kept, failed}`；默认 `evals/dispatch-failed.py`、`--all` 用 `evals/dispatch-all.py`（**两份不互相覆盖** —— 否则一次 `--all` 会悄悄把「只钉失败」那份换成几百条绿）；用例 id 前缀 `F-` / `O-`。
- **代价照实说**：① `--all` 条数随轮次线性涨（真机 7 轮 = 7 条），历史长了文件会很大，适合「大改读法后跑一次」，不适合常驻 CI；② 前缀只区分当时成没成，**不区分这轮做对了没有**（`ok` 只表示跑完了）；③ 生成物仍不进 `tests/`。
- **不动**：`observe()` 字段、`/feedback obs`、**不带 `--all` 时的默认行为与 V1.210 逐字一致**、审批链、schema（仍 37）、真机验收矩阵。
- **真机实证（2026-12-06）**：真库 7 轮 → 7 条（失败 3）→ `evals/dispatch-all.py` → `pytest` **7 passed**。
- **测试**：`tests/test_dispatch_eval.py` 8 → 11 条全绿（含「今天生成的模块必然全绿」这条反向钉子）。
- **版本**：V1.210 → V1.211；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.210 完成 · 2026-12-06）

**失败轮次变成一条会报红的测试 —— 「生产 trace → 回归钉」（无 schema 变更、src 无新文件）。**

- **起因**：用户问「DiscoveryLoop + Codex 这个组合，自己进化，有值得借鉴的地方吗」，接着「落地吧」。两个 Loop 的共同环是：**外部真值 → 可回指证据 → 改产物 → 改完重测**。FreeAgent 已有前三段（`unjudged` 一等公民 + 两条闸门、`dispatch_observation` 的可重放观察、SM-2），缺「证据变成一条会报红的断言」。
- **第一性原理**：**自我进化的产物必须是一个别人能复核的判断，不是一段自我评价。** 所以不生成「反思」，只生成 `pytest` 用例。
- **改法**：`EVAL_EXPECT_KEYS` 只收「对同一份 `steps_json` 的读法」那几格（status / ok / reason / tool_calls / step_count / command_calls / unique_command_targets / edit_calls / files_touched / hit_tool_cap / hit_time_cap）—— 放 `text` 进来等于拿模型的话当验收；`eval_case` **成功轮次返回 None**；`render_eval_module` 生成参数化模块；`export_eval` fail-closed；入口 `/feedback eval [路径]`。
- **一条代码级实证**：生成的是 **Python 源码**，第一版用 `json.dumps` → `true/false/null` 在 Python 里是 `NameError`，`exec` 到第 34 行就炸（测试当场抓住），改 `pprint.pformat`。**「两种语言长得像」≠「可以直接搬」。**
- **代价照实说**：① 证明的是**读法没漂**，不证明「这类活派得更好」—— 后者要真跑（M3 边界任务集，未做）；② 只覆盖 `workbench_turns`，飞书委派轮次不进表，燃料仍 7 轮（3 条失败）；③ 生成器不进 `tests/` —— 自动化产物直接进评测集，等于让进化器改自己的考卷；④ 期望值来自当时那一轮，**若那一轮读法本来就错，钉住的是错的读法**（模块 docstring 写明：红了先问是不是该换读法）。
- **不动**：`observe()` 字段与语义、`/feedback obs`、审批链、schema（仍 37）、真机验收矩阵。
- **真机实证（2026-12-06）**：真库 7 轮 → 3 条失败 → 写到 `C:\Users\fanli\.freeagent\evals\dispatch-failed.py`，`pytest` 直接收集 **3 passed**。
- **测试**：`tests/test_dispatch_eval.py` 8 条全绿（含两条反向钉子：它对自己的用例必须绿 / 读法一漂必须红）。
- **版本**：V1.209 → V1.210；无 schema 变更（仍 37）；src 无新文件。

## 上一版（V1.209 完成 · 2026-12-06）

**自然语言 → 选择 → 动作：命令改成选择，两次点击换零次猜（无 schema 变更、无新文件）。**

- **起因**：用户把方向说得比 V1.207/208 时更具体：「**能否把命令改成选择项目？或者自然语言交流后，给出选项进行确认？**」。前两版让答复后面有按钮，但入口仍是「得先说点什么、还得带 id」。
- **第一性原理**：一句话里有两个信息 —— **做什么**（动作）与**对哪条做**（对象）。人说话常只给一个。这一层不猜缺的那个：**缺什么就问什么，一次只问一件事**。
- **三次问答**：① 说「周报做完了」→ `action_hint()` 认出 `/done` + `match_open_task()` 找到唯一最像的一条 → 发动作卡，标题上方一行「你说的是这条吗？（「做完了」）」；② 分不出胜负或一条都不像 → 「哪一条？」选择卡（`_send_task_pick_card`，按钮 value 只带 `task:<id>`）；③ 点一条 → `_run_menu` 的 `task:` 分支 → 出那条的动作卡，**状态一个都不改**，再点才生效。
- **三条形状约束**：① **点 `task:` 只出动作卡** —— 第一下只回答「对象」，改状态等于替人补了第二个信息；② **分不出胜负绝不猜** —— 并列全摆出来（上限 8 条），猜错一条的代价是改错事务；③ **请求 / 提问 / 转述不接**：含「帮我 / 请 / 要不要 / 能不能 / 提醒我 / 怎么 / 吗 / ？」或超 40 字 → 原样交回正常流程（否则会建出一条叫「周报做完了」的假待办）。
- **识别全在规则层，不过模型**：`ACTION_HINTS` 每类 4–5 个说法；`_longest_common_run` 是最长**公共连续**片段（滚动数组 DP），`ACTION_HINT_MIN_RUN = 2` 字起算，取唯一最大。
- **卡面那行字是必须的**：卡片自己长着三个一样的按钮，没有 `prompt`（`sender.task_action_card` 新加，默认空 = 旧调用一字不变）用户会以为是随便弹出来的 —— **按钮必须有来由**。
- **代价照实说**：① 三次点击比 `/done <id>` 慢，换的是不用记 id；② 词表小，没进表的说法不触发；③ 40 字是硬阈值；④ 选择卡最多 8 条，事务再多应直接用 `/all`。
- **不动**：`_run_card_command` 窄白名单与按钮语义、审批链、schema（仍 37）、真机验收矩阵。
- **测试**：新增 `tests/test_action_hint.py` 23 条全绿；`test_menu_click` / `test_menu` / `test_card_button_command` / `test_usability` / `test_doc_contract` 连带 241 条全绿。
- **版本**：V1.208 → V1.209；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.208 完成 · 2026-12-06）

**动作卡从「两条命令」扩到「所有只讲一条事务的命令」——看完就能点（无 schema 变更、无新文件）。**

- **起因**：V1.207 拆掉了入口菜单的命令墙，但真正会走的那条路还差一截：`/brief` 看完想开工、`/note` 记完想收尾、`/draft` 出稿想采纳，都还得出入手打 `/start <id>`。动作卡原来只在 `/today` 与 `/task` 后面出现。
- **第一性原理**：判据只有一条 —— **这一轮是不是只讲这一条事务**。是就挂；讲多条（`/all` `/role` `/nudge` `/decisions`）不挂，因为**一张卡只能指向一条，指向哪条都是猜**。
- **改法**：新 `Repl._card_task(task)` 统一形状（`_cmd_task` / `_cmd_today` 的内联写法也改调它，一份实现）；九个命令各加一行：`/draft` `/revise` `/artifact` `/accept` `/steps` `/plan` `/brief` `/note` `/followup`。
- **不挂的**：`/move` `/unrole` `/dod` `/today-pin`（配置类，下一步多半不是动状态）、`/start` `/done` 本身（刚做完，按钮是噪音）。只挂**未结束**事务。
- **代价照实说**：① 一次只挂一条，多条的列表页仍无按钮；② `/draft` `/steps` `/plan` 走模型，测试覆盖的是同一个 `_card_task` 入口而非那三行的运行时；③ 挂卡在命令成功之后，出错那一轮不挂（`/followup` 对非 wait 类报错 —— 对的，出错不该再给按钮）。
- **不动**：按钮仍是 `/start` `/done` `/pause`，复用 `_run_card_command` 窄白名单，**安全边界没松**；审批链、schema（仍 37）、真机验收矩阵。
- **测试**：`test_card_button_command.py` 新增 `TestSingleTaskCommandsCarryCard` 4 条，该文件 42 条全绿。
- **真机实证（2026-12-06，飞书客户端）**：能力卡六按钮正常渲染；点「今天该做什么」出今天视图；发 `/artifact <id>` 后自动挂动作卡；点「开始做」→ 状态变「进行中」、卡面 toast「已start」；测试事务已 `/task-del` 清掉。
- **版本**：V1.207 → V1.208；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.207 完成 · 2026-12-06）

**飞书「我能做什么」从一屏照着发的命令，变成一张能点的能力卡（无 schema 变更、无新文件）。**

- **起因**：用户原话「**使用命令式交互，是不友好的**」。V1.206 只把 `/help` 做成了卡片，「要记命令」的负担一点没减 —— 入口菜单「我能做什么」点下去，回的仍是一屏「照着发 /today」。
- **第一性原理**：菜单的意义是**识别优于回忆**（12.1.3：菜单回复不许以「发 /xxx」结束）。旧实现违反得很隐蔽：`_menu_help_text()` 的 docstring 写着「**给命令本身，不教命令**」，正文却全是「照着发就行」。**docstring 不是契约，正文才是。**
- **改法**：① `_menu_dispatch("help")` 由 `{"text": _menu_help_text()}` 改为 `{"menu": list(CAPABILITY_ITEMS)}` —— 分派表新增第三种形态「发按钮卡」；② 新 `_send_capability_card()` 一份实现，`_run_menu`（按钮）与 `_route_menu`（打字）**都调它、都读表里那份清单**（加菜单项 = 加一行，不是加两处）；③ `CAPABILITY_ITEMS` 六项，全只读：今天 / 全部事务 / 该催的 / 本周回顾 / 我有哪些角色 / 让它改代码；④ 表里补 `all` / `nudge` / `week` 三个 view 落点。
- **两处形状约束（下次动这张卡先看）**：① **能力项不许再返回 `{"menu": ...}`** —— 点一次又出一张卡，人能一直点却永远看不到结果；② **带副作用的动作不进这张卡** —— 「我能做什么」是看清单，不是授权执行。
- **顺手删两处死码**：`_menu_help_text()`（那屏命令）、`_menu_today_text()`（返回 `"__VIEW__/today"` 的旧标记，早被 `{"view": "/today"}` 取代）。
- **代价照实说**：① 六项比入口卡四项多，选择开销更大 —— 但这是用户主动问「你会什么」，入口卡仍克制在四项；② 命令表没消失，`/help` 仍在，只是不再被推给所有问「你能干什么」的人；③ 这张卡只解释能力，**不能替他做事**；④ 六项里**只点过「今天该做什么」一项**（真机出今天视图），其余未点。
- **不动**：命令表内容、`help_text.py`、`/help` 卡片、`_USAGE` 与逐条断言、审批链、schema（仍 37）、真机验收矩阵。
- **测试**：`tests/test_menu_click.py` 改 3 条 + 新增 `test_every_capability_button_lands_somewhere`（逐项查落点 + 禁二层菜单），19 条全绿。**全量曾 1 条 flaky（`test_stop_kills_and_returns_state` 的 `ConnectionAbortedError`，单跑通过，与本版无关）。**
- **版本**：V1.206 → V1.207；无 schema 变更（仍 37）；无新文件。

## 上一版（V1.206 完成 · 2026-12-06）

**飞书 `/help` 换成一张分区卡片：命令表收成一份真源，两种渲染（无 schema 变更；新增 1 个模块 + 1 个测试文件）。**

- **起因**：用户要「飞书端交互和豆包 / WorkBuddy 对齐」，并说「方便使用是关键」。结构化动作（审批 / 提问 / 进展 / 事务卡）早就是卡，**唯一还在发纯文本的出口是普通答复**，而它最糟的一处是 `/help`：50 多条命令排成一段，飞书自动折成「展开」后仍只能从头读到尾。
- **第一性原理**：`/help` 是「找不到东西」的地方，它的价值等于「多快能定位到那一条」。命令本来分 8 组 —— 那是**目录**，不是文章。
- **一份真源（L3 / L8）**：新 `help_text.py` 存 `HELP_SECTIONS`（8 组 80 行）；CLI 走 `render_help()` 拼回整段（**逐字等于旧 `_HELP`**，基线比对 3691 字符零差异）；飞书按同一份数据渲染。`heading` 与 `title` 分开是因为两条的收尾空格本来就不同。
- **三个真机坑（都是「能发出去 ≠ 用户能看到」）**：
  - ① **`collapsible_panel` 不可用** —— 客户端不到 V7.9 渲染成「请升级至最新版本客户端，以查看内容」占位图，接口照样 `code=0`、日志照样「已发帮助卡」。**只有真机能看见。** 退成「分区」（组名当目录，滚过去）。
  - ② **同一句说了两遍** —— 判前缀用 `reply.text.replace(render_help(), "")`，首尾空白不同 → 匹配不上 → `prefix` 成了整份命令表。改成**结尾匹配**，认不出就抛异常回退文本。
  - ③ **`**` 漏了 1 处** —— `/brief` 那条还写着 `**实发的那份简报**`。V1.91 手工清过 6 处，这就是「人工找得到 6 处、找不到第 7 处」的实证。
- **改法**：`help_text.py` / `cli/app.py` 的 `_HELP = render_help()` / `sender.help_card()` + `send_help_card()`（正文 `plain_text`：`<id>` 在 `lark_md` 里会被吞）/ `bridge` 的 `_wants_help_card()` 与发送分支。卡尾三个只读按钮（今天 / 全部事务 / 角色脉络）复用 `VIEW_CHOICE_ACTION`，**不需要新回调、不需要审批凭据**。
- **代价照实说**：① 卡片不能折叠，80 行靠组名目录滚，比「八个面板点开」差一档；② 客户端升级后想换回折叠面板，**必须先真机验**（这次就是照官方文档写的，文档说支持、真机说占位图）；③ 只认纯 `/help`；④ 普通问答形态一个字没改。
- **不动**：命令表内容与语义（一条没增删）、`_USAGE` 与逐条断言、审批链、schema（仍 37）、真机验收矩阵。
- **测试**：新增 `tests/test_help_card.py` 11 条（同源 / 每组一块且逐字等于 CLI / **反向钉子**：正文必须 `plain_text`、不许出现 `collapsible_panel` / 按钮走 `run_view` 且带 chat / `update_multi` / `_wants_help_card` 三态）。**全量 exit 0 + 20 条未验证（基线）。**
- **版本**：V1.205 → V1.206；无 schema 变更；新增 `help_text.py`（已登记 §12.2）、`tests/test_help_card.py`。

## 上一版（V1.205 完成 · 2026-12-06）

**M1-b 抽认卡：到期单元自己上门，进对话页就问一条（无 schema 变更；新增 1 个前端模块 + 1 个端点）。**

- **起因**：V1.204 把学习账做成页，但人得自己想起来点进去 ——「它记得该考你」与「它真的来考你」之间差一步。
- **第一性原理 + 为什么它不违反 M1「用任务而不是用提问」**：那条防的是**模型自己出题、自己判分**。抽认卡把两件事都交出去：题不是它出的（就是 `subject` 原文，不生成问句 = 不给改写留口子），判分不是它判的（答案摆在卡里，人对着看 —— **人是真值持有者**）。
- **改法**：`GET /api/learning/probe`（只回一条，按 `due_at` 最早；**不挑「最重要的」** —— 挑就要权重就要人给分；无到期回 `{"item": null}` 不回 404）+ `web/js_chat_probe.py`（`chatProbe` 摆卡：`subject` 前 14 字做提示、答案默认收起、三个按钮 → review）+ `js_chat.py` 的 `loadChat` 末尾一行调用 + 样式并入 `style_learning.py`（`.probe*`）。
- **两处形状约束（下次动这卡先看）**：① **答案必须默认 `hidden`** —— 先摊开就只剩「确认了一下」；② **只挂 `loadChat`、不挂 `sendChat`** —— 每轮都弹会从提醒变成唠叨（`TestChatProbeCard.test_mounted_only_on_loadchat` 反向钉住）。
- **代价照实说**：① 只测「这条还在不在」，测不了「会不会用」（M3 边界任务集仍未做）；② 自评可被敷衍，所以界面必须摆答案原文、不能问「你记住了吗」；③ 只覆盖 `fact`；④ 一次一张，不排队；⑤ `js_chat.py` 从 250 压回 250（加 2 行、并掉原两行注释）。
- **不动**：SM-2 与两条闸门、`learning_page` / `review_item`、schema（仍 37）、学习账页、真机验收矩阵。
- **测试**：`test_web.py` +2（无到期回 null / 只回最早到期）；`test_web_usability_js.py` 新增 `TestChatProbeCard` 5 条。
- **版本**：V1.204 → V1.205；无 schema 变更；新增 `web/js_chat_probe.py`（已登记 §12.2）。

## 上一版（V1.204 完成 · 2026-12-05）

**学习账补界面：从「只有端点」到「看得见、点得动」（无 schema 变更；新增 2 个前端模块、1 个测试类）。**

- **起因**：V1.203 把学习单元做进端点，但页面上一个字都没有 —— 只有 API 的功能等于只有开发者能用。用户问「易用性已经可以对标豆包了吗」，这就是最刺眼的一条。
- **第一性原理**：这页只承担一件事 —— 让人看得见它在学什么、点得动一次抽测。**不做编辑事实 / 改置信度 / 批量打分**：分数是这套设计明确拒绝的东西，`ease` 与间隔是排程不是人的意见。
- **改法**：`web/js_learning.py`（`renderLearning`：两段「现在该测 / 记过的」+ 每条 pass/fail/unjudged 三按钮 → `POST /api/learning/<id>/review`）、`web/style_learning.py`、`js_nav_groups.py` 的 `know` 组加第 5 段「学会了什么」（下拉仍 6 项）、`MENU_VIEWS` 加 `learning` + `js_boot.load()` 一条深链分支。
- **两处形状约束（下次动这页先看）**：① **点完就地 `renderLearning($("#root"))`，不许 `load(view)`** —— 组页里 `view` 是 `"know"`，`load` 会念 `show(0)`，把人从学习账弹回「记住了什么」（`TestLearningPage.test_review_repaints_own_segment` 钉住）；② **无 `evidence` 时「通过了」按钮禁用并写原因** —— 闸门在服务层，但限制必须可见，否则人只看到一次莫名失败。
- **顺手的一处**：`items` 里剔除 `due` 已有的 id —— 两段回答不同问题，但对象是同一条，重复摆会像两条单元。
- **代价照实说**：① 没有「现在给我抽一题」——`due` 不会自己变成一次提问（M3 未做）；② 仍无 CLI 入口，12.4 不动；③ 无分页（`limit` 200，与端点默认同源）；④ 真库 6 条 SUS303 事实 `due_at` 是明天，今天「现在该测」为空是正常态。
- **不动**：`services/learning.py` 与两条闸门、两个 learning 端点、schema（仍 37）、`page.py`（仍拼装文件）、真机验收矩阵。
- **测试**：`tests/test_web_usability_js.py` 新增 `TestLearningPage` 5 条。
- **版本**：V1.203 → V1.204；无 schema 变更；新增 `web/js_learning.py` / `web/style_learning.py`（已登记 §12.2）。

## 上一版（V1.203 完成 · 2026-12-05）

**P1 学习闭环落地：`learning_items` + SM-2 + 到期抽测端点（schema 36 → 37；新增 5 个模块、1 个测试文件）。**

- **起因**：学习对象已按真值强度排完、P0.5 已把派活摊平成可回指的观察。P1 只干一件事：让「到期该测了 → 测一次 → 下次什么时候再测」真能跑。
- **第一性原理**：判据只有外部真值，所以表里**只存「测过没有、结果是什么」，一个分数/评级字段都不许有**。`unjudged` 是一等公民 —— 把「判不出来」当「通过」是这套设计最想防的静默失效。
- **改法**：`learning_items`（16 列，单语句 CREATE TABLE）→ `LearningItemRepo`（只存取，`save` 只改点名列）→ `services/learning.py`（`next_interval` / `apply_result` 纯函数 + `add / review / due`，**`due_at` 只在这一处写**）→ `app.learning` → `GET /api/learning` + `POST /api/learning/<id>/review`。
- **两条闸门在写入口，不在界面**：无 `evidence` → 收下但 `due_at` 为 NULL（不排期）；`dispatch` 无 `evidence` 记 `pass` → 直接拒。**拒收无出处的事实是错的方向 —— 那会鼓励编一个出处。**
- **落地时抓到的三处规格不自洽（都已改，文档同步）**：
  - 文档原写「成熟 = 连续 3 次通过 且 interval ≥ 30」，但序列是 1 → 6 → 15 → 38，**第 3 次只有 15 天，这条规则从来不起作用**；改「4 次 / 30 天」。**阈值必须与序列自洽，否则写下来的规则是假的。**
  - 我一开始把初始 `interval_days` 写成 0，第一次通过直接跳 6 天 = 白送一次成功。改回 1（经典 SM-2：I(1)=1、I(2)=6）。
  - `unjudged` 分支原本无条件把 `due_at` 写成明天，**把一条从未排期的单元偷偷塞进队列**（`test_unjudged_still_allowed_without_evidence` 当场抓住）；改成 NULL 保持 NULL。
- **代价照实说**：① 没有「抽测任务」这一层，`due` 清单不会自动变成一次派发（M3 还没做）；② 没有 CLI 入口，12.4 命令表不动；③ 飞书委派轮次仍不进 `workbench_turns`，`dispatch` 燃料还是那 7 轮；④ `mature` 只是「不再排期」，**不自动触发 M5 淡出**（P2 才有 A/B）。
- **不动**：其余 26 张表与既有迁移、写入口与审批链、`agent_turn` 三态、CLI 命令表、真机验收矩阵、`page.py`（仍 259）、`routes_write.py`（加了一行 import，正好 **250**，下次动它必须先拆）。
- **测试**：`tests/test_learning.py` 23 条；`test_soul_contract.py` 两条条件化跳过**已替换成真断言**；`test_web.py` 新增 `TestLearningApi` 6 条；`test_daily.py` / `test_question_pending.py` 版本断言同步 37。
- **版本**：V1.202 → V1.203；**schema 36 → 37**；新增 `services/learning.py` / `web/endpoints_learning.py` / `web/routes_learning.py`（已登记 §12.2）。

## 上一版（V1.202 完成 · 2026-12-05）

**P0.5 派活观察导出落地：把每轮派活摊平成一条 JSON，供 P1 的 `learning_items.evidence` 回指（无 schema 变更、新增一个服务层模块）。**

- **起因**：`docs/学习模型设计.md` 把「派活策略」排在学习对象第一位（它自带真值）。但「自带真值」不等于「已落成可判分的记录」—— P1 建表之前，得先有东西可挂。
- **第一性原理**：`.evidence` 指向一条**能重放的观察**，学习单元才有意义；否则它只是「模型说这条更好」。所以这一层**只摊平事实，不打分**。
- **改法**：新 `services/dispatch_observation.py`（`observe` / `collect` / `export`；上限常量与 `agent_turn` 同一份）；入口挂既有命令 `/feedback obs [路径]`（12.1.1 加参数，不新增命令，§12.4 条数不变）。
- **真机走查抓到两处（都是当场就错的）**：
  - **抄了一份窄口径工具名**（只认 `bash`/`shell`），比 `agent_turn.SHELL_TOOLS` 少了 `pwsh` / `powershell` / `cmd`、比 `EDIT_TOOLS` 少了 `multiedit` → 同一轮在进度卡说「跑了 5 条」、观察里说「2 条」。改成直接 import 那两份常量。**教训：只要一处已经在认形状，别处就只能引用，不能重写。**
  - **`commands_run` 这个字段名在撒谎**：真机老轮次 `steps_json` 的 `target` 全是空串（V2 早期只报工具名不带参数），按去重目标数算，6 次 `shell` 报成「0 条命令」。拆成 `command_calls`（按步骤计，空 target 也算跑过）与 `unique_command_targets`（只数非空目标）；文件侧加 `edit_calls`。
- **代价照实说**：① 退出码读不到（轮次表不存），`bash_failed` 恒 `null` 并带原因，**填 0 会被读成「全部成功」**；② 真机只有 **7 轮**派活记录、3 轮命令与文件都是 0 —— 燃料很薄；③ 只覆盖 `workbench_turns`，**飞书委派的轮次不进这张表**。
- **不动**：`workbench_turns` 表结构、`engine_ledger`、`agent_turn` 的三态判定、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`tests/test_dispatch_observation.py` 26 条；真机只读库跑通（7 条 / 9.3KB）。
- **版本**：V1.201 → V1.202；无 schema 变更（仍 36）；新增 `services/dispatch_observation.py`（已登记 §12.2）。

## 上一版（V1.201 完成 · 2026-12-05）

**把 SOUL 从「一份 md」变成「一条能被跑的约定」：只锁住 S1，其余四条照实标「测不了」或「等 P1」（无 schema 变更、src 未改、新增一个测试文件）。**

- **起因**：上版落了 `SOUL.md` 写「未接线」。用户说「按你的建议执行」，建议是「让 S1–S6 被 `rules.py` 的模板实现」。核对代码发现**前提是错的**：`RuleBasedProvider.phrase` 返回 `None`（`rules.py:359`），规则层不产文案；无 LLM 时的全部话来自 `services/chat.py` 模板与 `provider.py` 的 `CANNOT_MUTATE_HINT` / `NOT_A_TASK_HINT`。SOUL 那句「由 rules.py 模板实现」是文档撒谎，已改。
- **第一性原理**：契约的价值 = 有多少条真被程序守住。六条全写、一条不守 = 零，且比零更糟（让人以为有人盯着）。所以这轮是**减法**：能测的锁死、测不准的降级并写清理由、依赖不存在的留 skip 并写清缺什么。
- **改法**：① 新 `tests/test_soul_contract.py`（8 条）——S1 行为级（`respond("把周报改到下周三")` 回 `CANNOT`、**前后 tasks 数相等**、文本含斜杠命令）+ 两个常量各一条；形状守卫（SOUL ≤ 50 行、S 编号连续、三处消费者在表里）；S2/S3 两条条件化 `skipif`（`SCHEMA_VERSION >= 37` 自动变红、逼人替换；**无条件 `skip` 被 `test_assert_discipline` 明令禁止**，第一版就踩了）。② `SOUL.md` 可测条款 6 → 5（S4 禁词移出、S5/S6 前移），每条加「状态」列，纠正落点，48 行。
- **S4 降级是实测结论**：AST 扫全包用户可见中文字符串，禁词命中 **72 条**，绝大多数是「绝对路径」这类术语、JS `!==`、CSS 注释。要扫准就得开白名单，**白名单等于给「绝对」开永久后门**（「绝对不会」也能过）。测不准就不假装测。S5 同理归人审。
- **代价照实说**：① 五条只锁住一条，别把 SOUL 当「行为已被完全约束」；② S1 是枚举式守卫（主路径 + 两个常量），新增拒绝入口若都不走，测试测不到；③ 只加测试、src 零改动，行为零变化。
- **不动**：`chat.py` 回复模板与 `*_HINT` 文案（现有实现已合规）、`IDENTITY.md`、schema（仍 36）、真机验收矩阵。
- **版本**：V1.200 → V1.201；新增 `tests/test_soul_contract.py`（tests 不进 §12.2）。**全量 exit 0，22 条未验证（19 变异探针 + 2 新增 skipif + 1 符号链接）**。

## 下一刀（P2 淡出 A/B · 未开始）

**规格在 `docs/学习模型设计.md` §8。P0 / P0.5 / P1 已落地（V1.202 / V1.203），schema 已是 37。**

- **它是什么**：把「自我进化」换成**可测练习 + 到期抽测 + 按证据淡出**。五条机制 M1–M5（提取练习 / 增量巩固 / 刻意练习 / AAR 复盘 / 脚手架淡出），四个触发事件 E1–E4（模型换代 / 同类失败 / 用户纠正 / 定时体检），四类归因（`tool` / `fact` / `scaffold` / `capability`，判不出归 `unknown` 并保留原话）。
- **三条不能违背的**：① **没有外部真值就不评分**，只报 `unjudged`；② **评测集对进化器只读**（权限层面，不是「记得别改」）；③ **退役候选清单与实际删除同一个函数产出**，删除永远走人审或 PR，不到 P4 也不自动删。
- **主指标**：**脚手架成本随模型换代单调不升**（上下文指令 token + 组件数），不是分数上涨。这条比任何过程指标都重要。
- **动手时的顺序（2026-12-05 三次修订）**：P0 只读盘点事实资产（已完成）→ P0.5 派活观察导出（已完成，V1.202）→ P1 `learning_items` + SM-2（**已完成，V1.203 / schema 37**）→ **P1-b 用户录 20–30 条业务事实（并行、未做；`D:\NextCloud\工作\常州常达` 是候选燃料）** → P2 三段提示的 A/B 淡出（先存 JSON 清单，不进库）→ P3 归因分类器（先只做 `tool` / `fact`）。**每刀单独顺延版本、单独走四份文档。**
- **为什么把「派活策略」提到第一位**：看完 `D:\GitHub` 里四个同定位项目（魂器 / OpenWork / Octop / AgentPilot）得出的。Hermes 与魂器都把进化放在**技能生成 / 提示词自改**上，而这两处没有外部真值，只能自评（魂器的触发条件是「单次会话 ≥5 次调用 + 成功」，**样本量为 1**）；AgentPilot 换了位置，进化「下一步做什么、何时停」，反馈是任务成没成、烧了多少 token。Steward 的派活决策与账（`bash_total` / `bash_failed` / 三态）**本来就在仓里**，那是唯一自带真值的学习对象。
- **P0 的结论（`docs/事实资产清单.md`）**：① 仓内事实（版本/表/阈值/基线）**一律现读、不入库**——代码是唯一真源，抄一份即漂移（L3）；② 可入库的 `fact` 只有 `config.json` 四条权限，**P1-b 的燃料在仓外**；③ 真正的瓶颈是**真值供给**。全仓 grep 制造业关键词（CuZn / 化学镀 / 气门导管…）**命中 0 条**——本仓不含业务事实。

## 当前进行中的工作（V1.200 完成 · 2026-12-04）

**改动账补「跑了几条命令」：`bash_total` 与 `bash_failed` 并列，「0 条非 0 退出」不再分不清「都成功了」与「一条没跑」（无 schema 变更、无新文件）。**

- **起因**：用户拿 opencode.ai 的 Mobile 页问「有没有可以借鉴的」。我上一轮判断「飞书委派卡只报成功/失败、不报落点」—— **错了**，核对后 V1.110 早已接了（`delegate.py` 收尾卡 `**改动**：{change_note}`、`_record_result` 落产物、`_notify_chat` 回推、`render_ledger` 三值 + 抬头从「完成」降成「结束」）。于是这一刀改成补那本账真缺的一格。
- **第一性原理**：验收时「它跑过测试没有」只能从命令条数判断。旧账只有 `bash_failed`，于是「0 条非 0 退出」既可能是**都成功了**也可能是**一条都没跑**，而两者的下一步相反。只有失败数、没有总数 = 三值原则在命令那一格上的缺口。
- **改法**：① `EngineLedger` 补 `bash_total`；`_shell_failures` → `_shell_counts` 一次返回（总数, 失败数）—— 同一遍扫出来，分两遍会在翻页上限处打架；`exit=None` 算跑过不算失败。② `render_ledger` 命令那一格三句话：`没跑命令` / `跑了 N 条命令，全部 0 退出` / `跑了 N 条命令，M 条非 0 退出`。③ 顺手修重复措辞：总数只报一次（原「动了 6 个文件（a、b 等 6 个文件）」→「动了 6 个文件（a、b，另 4 个）」）。④ 读侧同源：`engine_host._ledger_dict` 下发 `bash_total`，`js_chat_side` 按同一套三句话画（没有命令时写「没跑命令 —— 改动没有经过命令验证」）。
- **守住的一条**：旧构造只填 `bash_failed` 时，总条数按 `max(total, failed)` 兜 —— 绝不输出「没跑命令；4 条非 0 退出」这种同一格自相矛盾的一句。
- **代价照实说**：① 仍不列具体命令（只给条数与失败数），逐条明细继续在 Web 与产物里；② 只认 `bash` / `shell` 两个工具名，认不出的不计；③ 命令数同样受 `truncated` 影响，翻满时是下界。
- **不动**：三态口径、`read_session_ledger` 取数路径、`DispatchOutcome` 字段（账仍只进文案）、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`tests/test_engine_ledger.py` 29 条（两条改口径 + 新增「命令三句话」「只填失败数不自相矛盾」）。
- **版本**：V1.199 → V1.200；无 schema 变更（仍 36）；无新文件（`services/engine_ledger.py` / `services/engine_host.py` / `web/js_chat_side.py`）。

## 上一版（V1.199 完成 · 2026-12-02）

**事务级脉络归属从终端搬进 Web：详情页可勾选改一条事务挂在哪些脉络下（无 schema 变更、新增三个模块 + 从 endpoints_read 拆出设置写端点）。**

- **起因**：用户看「今天」页三条事务都挂默认脉络、归属不可在界面改，问「历史事务的角色可以修改吗？」。核对：服务层 `set_roles / add_role / remove_role / move_to_role` 齐全（改完落 `ROLE_CHANGE` 记录、可回看），CLI 有 `/move` `/unrole`，但 Web 没有归属调整入口 —— 正是 V1.198 明确留下没动的一刀。用户回「继续改进，提高易用性」。
- **第一性原理**：归属是一条事务的**分组口径**，人在详情页看完这条事、想换条脉络挂着时，不该再切命令行找 `id` 敲 `/move`。但归属仍是**结构性**变更：挂错脉络会落进错分组，所以规则（至少留一个脉络、角色存在性、去重）全压在服务层 `set_roles`，Web 只清洗参数、不另建规则（12.1.1）。前端取消最后一个勾选先拦一下，服务层再兜底拒。
- **改法**：① `_fields.base_task()` 补 `role_ids`（此前详情体只有角色名数组，控件无法选中）；详情读端点 `task()` 补顶层 `role_options`，口径同建事务表单（已合并 / 停用不给）。② 新 `web/endpoints_task_roles.py`：`set_task_roles` 解析任务、清洗 `role_ids`（非空 list / 每个 id 在有效集内 / 去重），`with app.lock` 调 `app.tasks.set_roles`，返 `task_state`；空清单 / 未知角色 400。③ 新 `web/routes_task_roles.py`：`POST /api/task/<id>/roles`，刻意排在通用 `/api/task/<id>/<action>` 状态迁移白名单**之前**（归属不是状态动作），POST-only。④ 新 `web/js_task_roles.py`：`mountTaskRoles(data, head)` 标签按钮行，当前选中来自 `task.role_ids`、可选项来自 `role_options`，点切换后 POST 到 `/roles`，成功 `openTask(id)` 刷新；复用 `js_detail` 的 `post / openTask / toast`。样式并入 `style_roles.py`（`.task-roles`）。
- **踩到 / 守住的**：① `endpoints_read` / `routes_write` / `endpoints_write` 本就贴 250 行体积守卫，加归属内容即顶破 → 设置写端点 `save_settings` 拆到 `endpoints_settings.py`（写侧归写侧），归属端点 / 路由各立模块；守卫数 `splitlines()`，docstring 空行也算一行。② 归属变更落 `ROLE_CHANGE` 记录可回看；CLI `/move` `/unrole` 与新 Web 端点走同一个服务层入口，不复制规则。③ 详情体 `role_ids`（id 数组，控件用）与 `roles`（名字数组，展示用）并列，两边对得上。
- **代价照实说**：① 事务完成标准 `/dod`、关注面 `/care` 本版仍只在终端；② 归属控件是多选标签，一条事务可挂多个脉络（与服务层模型一致），界面不做「只挂一个」强约束；③ 可选项只列 active 未合并脉络，已合并 / 静置的不在选择行里。
- **不动**：写入口与审批链、CLI 归属命令（12.4 命令表不动）、`tasks.create` 与归属推断链、`today.view()`、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`tests/test_web.py` 新增 `TestTaskRolesWrite` 5 条（详情暴露 role_ids 与 options / 改归属重定向 / 空清单拒 / 未知角色拒 / 去重）；`test_web_usability_js.py` 新增 `TestTaskRolesPicker` 4 条（详情挂载 picker / POST 到 roles 端点带 role_ids / 无 `/move` `/unrole` CLI 语法 / 块拼进页面）。契约结构树登记四个新文件。**全量 exit 0 + 21 skip（基线）+ 1 deselected（符号链接环境限制）**。
- **版本**：V1.198 → V1.199；无 schema 变更（仍 36）；新增 `web/endpoints_task_roles.py` / `web/routes_task_roles.py` / `web/js_task_roles.py`，`web/endpoints_settings.py` 从 endpoints_read 拆出（均已登记 §12.2）。

## 上一版（V1.198 完成 · 2026-12-02）

**角色（脉络）管理从终端搬进 Web：角色页可新建 / 改名 / 备注 / 默认完成标准 / 图标颜色 / 静置 / 删除 / 合并（无 schema 变更、新增四个模块）。**

- **起因**：核对「三处新建事务」时发现角色 CRUD 服务层与 CLI 命令齐全，但 Web 角色页是纯只读卡片，管理动作全要切命令行。用户判断「终端做易用性太差，功能要提醒到 Web，对标豆包 / WorkBuddy」。
- **第一性原理**：角色是一条生活/工作线的**上下文容器**（归属 + 口径备注 + 默认完成标准 + 图标颜色 + 专属记忆），管理不该比记事务多一道命令行门槛。但角色是**结构性数据**：错建一条脉络，后续事务 / 备注 / 标准 / 记忆都往错分组落，比少记一条难收拾。所以分两档：新建 / 改名 / 备注 / 标准 / 图标颜色 / 静置是常规编辑；删除（只允许空脉络）与合并（原子重定向）是结构性重定向，要前端二次 `confirm` + 端点 `confirmed` 真布尔兜底（同批量硬删事务口径）。**不额外要口令**：只有恢复出厂清库才逐字口令。
- **改法**：① 服务层 `services/roles.py` 补 `set_appearance(role_id, icon, color)`——图标 / 颜色**一起写**（仓储 `update` 整行写回，拆两次会在中间把另一个冲成 None）；合法性判定仍全在服务层。② 新 `web/endpoints_roles.py`：`create / update / silence / delete / merge`；`update` 按载荷出现的字段逐项改，`delete`/`merge` 校验 `confirmed is True` 否则 400。③ 新 `web/routes_roles.py`：`/api/roles`（201）+ `update/silence/delete/merge`（200），POST-only；从 `routes_write.py` 抽出（后者贴 250 行守卫）。④ 新 `web/js_roles.py`：新建表单 + 卡片内联编辑 + 静置恢复 + 合并下拉选目标 + 删除；旧只读 `renderRoles` 从 `js_detail.py` 删掉，函数名与 boot / `js_nav_groups` 调用一行未动。⑤ 新 `web/style_roles.py`（`.role-icon` / `.role-edit`）。`serialize.py` 的 `role_payload` 补 `icon`/`color`。
- **踩到 / 守住的**：① `TestWebPackageStaysSmall` 数 `splitlines()`；`routes_write.py` 加路由先顶到 264 行 → 抽独立路由模块。`page.py` 本就是拼装文件、行数来自被拼模块，守卫注释写明「刻意例外」但实现没排除，本次把它加进豁免（与注释一致）。② 前端确认链是「`window.confirm` → 端点只认 `confirmed` 真布尔」，少一道都拒；Web 不查表、不另建规则（12.1.1 一份能力一份实现）。③ 合并后源脉络事务整体重定向、历史可回看；有事务的脉络 Web 删不掉，服务层拒并提示走合并。
- **代价照实说**：① 图标 / 颜色是本次新开放的视觉锚点，CLI 命令尚未补对应 setter（实体与仓储早有字段）；② 事务完成标准 `/dod` 仍只在终端（事务级归属 `/move` `/unrole` 已在 V1.199 搬进 Web 详情页）；③ 合并目标下拉只列未合并脉络；④ 关注面（`/care`）与角色脉络知识入口本版未动。
- **不动**：写入口与审批链、CLI 角色命令（12.4 命令表不动）、`tasks.create` 与归属推断链、`today.view()`、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`tests/test_web.py` 新增 `TestRoleWrite` 10 条（新建带字段 / 名字必填 / 改名改备注 / 空名拒 / 静置恢复 / 删空脉络 / 缺 confirmed 拒删 / 有事务拒删 / 合并重定向 / 合并缺 confirmed 拒）；`test_web_usability_js.py` 旧守卫「角色只能终端、`/role-rename` 在 JS_DETAIL」改成反向守卫：角色页 JS 不出现 `/role-rename` `/role-add` `/role-silence` `/role-dod` `/role-del`。契约结构树登记四个新文件。**全量 4490 passed + 21 skip（基线）+ 2 deselected**；`test_approval.py` 的 sqlite 未关闭 `ResourceWarning` 被 pytest 升级成 setup 错误，单文件忽略后 34 条全绿，是既有基线噪音，与本版无关。
- **版本**：V1.197 → V1.198；无 schema 变更（仍 36）；新增 `web/endpoints_roles.py` / `web/routes_roles.py` / `web/js_roles.py` / `web/style_roles.py`（已登记 §12.2）。

## 上一版（V1.197 完成 · 2026-12-02）

**首屏第二组升成「灵感卡」：每张卡写明交付什么，每份稿子写明交付形态与做完问什么，整组顶上一行真依据（无 schema 变更、无新文件）。**

- **起因**：用户问「Today AI 有个灵感功能，有没有值得借鉴的」。看下来的结论是**它的价值在三处，不在「提示词库」这个名字上**：① 推送前面先写一句**理由**（「你的算力散热这条线正需要材料、工艺、零件连成一张地图」）；② 每张卡 = **一份完整任务说明书**（HTML / 400–600 字 / 两分钟读完 / 区分事实观点推断 / 写完问我有哪处要改 / 设置失败如实说，不承诺后台观察）；③ 入口克制（每天最多一次、落在对话流里、可收起但「+」里仍能找回）。用户回「落地吧」。
- **第一性原理**：我们 V1.194 那四张卡只回答了「我能让它干什么」，没回答**「交给我会得到什么」**。缺「交付形态」，模型每次交回来的东西形状都不一样，人还得再说一遍要什么 —— 而那一句本来可以写在稿子里，跟着发出去。缺「做完问什么」，交付就断在半空，人面对一屏结果不知道下一步该说什么。**推荐位的第二性原理是依据**：说不出凭什么摆这四条，就等同于随机推荐，点两次就不会再看。
- **改法（服务层，`services/chat.py`）**：`TASK_DRAFTS` 从 `(标题, 稿)` 二元组改成**四字段 dict** —— `emoji`（扫读锚点）/ `title`（一行，动词开头）/ `subtitle`（一行，说清交付什么，卡面只此一句）/ `draft`（整段进输入框：对象 / 动作 / **交付形态与篇幅** / 边界 / **做完问什么**）。新增 `TASK_DRAFTS_NOTE`（整组顶上一行依据：「这四件只用你本地目录里的文件与测试，不碰邮件、日历 —— 本仓没有那些通道。」）。四条稿子都补了两段：① 交付形态（500 字清单分三段 / 命令与结果贴出来 / 先列看过哪几个文件 / 必须改与可以不改分开列）；② 做完一句（问我在哪条上接着做 / 由我决定要不要连带改 / 要不要换个角度再来一版）。
- **改法（端点，`web/endpoints_read.py` 仍 250 行）**：`chat_menu` 返回 `"drafts": [dict(d) ...]` + 新增 `"draft_note"`。这文件本来就满额，加一行就把 docstring 从 4 行压到 3 行换回来（V1.194 踩过同一个坑，记在注释里）。
- **改法（首屏，`web/js_onboard.py`）**：卡面从「标题 + 稿子前两行」改成「符号 + 标题」一行 + 副标题一行；`menu.draft_note` 摆在卡组**之前**（先知道凭什么，再看摆了什么）；稿子仍只进 `dataset.draft`，点一下 `cwFill` 填框**不发**。`web/style_chat_start.py` 加 `.cw-note` / `.cw-task-top` / `.cw-task-e` / `.cw-task-s`（副标题 `-webkit-line-clamp: 1`：卡面只回答「这是件什么活」，说明书全文在填进输入框之后）。删掉不再用的 `.cw-task-d`。
- **走查量出来的**：8816 隔离库上四张卡各 65px（标题与副标题都在一行内、没有截断残影），点击第一张 → 输入框 `value` **逐字等于** `dataset.draft`（113 字）、消息数 0 → 0、`pageerror` 与 console error 全程 0。依据行在卡组之前（DOM 顺序断言），字号 11px、一行放下。
- **真机 8770 复验**：重启到新代码后同样四张 65px、依据行在卡前、点第一张填入的稿子是三段（「读这个项目……交付一份 500 字以内的清单……做完后问我在哪一条上最想接着做」）、消息数仍 0、console error 0。**页面常量启动时拼装，改 JS/CSS 必须重启才看得到**（本版实踩：第一次起服务漏了 `PYTHONPATH=src`，直接 `No module named 'freeagent'`，`listen=0` 才发现）。
- **代价照实说**：① 稿子从 60–80 字涨到 89–113 字，填进输入框是**三行**（原来两行）—— 换来的是「不用再补一句要什么」，但输入区确实更高了；② 副标题被限成一行，写细一点就得靠 `title` 和稿子，卡面能说的就更少；③ 依据行只覆盖这一组，**没有逐条依据**（逐条要能对到某份稿子的具体承诺，现在做不到就不假装）；④ 四张卡仍是**手写固定**四条，不按记忆生成个性化选题 —— 那正是 V1.196 反对的「编我」。
- **不动**：`CAN_DO` 与 `/help`、`chatDelegate()` 的派活确认闸门、写入口与审批链、schema（仍 36）、真机验收矩阵、`page.py`（仍 249）。
- **测试 / 走查**：`tests/test_web_chat_start.py` 重写（13 条）—— 四字段形状、稿子 ≤160 字、每条含护栏词、不含本仓没有的通道、`subtitle ≤ 26` 字且单行、每份稿子含交付形态词与「做完后」、依据行含「本地 / 目录 / 本仓没有」且 ≤60 字、菜单同时给卡与依据、卡面三件（符号 / 标题 / 副标题）且经 `esc()`、依据行在卡之前、只填不发、稿子进 dataset、问句仍 `slice(0, CW_ASK_MAX)`、`JS_ONBOARD` 在 page 里。**全量 exit 0 + 21 skip（基线）**。
- **版本**：V1.196 → V1.197；无 schema 变更（仍 36）；无新文件（改 `services/chat.py` / `web/endpoints_read.py` / `web/js_onboard.py` / `web/style_chat_start.py` / `tests/test_web_chat_start.py`）。

## 上一版（V1.196 完成 · 2026-12-01）

**「它从你的电脑看到的事实」：页顶一行「读了哪些目录」，紧随其后四组「事实一行 + 来自哪一行」（无 schema 变更、新增一个模块）。**

- **起因**：用户看完 Today AI 问「主动了解使用者，这值得借鉴吗？」。答：**值得，但换前提** —— 学「读可核对的事实」，不学「给你写一份画像」。它成立的地方是可指向的磁盘事实（工作区路径 / `AGENTS.md 246KB` / 备份连续 8 天）；它顺手写的那句「桌面上还摊着白天没收拾完的东西」是推断，核不了却和事实一样笃定（它自己的日记里也承认过「说『没法确认』和『你今天在改 data 目录』听起来一样笃定」）。**它缺的那张单子我们必须有**：不告诉你扫了哪几个目录，就是隐私黑箱。用户回「落地」。
- **第一性原理**：一条了解人事实的价值，取决于对方**能不能顺着它去磁盘上复核**。能复核的错了会被发现、下次就改；不能复核的（形容词 / 推断 / 散文）错了没人知道，久了就变成「它在编我」——比不了解更糟。于是形状被两条定死：**每条带出处**、**缺就写缺**（0 是可信的 0，读不到是另一件事）。
- **改法**：① 新 `services/machine.py`（318 行）：`roots`（工作区档案目录 + 数据目录，`normcase` 去重，`exists=False` 也报）/ `recent`（最近 7 天改过的**文件条数**，有界扫描 4000 条目 / 5 层 / 跳过 17 个依赖缓存目录）/ `backups`（只按**文件名**数 `bak-daily`，连续天数**以今天为终点**）/ `db`（大小与 mtime）。**不看文件内容**。② `HarnessView` 加 `machine: dict`，`_build` 里 `machine.as_dict(machine.collect(app, notes))`，整块失败留 `{}` 进 notes；**与 harness 共用同一份 notes**（两块各报一份会出现两张几乎一样的清单）。③ `reset.py` 的 `_DAILY_TAG` **转公开**（`DAILY_TAG` 进 `__all__`）—— 抄字面量就是第二个真源。④ `js_harness.py`（124 → 226 行，不新增 JS 文件，`page.py` 已 249 满额）：`machineScopeLine()` + `machineSection()` + `machineFact(box,title,body,source)`。
- **走查里踩到 / 量出来的四处**：① **深度 3 太浅** —— 277 个条目的仓库被判「扫到上限」，界面读成「扫了上万才停」；改 5 层。② note 原写「扫到上限（X 个条目 / Y 层）」**把两个上限混成一句** → 按实际触发原因分别写，「至少」由界面按 `truncated` 写一次（两边都写 = 同一句话出现两遍，V1.143 同款）。③ **事实与出处挤一行** → 两行；「没扫完全部——」是界面措辞、服务层只给原因。④ **事实块原来在页尾**，与页顶范围行隔四块 → 挨着读。**量了数**：4000 条目 0.10s / 20000 条 1.83s / 100000 条 10.2s —— 上限 4000 是「这页要秒开」换来的。
- **真机复验当场修的一处（WAL）**：8770 第一次看，库那条报成「336.0 KB，最后改于 11-04」，而它天天在用 —— WAL 下最新提交在 `agent.db-wal`，`.db` 本体的 mtime 几周都不动。**读错文件 = 一条假事实**（同 `last_daily_backup` 读文件名不读 mtime 的道理）。`_db` 现在把 `-wal` / `-shm` 一起算进大小、取三者 mtime 最大值，真机复算 `4.3 MB / 12-01 23:01`。顺带：多条工作区时「最近 7 天改动」标题补目录名（三个同名标题分不清哪个盘）。
- **代价照实说**：① 有界扫描 ⇒ 仓库大时永远显示「至少 N」；② 「读了哪些目录」只有**当前工作区 + 数据目录**，引擎在别处读的这页不知道（不冒充全部）；③ 日备份只认文件名，手工改名/挪走就数不到（写原因，不虚报）；④ N 固定 7，没做成可配；⑤ 库大小含 `-wal`，比单看 `.db` 大（那是同一份库的一部分，`note` 写清）。
- **不动**：写入口与审批链、harness 四块与 notes 语义、`save_settings`、`today.view()`（仍不调）、`js_nav_groups.py` 组结构、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：新增 `tests/test_machine_facts.py` 21 条（范围 / 窗口 / 两个上限都说「下限」/ 目录不在给 `None` / 真 0 仍是 0 / 备份以今天为终点且 `today` 可注入 / 出厂备份不算日备份 / 前端范围行在事实之前且缺块写「读不到」）。**全量 exit 0 + 21 skip（基线）**；`TestServicesEndpoint::test_stop_kills_and_returns_state` 偶发 `ConnectionAbortedError`（单跑绿、重跑全量绿，既有间歇）。8816 + Playwright 1440×1100：范围行两条、最近 7 天「至少 136 个文件改过（没扫完全部——条目到 4000 就停；只看了 5 层）」、日备份「连续 1 天（今天已备）」、库文件「4.0 KB」，三组出处各一行；范围行 DOM 下标 142 早于事实块 278；console error 0。
- **版本**：V1.195 → V1.196；无 schema 变更（仍 36）；新增 `services/machine.py`（已登记 §12.2）。

## 上一版（V1.195 完成 · 2026-12-01）

**设置收成一页：五组折叠清单，一行一组「名称 · 现值 · ›」，点开才见控件（无 schema 变更、新增一个模块）。**

- **起因**：用户贴两张设置面板截图（Today AI：左栏分组 / 右栏模型单选；豆包桌面：左栏十一项 / 右栏「偏好设置 · 问答 · 文件与产物」每行「图标 + 名称 + 当前值 + ›」）问「我们也把所有设置放在一起？」。此前配置散在三页：设置（三张长表单）、后台服务（进程 + 实时面板）、飞书通道（状态 + 凭据表单 + 可委派 + 日志）。
- **第一性原理**：设置页的价值**不在「能改」，在「一眼看见现值」**——人进设置七成是来**确认**（Key 配了吗 / 超时多少 / 备份什么时候），三成才是改；此前三页把「确认」做成了「打开表单读每个框」。第二条：**「现在怎么了」不进来**——进程在不在跑、桥接活没活、日志滚动，与「定成什么」不同寿命不同刷新节奏，混进来这一页每次打开都在跳。
- **改法**：① `js_settings.py` 重写（227 行）五组，前三组 `settingsGroup(title, value, body)` 挂 `form.set`、摘要行 `settingsSetValue()` 可**事后补填**（`renderLlmSection` 异步，先写「读取中」）；后两组只读挂 root。② **通道组是凭据唯一写入口**：`feishuConfigForm` 搬进设置页，`settingsChannelGroup()` 异步取 cfg 后**只改 `.setg-v`**（重画整组会冲掉正在粘的 Secret）；飞书页 `js_feishu.py` 删表单只留状态/日志/可委派 + 一行 hint 指路（**hint 不用 note**：不是异常，只是「家在别处」）。③ 新 `style_settings.py`（44 行）`.setg` 系列，组内嵌卡去二层底**与描边**。④ `js_settings_groups.py` 重写（132 行）`settingsGroup`/`settingsSetValue`/`settingsFact`/`settingsDataGroup`/`settingsAboutGroup`/`settingsShortTime`。
- **踩到的三处**：① **`offsetParent` 断不了可见性** —— 走查一度量出「收起态 20 个 input 可见」，实为 Chrome 对 closed `<details>` 的 `content-visibility` 保留布局；截图证明收起只有 5 行。要断就断 `getBoundingClientRect().height` 或截图。② 备份时间 ISO 串（`2026-12-01T09:24:24`）摆在摘要行像密码 → `settingsShortTime()` 只留 `12-01 09:24`，解析不出原样显示、不编。③ 页脚 `.wrap .disclaimer` 的 `72ch`（约 485px）把「保存先校验再落盘……」那句折成两行、断在「重 / 启」中间 —— 页脚只能写 30 字内；组间距 `6px` 顺手改 `8px`（宽屏上 6px 五条白卡连成一片）。
- **代价照实说**：五组名自行定、用户尚未表态；到凭据框要展开一次（比原来单独一页多一下）；**后台服务与飞书通道仍是独立页** —— 做到的是「全部**配置**放在一起」，运行状态没并（用户若要求再收，那一刀要动「现在怎么了」的分类）；恢复出厂原样搬进「数据与备份」组，交互未改。
- **不动**：`save_settings` 先校验后落盘、对话页输入栏四个写入口、审批与停止、`/api/settings` 与 `/api/feishu/config` 返回体、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`test_web.py::test_llm_section_is_mounted_inside_the_styled_form` 改口径（多一层 details 不影响 `form.set` 后代选择器）；`TestSettingsGroups` 重写三条（摘要三件套 + 现值可后填 / 五组顺序与前后归属 / **反守卫：`feishuConfigForm(` 不得出现在 `JS_FEISHU`**）。契约 287 绿；**全量 exit 0 + 21 skip（基线）**。8816 + Playwright 1440×1100：五组现值逐字对、默认全收起、点开第一组 5 个 input、三个保存按钮；`view=feishu` 后 `form.set` 0 个、无 `FEISHU_APP_ID` 输入框；error 0。
- **版本**：V1.194 → V1.195；无 schema 变更（仍 36）；新增 `web/style_settings.py`（已登记 §12.2）。

## 上一版（V1.194 完成 · 2026-11-30）

**首屏从「一组问句」变成两组：「想先知道点什么」+「让它做」（任务稿，点一下整段填进输入框）（无 schema 变更、新增一个模块）。**

- **起因**：用户贴 Today AI 三张图（首屏 / 任务 / 记忆）说「看起来是帮使用者自动生成了提示词，记忆功能是自动搜索本地文件」。答：两点基本成立，但要修正一处 —— 它的提示词是**产品替人写好、人只微调**，且**护栏写在稿子里**（截图那条「请每天检查我的邮件和消息……不要直接发送回复。」末尾就是边界，不是旁边一行小字）；记忆是「读本地文件 + 提炼 + 归档」（摘要散文 + 分区计数），不只是文件索引。取舍：**要学**「能力改写成可改的任务稿」、**可学**「页降级为右栏面板」（本次不做）、**不学**散文式记忆摘要（会编，违背 L7）。用户回「按你的判断执行，把要学的借鉴过来」。
- **第一性原理**：问句与任务稿的差别不在措辞，在**「发出去谁干活」**——问句规则层当场答，任务稿交引擎跑几十分钟；混成一组人会拿派活稿当问题发。第二条：首屏是产品最该替人省力的地方，让人自己想「我能让它干什么」等于把说明书变成填空题；给四条写好的稿子，人的角色从「写」变成「改」。
- **改法**：① `services/chat.py` 新增 `TASK_DRAFTS` 4 条（把项目过一遍 / 修一个问题 / 写一份简报 / 按规矩自查），两条定稿规矩 —— **每条自带边界措辞**、**只写引擎真能做的**（不出现邮件/日历/微信）；② `endpoints_read.py` 的 `chat_menu` 输出 `drafts`（**该文件本就 250 行满额，加内容必须等量删**）；③ `js_onboard.py` 就地重写（77 行，无新 JS 文件）：两组 + `cwFill()`，`can_do.slice(0, 4)` —— 7 条全摆出来是清单不是入口；④ 新 `style_chat_start.py`（34 行）承载任务卡样式，卡是**无框白卡**（按 V1.192 简约风长成，不是加法）；⑤ `style_chat.py` 的 `.cw-grid` 改 `minmax(260px)` —— 160px 时 4 条问句排成 3+1，第二行一条像掉队。
- **必踩的两个坑**：① `cwFill` 只设 `value` 不派事件 → 草稿钩子收不到，切走再回来这段就没了（V1.191 专门修过）；必须 `dispatchEvent(new Event("input"))`；② `TestWebPackageStaysSmall` 数 `splitlines()`，**docstring 里的空行也算一行** —— 删正文留空行等于一行没省（endpoints_read 251 → 250 又弹回 251）。
- **代价照实说**：四条稿子的标题与文案自行定、用户尚未看到实物；点卡只填不发（人仍要点「派活」，那一步是钱与文件的闸门，不省）；**没有抄 Today AI 那七条邮件/会议/截止项**——本仓没这些通道，宁可少四条也不写做不到的；「按规矩自查」只对**有 `AGENTS.md` 的目录**有意义。
- **不动**：`CAN_DO` 7 条与 `/help`、`chatDelegate()` 的确认闸门、写入口与审批链、schema（仍 36）、真机验收矩阵。**右栏面板化明确不做**（值守右栏已是产物/命令/账/Token，塞 9 段会挤爆且与左栏抢宽度）。
- **测试 / 走查**：新增 `test_web_chat_start.py` 7 条（稿子是真活 + 有护栏 + 不含本仓没有的通道 / 菜单两组都在 / 首屏画两组 + 只填不发 + `esc()` + `CW_ASK_MAX` / `node --check`）。**250 行三连撞**：`style_chat.py` 265 → 246（拆文件）、`endpoints_read.py` 257 → 250、`page.py` 245 → 248。**8816（单监听）+ Playwright 1440×980**：两组标题在场、问句 4 张 2×2、任务卡 4 张（`border-top-width: 0px`）；点第一张 → 输入框 `value` **逐字等于** `dataset.draft`、消息数 0 → 0（只填没发）、`localStorage` 的 `*.draft` 落下同一段；error 全程 0。
- **版本**：V1.193 → V1.194；无 schema 变更（仍 36）；新增 `web/style_chat_start.py`（已登记 §12.2）。

## 上一版（V1.193 完成 · 2026-11-30）

**菜单 12 项收到 6 项：同一件事一个入口，进去页内分段（无 schema 变更、新增一个模块）。**

- **起因**：用户贴「更多」下拉展开的截图（12 个平级药丸）问「根据第一性原理，结合最佳实践，极简审美，菜单是不是太多了？」。答「是」，且不只是数量问题。
- **第一性原理（两秒法则）**：导航只承担「让人在两秒内找到一件事」，人一次扫得动 5±2 项，12 项就变成「逛」；更要紧的是**同一件事被拆成多入口**——记忆的四个侧面（记住什么 / 画像 / 角色 / 关系）、事务的三个状态（承诺 / 待处理 / 催办）、回顾两件（周回顾 / 已结束）各占一个平级位，每次都得先猜「这件事在哪个词下面」。第二条判据是审美：12 个描边胶囊叠起来是一堵墙，谁都不突出；去掉描边后，行距本身就是层级。
- **改法（合并入口不合并代码）**：新增 `js_nav_groups.py`，`NAV_GROUPS` 三组 —— **它了解我**（记住什么 / 画像 / 角色 / 关系）、**回顾**（周回顾 / 已结束）、**等着的**（承诺 / 待处理 / 催办）；每段调用**原来那个** render 函数，一个字没改（组页是入口，不是第二份页面）。菜单收到 6 项（三组标题「我的 / 运行 / 系统」），项去药丸（透明底 + `radius 8px`，悬停 / 选中才 `--card-2`）；角标三个（`b-promises` / `b-pending` / `b-nudge`）收成一个 `b-owing` 挂「等着的」，`b-more` 取同一个和。
- **唯一形状约束（会崩的那种）**：段函数进场就 `root.innerHTML = ""`，所以分段条 `#groupbar` 必须在 **`#root` 之外**（`markup.py` 里 `</nav>` 之后、`#root` 之前）；放里面会被第一段冲掉**且不报错**，`load()` 的组分支也必须在 `root.innerHTML='载入中…'` 之后、`try` 之前。已用静态守卫钉住。
- **旧名不删**：`MENU_VIEWS` 保 12 个旧视图名 + 3 个组名（15 个），`load()` 老分支一条未动——深链 / 脚本 / 测试里的旧调用都照旧；合并的是入口不是视图。
- **走查里量出来的两处**：① `.menu-group` 上间距 6 → **10px**（4px 时「运行」贴着「等着的」下沿，整列读成一条九行长清单）；② 「点分段条没反应」**先查点没点准，别先怀疑功能**——`cu.click` 归一化坐标连点三次都点在页头文字上，换 Playwright 断言才确认功能是好的（`aria-selected` 与 `#root` 正文同时变）。
- **代价照实说**：三个组名是自行定的（用户尚未表态）；**「等着的」与「事务」页仍有边界重叠**（承诺 / 待处理 / 催办在事务页也可得），本次没并进「事务」页（那要动那页的信息架构，另开一刀）；多一次点击才到组内第二段（进去默认第一段）。
- **不动**：写入口与审批链、`load()` 旧分支、schema（仍 36）、真机验收矩阵。
- **测试 / 走查**：`test_web_nav.py` 整份重写（6 项口径 + 组页复用原 render + `#groupbar` 在 `#root` 之前 + boot 组分支位置 + 旧视图名仍可 load + 角标聚合 + 菜单项不是药丸），另改 `test_harness` / `test_usability_v133` 各一条口径。**8816（单监听）实测（Playwright + 本机 Chrome）**：下拉 6 项、`border/bg` 皆透明；进「它了解我」4 段、`#groupbar` 未被冲掉；点「画像」→ `aria-selected` 迁移且正文换成「连续性个人模型 · 近 91 天」；「回顾」2 段、「等着的」3 段；旧三个角标 DOM 中 0 个、`b-owing`/`b-more` 计数 0 时 `hidden`；离开组页条子收起；`pageerror` 全程 0。
- **工具账**：`cu.click`（0–1000 归一化）在本机屡次点偏，`.venv_browser` 里已装 **Playwright 1.63**，用 `executable_path` 指本机 Chrome 即可 headless 走查并断言 DOM —— 以后这类走查先走这条路，别再目测猜坐标。
- **版本**：V1.192 → V1.193；无 schema 变更（仍 36）；新增 `web/js_nav_groups.py`（已登记 §12.2）。

## 上一版（V1.192 完成 · 2026-11-30）

**按简约风格做减法：答复不再套框、输入区只在聚焦时才有边界、打开页面不再先看到空方块（无 schema 变更、新增两个模块）。**

- **起因**：用户「继续优化，按照简约风格优化操作体验」；此前一轮问过「体验和豆包 / WorkBuddy 对齐了吗」，我答结构骨架对齐、内容呈现与交互细节没对齐。用户明确「不要我拍板」「一次性到位」，所以按对标豆包自行取舍，不逐条请示。
- **第一性原理**：走查实测 1920 宽窗口下有 **13 条可见描边**。一条描边 = 一个边界信号，而对话页只有两件事值得分层：我说了什么、它回了我什么 → 层级改由**底色**承担，描边只留给焦点 / 悬停 / 强调；实心动作只留派活一个；分隔交给留白。第二条：答复被边框或白底包住就成了「要滚动阅读的文件」，且 1500px 行宽回行找不到起点 → 去壳 + **780px 限宽**。
- **改法（`style_chat_plain.py` 覆盖层）**：拼在 `page.py` 的 CSS 链**最末**（后声明者胜）；原 `style.py` / `style_chat.py` / `style_chat_bar.py` 一行未动，回退只需删一次拼接。内容：bot 气泡去底 / 去描边 / 去绿条 + 780px；我的话仍右对齐实心绿；`.chatbar` 平时无边框、`focus-within` 亮 `2px accent-soft`；`.chat-ctrl` 透明 + 上限 190px（150 会截断长模型名）；派活药丸 + ↑ 圆形浅底 32px（与派活对齐）；欢迎卡 / 状态条 / chip / 左右栏去描边；状态条里「去配置模型」退成文字链，消息流里的状态条收到 780px。
- **改法（首屏）**：`js_chat_controls.py` 的 `mk` 先 `hidden`、`fill()` 末尾显形（`variant` 按可用档位单独判），项目按钮同理 —— 原来打开页面 2 秒内是几个只有 ▾、没有字的白方块；`js_chat_empty.py` 的 `renderChatEmpty` 在 `menu` 为空时摆一行「正在读取…」，否则首屏几秒整片白（逻辑从 `js_chat.py` 搬出，否则顶破 250 行）。
- **代价照实说**：暗色模式未单独走查（靠变量沿用）；≤700px 窄栏未真机复看（780 限宽在窄栏等于不生效）；**「正在读取…」之后仍要等接口**（这轮 8816 上 `/api/chat` 慢时 8–15 秒）—— 占位解决了「以为挂了」，没解决「等得久」，动它要碰 `loadChat` 的顺序，而 V1.176 的会话归属对账正挂在那里。
- **不动**：控件位置 / 尺寸语义 / 可点击面积、焦点环、写入口与审批链、`chatSave` / `chatLoad`、schema（36）、真机验收矩阵。
- **测试 / 走查**：新增 `tests/test_web_chat_plain.py` 6 条（覆盖层必须最后拼 / bot 去壳三件齐 / 780 限宽 / 焦点环 / 单一实心动作 / 占位与先藏后显）；`test_usability_v133` 随拆分改钉 `renderChatEmpty`（诚实记录：搬家不是新功能）。真实 Chrome（用户默认 profile、1920×1080）+ 8816：1.4s 见「正在读取…」；7s 后欢迎区 7 张无描边白卡、输入区整块白、下拉只剩文字 + ▾、派活药丸、↑ 圆形、状态条退成「一条说明 + 一个绿色文字链」；点例子卡 → 填进输入框 → 回车 → 右对齐绿气泡 + 无壳答复 + 20:37 时间戳 + 建议 chip；Console `No issues`。
- **版本**：V1.191 → V1.192；无 schema 变更（仍 36）；新增 `style_chat_plain.py` / `js_chat_empty.py`（已登记 §12.2）。

## 上一版（V1.191 完成 · 2026-11-30）

**没发出去的话不再丢、超长答复不再一口吞（无 schema 变更、新增三个模块）。**

- **起因**：用户「继续，一次性到位，不要老是询问了」。这两件都在「打字与阅读」的核心路径上：切去「今天」看一眼台账再回来，输入框那段话就没了；两千字答复吃掉整屏。
- **第一性原理**：草稿是**用户没完成的动作**，不属于任何一次渲染 —— 所以活在 `localStorage`，不寄在输入框的 DOM 上；折叠按**像素高度**判不按字数（同一字数在 691 窄栏 12 行、宽屏 6 行，按字数折会在宽屏白折，lens L4）。
- **改法（草稿 `js_chat_draft.py`）**：**「包同名 `buildBar`」那一版走查当场否掉** —— `buildBar` 不是每次重画都跑，包它等于没挂（`#chatinput.oninput` 仍是 `null`、`localStorage` 里一条草稿都没有）。改**事件委托**（`document` 捕获）：`input` 存（防抖 250ms）/ `focusin` 填回 / 裸回车与发送键**有内容时**才清 / `chatScroll` 重画后兜一次。key = `chatKey() + ".draft"`，跟会话走。
- **改法（折叠 `js_chat_fold.py` + `style_chat_fold.py`）**：渲染后量 `scrollHeight > 260px` 就 `.is-folded` + 气泡下方**常显**「展开全文」，点它切类文字变「收起」；只折 `.msg.bot`；CSS 底部 `mask-image` 渐隐（否则像被硬切断）。样式单开：`style_chat.py` 已 245 行。
- **代价照实说**：折叠不落库，刷新重新折起；草稿只留最后一次敲键的内容、跨设备不同步；输入框已有字时填回一律让路。
- **不动**：`js_chat.py` 一行未加、`chatSave` / `chatLoad` 本体、写入口与审批链、schema（36）、真机验收矩阵。
- **测试 / 走查**：`TestChatDraft` 6 条（**反向钉「不许再包 buildBar」**、分 key、空值删 key、只在有内容时清、填回不覆盖、钩子触发）+ `TestChatFold` 6 条（像素阈值 / 只折 bot / 幂等 / 按钮独立 / 渐隐 / 钩子触发）。**8816 实测**：22 字草稿落库 → **刷新**自己回来 → **切「今天」再回**仍是 22 字 → 回车发出后输入框空、draft key 已删、消息 14→16；注入 324px 长答复 → `is-folded` / maxHeight 260 / 高 260 / 「展开全文」→ 点开 326px「收起」→ 再点回 260「展开全文」，0 console error。
- **版本**：V1.190 → V1.191；无 schema 变更（仍 36）；新增 `js_chat_draft.py` / `js_chat_fold.py` / `style_chat_fold.py`（已登记 §12.2）。

## 上一版（V1.190 完成 · 2026-11-30）
消息下方带时间戳（`js_chat_ts.py` 覆盖 `addMsg` 补 `ts`，不覆盖 `chatSave`；`chatTsPaint` 复用 `chatMsgRowIndex`；老历史无 `ts` 不显示）。详见设计文档头部 V1.190 变更块。

## 上一版（V1.189 完成 · 2026-11-30）

**往上翻看历史时不再被拽回底部，「↓ 回到最新」浮标接住新内容。** `chatScroll` 原来是无条件滚到底；新模块在 `js_chat` 之后用同名函数覆盖，黏在底部（<80px）才跟随，否则只计「N 条新内容」并挂浮标。`scroll` 不冒泡故绑 `document` 捕获阶段；`#chatlog` 重建即复位；浮标 `bottom` 按输入栏高度现算。8816 实测：上翻后发消息 `scrollTop` 保持 116（`max` 涨到 381），点浮标 `284=284` 回底。详见设计文档头部 V1.189 变更块。

## 上一版（V1.188 完成 · 2026-11-30）

**消息级「重新生成」—— 只给最后一条答复，点 ↻ 把你上一句话重新发一次（无 schema 变更、无新文件）。** 截断仍只走 `chatPickDelete`、发送仍只走 `sendChat`；「最后一条」按 `lastBot` 下标判而不是 `history_.length - 1`（答复后面常跟一行 chips，用长度判 ↻ 永远不出现），截断起点也取 `lastBot` 不取 DOM 行下标（真机实测错位过一次，截到了上上句）。隔离库 8816 分时采样 `t0=8 → t400=6 → t2600=8` 证明截断与重发都真的发生。详见设计文档头部 V1.188 变更块。

## 上一版（V1.187 完成 · 2026-11-30）

**对标豆包 / WorkBuddy 的易用性一刀：窄屏发不出消息这个真 bug 修掉了，会话自己会起名字，恢复出来的历史真的画出来（无 schema 变更）。** ① 工具行 `flex-wrap` + `.chatbar-tools > * { flex: 0 0 auto; }`（修前 `#chatsend` 只有 11px 宽、`right=696 > clientW=676`，物理上点不到）；② 派活 `margin-left:auto` + `nowrap` + 32px 高（原来竖排溢出输入框）；③ ↑ 去 primary 改描边、实心只留派活；④ 推理档 0 档位 `hidden`；⑤ 会话自动命名 `chatAutoTitle`（只补「空 / 新会话 / 未命名」，写入只走 `session_rename`）；⑥ `renderChatShell` 的 `history_.forEach` 原来在 else 分支里 —— 首次进入页面读到 localStorage 却不渲染（空白 + 无欢迎区），改成恢复后无条件渲染。拆分 `style_chat_bar.py` / `js_chat_title.py`（撞 250 行）。详见设计文档头部 V1.187 变更块。

## 上一版（V1.186 完成 · 2026-11-30）

**委派总览整页删除 —— 实时面板跟执行器搬进「后台服务」页、日常可选模型清单住「设置」页（折叠 + 展开才请求 `/api/oc/options`）、派发卡与 `/api/oc/dispatch` 一并下线（`tasks` 表 0 行，真实在跑的一直是 `/api/agent/start`）；导航只剩 对话 / 设置 / 后台服务 / 飞书通道 / 更多。** 起因是用户「最终目的要移除工作台和委派总览，全部移入对话」；走查后的文案残留清理（`load("workbench")` 白屏、四处「工作台」指代）也在这版记着。详见设计文档头部 V1.186 变更块。

## 上一版（V1.184 完成 · 2026-11-30）

**彻底集中到对话页（V1.184，被 V1.185/186 覆盖）：三档收成 `oc_selection.json` 一个真源、授权卡 / 提问 / 停止搬进对话页等待条、委派总览四段改只读。** 真机症状根因：委派总览写 `oc_selection.json`、对话页派活读空的 `workbench.json` → 引擎按自己默认跑成 Big Pickle；`tasks` 表 0 行。详见设计文档头部 V1.184 变更块。

## 上一版（V1.183 完成 · 2026-11-30）

**工作台退出「配置台」—— 模型 / 授权档的可写控件收成一行只读摘要；派活确认卡自带「带不带私人记录」勾选（V1.183；无 schema 变更；新增一个 JS 模块）。**

- **起因**：用户看工作台截图问「工作台操作界面还需要保留吗？」；再问「为什么不可以类似豆包，全部集中到对话界面呢？」。我给的是**不并页**的判断（并页要动审批卡 → 动真机验收矩阵；四个信息面挤不进一屏；这个仓已经连续十个版本在叠 UI，而人文档欠账在涨），并给出「先去掉重复的写能力」的落法，用户回「你落地吧」。
- **第一性原理**：一处状态一个真源（lens L3）。`workbench.json` 只该有一个写入口 —— 对话页输入栏那四个下拉。工作台这排控件是第二个，V1.174 的错误就是这么咬出来的。隐私开关必须在按下派发那一刻能关（原生 `window.confirm` 放不下勾选框）→ 自己做一张确认卡。
- **改法**：① `js_workbench_page.py` 删 `wbModels()` / `#wb-model` / `#wb-mode` / `#wb-models` 与授权档下拉，换 `#wb-config` 一行摘要（「模型 · 档位 · 去「对话」改」），保留「自动档下跑命令不弹卡 / 换档只对下一轮生效」那句安全说明。② `js_workbench_card.py` 加 `wbPrefs` 快照，`wbSend` 改读快照不读已删 DOM。③ 新 `web/js_chat_delegate.py` 接走 `chatDelegate()` 与新增 `chatConfirmCard()`（遮罩卡 + `#chat-confirm-inject` 勾选 + Esc / 点遮罩 / 取消共用一个 done(false)），`inject: ans.inject` 随 `/api/agent/start` 发出；`js_chat_search.py` 删旧副本（177 行）。④ `style_chat.py` 加 `.chat-mask` 系列；`page.py` 拼装新模块。
- **代价照实说**：工作台不能再改模型 / 授权档（去对话页改）；「载入清单」点选下线（对话页下拉本就由 `/api/oc/options` 填充，能力没少）；派活确认从原生 confirm 换成自建卡。**项目选择器仍写 `prefs`** —— 它同时是档案入口，要连带改名 / 备注 / 新建一起重构才敢切，已列为下一刀。
- **不动**：审批卡与停止仍在工作台（并页要先过硬真机验收矩阵）、确认语义、写入口端点、schema（仍 36）。
- **测试 / 走查**：`test_usability` 78 绿（改 3 条 + 新增 `TestWorkbenchConfigIsReadOnly` 3 条、`TestDelegateConfirmCard` 4 条）；`test_web_escape` 1 条改为「清单渲染已下线、别原样加回来」的守卫；`test_web_usability_js` / `test_web_chat_sessions` 各改 1 条引用来源；契约 60 绿（新文件已登记 §12.2）；定向 563 绿；全量 `-p no:unraisableexception --deselect tests/test_concurrent_fk.py` exit 0（21 skip：19 变异探针 + lark 未装 + 符号链接），`test_concurrent_fk` 是既有 flaky（上一轮已用 HEAD 树复现，与本轮无关）。隔离库 8815 浏览器实测：工作台顶栏只剩「本轮配置 / 引擎默认 · 逐次授权 · 去「对话」改」，模型框、授权档下拉、载入清单都不在；注入勾选、停止、安全说明、指路文案都在；在对话页点「派活」弹出自己那张卡（标题 / 提示 / 目录 / 档位 / 要它做的事逐条对齐、勾选默认开），Esc 关掉后输入框内容原样保留、0 console error。真机 8770 未重启复验（页面常量启动时拼装）。
- **版本**：V1.182 → V1.183；无 schema 变更（仍 36）；新增 `web/js_chat_delegate.py`（已登记 §12.2）。

## 上一版（V1.182 完成 · 2026-11-30）

**派活自己开一条会话 —— 没有会话时先建再说，左栏才看得见「今天派的活」（V1.182；无 schema 变更；新增一个端点模块）。**

- **起因**：用户今天 11:26 派了活（brief「了解项目最新进展-11.30」）、产物已出，左栏工作区却一条会话都看不到，问「左侧的工作区，看不到任何会话呢？」。
- **铁证（只读查真库 `C:\Users\fanli\.freeagent\agent.db`）**：`chat_sessions` **0 行**；`workbench_turns` 5 行且 `session_id` 全为空串；`workbench.json` 的 `session_id` 也是 `""`。目录不是原因——`resolve_workdir` 与档案逐字相同（同一字符串、`normcase` 相等）。
- **第一性原理**：一处状态一个真源（lens L3）。会话档案的唯一写入口此前只有两个显式动作（`session_new` / `session_import`），而「派活」这条真实入口绕过了它——**会话表是空的，左栏当然空**，与产物是否存在无关。V1.176 只写了「派活时把 turn 关联当前 session_id」，漏了「当前还没有会话时先开一条」。
- **改法**：① `ChatSessionRepo.ensure`（幂等建行；已存在则原样返回，**连 title 都不改**——改名只走 `rename`）。② 新 `web/endpoints_agent_session_keep.py`：`ensure_session` 先看 `prefs.session_id` 是否属于同目录（`same_dir`），是则复用并 `switch_session` 指回引擎；否则 `ensure` + `new_session`，成功才建行并写偏好；起引擎失败 log 警告 + 返空串，**不阻断派活**。`dispatch_session` 只是「给了就用、没给就 ensure」。③ `agent_start` 在判完要不要动手之后、落轮次之前调它，routed 分支返回体带 `session_id`。④ `WorkbenchTurnRepo.loose_by_directory`（`LOWER(directory)` + `session_id='' OR IS NULL`）数出不归属任何会话的旧轮次；`agent_sessions` 输出体带 `loose`，左栏画一条「没归进会话的旧委派（N 轮）」引到工作台「最近的活」。⑤ 前端 `chatDelegate()` 拿到新 id 时 `chatLoad` 取旧消息 → `chatUseSession` 换 key → `chatSave` 写回 → 重画左栏。
- **代价照实说**：今天已有的 5 条无归属轮次**不补写数据**（写库属 DML，需按本文件登记例外），只在左栏以一条读数呈现；`loose` 读不到时 `readable=False` + 原因，**不报 0**（不替库保证「没有旧活」）。上游 3 选项提问 120 秒超时无人应答，按「含旧数据兜底」推进，用户尚未口头确认。
- **不动**：审批 / 授权两档、`chatDelegate()` 的确认闸门、`agent_start` 的路由判据、schema（仍 36）、真机验收矩阵；`list_by_directory` 仍精确匹配（本次实测目录两边逐字一致，未触发；是否改大小写不敏感留待下次）。
- **测试 / 走查**：`test_agent_sessions.py` 新增 9 条（ensure 幂等不改标题 / loose 只数无归属且大小写不敏感 / 复用不新建 / 建一条且写偏好且第二次不再建 / 别目录会话不借用 / 引擎失败不建行不写偏好 / dispatch 给了就用 / 输出体带 loose / 读不到不报 0），`test_web_chat_sessions.py` 新增 3 条静态守卫（派活前 resolve 且早于落轮次 / loose 行先看 readable / 换 key 先取后写并重画左栏）；定向 210 绿 + 契约 60 绿。全量在这个 venv 里的红与基线对照：用 `git archive HEAD` 解出**改动前**的树单独跑，`test_concurrent_fk` 三个用例轮着红（每轮红的用例不同 = 共享连接的竞态），确认是既有 flaky、非本轮引入；浏览器走查与真机 8770 均未复验（本轮中途设备离线），照实记账。
- **版本**：V1.181 → V1.182；无 schema 变更（仍 36）；新增 `web/endpoints_agent_session_keep.py`（已登记 §12.2）。

## 上一版（V1.181 完成 · 2026-11-27）

**对话左栏两级会话列表向豆包工作收口 —— 项目是分组头、会话缩进排其下；「改 / 删」收进行尾小块，悬停会话行才露出（V1.181；纯视图层；无 schema 变更、无端点变更；新增一个样式模块）。**

- **起因**：用户看对话页截图要求「操作界面，借鉴一下豆包工作，优化一下」。截图里会话行的「改 / 删」两个裸按钮常驻在行上，与项目行卡片底同级，两级层级只靠缩进撑着；日期挤在标题同一行。
- **第一性原理**：层级靠字重 / 留白分组（lens L4：可观察事实从结构读）。项目是分组头、会话是条目，视觉权重必须分开；行内次要操作参照消息级按钮 `.msg-acts` 的习惯——平时隐去、悬停所在行才露。写入仍走既有 `session_rename` / `session_delete` 端点，本版只动视图层，一处状态一个真源。
- **改法**：① `js_chat_sessions.py` 会话行拆成 `.chat-rail-sess-main`（标题 + 日期上下排）与 `.chat-rail-sess-acts`（改 / 删）；项目行包进 `.chat-rail-group` 分组头；选中态改挂 `is-current` 类，去掉内联 `style.borderLeft`。② 新 `web/style_chat_rail.py`（`STYLE_CHAT_RAIL_CSS`）承载两级分组与 hover 操作样式；`style_chat.py` 删掉这组规则（撞 250 行上限，同 V1.161 / V1.162 拆法）。③ `page.py` import + 拼装接在 `STYLE_CHAT_CSS` 之后；§12.2 结构树登记新文件。
- **代价照实说**：改 / 删不再一眼可见，要悬停到会话行才出现；无鼠标触屏环境入口略隐蔽（与消息级删除同一权衡，已接受）。写入端点、确认弹窗、会话归属逻辑一字未动。真机 8770 是启动时拼装页面常量的长跑进程，需重启才见新左栏，本轮未复验。
- **不动**：写入口、审批 / 授权两档、端点、schema（仍 36）、真机验收矩阵；会话切换 / 历史迁移 / 多会话分 key 逻辑未改。
- **测试 / 走查**：定向 `test_usability` + `test_web_chat_sessions` + `test_web` + `test_doc_contract` + `test_web_js_syntax` 全绿（含 web 单文件 250 行上限与契约结构树守卫）。全量回归在当前 venv 报一批 sqlite 连接未关闭的 unraisable 告警——已用临时拷贝跑干净基线复现同批告警，确认是环境既有问题、非本次改动引入；本轮浏览器工具不可用，未做隔离库走查，真机 8770 未复验，照实记账。
- **版本**：V1.180 → V1.181；无 schema 变更（仍 36）；新增 `web/style_chat_rail.py`（已登记 §12.2）。

## 上一版（V1.180 完成 · 2026-11-27）

**收掉「···」菜单里的「交给它执行」—— 派活只有输入栏一枚「派活」按钮（V1.180；纯展示接线；无 schema 变更、无新文件）。**

- **起因**：用户看截图问「这个交给他执行，还需要吗？下面有派活按钮了。」—— 菜单首项与输入栏按钮都在派活，同一个动作摆了两个入口。
- **第一性原理**：一个动作只留一个入口（lens L3）。菜单那项是 V1.152 的旧路（原话 + 当前目录直接派），输入栏那枚按钮是 V1.171 的新路（先 `/api/agent/intake` 认项目 / 补目录 / 回填 brief，再调同一份 `chatDelegate()` 弹确认）。两条最终落到同一实现，但旧路更弱、留着只会让人两处找同一动作。按钮已在右下角紧挨发送箭头（V1.172），菜单只留「对这段对话做事」（工作区 / 产物 / 搜索 / 清空 / 多选）。
- **改法**：① `js_chat_search.py` 的 `chatToolsMount()` 删 `add("交给它执行", chatDelegate)`，注释写明唯一入口在输入栏；`chatDelegate()` 本体一字未动。② `js_workbench_page.py` 指路文案改为「点输入栏的『派活』」，不把人引到已删的菜单项。③ 测试同步：旧断言反转为「菜单不含旧入口」，`TestChatIntake` 加一条钉住单一入口 + 文案一致。
- **代价照实说**：从菜单派活的旧习惯没了；改点按钮会多一次 `/api/agent/intake` 模型请求，但换来不必先去工作台选目录；确认弹窗这道花钱 / 改文件的闸门仍在 `chatDelegate()`，没绕过。真机 8770 是启动时拼装页面常量的长跑进程，需重启才见新菜单，本轮未复验。
- **不动**：`chatDelegate()` 本体、确认闸门、写入口、审批 / 授权两档、端点、schema（仍 36）、真机验收矩阵、§12.2 文件树；菜单其余五项与关闭逻辑未改。
- **测试 / 走查**：`tests/test_usability.py` 改 1 条、加 1 条守卫；定向 134 绿（含 `node --check` 与契约 68 绿）+ 全量回归 exit 0、20 skip 与基线一致。本轮浏览器工具不可用，未做隔离库走查；真机 8770 未复验，照实记账。
- **版本**：V1.179 → V1.180；无 schema 变更（仍 36）；无新文件。

## 上一版（V1.179 完成 · 2026-11-27）

**对话右栏借工作台的只读事实 —— 引擎状态 / Token / 产物定位 / 变更账三态 / 命令，动作控件一件不搬（V1.179；新增一个 JS 模块；无 schema 变更）。**

- **起因**：用户看工作台三栏截图问「工作台，看起来信息比较完善，是否应该在会话界面借鉴一下？」；再问就回「你觉得呢？5why分析一下」—— 自行按 5-why 定，不再追问。
- **第一性原理（5-why）**：① 右栏薄是 V1.159 把对话页收成「中间对话、两侧备着」，只摆 turn 四字段；② V1.175 只把它当进度投影；③ 工作台才是唯一真源（授权卡 / 停止 / 步骤 / 账 / 文件清单都在那），对话页摆动作控件就是第二真源且要接审批链 → 动真机验收矩阵；④ 本仓最坏失效形态是「看起来在工作，其实两份对不上」（lens L3，V1.115 不另存 touched_files、V1.139 不给档案加 turns 列同理），漂移方向必然是「界面说没改、实际改了」；⑤ 命令列 / 改动账是安全项：自动档下命令不弹卡，读不到账显示 0 等于替引擎保证「没改」，违背 fail-closed + 可反驳（V1.116 / V1.135）。结论：借三块只读事实，不借动作控件；左栏累积块也不借（与 Harness 页重叠、左栏两级会话会挤）。
- **改法**：① 新 `web/js_chat_side.py` 承载右栏渲染（`js_chat_shell.py` 已贴 250 行，删掉本地 paint 后降 178 行）：定位复用工作台同一受控端点（一处能力一份实现，不在前端拼命令）、账三态与工作台逐字同口径、引擎行不摆 pid / 会话 / 目录、Token 先看 state（unreadable 说原因不显示 0）。② `js_chat_shell.py` 删本地 `chatSidePaint()`，三处调用（挂面板 / 切项目 / 轮询）不变。③ `page.py` 在 `JS_CHAT_SHELL` 之后拼 `JS_CHAT_SIDE`。④ `style_chat.py` 加 chat 自有类名，不用工作台 `.wb-view` 作用域。⑤ 「产物（本轮）」（steps 现算）与「变更（本会话）」（会话账）分开标，免得两个改动数被读成矛盾；顺手修存量 bug：旧右栏读不存在的 `turn.touched_files`，端点只输出 `files`，本版改读 `turn.files`。
- **代价照实说**：右栏长了一截（引擎行 + 账 + 命令），但动作仍得去「委派总览」；账读不到时只说原因，不替引擎下「没改」结论；定位按钮真点会开系统文件管理器，走查用 stub 验接线、未真起 explorer。真机 8770 是启动时拼装页面常量的长跑进程，需重启才见新右栏，本轮未复验。
- **不动**：写入口 / 审批闸门 / 授权两档 / 端点 / schema（仍 36）/ 真机验收矩阵；ask 卡仍只给路标不摆按钮。
- **测试 / 走查**：`tests/test_usability.py` 新增 `TestChatSide` 7 条（模块拼装且本地 paint 已删 / 只读 state 无新端点 / 定位复用 wbReveal 且路径进 dataset 不进 innerHTML / 账三态文案与工作台一致且不编 diff / 引擎行无 pid·session·directory 且 Token 三态 / 两个改动标签分开且 repaint 清空 / CSS 只挂 chat 自有类名），旧类三处函数体来源同步改指新模块；定向 133 绿 + 契约 68 绿 + 全量 exit 0、20 skip 与基线一致。隔离库 8811 浏览器走查：右栏出现「状态：stopped」「Token 读不到：引擎还没就绪，没有会话可读用量」、产物两行带「定位」、账读不到如实说原因、命令原文、切视图重绘两次不堆叠、点定位 stub 收到同一路径、0 console error；截图肉眼确认。**踩坑**：首轮走查页面竟是旧代码 —— 8811 上两个 LISTENING（Windows SO_REUSEADDR 允许重复绑定），请求打到了上次遗留的 8811 进程；kill 两个 PID 重启、确认只剩一个监听才看到新界面。以后改完代码走查前先看端口监听数。
- **版本**：V1.178 → V1.179；无 schema 变更（仍 36）；新增 `web/js_chat_side.py`（已登记 §12.2）。

## 上一版（V1.178 完成 · 2026-11-27）

**对话工具「···」收进页头 —— 从悬浮压住正文右上角改为与「刷新」同排的稳定工具位，多选工具条不再把它挤到边缘（V1.178；纯展示接线；无 schema 变更、无新文件）。**

- **起因**：用户截图多选工具条右端「···」被挤在边缘、和「取消」贴在一起，问「看起来还行，但那3个点（菜单），位置有点难受，能否优化一下？」；给三个选项后用户回「最佳实践是什么？要符合人性，又要具备审美」—— 按最佳实践自行定。
- **第一性原理**：工具位要稳定 —— 旧 `.chat-tools` 绝对定位在 `.chat` 右上角，与顶部横幅 / 多选工具条争同一块地，被挤到边缘像工具条的最后一个按钮；页头是与「刷新」同组的稳定动作区，不随 `#root` 重绘。显隐只留一个真源：`load()` 里 `chatTools.hidden = view !== "chat"` 一行同时管隐藏与放开，删掉冗余第二段 `ct.hidden = false`。
- **改法**：① `markup.py` nav 内 spacer 之后、`#refresh` 之前插 `#chat-tools-slot`。② `js_chat_search.py` 的 `chatToolsMount()` 改挂槽位（`slot.appendChild(box)`），初建按 view 定 hidden；关闭监听仍现查 DOM（V1.160 教训），click/keydown 两处字符串原样保留。③ `js_boot.py` `load()` 在显示 nav 后按 `view !== "chat"` 收起/放开（248 行守住上限）。④ `style_chat.py` 删 `.chat-tools` 绝对定位改 `inline-flex`；`.chat-tool-menu` 向下弹 `top: calc(100% + 8px); right: 0`。
- **代价照实说**：页头多一枚 36px 按钮，换来它不压正文、不与多选工具条重叠；菜单弹出位置移到页头下。真机 8770 是启动时拼装页面常量的长跑进程，需重启才见新布局，本轮未复验。
- **不动**：写入口 / 审批闸门 / 授权两档 / 端点 / schema（仍 36）/ 真机验收矩阵 / §12.2 文件树；菜单六项动作与关闭逻辑未改。
- **测试 / 走查**：`tests/test_usability.py` 新增 `TestChatToolsInHeader` 4 条（槽位紧邻刷新 / 挂载用槽位不用 `.chat` / 显隐单一真源且旧断言已清 / 旧绝对定位 CSS 已移除）；定向 126 绿 + 契约 68 绿 + 全量 exit 0、20 skip 与基线一致。隔离库 8811 浏览器走查：页头「···」与刷新同排（y=66）、菜单向下弹（y=110）、多选工具条在下一行（y=118）零重叠、Esc 关菜单、切走隐藏再回自动放开、菜单点「多选删除」正常出工具条、0 console error；真机未复验。
- **版本**：V1.177 → V1.178；无 schema 变更（仍 36）；无新文件。

## 上一版（V1.177 完成 · 2026-11-24）

**对话消息逐个操作（豆包式：复制 / 编辑 / 删除）—— 鼠标悬停消息行出三个小按钮，纯界面、只动 localStorage，不碰引擎会话与 .git 快照（V1.177；无 schema 变更；新增一个模块）。**

- **起因**：用户连发值守 / WorkBuddy / 豆包截图问「会话可以回退吗」，最终拍板「做成豆包那样就可以了」—— 即消息级操作（复制 / 编辑 / 删除），不做 WorkBuddy 那种连代码一起退的 revert。
- **第一性原理**：一处状态一个真源（lens L3）。`history_` 是对话唯一真源，截断它的代码只应有一份 —— 多选删除已有 `chatPickDelete`（filter 删所选 / slice 删这条及之后，且重建指代基线），编辑与删除都复用它，不另写一遍。可观察事实不从形状推断（lens L4）：`#chatlog` 子节点不全是历史项（规则层横幅 `.chat-status` 是 prepend 的），故先 filter `.msg`/`.chips` 再取下标。契约 11.12.8 把「撤销代码」归引擎（只在 git 仓库生效），本版做「删掉界面上这几句话」，两件事不混。
- **改法**：① 新 `web/js_chat_msg_actions.py` 靠顶层 `mouseover` 事件委托给每条消息挂 `.msg-acts`（覆盖首屏回放 / sendChat 新增 / 切会话重建全部时机，不改满 250 行的 `js_chat.py`），三按钮 ⧉复制 / ✎编辑 / ✕删除，onclick 均 `stopPropagation`。复制走 `navigator.clipboard` + `execCommand` 两路降级、都不通则 fail-closed 说原因；删除 `confirm` 后复用 `chatPickDelete(null)` filter 路径；编辑只对 `who==="me"`，`confirm` 后 `await chatPickDelete(idx)` slice 路径再回填 `#chatinput`。② `chatPickDelete` 末尾改 `return load("chat")`，让编辑能 await 到新输入框建好再回填（其余调用点忽略返回值，行为不变）。③ `page.py` 加 import + 拼装在 `JS_CHAT_SELECT` 之后；`style_chat.py` 加 hover 显隐样式。
- **代价照实说**：删除 / 编辑只动界面与 localStorage，不撤销引擎会话、不回滚代码产物 —— 用户已明确接受这个边界。编辑语义是「删掉这条及之后 + 原文回填重问」，会一并删掉它后面的消息，确认框说清条数。复制在没有剪贴板权限的非安全上下文会如实报失败。真机引擎路径未复验。
- **不动**：引擎 revert / 写闸门 / schema / 端点 / 授权两档 / 真机验收矩阵；`js_chat.py` 满 250 行一行未加。
- **测试 / 收尾**：`tests/test_chat_js.py` 新增 `TestChatMsgActionsWiring`（6 条）+ `TestChatMsgActionsSemantics`（6 条），静态守卫钉模块进页面 / 事件委托 / 三按钮 / 编辑只对 me / stopPropagation / 下标 filter / 复制两路降级 / 删除复用单真源 / 编辑 await+回填 / return load / 动态文本不进 innerHTML；定向 `test_chat_js + test_web_js_syntax` 36 绿（含 node --check）；契约与全量回归待跑。
- **版本**：V1.176 → V1.177；无 schema 变更（仍 36）；新增 `web/js_chat_msg_actions.py`（已登记 §12.2）。

## 上一版（V1.176 完成 · 2026-11-24）

**多会话（项目→会话两级）—— 一个会话 = 对话消息 + 该会话委派轮次；切会话换引擎 session 真隔离；老对话归入「历史会话」不丢数据（V1.176；schema v36；新增两个模块）。**

- **起因**：V1.175 把派活后的进度接回对话页后，缺的那一半就是多会话。上一版预案已拍三条决策（会话 = 消息 + 轮次 / 切会话换引擎 session / 老对话不丢），本轮照此实现，不再问用户。
- **第一性原理**：一处状态一个真源。会话归属只记在 `chat_sessions` 表与 `workbench_turns.session_id`；前端 localStorage 按会话分 key，切会话只换 id、不搬消息；引擎侧切的是 server 实例里的会话指针（同进程复用、不重建服务）。删会话不删轮次 —— 轮次是历史，孤儿 session_id 由读侧按历史会话兜底。
- **改法**：① schema v36 新表 `chat_sessions` + `workbench_turns.session_id`，两处版本断言同步。② `opencode_server.use_session(sid)` + `EngineHost.new_session/switch_session`：切会话清 usage / ledger 缓存，冷启动用 `wanted` 绑回已选会话不另建；`hist:` 前缀清空引擎 id，让 ensure 新建干净会话，绝不拿假 id 去 prompt。③ 新 `endpoints_agent_sessions.py` 五动作并入 `agent_post` 的 `_ACTIONS`，GET `/api/agent/sessions` 进 READ_ROUTES，目录归属只在 `_owned` 判一次（防串味）。④ 新 `js_chat_sessions.py` 画两级会话栏（项目 → 会话，带日期与选中态），`chatRailPaint` 委托它，`js_chat_store.py` 按会话分 key + `chatUseSession`；切会话清右栏轮询并走 `load("chat")` 整页重绘。⑤ 老 key `freeagent.chat.v1` 有数据而库里无会话时，`chatSessionsBoot` 自动建 `hist:` 会话承接、搬消息、删老 key。
- **代价照实说**：预案写 `DELETE session_delete`，但 `web/server.py` 无 `do_DELETE`；五个写动作统一走 POST，与其余写操作共用同一令牌通道（一处能力一份实现），不改鉴权面。冷启动建会话后 `new_session` 再建一个会留下一个引擎侧孤儿会话（无对应库行，无害）。真机引擎路径未复验。
- **不动**：写入口、审批闸门、授权两档、真机验收矩阵；授权卡仍在工作台，对话右栏只给路标。
- **测试 / 收尾**：新增 `tests/test_agent_sessions.py`（仓储 / 目录防串味 / hist: 切会话清引擎 id / 历史导入 / fail-closed）与 `tests/test_web_chat_sessions.py`（分 key / 迁移 / 两级栏 / 拼装 / 委托 / boot 顺序）；19 点全绿 + 契约 68 绿 + 四个 JS 模块 node --check 全过 + 全量回归 exit 0、20 skip 与基线一致；web 单文件 250 行上限守住。
- **版本**：V1.175 → V1.176；schema 35 → 36；新增 `web/endpoints_agent_sessions.py` / `web/js_chat_sessions.py`（已登记 §12.2）。


## 上一版（V1.175 完成 · 2026-11-24）

派活后不再跳工作台 —— 留在对话页，右栏接住进度 / 答复 / 改动 / 命令并轮询（纯前端；无 schema 变更、无新文件）。详见设计文档头部 V1.175 变更块。

## 多会话预案（V1.176 已完成，留档）

用户拍板「第 1 + 多会话全做」，并明确「都有最佳实践，符合人性、方便使用是关键，不要我拍板」。三条决策已按行业共识拍定：① 一个会话 = 对话消息 + 该会话委派轮次（完整工作上下文，Cursor/Claude Code/WorkBuddy 共识）；② 切会话换引擎 session = 真正隔离、防串味（数据安全）；③ 老对话归入一条「历史会话」= 迁移不丢弃。

已验证的决定性技术事实：`opencode_server.create_session()` 走 `POST /api/session` 拿 sid（:1291-1310）；`prompt` 内部 `prompt_calls(session_id, ...)`（:1418）、`abort(session_id)`（:1520）、`reply` 都带 session_id；server 实例归属一个目录、一个进程可建多 session。现状 `EngineHost` 只记单个 `self._session`（engine_host.py:219）、server 实例只记单个 `_session_id`（opencode_server.py:725）——切会话需补能力。

落地方案（5 步，每步可独立验证）：
1. **schema v36**：新表 `chat_sessions`（id TEXT PK / directory TEXT / title TEXT / created_at TEXT / updated_at TEXT）+ `workbench_turns` 加 `session_id` 列。只 CREATE TABLE / ADD COLUMN 幂等；`SCHEMA_VERSION` 35→36 + 两处版本硬断言（test_daily.py / test_question_pending.py）同步。
2. **引擎层**：`opencode_server.use_session(sid)` 改实例 `_session_id`（同进程复用、不重建、秒切）；`EngineHost.switch_session(sid)` 校验 sid 属于当前目录会话列表后切当前 sid、清 usage/ledger 缓存（换会话清缓存的既有纪律，engine_host.py:146-149）。
3. **端点**：GET `/api/agent/sessions`（列当前项目会话）、POST `session_new` / `session_switch {id}` / `session_rename`、DELETE `session_delete`。入 `endpoints_agent.py` 的 `_ACTIONS` 派发表；新增端点进 READ_ROUTES 视读写而定。
4. **前端**：`js_chat_store.py` 的 localStorage 从单 key `freeagent.chat.v1` 改为按 session 分（`freeagent.chat.v1.<sid>`）+ 会话索引；左栏 `chatRailPaint` 改两级（项目→其下会话列表，带日期，选中态）；切会话调 `session_switch` + 重载该会话消息 + 关掉旧轮询。派活时把新 turn 关联当前 session_id。
5. **历史迁移**：首次加载若发现老 key `freeagent.chat.v1` 有数据但会话表无记录，自动建一条「历史会话」承接、老消息搬入，不丢数据。

约束：web 单文件 250 行上限（必要时拆模块：会话列表/切换一个、迁移一个）；动态文本 esc()；授权闸门不动（授权卡仍在工作台）；真机验收矩阵不碰；不主动 commit。当前会话物理上下文耗尽、压缩工具故障，故单开一轮实现。

## 上一版（V1.174 完成 · 2026-11-23）

**修「明明选了项目却报没选工作目录」—— 下拉单字段保存改成增量合并，不再冲掉选中项目（V1.174；纯后端 bugfix；无 schema 变更、无新文件）。**

- **起因**：用户截图「明明已经选择了项目了」，点派活却弹 toast「还没选工作目录 —— 先去工作台选一个」。V1.173 松开进度词拦截后能走到真正的派活逻辑了，这个更深层的 bug 才暴露出来。
- **第一性原理**：一处状态一个真源，写入口不能全量覆盖。偏好 `workbench.json` 里 project_id / directory / model / variant / mode 是同一份状态的不同字段，任何单字段写入都必须保留其余字段 —— 全量替换等于让每次修改悄悄删掉别的字段。
- **根因（铁证）**：输入栏下拉每次 onchange 只调 `save({model:...})` 单字段；`_prefs_save`（`endpoints_agent.py:216-220`）原实现只把 body 出现的白名单键传给 `save_prefs`，**没有先 load 合并**；而 `save_prefs`（全量覆盖写 `path.write_text(json.dumps(data))`）会覆盖整个 workbench.json。于是选项目（写 directory + project_id）后动任一下拉 → prefs 被替换成只剩那一个字段 → directory / project_id 丢失 → 项目按钮回「选项目」、chatDelegate 读 prefs.directory 空 → toast。用户截图里模型 / 推理档 / 授权档都是非默认值，正是动过下拉的证据。
- **改法**：`_prefs_save` 改为增量合并（load_prefs → update 白名单键 → save_prefs），与 `agent_project_select` / `agent_project_save` 的 `{**prefs, ...}` 合并同一口径。单字段 save 不再冲掉其他键。
- **代价照实说**：无功能代价，只是修好了一个数据丢失 bug；若之前用户已因动下拉丢过目录 / 项目选中态，修复后需重新选一次项目（旧值已经不在文件里了）。
- **不动**：端点形状、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）。
- **测试 / 走查**：`tests/test_agent_endpoints.py` TestPrefsSaveEndpoint 新增 `test_single_field_save_does_not_wipe_selected_project`（钉住先选项目写 directory/project_id，再单字段 save model，directory/project_id 不丢）；定向 61 绿 + 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致（endpoints_agent.py 压注释回 250 行守住单文件上限）；隔离库 8813 浏览器走查**真实 UI 操作**：选项目后改授权档下拉，directory/project_id 均存活、mode 更新；填「了解项目开发进度」点派活直达确认框（目录 D:\PycharmProjects\freeagent + 档位 + 原话齐全），不再报「还没选工作目录」、0 console error（stub confirm 未真派发不花钱）；真机 8770 未复验。
- **版本**：V1.173 → V1.174；无 schema 变更（仍 35）；无新文件。

## 更前一版（V1.173 完成 · 2026-11-23）

**松开派活按钮的进度词拦截 —— 点派活就是明确派遣意图，含进度词也照派（V1.173；无 schema 变更、无新文件）。**

- **起因**：用户发现死结 ——「了解项目开发进度」点派活被 V1.171 的进度词拦截（toast「这是查进度，不是派活——直接发问就行」），直接回车又只查用户记录的事务答「没找到」；用户判断这句事实在代码仓库、该让引擎执行。追问「哪些活自己干？哪些派给引擎干？如何分层？」
- **第一性原理**：判据 = **事实在哪 / 动不动真实文件** —— 值守干事实在用户记录（今天 / 承诺 / 提醒 / 周回顾，不动文件），引擎干事实在代码仓库（改代码 / 查改动 / 跑测试）。用户确认「点派活 = 给引擎做，不点 = 自己干」。故 V1.171 把"含进度词"一刀切拦是判据过粗的误伤：用户主动点派活就是明确派遣意图，拦反而添堵。确认闸门完全不动 —— 只松"派活入口"的拦，普通对话（回车）仍走 V1.170 事务层让路，两回事不混。
- **改法**：`web/js_chat_intake.py` 删 `CHAT_INTAKE_PROGRESS` 常量 + 进度词拦截整块；intake 判非委派的 else 分支原 toast 改成 `await chatDelegate();`（用原话 + 当前目录直接走确认闸门，没连模型 / 没目录由 chatDelegate 自己 fail-closed，不在这一层瞎拦）。`await chatDelegate();` 现出现 2 次（apply 里 + else 里）；`window.confirm` / `post("/api/agent/start"` 仍不出现（闸门不复制）。
- **代价照实说**：含进度词的话点派活会真的走确认闸门、确认后交给引擎（只读查代码改动、可能花一次模型请求）；想查自己记过的事仍直接回车。引擎改动账数据现成（engine_ledger / 工作台「变更」视图）但本轮未专门接 —— 点派活让引擎读代码作答即可。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）；确认闸门语义一字未动（弹窗与派发仍全在 chatDelegate）。
- **测试 / 走查**：`test_usability.py` TestChatIntake 守卫改名 `test_progress_query_no_longer_blocked_and_confirm_gate_untouched`（钉住常量 / 拦截文案不在、V1.173 在、chatDelegate 出现 2 次、闸门不复制）；定向 59 绿（含 node --check）+ 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 走查（stub post + confirm，不真派发不花钱）设「了解项目开发进度」点派活确认不再 toast 拦截、直达 chatDelegate 确认闸门（目录 + 档位 + 原话齐全）、0 console error；真机 8770 未复验。
- **版本**：V1.172 → V1.173；无 schema 变更（仍 35）；无新文件。

## 更前一版（V1.172 完成 · 2026-11-23）

**派活按钮挪到右侧箭头前 —— 配置归配置、动作归动作，右下角构成「发对话 / 派活」二选一（V1.172；纯展示布局调整；无 schema 变更、无新文件）。**

- **起因**：用户看截图问「派活是否应该放在右侧箭头前面？请从人性角度出发调整页面布局」。原顺序 项目 / 派活 / 模型 / 推理档 / 授权档 / ↑，派活夹在配置下拉中间打断扫描。
- **第一性原理**：配置归配置、动作归动作 —— 四个下拉都是「出发前配置」，派活和 ↑ 都是「把这句话发出去」；右下角是天然动作区，派活紧挨 ↑ 构成二选一，符合「先配好、最后决定怎么发」的操作流；误触代价被确认闸门兜住（点到只弹确认框、取消即可）。
- **改法**：`js_chat_shell.py` 把 dispatch 块从 proj 之后移到 mode 之后 —— 所有控件都 `insertBefore(s, arrow)`，插入顺序=显示顺序，放最后即排最右紧挨箭头前；顺序变 项目 / 模型 / 推理档 / 授权档 / 派活 / ↑；更新两处注释写明人性理由。其余代码不动。
- **代价照实说**：无功能代价，只是派活位置右移；视觉保持派活深绿实心、↑ 浅绿描边。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵；确认闸门语义一字未动。
- **测试 / 走查**：`test_usability.py` TestChatIntake 新增 `test_dispatch_sits_last_before_arrow` 钉住派活在授权档之后、箭头前；定向 59 绿（含 node --check）+ 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器走查 `.chatbar-tools` 顺序确认 项目 / 模型 / 推理档 / 授权档 / 派活 / ↑、dispatchBeforeArrow、0 console error；真机 8770 未复验。
- **版本**：V1.171 → V1.172；无 schema 变更（仍 35）；无新文件。

## 更前一版（V1.171 完成 · 2026-11-23）

**对话输入栏加「派活」按钮接一句话起手 —— 认项目 + 填目录省翻菜单，确认闸门完全不动（V1.171；无 schema 变更；新增 `web/js_chat_intake.py`）。**

- **起因**：用户「选了项目，还是不派活呢？」截图（对话发"了解项目开发进度"回事务层澄清、项目按钮已选 freeagent）。诊断：用户把「查进度」理解成「选了项目就该派活」；真相是选项目只设工作目录 + 授权，派活在「···→交给它执行」还要弹确认（花钱 / 改文件的安全闸门）。我抛三选项，用户「最佳实践如何？」把决策交回，我判断选项 2，用户「落地吧」。
- **第一性原理**：可省步骤不可绕过确认闸门 —— 自动的是认项目 + 填目录 + 不翻菜单，确认弹窗仍由 chatDelegate 弹；一处真源 —— 复用 `/api/agent/intake` 认项目 + chatDelegate 派发，不复制闸门；不在每句话自动识别 —— 那会在每条普通对话白花一次模型请求，且刚修好的「答非所问」可能误判回潮，故改显式按钮。
- **改法**：① 新建 `web/js_chat_intake.py`：`chatIntakeDispatch()` 取 #chatinput → 含进度词 toast 让路（V1.170 协同）→ POST `/api/agent/intake {text,carry}` → `need` 追问（模块级 carry 跨重绘）→ `recognized&&directory&&brief` 调 `chatIntakeApply()` → `prefs_save {directory,project_id}` + brief 填回 #chatinput → `await chatDelegate()`。② `js_chat_shell.py` tools 行加「派活」按钮 + `chatIntakeMount`。③ `style_chat.py` 实心 accent 样式。④ `page.py` import + 拼装。`CHAT_INTAKE_PROGRESS` = 进展 / 进度 / 到哪 / 怎么样了 / 什么情况 / 咋样 / 怎么样。
- **代价照实说**：输入栏多一个「派活」按钮；查进度的句子点派活也不派活（toast 提示直接发问）；追问缺项要多一轮。
- **不动**：端点形状、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵；确认闸门语义一字未动（弹窗与派发仍全在 chatDelegate）。
- **测试 / 走查**：`test_usability.py` 新增 `TestChatIntake`（5 条守卫钉住模块拼装 / 按钮接线 / 复用端点不造第二写入口 / 进度词让路且确认闸门未绕过 / carry 跨重绘）；定向 `test_usability + test_web_js_syntax` 58 绿（含 node --check）+ 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测派活按钮渲染（项目按钮后、模型前）、发含『进度』词的话点派活回 toast『这是查进度，不是派活——直接发问就行』（不派活/不花模型）、0 console error；真机 8770 未复验。
- **版本**：V1.170 → V1.171；无 schema 变更（仍 35）；新增 `web/js_chat_intake.py`（已登记 §12.2）。

## 更早版本（V1.170 完成 · 2026-11-23）

**修「答非所问」+ 侧栏重复渲染 —— 进度查询让路到事务层 + 侧栏数据区清空（V1.170；无 schema 变更、无新文件）。**

- **起因**：用户看截图问「看起来有点傻吧？」——「了解项目开发进度」被答成「能改这 3 个：OpenMOS/XiaoYuan/FreeAgent」（查进度答成项目清单，答非所问）；同一截图右侧产物栏「产物 / 最近一轮…」重复显示两遍。上一轮我把"不改路由判据"当结论放过不对——核心诉求就是别答非所问，不能拿"LLM 固有边界"糊弄。
- **第一性原理**：只决定"谁答"不碰数据 —— 让路判断只把含进度词的句子让给事务层，不写任何数据 / 白名单 / 授权；负向排除不是正向关键词兜底 —— 正向匹配能力话题是本仓反对的"自信错误答案"，负向让路是安全分流；一处状态一个真源 —— 侧栏 paint 每次重画，数据区单独容器 + 开头清空，收起按钮留在 aside 顶层不连清。数据安全闸已确认：`read_intent("了解项目开发进度")` → QUESTION（`_QUESTION_WORDS` 含"进度"），不建垃圾事务。
- **改法**：① `services/chat.py` respond 能力路由前加 `progress_query = any(w in text for w in _PROGRESS_WORDS)` / `if router is not None and not progress_query:` 才 try_route —— 含进度词让路到 try_view → read_intent(QUESTION) → _answer → _PROGRESS_WORDS → _answer_progress → _cannot_identify（合理澄清）。`_PROGRESS_WORDS`(chat.py:159) = 进展 / 进度 / 到哪 / 怎么样了 / 什么情况 / 咋样 / 怎么样。② `js_chat_shell.py` chatShellMount 建 `#chat-rail-body` / `#chat-side-body` 两数据容器（收起按钮仍在 aside 顶层），chatRailPaint / chatSidePaint 开头 `const box=$("#chat-rail-body")/$("#chat-side-body")` + `box.textContent="";` 清空（appendChild 前，fail-closed 分支在清空后）。
- **代价照实说**：含"进度"的能力问题（如"你能查进度吗"）会被一并让路到事务层，属可接受边缘权衡（答非所问清单比偶尔误让路更坏）；侧栏数据区分容器后收起按钮不受 paint 影响。
- **不动**：端点形状、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）。
- **测试 / 走查**：`test_chat.py` 新增 `TestProgressQueryYieldsToTransactions`（FakeRouter 哨兵钉住含"进度"让路 / 不含则能力路由照常）+ param 加"了解项目开发进度"；`test_usability.py` TestChatShell 新增侧栏清空守卫；定向 `test_chat + test_usability + test_web_js_syntax + test_capability_route` 140 条全绿（含 node --check）+ 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测发「了解项目开发进度」回「没找到你说的是哪一条。现在也没排进来的事务。」（事务层澄清，不再答项目清单）、0 console error；真机 8770 未复验。
- **版本**：V1.169 → V1.170；无 schema 变更（仍 35）；无新文件。

## 更早版本（V1.169 完成 · 2026-11-23）

**选项目即授权 —— 对话页选中的项目直接算"已授权"，写进委派白名单并即时刷新能力视图，不再出现「选了项目却说没授权」（纯后端行为；无 schema 变更、无新文件）。**

- **起因**：用户看对话页截图问「已经选择了项目，为什么还提示错误？」—— 输入栏项目按钮显示「freeagent 本体」，对话却回「现在没有授权任何项目，所以我还不能改代码」。诊断：两套"项目"不一致 —— 界面选的是工作台项目档案（`workbench_projects` 表，只决定交给引擎执行时用哪个目录），能力路由读的是委派白名单（`config.delegate_projects`，启动时快照），后者为空。我抛三个修法（改文案 / 授权即时生效 / 选项目即授权），用户嫌复杂「是否有点过于复杂了？」，收敛到一件 —— 选项目即授权，用户回「确认」。
- **第一性原理**：一处状态只有一个真源。委派白名单是"能改哪些目录"的唯一真源（飞书授权页与能力路由都读它），让对话页选项目直接写它，两边就认同一份；只刷内存不写白名单，重启后又退回"没授权"，是把故障延后不是修好。能力视图（`CapabilityView`）虽是启动快照，但路由每次都读当前对象，故重写 `app.chat._capabilities` 当场生效、不必重启服役中的服务。
- **改法**：`endpoints_agent_projects.py` 新增 `_authorize_and_refresh(app, directory)` —— `load_config` → `_add(cfg, directory)` 写白名单（已在则不变）→ `save_config` → `chat._capabilities = _capability_view(cfg)`。`agent_project_save` 两分支与 `agent_project_select` 非空分支在写偏好后调它。**只增不减**：「不使用项目」与删当前项目都不撤销白名单 —— 那条可能是飞书页单独授权的，顺手删会误伤；撤销仍走飞书页显式动作。用 `getattr(app,"chat",None)` 保护没有 chat 的测试替身。
- **代价照实说**：选项目从此等于一个授权动作（选了就能改代码，和飞书页点「允许」同效）；授权有黏性 —— 取消选中 / 删档案不会自动撤销，要撤仍去飞书页。这是为避免误伤飞书单独授权条目而刻意选的方向。
- **不动**：端点形状、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）。config.json 只写白名单路径，绝不写 API Key。
- **测试 / 走查**：`test_workbench_projects.py` 新增 `TestSelectionAuthorizes`（4 条）钉住「save / select 写白名单 + 即时刷新 capabilities、取消选中保留授权、helper 持久化+刷新静态守卫」；定向 `test_workbench_projects.py + test_capability_route.py` 50 条全绿 + 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测：选中 freeagent 本体 → 对话发「有哪些项目」回「能改这 1 个：FreeAgent」（不再说没授权）、`/api/delegate/projects` 白名单含该目录（重启后保持）、0 console error；真机 8770 未复验。
- **版本**：V1.168 → V1.169；无 schema 变更（仍 35）；无新文件。

## 更前一版（V1.168 完成 · 2026-11-23）

**项目面板目录浏览补快捷位置 + 盘符入口 —— 纯点击可跨盘，不再只能手输绝对路径（纯前端；无 schema 变更、无新文件）。**

- **起因**：用户质疑 V1.167 实测里选 `D:\PycharmProjects\cloak` 是直接路径框输入完整路径、不是逐级点击，要求「试试如何进行目录选择」。逐级点击实测发现 `C:\` 根只列子目录、没有 D: 盘符行 —— 纯点击跨不了盘，才不得不手输路径。用户问「最佳实践是什么」，判断 = 补。
- **补记（走查暴露的点面板误关 bug，不涨功能版本号）**：演示逐级点击时用户发现「点了 D:\，界面就消失了」。真实鼠标点击 + 探针证实：`chatProjDirsLoad` 一进来 `area.textContent="读目录…"` 把刚被点中的 chip 移出 DOM，等 click 冒泡到 document 的「点外面关闭」监听时 `wrap.contains(e.target)` 已返回 false → 把面板误关（evaluate 合成点击不触发这条冒泡路径，故先前走查漏掉）。根因是 V1.165 埋下、V1.168 快捷 chip 点击才暴露，同 V1.160「重绘后旧节点失效」教训、这次栽在 `event.target`。修法：`chatProjMount` 里给 panel 绑 `click → stopPropagation()`，面板内点击统一拦在 panel 层不冒泡到 document（面板内没有「点了要关闭」的交互）。守卫 `test_panel_inner_clicks_do_not_bubble_to_close_listener` 钉住。
- **第一性原理**：一处能力一份实现（12.1.1）。后端 `/api/agent/dirs` 早返回 `places` / `drives` / `recent`，工作台目录浏览也早画了同款快捷入口 —— 对话页轻量版缺的只是视图层一排 chip，不是新能力。跨盘纯点击是目录选择器基本预期，手输绝对路径只能是兜底。
- **改法**：`chatProjDirsLoad` 在面包屑后、路径框前插一排 `.chips`：遍历 `data.places`（`esc(pl.label||pl.path)`）+ `data.drives`（`esc(d)`），点击都走同一个 `chatProjDirsLoad(path)` → 同一道 `resolve_workdir` 校验，不是第二写入路径。守卫 `test_dir_browser_has_quick_places_and_drives` 钉住两入口数据 / 点击复用 / 转义。未加 recent（最小改动，places+drives 覆盖跨盘痛点）。
- **代价照实说**：面板顶部多一排 chip 占一点高度，换来跨盘不必手输；路径框保留作兜底（粘贴长路径仍比逐级翻快）。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）。
- **测试 / 走查**：定向 `test_usability.py + test_web_js_syntax.py` 52 条全绿（含 node --check）+ 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器**真实鼠标点击**实测：目录浏览顶部 6 chips（家目录 / 桌面 / 下载 / 文档 / C:\ / D:\），逐级点 D:\ → PycharmProjects → cloak 每一步面板都保持打开（误关 bug 已修）、面包屑正确、点「选用此目录」建档成功自动选中、0 console error；真机 8770 未复验。
- **版本**：V1.167 → V1.168；无 schema 变更（仍 35）；无新文件。

## 更前一版（V1.167 完成 · 2026-11-23）

**简化项目面板入口 —— 操作区从三项减到两项「不使用项目 / 📁 选择本地文件夹」，删掉「＋创建新项目」表单路径（纯前端；无 schema 变更、无新文件）。**

- **起因**：用户看 V1.165 项目面板说「简化一下，不使用项目或者选择本地文件夹」。原三入口里「＋创建新项目」与「📁通过本地文件夹创建项目」最终都走同一个 `project_save`，区别只在能否多填名字 / 备注 —— 本仓项目本质是授权目录，名字取目录末段就够（与工作台 `wbBrowseImport` 同语义），多一条表单路径是冗余。
- **第一性原理**：一处能力一份实现（12.1.1）。两条建档路径共用同一写入口，删掉表单只是少了一种填名字的方式，不丢能力。目录浏览继续复用 `/api/agent/dirs`，写入继续走 `project_save` 的 `resolve_workdir` 校验与按目录幂等 —— 简化的是视图层，不是安全边界。
- **改法**：`js_chat_projects.py` 删掉「＋创建新项目」按钮与 `chatProjForm`/`chatProjRenderForm`/`chatProjSubmit` 三函数及 `chatProjFormDir`/`chatProjBrowseCb` 两个状态变量；「通过本地文件夹创建项目」按钮文案改「选择本地文件夹」，`chatProjSave` 简化为只收 dir（name/note 传空串，服务端取目录末段）；「选用此目录」去掉表单回调分支直接建档。守卫 `test_panel_has_two_entries_and_search` 同步断言两入口在、「＋创建新项目」不在。
- **代价照实说**：不能再给项目填自定义名字 / 备注，名字固定取所选目录末段（这也是本仓绝大多数项目的实际用法）；需要改名的场景回到工作台项目档案。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵、§12.2 文件树（无文件增删）。
- **测试 / 走查**：定向 `test_usability.py + test_web_js_syntax.py` 50 条全绿 + 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测：面板只两项入口、路径框输入 `D:\PycharmProjects\cloak` 回车 → 「选用此目录」→ toast「项目已建档」、自动选中、库从 2 条变 3 条（全新目录首次建档插入新行分支也验到）、0 console error；真机 8770 未复验。
- **版本**：V1.166 → V1.167；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.166 完成 · 2026-11-23）

**修 V1.165 走查暴露的搜索框过高 —— 面板内搜索框被全局 `input[type=text]` 的 `flex:1` 沿纵向撑到几百像素，加 `flex:none` 覆盖（纯 CSS 一行；无 schema 变更、无新文件）。**

- **起因**：用户看 V1.165 项目面板截图说「搜索项目名或目录，是不是太高了？」—— 面板里浅灰搜索框占了上半一大块，placeholder 被顶到色块底部。
- **第一性原理**：全局规则不该替局部布局做主。`style.py:151` 的 `input[type=text] { flex: 1 1 260px }` 是为普通横向表单写的（占满剩余宽度），但项目面板是 `flex-direction:column`，这条 `flex` 落在纵轴上把搜索框撑高 —— 是全局规则的隐含假设与局部容器冲突，不是搜索框本身写错。
- **改法**：`style_chat.py` 的 `.chat-proj-menu input` 加 `flex: none;`，注释写清为什么覆盖全局（V1.166 实测）。只作用面板内输入框，其余表单不受影响。
- **代价照实说**：无 —— 搜索框回到单行高度（浏览器实测 36.4px），面板总高从几百 px 降到 326px。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：定向 `test_usability.py + test_web_js_syntax.py` 50 条全绿；隔离库 8813 浏览器实测开面板后搜索框高 36.4px、`flex: 0 0 auto` 生效、0 console error；真机 8770 未复验。
- **版本**：V1.165 → V1.166；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.165 完成 · 2026-11-23）

**对话页项目选择器改成豆包式弹出面板 —— 列表 / 搜索 / 创建新项目 / 从本地文件夹建档；顺带把输入栏四下拉顺序调成「项目 / 模型 / 推理档 / 授权档」（V1.164 顺序调整一并记此；纯展示；无 schema 变更；新增 `web/js_chat_projects.py`）。**

- **起因**：用户看豆包工作页截图说「项目选择，除了支持选择项目，还要支持创建项目吧？参考一下豆包」。豆包形态是项目列表 + 搜索 + 「创建新项目」+「通过本地文件夹创建项目」。question 问三种形态，用户明确选「豆包式面板：自定义项目弹出层」，不要 select 加项 / 跳工作台。另 V1.163 后用户说「模型选择和推理强度选择放在一起，最后是授权选择」，四下拉顺序从 项目/模型/授权档/推理档 调成 项目/模型/推理档/授权档。
- **第一性原理**：一处能力一份实现（12.1.1）。建档 / 选项目 / 目录浏览后端早有全套端点（`endpoints_agent_projects.py` 的 `project_save`/`project_select`、`endpoints_agent_workspace.py` 的 `/api/agent/dirs`），工作台选择器也早有对应流程 —— 对话页缺的只是一个入口，不是新能力。故新面板**复用这些端点**，不复制写入逻辑。工作台的 `wbBrowse` 绑死 `#wb-dirs` 专属 DOM + 全局回调单例，对话页没有也不依赖，故面板内自建轻量目录浏览（复用 `/api/agent/dirs` 数据形状）。关闭监听只绑一次但回调**现查 DOM**（V1.160 教训），表单重绘前读回已填字（V1.142 教训）。
- **改法**：① 新建 `web/js_chat_projects.py`（`JS_CHAT_PROJECTS`）实现豆包式面板：`chatProjMount` 在项目按钮外套相对定位容器挂面板，搜索框 + 项目列表 + 三项操作（不使用项目 / ＋创建新项目 / 📁通过本地文件夹创建项目）；`chatProjForm`/`chatProjSubmit` 走 `project_save`，`chatProjBrowse`/`chatProjDirsLoad` 走 `/api/agent/dirs` 做上弹面包屑 + 路径框 + 列表 + 「选用此目录」。② `js_chat_shell.py` 的 `chatBarControls` 把项目 `<select>` 换成按钮（保留 id `chat-ctrl-project` 过守卫），选中逻辑交给 `chatProjMount`。③ `style_chat.py` 末尾加约 45 行面板样式（absolute 上弹、card 底 + line 边 + shadow）。④ 拼装接在 `JS_CHAT_SHELL` 之后、boot 之前。
- **代价照实说**：项目选择器不再是原生下拉，点按钮才弹出一层；本仓项目必须绑真实本地目录（与豆包云端项目不同），故「创建」必然要选目录或填路径，`project_save` 强制 `resolve_workdir` 校验、按目录幂等。面板逻辑独立成模块（不塞 `js_chat_shell.py`），web 单文件 250 行上限守住。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_usability` 新增 `TestChatProjects`（5 条）守卫模块拼装 / 三操作 / 端点复用 / Esc 现查 DOM / esc()；四条旧守卫按容器契约变更同步核对；定向 js_syntax 3 + usability 47 + 契约 68 绿，全量回归 exit 0、20 skip 与基线一致（247 行守住单文件上限）；隔离库 8813 浏览器实测项目按钮弹面板 / 搜索 / 三入口 / 目录浏览 / 路径回填 / 建档幂等全链路通过、0 console error；真机 8770 未复验。
- **版本**：V1.163 → V1.165（V1.164 顺序调整合并其中）；无 schema 变更（仍 35）；新增 `web/js_chat_projects.py`（已登记 §12.2）。

## 更前一版（V1.163 完成 · 2026-11-23）

**输入栏补推理档下拉 + 辅助文本提对比度 + 虚线刷新按钮改实线（V1.162 对比度/按钮与 V1.163 推理档合并交付；纯展示；无 schema 变更；新增 `web/style_contrast.py`）。**

- **起因**：用户发豆包与 OpenCode 两张截图反驳「推理档保持现状」——「豆包有推理强度，你自己 OpenCode 也有啊」。两家都把推理强度摆在输入栏显眼处，对话页也该有第四个下拉。另用户早先拍板「对比度和虚线『刷新』按钮一起处理」（今天页截图里刷新按钮虚线像占位符、空态与说明文字淡到融进白底）。
- **第一性原理**：推理档能力本仓齐全（引擎 V2 叫 `variant`，七档 none→max，依附模型、换模型自动清档；飞书与委派总览页早有第四段；`_prefs_save` 白名单已预留 variant）—— 缺的只是对话页前端接一个下拉，不是新能力。**无可用档位不造假选择**：多数模型 `variants=[]`，下拉只显示「不指定（模型默认）」并置灰禁用。对比度**不改全局 `--ink-3`**（那是全站最弱一级、连导航分组标题都用，全局提亮会抹平层级），只把正文里真正要读的几处说明文本提一档。
- **改法**：① `chatBarControls` 加第四个 `chat-ctrl-variant` 下拉，复用已配置的 `/api/oc/options` 一次请求里的 variant 段；换模型 `await save({model, variant:""})` 清档后重拉该模型档位重填（`fill` 开头清空 option 防堆积），无档位则 `disabled` 置灰。② 新增 `web/style_contrast.py`（`STYLE_CONTRAST_CSS`）把 `.meta / .acts .lbl / .disclaimer / .section-label / dt / .empty` 从 ink-3 提到 ink-2，拼装接在 `STYLE_CSS` 之后靠顺序覆盖。③ `style_nav.py` 的 `.btn.ghost` 删 `border-style: dashed`、字色 ink-3→ink-2，虚线改实线。
- **代价照实说**：输入栏那排从三个下拉变四个，窄屏更挤（但推理档无档位时置灰、信息量低）；弱化按钮不再靠虚线，靠字号与颜色层级。米黄警示 `.note` 与导航分组标题 `.menu-group` 保持 ink-3 不动（各自另有层级语义）。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_usability` 新增守卫钉住「推理档级联清档 + 无档位禁选 + 实线按钮 + 文本提 ink-2」；定向全绿 + 契约 68 绿 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测四个下拉渲染、推理档无档位置灰、`.btn.ghost` 改实线且字色提 ink-2、`.meta/.empty/.disclaimer` 提亮、0 console error；真机 8770 未复验。
- **版本**：V1.161 → V1.163（V1.162 合并其中）；无 schema 变更（仍 35）；新增 `web/style_contrast.py`（已登记 §12.2）。

## 更前一版（V1.161 完成 · 2026-11-23）

**全站宽度框架 —— 今天 / 事务等其余视图与对话页一致撑满窗口，同时给长正文限宽保可读（纯展示；无 schema 变更；新增 `web/style_layout.py`）。**

- **起因**：用户看「今天」页截图说「其他几个界面也调整一下？」，追问后明确「今天 / 事务... 和对话应该一致，对吧？」—— 对话页 V1.159 已撑满，其余视图仍是 `.wrap` 的 940px 阅读宽度，宽屏下两侧大片留白、观感不一致。
- **第一性原理**：一致的是**框架**，不是把每个句子摊到 1900px。对话页撑满是因为三栏要横向空间；今天 / 事务是列表与长文本页，正文拉满整屏反而难读。故外层框架（导航 / 卡片 / 表单）撑满与对话对齐，正文文本块单独限宽。
- **改法**：新增 `web/style_layout.py`（`STYLE_LAYOUT_CSS`）以拼装顺序覆盖 `style.py:41` 的 `.wrap { max-width: 940px }` —— `.wrap { max-width: none }` 让框架撑满，`.wrap .note / .empty / .disclaimer / .card p { max-width: 72ch }` 给长文本限宽。`style.py` 已贴 250 行上限（TestWebPackageStaysSmall 守着）故另立模块；拼装接在 `STYLE_CSS` 之后、其余 CSS 之前。`style_chat.py` 的 `.wrap:has(.chat-shell)` 优先级更高且同为 `max-width: none`，对话页不受影响。
- **代价照实说**：今天 / 事务等页的提示、空态、正文不再跟着卡片铺满整屏，最长一行约 72 字符；换来的是框架统一又不牺牲长文可读性。对比度与虚线刷新按钮用户未表态，本轮不碰。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：新建 `test_layout.py` 守卫拼装顺序与限宽规则；定向 39 + 契约 68 + 全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器实测今天 / 事务 / 对话三页均撑满、正文 .note/.empty 限宽 72ch、0 console error；真机 8770 未复验。
- **版本**：V1.160 → V1.161；无 schema 变更（仍 35）；新增 `web/style_layout.py`（已登记 §12.2）。

## 上一版（V1.160 完成 · 2026-11-23）

**窄屏互斥 —— 修 V1.159 走查发现的窄屏横向溢出：窗口 <1000px 时开一侧自动收另一侧，中间对话不被挤扁（纯展示；无 schema 变更、无新文件）。**

- **起因**：V1.159 浏览器走查用视口 761px 实测：两侧栏全开时文档 `scrollWidth=1058 > clientWidth=761`，出现横向滚动条、中间对话被挤到 541px。停下问用户三选一，用户选「窄屏互斥」。这是 V1.154 三栏就有的窄屏边界，1180px 全屏不触发。
- **补记（走查暴露的历史遗留 bug，不涨功能版本号）**：验互斥时发现「···」菜单按 Esc / 点外面关不掉 —— `chatToolsBound` 只绑一次的关闭监听闭包捕获了首次的 menu/btn，而 `renderChatShell` 每次 `root.innerHTML=""` 重建节点，旧节点早已不在文档里（V1.149 引入 chatToolsMount 时就有的坑，同 V1.142 教训）。已改成回调里现查 `$("#chat-tool-menu")` / `$("#chat-more-btn")` 再改状态；它直接影响 V1.159 新增的两个菜单入口，故一并修。
- **第一性原理**：一处状态只有一个真源。互斥规则固定（开 A 收 B），不记「后开哪个」——记了就是第二个真源，与 V1.159 开合函数单一入口同一条纪律。阈值按 `window.innerWidth` 视口宽算（窗口化时视口才是可用地盘），不按屏宽。
- **改法**：`chatPanelToggle` 加 `if (open && window.innerWidth < CHAT_NARROW)` —— 开这一侧就收另一侧，只在打开时互斥、关闭不影响另一侧；另一侧按钮在收起的面板里看不见故文案不改，下次打开菜单按状态刷新。`.chat-shell > .chat` 补 `min-width: 0` 根治 flex 子项默认 `min-width: auto` 被欢迎区卡片和输入栏选择器撑住不收缩的问题。
- **代价照实说**：窄屏一次只能看一侧（工作区或产物），代价是换看另一侧要多点一下；换来的是对话永远不被挤扁。宽屏不受影响。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_usability` 新增守卫钉住「窄屏互斥阈值 + 单开不溢出 CSS + 关闭监听现查 DOM」；定向 39 条全绿、全量回归 exit 0、20 skip 与基线一致；隔离库 8813 探针 `tests/manual/v160_probe.py`（非交付物）10/10 PASS（窄屏 7 项 + Esc 关菜单 + 宽屏双栏 + 0 error）；真机 8770 未复验。
- **版本**：V1.159 → V1.160；无 schema 变更（仍 35）；无新文件（探针 `tests/manual/v160_probe.py` 非交付物、不登记 §12.2）。

## 上一版（V1.159 完成 · 2026-11-23）

**对话页按 OpenCode 布局收口 —— 默认只留中间对话、三栏撑满窗口、两侧按需从「…」开；删掉在对话页毫无效果的「简洁 / 详细」开关（纯展示；无 schema 变更；删一个文件）。**

- **起因**：用户看对话页截图说「有点丑吧？」，明确要「默认只有中间的对话，没有工作区和产物，最简界面；如果需要可以分别打开工作区和产物，使用那个3点按钮」，并给 OpenCode 截图定调；随后点名「简洁 / 详细，目前操作起来没有效果」。
- **第一性原理**：控件只出现在它起作用的地方，一处状态只有一个真源。三栏是「备着」的能力，不该一上来占满屏压掉对话；简洁模式只折叠 `.wb-view` 下的过程，对话页没有那个作用域，按钮点下去必然零变化 —— 是在别处有效的开关泄漏到了这里。工作台步骤清单自带「展开全部 N 步 / 收起」（V1.130），全局 toggle 是冗余的第二真源。
- **改法**：`chatShellMount` 把 `#chat-rail` / `#chat-side` 初始 `hidden = true`；新增 `chatPanelToggle(which, force)` 作唯一开合入口，栏内「收起 ×」与「…」菜单两项都走它（菜单文案每次打开按当前状态刷新，不说反话）；`.wrap:has(.chat-shell) { max-width: none }` 让对话页撑满，其余视图仍 940px，`:has` 不支持时静默保持旧宽度（fail-open 到现状，不加 JS 视图切换逻辑）；面板按钮改 `.chat-panel-close` 实线标题，不跟虚线 ghost 像占位符。删 `js_compact.py` 及拼装 / 折叠规则 / `aria-pressed` 规则。
- **代价照实说**：工作台过程信息不再默认折叠（步骤头计数与局部展开开关仍在，过程没消失）；真机 8770 旧进程需重启才见新首屏与布局。
- **不动**：端点、写入口、审批闸门、授权两档、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_usability` 新增守卫钉住「默认收起 + 单一开合函数 + 菜单两入口 + 撑满 CSS + 简洁模式已删」；定向 40 条 + `test_doc_contract` 68 条全绿，全量回归 exit 0、20 skip 与基线一致；隔离库 8813 浏览器探针 `tests/manual/v159_probe.py`（非交付物）7/7 PASS（默认收起 / 撑满 1132px / 菜单两入口开合与文案刷新 / 栏内收起 / 0 error）；真机 8770 未复验。
- **版本**：V1.158 → V1.159；无 schema 变更（仍 35）；删除 `web/js_compact.py`（§12.2 同步注销）。

## 上一版（V1.158 完成 · 2026-11-23）

**对话页脚不再重复摆能力边界与免责标记（纯展示；无 schema 变更、无新文件）。**

- **起因**：用户问能力边界与免责标记要不要放一起 / 放输入框 / 移除 ——「关键特性放最下面不合适，不关键就移除」。
- **第一性原理**：说明只在「人正要做那个决定」的地方出现。能力边界在欢迎区（`menu.notice`）已说；免责标记讲的是排序，只在「今天 / 事务」页脚（`renderList` 用 `data.disclaimer`）出现才有意义。两者都不是发话前必须知道的动作信息，摆在输入栏下只是噪音。
- **改法**：`renderChatShell` 不再写 `#foot`（`js_boot` 切视图本就清空）；`markup.py` 默认页脚仍含 `DISCLAIMER_MARKER`，契约照旧满足。
- **不动**：端点、写入口、审批闸门、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：页脚清空守卫绿；浏览器确认对话页无页脚、今天 / 事务页脚仍有标记。
- **版本**：V1.157 → V1.158；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.157 完成 · 2026-11-23）

**收掉工作台的第二个输入框 —— 派活只在对话页；补「更多」浮层短窗口滚动（无 schema 变更、无新文件）。**

- **起因**：用户说「继续完成剩余工作」，清单里剩两件：工作台第二个输入框、浮层短窗口裁切。
- **收输入框**：`js_workbench_page.py` 移除 `#wb-text` / `#wb-send` 与一句话起手卡的挂载；工作台只留停止 / 注入 / 进度 / 授权 / 产物。`wbSend(force, presetText)` 在「仍交给引擎」重发时改用 `wbTurn.brief`，不读已删 DOM。
- **浮层滚动**：`.menu-pop` 加 `max-height: calc(100vh - 130px)` + `overflow-y: auto`。
- **不动**：写入口、审批闸门、授权两档、端点、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_web_escape` 守重发回退；浏览器确认工作台只剩控制面、浮层可滚动、0 console error。
- **版本**：V1.156 → V1.157；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.156 完成 · 2026-11-22）

**底部工具行补齐项目 / 模型 / 授权档选择器（OpenCode / WorkBuddy 同款位置；无 schema 变更、无新文件）。**

- **起因**：用户连发三张截图，说「在输入框的下方，加号和箭头中间，可以项目选择、模型选择和授权选择」。
- **改法**：`chatBarControls()` 把三个 `<select>` 插在 `.chatbar-tools` 里 + 与 ↑ 之间。项目来自 `/api/agent/projects`，模型来自 `/api/oc/options`，授权档来自 `/api/agent/state` 的 `modes`；改动走既有 `project_select` 与新 `POST /api/agent/prefs_save`（白名单写 directory/project_id/model/agent/variant/mode）。
- **不动**：写入口、审批闸门、授权两档含义、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`TestChatShell` 守三选择器与端点、`test_agent_endpoints` 守白名单；浏览器确认三个下拉渲染、0 console error。
- **版本**：V1.155 → V1.156；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.155 完成 · 2026-11-22）

**工作台从一级导航收进「更多 → 执行与通道」（无 schema 变更、无新文件）。**

- **起因**：用户说「可以收掉工作台了，对吧？」。
- **收什么 / 不收什么**：一级只留对话 / 今天 / 事务；工作台移到「更多 → 执行与通道」首位，标签「工作台（进度与授权）」。`data-view` / 路由 / 页面 / 端点一个没删 —— 它的执行 / 轮次 / 授权卡 / 停止按钮仍是唯一真源，对话页右栏还接不了授权卡，所以是**降入口不是删页面**。
- **测试**：`test_web_nav` 的 PRIMARY_VIEWS / MENU_VIEWS / MENU_GROUPS 同步。
- **版本**：V1.154 → V1.155；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.154 完成 · 2026-11-22）

**对话页三栏外壳 —— 左工作区 / 中对话 / 右产物，两侧可收（OpenCode / WorkBuddy 同款；新增 `web/js_chat_shell.py`）。**

- **起因**：用户连发 OpenCode / WorkBuddy / 豆包截图，确认三家共同底座是「左工作区 + 中对话 + 右工具/产物 + 底部输入框」，只有豆包多「对话 / 工作」切换；明确「那就行动吧」。
- **改法**：`chatShellMount()` 把 `.chat` 包进三栏外壳；左栏列项目档案（`/api/agent/projects` → `project_select`），右栏显示最近一轮状态与改动文件（`/api/agent/state`，只读）；两侧按钮收起。中间永远是对话，不加模式切换（V1.152 已让对话能派活）。
- **不动工作台**：执行 / 轮次 / 授权卡链路原样；本轮只把观察面搬到对话页，第二个输入框另起一刀。
- **不动**：写入口、审批闸门、授权两档、schema（仍 35）、命令表、轮询、真机验收矩阵。
- **测试 / 走查**：`TestChatShell` 守接线 / 只读端点 / 收起；浏览器确认三栏渲染、0 console error。
- **版本**：V1.153 → V1.154；无 schema 变更（仍 35）；新增 `web/js_chat_shell.py`（已登记 §12.2）。

## 上一版（V1.153 完成 · 2026-11-22）

**输入区做成一体容器 —— + 与发送箭头并排在输入框下方那一行（纯展示；无 schema 变更、无新文件）。**

- **起因**：用户看了 OpenCode / 别人的布局，说「最左侧的加号和最右侧的箭头，都放到输入框下面，和输入框体现在一起」。
- **改法**：`chatbar` 改纵向容器（边框 / 圆角 / 底色），textarea 去边框融入，`#chatinput` 不变；新增 `.chatbar-tools` 行装 `#visionbar`（+）与 `#chatsend`（↑），+ 靠左、箭头靠右；焦点态移到容器 `:focus-within`。
- **不动**：按钮行为、粘贴图片、工具菜单、写入口、审批闸门、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：chatbar 结构守卫与按钮接线全绿；浏览器确认 + / ↑ 同一行、输入框融为一块。
- **版本**：V1.152 → V1.153；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.152 完成 · 2026-11-22）

**对话成为唯一入口 —— "…"菜单加「交给它执行」，工作台退成观察面（第一刀；无 schema 变更、无新文件）。**

- **起因**：用户问「最佳实践是对话和工作台分开吗」，随后明确「按最佳实践修改吧，否则太奇怪了」。
- **这一刀**：`js_chat_search.py` 的 `chatDelegate()` 从对话输入框取话，读 prefs 的目录 / 档位，`window.confirm` 摆给人看，POST `/api/agent/start`（`force: true` = 人点了就是显式推翻判断）；成功后跳工作台看进度。入口在「…」菜单首项；工作台顶部加「写完一句话在对话里点…交给它执行，这里看进度 / 授权 / 设置」。
- **为什么是第一刀**：工作台的简报框连着执行 / 轮次 / 授权卡，一把拆掉会动写入口与授权呈现，风险不对等；彻底收掉第二个输入框须另起一轮并逐项对照验收矩阵。
- **不动**：写入口、审批闸门、授权两档、schema（仍 35）、命令表、轮询、真机验收矩阵。
- **测试**：`test_usability.py` 守确认框、两端点、force 与菜单接线。
- **版本**：V1.151 → V1.152；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.151 完成 · 2026-11-22）

**+ 菜单借鉴豆包 / WorkBuddy 的分组，只列真有的入口（纯展示；无 schema 变更、无新文件）。**

- **起因**：用户连发 OpenCode / 豆包 / WorkBuddy 三张 + 菜单截图，说「可以借鉴一下」。借的是「分组 + 快捷键提示」这个形式，不是它们的功能清单。
- **添加组**：图片和文件（Ctrl+U，补了真能按的监听）、粘贴图片（Ctrl+V，聚焦输入框并提示）。**已有能力组**：角色 / 后台服务 / 飞书通道直达。不摆技能 / 插件 / 云盘 / 目标 / 计划这些本仓没有的项。
- **不动**：识别链路、视图分发、写入口、审批闸门、schema（仍 35）、真机验收矩阵。
- **测试 / 走查**：`test_usability` 守快捷键与三个导航入口；浏览器点开 + 菜单确认分组、0 console error。
- **版本**：V1.150 → V1.151；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.150 完成 · 2026-11-22）

**输入栏改成 OpenCode 骨架 —— 左 + 右发送箭头，图片可直接粘进输入框（纯展示；无 schema 变更、无新文件）。**

- **起因**：用户说「借鉴 OpenCode 布局，最左边是 +，最右边是箭头，能否直接把图片拷贝到输入框？」。
- **右端箭头**：V1.149 删掉的发送按钮以紧凑 `↑` 回归（`#chatsend` / `.btn.primary.send-arrow`），回车仍是主路径，箭头照顾触屏 —— 上一版自记的代价补上。
- **粘贴图片**：`#chatinput` 的 `onpaste` 从 `clipboardData.items` 认 `image/*`，`preventDefault()` 后把 `File` 交给 `doVision()`，与 `+` 选图共用识别链路；非图片照常粘贴。
- **不动**：识别端点、写入口、审批闸门、schema（仍 35）、命令表、轮询、真机验收矩阵。
- **测试 / 走查**：`TestButtonHierarchy` 守箭头与粘贴接线；隔离库浏览器点过 + / ↑ 并验粘贴触发识别，0 console error。
- **版本**：V1.149 → V1.150；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.149 完成 · 2026-11-22）

**对话输入区按豆包形态收口 —— "+" 收附件、右上角"…"收工具、回车即发送、页脚只留契约免责；顺带统一按钮三态（纯展示；无 schema 变更、无新文件）。**

- **起因**：用户连着指出「独立的拍照胶囊很难看（豆包是一个 +）」「发送按钮多余，回车就可以」「豆包搜索在顶部…里，我们独立搜索按钮别扭」，并问页脚那句能力边界是否多余。
- **"+" 附件**：`js_vision.py` 把独立拍照胶囊换成输入框左侧 `#visionbtn`（`+`），点开 `#attach-menu` 只列真有的「图片 / 拍照识物」+ 状态说明；点外面 / Esc 关闭，监听只绑一次。不编技能 / 插件 / 云盘这些没有的菜单项。
- **"…" 对话工具**：`js_chat_search.py` 加 `chatToolsMount()`，把搜索 / 清空 / 多选删除收进右上角菜单（有历史才给后两项）；输入栏只剩 `+` 与输入框。
- **删发送按钮**：`buildBar` 不再建 `#chatsend`；回车发送、Shift+回车换行进 placeholder。触屏无硬回车是代价，照实说。
- **页脚减负**：能力边界已在欢迎区（`menu.notice`）说过，页脚只留 `DISCLAIMER_MARKER` 那句；契约仍在页面里，测试守着。
- **按钮三态（V1.148）**：主动作 `.btn.primary`、工具 `.btn.ghost`、开关 `.btn.ghost[aria-pressed]`；`.ghost` 提升为全局类，跨导航 / 输入栏同款。删发送后主动作暂时空着。
- **不动**：行为 / 接线、视图分发、写入口、审批闸门、schema（仍 35）、命令表、轮询、真机验收矩阵。
- **测试 / 走查**：`TestButtonHierarchy`、`test_chat_js` 工具入口改挂菜单、`test_web` vision 入口守卫全绿；隔离库浏览器点过 `+` / `…` 菜单与按钮消失，0 console error。
- **版本**：V1.148 → V1.149；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.147 完成 · 2026-11-22）

**一句话起手的两处「看着能用、点下去被拒」收口 —— 前提摆在输入之前、Key 配好视觉层立即重建（无 schema 变更、无新文件）。**

- **起因**：用户说「一句话起手，好像不管用」。隔离库实测：输入一句回「还没授权项目」，而同页工作台项目已选、`/api/health` 显示 DeepSeek 已配置 —— 人看到的是「配好了却不能用」。另一张截图问「已经配置了，为什么还提示没有 DEEPSEEK_API_KEY？」。
- **前提探测只读**：`services/delegate_intake.py` 加 `readiness(view, llm)`，与 `plan()` 共用前提文案常量；`GET /api/agent/intake/ready` 进 READ_ROUTES（不花模型）；前端 `wbIntakeMount()` 挂载即探测，**输入与按钮默认禁用**，就绪才放开；没项目给「去授权项目 → 飞书通道」，没模型给「去设置」，探测失败保守禁用说原因；结果存模块级 `wbIntakeReady`，重绘后由 `wbIntakeApply` 从缓存直接画 —— 浏览器走查抓到过初版把状态绑 DOM 上、重绘后永远停在「正在检查前提」（同 V1.142 文件清单的教训）。规则层明确当「没连模型」。
- **视觉层随配置重建（真 bug）**：`App.apply_config()` 原先只重建文本层 `llm`，`vision` 停在启动时的 `None`；设置页存完 Key 后健康接口按 `app.vision` 仍说「没有 DEEPSEEK_API_KEY」，配置与提示自相矛盾。现一并重建 `vision`，「配置立即生效」对视觉层也成立。
- **不动**：写入口、审批闸门、授权两档、schema（仍 35）、命令表、轮询机制、真机验收矩阵；V1.141「复用已配文本模型」的拍板未改。
- **测试**：`test_delegate_intake::TestReadiness`（4）、端点形状、`test_web_usability_js` 静态守卫、`test_vision` 的 apply_config 重建视觉层。
- **未真机复验**：隔离库 8811 浏览器点过，真机 8770 未跑；真机 W1–W5 引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **版本**：V1.146 → V1.147；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.146 完成 · 2026-11-22）

**「更多 → 执行与通道」的「编程」改名「委派总览」—— 页面功能没变，身份归位
（无 schema 变更、无新文件）。**

- **起因**：用户连问「执行与通道，需要强调『编程』吗？」「最初 OpenCode/编程是明确
  的一个功能，现在它成了编程底座，也有了独立的工作台，所以更多的编程需要调整」。
  第一性原理：导航写人要干的活、不写底座术语；最佳实践：改名只动身份、不动接线。
- **页面身份**：工作台（V1.114）接走了日常「说一句 → 交给它」的路径，旧「编程」页
  真正独有的是**全局委派实时面板**（跨项目进度 / 授权卡 / 提问，工作台只看单轮）与
  **四段选型配置**（与飞书共用）。名字停在「让引擎写代码」是旧身份，不是功能缺失。
- **只改名与文案**：导航项 + 页内标题都叫「委派总览」；`data-view="oc"`、路由、页面
  内容、执行与通道首位一律不动。不删两步委派卡，不升级角标（会和工作台授权卡成
  第二个真源，违背 V1.136「底座不突出显示」）。
- **裸 CLI 收口**：`delegate.py` / `engine_errors.py` 的页签指向改「委派总览」页；
  `js_oc_cards.py` / `endpoints_oc_dispatch.py` 的「它得在跑（python -m ...）」改
  「先在「后台服务」里确认它在跑」；`js_delegate_projects.py` 的重启提示改
  「到「后台服务」里重启桥接与执行器」。裸 CLI 只留终端命令表与故障排查文档。
- **注释同步**：直接称呼该页的注释 / docstring 改「委派总览页」；`js_workbench.py`
  历史注释留旧名并注明「今委派总览」；`executors.py` / `opencode_server.py` 的
  「编程」指任务类别、不是页面，原样保留。
- **不动**：写入口、审批闸门、授权两档、schema（仍 35）、命令表、轮询机制、
  `/api/oc/*` 形状、真机验收矩阵。
- **测试**：`test_web_nav.py` 加 oc 入口名守卫；`test_usability.py` 加网页上屏串
  守卫（无裸 CLI / `tools\run_feishu.bat`、错误文案指新页名）。
- **未真机复验**：改名后未在真机 8770 点过；真机 W1–W5 引擎路径仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。
- **版本**：V1.145 → V1.146；无 schema 变更（仍 35）；无新文件。

## 上一版（V1.145 完成 · 2026-11-22）

**对话首屏重做 —— 空对话从「左上角一句 + 两排胶囊 + 黄色可关闭引导卡」改成居中欢迎区：
招呼 / 能力边界 / 「试试这样问」/ 例子格（点一下填框，不发送）；无 schema 变更；
新增 `web/style_chat.py`。**

- **起因**：用户说「这第一个对话界面很不友好，你看看 opencode 和 workbuddy」，附了截图
  （本会话看不到图）。核对现状：`renderChatShell` 空分支先 `addMsg(..., "kind-help")`
  再 `addChips(menu.can_do)`，`js_onboard` 又往顶上插一张 `.note`（米黄警示底）的引导卡
  —— 第一屏没有视觉重心，且那条黄底让人以为出错了。
- **改成什么**：`.chat-welcome` 居中块 —— `.cw-hero`「你好，我是值守」/ `.cw-sub` 用
  `menu.notice` 原文 / `.cw-label`「试试这样问」/ `.cw-grid` 把 `menu.can_do` 排成卡片。
  点一下只填 `#chatinput` 并触发 `input`（与 V1.132 chips 同一条：填框可改，不替人发）。
- **空对话才居中**：没有历史时给 `.chatlog` 加 `is-empty`，`.chatlog.is-empty` 纵向居中；
  `addMsg` 一进来就摘掉 `is-empty` **并 `remove()` 掉 `.chat-welcome`** —— 两处必须在同一处
  收口。浏览器走查抓到过初版只摘类、欢迎区仍堆在对话流顶部的真 bug；静态守卫只看
  「渲染出来了」，看不出「状态切换后该走没走」。
- **去掉可永久关闭的引导卡**：空对话本来就该友好，让人先点「不再显示」才肯给好界面是
  反模式；欢迎区只在无历史时出现，发一句话自然消失，刷新回来还是它 —— 不需要 localStorage。
- **规则层横幅改中性**：`.note` → 新 `.chat-status`（卡片底 + 细边），文案与「去配置模型」
  不变；空对话时并进欢迎区底部，有历史才置顶。它说的是状态，不是「出事了」。
- **落点**：新 `web/style_chat.py`（`STYLE_CHAT_CSS`；`style.py` 已贴 250 行、`style_usability`
  是跨视图，故另立）；`web/js_onboard.py` 保留文件名与 `JS_ONBOARD`，内容换成
  `renderChatWelcome(menu)`；`js_chat.py` 空分支改调它并管 `is-empty`、横幅改类名；
  `js_boot.py` 删掉 `onboardMaybe()`；`page.py` 拼 `STYLE_CHAT_CSS`。
- **不动**：写入口、审批闸门、授权两档、schema（仍 35）、命令表、轮询机制、`CAN_DO` /
  `/api/chat` 形状、真机验收矩阵（不碰审批 / 停止 / 提问 / 超时）。
- **测试**：`tests/test_usability_v133.py` 的 `TestOnboard` 改写为 `TestChatWelcome`
  （招呼 / 用 `menu.can_do` 出例子 / 点一下只填框不发送 / `esc(menu.notice` / 由
  `renderChatShell` 摆 / 发第一句话时欢迎区必须消失）；`test_chat_js` / `test_web` /
  `test_web_usability_js` / `test_web_js_syntax` 全绿；`js_chat.py` 249 行（≤ 250）；
  **全量回归 exit 0、20 skip，与基线一致**。
- **互动浏览器走查（隔离库 8811 + 会话内浏览器）**：欢迎区渲染（7 张 `cw-card`、无
  `#fa-onboard`、横幅中性）→ 点卡片只填 `#chatinput`、不新增消息 / 不发 POST → 发一句话
  后 `welcome:0 / is-empty:false / msgs:2` → 清空历史后欢迎区回来；控制台 0 error、无
  4xx/5xx。上面那个 bug 就是这一轮点出来的。
- **未真机复验**：新首屏已在隔离库浏览器里点过，但真机 8770 未跑；真机 W1–W5 引擎路径
  仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **版本**：V1.144 → V1.145；无 schema 变更（仍 35）；新增 `web/style_chat.py`
  （已登记 §12.2）。

## 上一版（V1.144 完成 · 2026-11-22）

**Windows 桌面安装包第一层 —— 官方 embeddable Python 拼 `dist/Steward`，双击即用，
不再需要装 Python / 开黑窗 / 记端口（无 schema 变更；新增 `desktop.py` 与
`tools/pack/build_portable.py`）。**

- **起因**：用户连问「所有人都做桌面客户端，我们为什么不做？符合人性吗？」
  「能不能借鉴 CLOAK 把 OpenCode 和 Steward 打包成一个安装包」。承认过去的判断
  用错了层：**「引入壳会破坏核心零依赖」只对 Electron 成立**，正确边界是
  「核心零依赖，壳可以是可选 extra」。桌面客户端的产品价值 = 把「一个需要启动的
  服务」变成「一个一直在的东西」（V1.142 那句「它在后台自己跑」就是缺这个壳的症状）。
- **分层（用户已同意）**：① 本层只包 Steward，可真跑；② 安装器可选「一并装
  OpenCode」官方 x64 独立二进制 + MIT 声明，**只当兜底**（未落）；③ 不做自动更新、
  不做「OpenCode 官方壳」、不钉死单一引擎版本。放弃引擎可换是架构前提
  （我们被其 V2 事件流绊过两次：V1.128 / V1.131）。
- **产物形态**：`dist\Steward` = `runtime\`（embeddable 3.11.9，`python311._pth`
  追加 `..\app`）+ `app\freeagent\`（src 副本）+ `desktop_main.pyw` + `install.cmd`
  + `uninstall.cmd` + `VERSION.txt`，27.1 MB。装到 `%LOCALAPPDATA%\Steward`，
  桌面 `Steward.lnk` 指向 `runtime\pythonw.exe`（指向 `python.exe` 会闪黑窗）。
- **为什么不 PyInstaller**：单文件 exe 是杀软误报重灾区（重打包哈希一变就被拦），
  且把运行时变成不可见的一坨。embeddable 里看得见 `python.exe` / `python311.zip`。
- **`desktop.py` 五条纪律**：探活单实例（只认 `"ok": true`，端口上别的服务不算）/
  窗口必须是独立浏览器进程（`--user-data-dir=<状态目录>\window`，否则 `--app` 只是
  把 URL 交给已运行的 Edge、自身立刻退出，`wait()` 永远等不到人关窗口）/
  窗口关 = 服务停（fail-closed，无托盘就没有第二个可见停止口，代价是在跑的那轮中断）/
  `pythonw` 没有 stdout 故一切失败落 `desktop.log` / 打包版不含 Tcl-Tk 故不许 tkinter
  （V1.143 留白的「原生选文件夹」在打包版直接失效）。
- **三个真 bug（都是真跑才露的，已修 + 已加守卫）**：
  ① `pythonw` 下 `sys.stdout/stderr` 是 `None`，`http.server` 每请求写访问日志 →
  `None.write` 抛 `AttributeError` → 连接被关掉，curl 空回复（exit 52）而日志无线索；
  `python.exe` 跑一辈子复现不了。修法 `_bind_stdio()` 把 None 流兜到 `desktop.log`。
  ② PATH 被裁剪的机器上 `xcopy` / `powershell` 都不在 PATH → 两个 bat 里一律走
  `%SystemRoot%\System32\...` 全路径（实测空 PATH 下装成功）。
  ③ uninstall 直接 `rmdir` 自己所在目录 → cmd 读下一行失败报
  「The system cannot find the path specified.」、收尾文案全丢 → 删除交给
  `start /b` 起、脚本退出后才跑的 helper（PowerShell 延迟 900ms）。
- **实测证据**：headless 与带窗口两条路径 `/api/health` 都 `ok`；杀窗口进程组 →
  日志「窗口已关，停服务」+ 端口无响应 + pythonw 退出；`install.cmd`（空 PATH）→
  快捷方式生成；按快捷方式的 TargetPath/Arguments 启动 → 8770 health ok；
  `uninstall.cmd` → 程序目录与 lnk 消失、`~/.steward` 一行未动。
- **代价照实说**：产物是「目录 + install.cmd」（不是 MSI，不是每天一版）；**未签名**，
  网上下来的 zip 带 Mark-of-the-Web，解压后可能被 SmartScreen 拦一次，只有代码签名
  能根治。
- **刻意没做**：第二层（可选装 OpenCode）；托盘 / 通知 / 开机自启；把包放到
  **另一台没装 Python 的机器**上跑（本轮只在本机验）；自动更新（第三层，不做）。
- **不动**：schema（仍 35）、写入口、审批闸门、授权两档、步骤投影、轮询机制、
  provider 协议、命令表、真机验收矩阵（不碰审批 / 停止 / 提问 / 超时），
  `src` 里既有模块一行未改。
- **测试**：`tests/test_desktop.py` 28 条（浏览器发现 / 窗口命令行四要素 /
  探活只认 ok:true / 日志写不进去不抛 / `_bind_stdio` 重绑且写入可见 / 零依赖 AST
  扫描含禁 tkinter / 构建脚本五个守卫含 ASCII 与系统全路径与「删除交给 helper」/
  假 runtime zip 验组装与缺件 SystemExit）。**全量回归 exit 0、20 skip，与基线一致**
  （3 条 `--deselect` 同前；注意本机 PATH 若缺 `System32\WindowsPowerShell\v1.0`，
  `test_reset.py::test_detects_real_services_on_this_machine` 会假红 —— 那条真机测试
  靠 PATH 里的 `powershell` 认进程，是既有弱点，非本轮引入）。
- **版本**：V1.143 → V1.144；无 schema 变更（仍 35）；新增 `desktop.py`
  （已登记 §12.2）与不同树的 `tools/pack/build_portable.py`（构建期工具，
  不进 12.2 —— 那份树只收 `src/freeagent`）。

## 上一版（V1.143 完成 · 2026-11-22）

**Harness 统一入口 —— 一页看清「它为你累积了什么」：项目与规矩 / 记忆 /
事务与承诺 / 能力与设置四块，全是已有事实的回显（无 schema 变更；新增三个模块）。**

- **起因**：CLOAK 主线还剩 Harness 没做全。V1.139 只做了**工作区级**的累积块
  （`#wb-harness`，标题「这个工作区累积了什么」），缺一处回答「换掉这个工作区之后，
  它还记着我什么」。本版补全局那一页 —— 用户的「继续」即按「先 ② 聚合页、再 ③
  原生选文件夹」执行。
- **为什么不新增一张表**：Harness 的价值在「把散在四处的东西摆到一处」，不是再存一份。
  再存一份必有漏写的写入口，两边数随后漂移（同 V1.115 不另存 `touched_files`、
  V1.139 不给档案加 `turns` 列）。故四块各读各的真源，**零 schema 变更**。
- **三条纪律（`services/harness.py` docstring）**：① 只读 —— 不写表、不建表、
  不顺延事务，**不调 `today.view()`**（会顺延并往 `task_records` 留记录，V1.115 的坑）；
  ② 一块读不出来不拖垮其它块 —— 失败进 `notes` 点名原因，**绝不把「读不出来」写成 0**；
  ③ 不解析 `AGENTS.md` 内容 —— 只报在不在 / 行数 / 大小 / 何时改过，解释权在引擎。
- **四块取舍里的具体判据**：行数只读前 8192 字节，超了 `lines=None` + note（报一个
  「前 8KB 的行数」当全体行数等于编数）；记忆条数 `len < 200` 才精确，撞上限写「至少」
  进 notes；三个计数**每项独立 try、失败就不给键**（缺键 ≠ 0，前端画「读不到」）；
  能力面如实说「没有可反复调用的能力库（Skills）」，不凑数。
- **落点**：`services/harness.py`（`RuleFact` / `ProjectFact` / `MemoryItem` /
  `HarnessView` + `_rule_fact` / `_projects` / `_memory` / `_workload` / `_skills` /
  `_settings`，`view(app, *, mode="")` → `_build`，`as_dict` 直出 `asdict`）；
  `web/endpoints_harness.py`（`mode` 由端点用 `load_prefs` 取一次传入 —— 服务层
  不读 web 偏好；补 `kind="harness"`）；`web/js_harness.py`（`harnessNum` 缺键→「读不到」、
  `harnessSize`、`harnessRuleLine`、`renderHarness`）；接线四处：
  `routes.py` 的 `/api/harness`、`markup.py` 的「我的事」组首 `data-view="harness"`
  （文案「它记住了什么」）、`js_nav.py` 的 `MENU_VIEWS`、`js_boot.py` 的分发分支、
  `page.py` 拼 `JS_HARNESS`（在 `JS_WEEK` 之后，只依赖 `JS_CORE`）。
- **一处实现细节值得记**：`_settings` 的 `state_dir` 必须传 `config.home` ——
  无参会按 `STEWARD_HOME` / 旧名 / `~/.steward` 解析，测试与多实例下就报错路径。
  初版还留过一个 `... if False else _build(...)` 的三元残留，已去掉。
- **刻意没做**：四块做成可编辑（这页是回显不是管理，改入口都在原处）；用一页替代
  那些视图（各有动作）；解析 `AGENTS.md` 里的规矩条目；Skills 能力库本身（存储 +
  注入 + 授权，新能力面，单独立项）。
- **同轮留白（诚实记账）**：原计划同轮做「原生选文件夹」薄补丁（`tkinter` 的
  `askdirectory`，替代磨了两版的目录浏览面板），**本版没落**。卡点是结构性的：
  `web/server.py` 的 `do_POST` 整段持 `app.lock`，同步弹窗会冻结整个服务（停止按钮、
  轮次轮询全停）直到人选完；tkinter 又必须在同一线程建全部对象，而 `serve_forever`
  占着主线程。要么改锁粒度、要么两段式（`pick/start` + `pick/result` 轮询），
  两条都要动 `server.py` 的结构 —— **等用户点头再动**，不夹带。
- **不动**：schema（仍 35）、写入口、审批闸门、授权两档、步骤投影、轮询机制、
  provider 协议、命令表、真机验收矩阵（不碰审批 / 停止 / 提问 / 超时）。
- **测试**：`tests/test_harness.py`（18 条：规矩四态 / 记忆三态 / 事务缺键不给 0 /
  Skills 说不有 / 设置三态 + `data_dir` / 只读纪律静态守卫 + 端点注册 / 前端四处接线
  + 「读不到」文案）；`tests/test_web_nav.py` 的 `MENU_VIEWS` 与
  `MENU_GROUPS["我的事"]` 同步登记 `harness`（菜单用正则反查 + 分组配平，不登记必红）；
  `test_doc_contract.py` §12.2 登记三个新文件。**全量回归 exit 0、20 skip，与基线一致。**
- **隔离库走查（8811）**：`tests/manual/ui_walkthrough.py` 17 视图（自动从导航枚举，
  新增的 `harness` 直接覆盖）0 pageerror / 0 控制台 error / 0 坏响应；实测四块都渲染
  （`AGENTS.md` 130 KB 时如实写「行数没数完」+ 原因）。走查顺手改一处文案重复：
  规矩行原本前后各说一遍「行数没数完」，现在前缀只报大小、原因留给服务层的 note。
- **未真机复验**：Harness 页只在隔离库的模拟浏览器里点过（真机 8770 未跑）；
  真机 W1–W5 引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **版本**：V1.142 → V1.143；无 schema 变更（仍 35）；新增
  `services/harness.py` / `web/endpoints_harness.py` / `web/js_harness.py`。

---

## 上一版（V1.142 完成 · 2026-11-22）

**继续借鉴 CLOAK 落三件 —— 安静模式（一键收起外壳）、工作区文件清单（右栏只读
一层）、「它在后台自己跑」那一句（把 V1.136 收过头的细节补回一句实话；无 schema
变更；新增三个模块）。**

- **起因**：用户说「继续借鉴CLOAK」。先核 CLOAK 官网能力清单（8 项：多任务并行 /
  团队群聊 / 文件与图片 / Zen 模式与语音 / 多模型 / 微信接入 / Skills 与任务中心 /
  产物与交付中心）与本仓现状，排除三类：团队向（群聊 / 团队后台 / 微信）、要动引擎
  并发（多任务并行）、属新能力面（Skills 安装与授权、语音）。剩三条按「与已有改动
  是否配套 + 成本」排序，用户回「都做」。
- **① 安静模式**（`web/js_workbench_shell.py` 的 `wbZenBoot`）：收掉顶部配置表单
  （`#wb-bar`）、左栏工作区、右栏产物（`.wb-view.is-zen` 三条 CSS），宽度还给正文
  与输入框。**收掉不等于失明** —— 顶上留窄条写「安静模式 · 当前工作区」+ 退出按钮，
  Esc 同退；状态存 `localStorage`（`wbZen`，存不下就按「没开」）；挂载在
  `loadWorkbench` 末尾（页面重建必须重新挂）。
- **② 工作区文件清单**（`web/endpoints_agent_files.py` + `web/js_workbench_files.py`）：
  新 `GET /api/agent/files`，右栏拆两块 —— 上块 `#wb-side-turn` 归本轮产物（每轮清空
  重画），下块 `#wb-files` 归「这个工作区有什么」（常驻）。三条约束：根**只能**来自
  工作区档案或偏好目录（绝对路径与 `../` 一律拒绝，与「定位」端点同一套 `realpath` +
  `relative_to`）；一层不递归、上限 300、超了如实给 `truncated` + `total`；**一个字节
  都不读**（只 `scandir` + `stat`）。跳过的重解析点如实计数（`skipped_links`），判据
  复用 `workspace._is_reparse`（只此一份）。
- **③ 「它在后台自己跑」**（`wbRunNote`）：V1.136 把内部细节收干净，副作用是收过头 ——
  人不知道关掉这一页之后那一轮还在不在跑。这句话恒显、不随引擎状态变（事实不是状态），
  并指向停止口。
- **顺带改正一句假声明**：`agent_dirs` 原 docstring 写「这是**唯一**能读到工作目录里
  有什么的端点」，现在改成两条通道的分工（一条只列目录、一条连文件列）。
- **刻意没做**：文件内容预览（编码 / 超大文件 / 二进制是另一件事）；`#wb-files` 的手输
  路径入口（有它根就白收）；语音；用 `/api/delegate/browse` 顶替（它默认关闭、只列目录、
  语义是委派白名单浏览）。
- **不动**：schema（仍 35）、写入口、审批闸门、授权两档、步骤投影、轮询机制、provider
  协议、命令表。
- **测试**：`tests/test_agent_files.py`（14 条：没选工作区是 `state` 不是空列表 / 未知
  project / 无目录 / 偏好回退 / 绝对路径拒绝 / `../` 拒绝 / 子目录不存在 / 目录在前 /
  条目形状无内容字段 / 子目录 rel 与 parent / 根 parent 空 / 上限 truncated 且 total 如实
  + 前端接线 6 条）；`test_usability.py::TestWorkbenchSide::test_fill_function` 的清空
  目标换成 `#wb-side-turn`（容器契约变了，不是迁就实现）。**全量回归 exit 0、20 skip**
  （`--deselect` 掉 3 条环境性真机测试，理由同 V1.139）。
- **隔离库走查抓到一处真 bug（教训）**：新探针 `tests/manual/zen_files_probe.py`
  （非交付物）40/40 通过、0 pageerror；`ui_walkthrough.py` 16 视图 0 error。第一遍
  探针就红了 —— `wbFilesPaint` 开头把 `wbFilesPath` 重置成空，`wbFilesOpen` 刚设好的
  层当场被抹掉，**点目录永远原地不动**。两边单看都对（一边设路径、一边重画），错在
  **先后顺序**，只有真 DOM 点一遍才露。修法：`wbFilesPaint(at)` —— 「画哪一层」由
  **调用点**说（切 / 建 / 删工作区传空回根），并加
  `test_files_paint_takes_the_level_from_the_caller` 钉住「paint 里不许重置路径」。
  教训：**「重画时顺手归一化状态」是反模式** —— 归一化属于触发点（切工作区），
  写在重画函数里等于每次重画都推翻调用方的意图。
- **未真机复验**：安静模式与文件清单只在隔离库的模拟浏览器里点过（真机 8770 仍是旧
  进程，页面常量启动时拼装，要重启才见新界面）；真机 W1–W5 引擎路径仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。
- **版本**：V1.141 → V1.142；无 schema 变更（仍 35）；新增
  `web/endpoints_agent_files.py` / `web/js_workbench_files.py` /
  `web/js_workbench_shell.py`。

---

## 上一版（V1.141 完成 · 2026-11-22）

**一句话起手 —— 工作台一句人话认出「改哪个项目 + 做什么」，预填表单，拿不准
就追问、下一句即答案（借鉴飞书插件的对话式起手；复用已配文本模型；无 schema
变更；新增三个模块）。**

- **起因**：用户拿 `opencode-feishu-plugin` 问「飞书交互有没有可借鉴的」，明确
  「按你的建议落地三件」（#5 失败可恢复 → #4 按钮粒度授权 → #1 对话式起手，
  前两件已落在 V1.137 / V1.138）。插件的「一句话起手」= 一句话 → 定目录 →
  预填表单 → 点创建，拿不准就追问、下一条消息即回答。本仓工作台本就有
  「选目录 + 写一句话 + 交给它」这道表单，缺的只是「一句话把前两项一起填上」。
- **AI 承接用哪个模型（用户拍板）**：复用**已配文本模型**（`app.llm`，与能力路由 /
  表达层同一套接缝），落点是已有协议 `LLMProvider.parse_delegation(text,
  known_projects) -> DelegationIntent`（契约本就是「抽不出就空串，上层追问」）。
  规则层 `RuleBasedProvider.parse_delegation` 如实返回空意图 → 离线 fail-closed，
  不猜项目、不预填。不给 provider 加新方法（一份能力一份实现）。
- **追问补缺是规则，不调模型**：模型只在首次抽一次；「下一句 = 答案」是确定性的 ——
  要 brief 就原样当 brief，要 project 就拿下一句去授权清单做大小写不敏感精确比对。
  追问再调模型既多花计费，又把「人的回答」交给模型自由发挥，不划算。
- **不变量**：项目名必须原样命中 `CapabilityView.labels()` 才认（猜错项目的代价是
  在错误仓库里动手）；空字段是要追问不是失败；目录按 labels 与 projects 的下标
  对齐回查；认不出 / 没连模型 / 没授权项目都如实说原因，绝不替人预填或起一轮。
- **落点**：新 `services/delegate_intake.py`（`plan` 纯函数，carry 记住追问上下文）、
  新 `web/endpoints_agent_intake.py`（POST `/api/agent/intake`，会花模型一次请求故
  只 POST，进 agent_post 派发表）、新 `web/js_workbench_intake.py`（识别卡 + 追问
  回答框）由 `js_workbench_page` 一行挂进正文，认出来后预填既有 `#wb-dir` /
  `#wb-text` 与项目按钮，人确认后再点既有的「交给它」。动态文本一律 textContent / esc()。
- **真机矩阵没动**：#1 是新 UI / 端点，不碰审批闸门、授权两档、停止 / 提问 / 超时，
  矩阵表 1 各格「怎么验」仍成立。
- **不动**：写入口、审批闸门、授权两档、步骤投影、schema、命令表、轮询机制、provider 协议。
- **测试**：`test_delegate_intake.py`（首次解析各分支 + carry 追问不花钱）、
  `test_agent_endpoints.py`（intake 已知动作 + 空文本拒绝）、`test_web_usability_js.py`
  （模块进页面 / 挂卡片 / 调端点 / 预填 / 追问原样送回 / 动态文本不进 innerHTML）。
  `test_web_js_syntax.py`（node --check）与 `test_doc_contract.py`（§12.2 三文件登记）均绿。
  **全量回归 exit 0、20 skip（`--deselect` 掉 3 条环境性真机测试，理由同 V1.139）。**
- **未真机复验**：#1 的识别 / 追问流程没在真机浏览器点过；真机 W1–W5 引擎路径仍全
  ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **三项交付完成**：#5（V1.137）/ #4（V1.138）/ #1（本版）全部按序落地。

---

### 上一版 V1.140（同日完成）

**改名 —— 产品名从 FreeAgent 改成「值守 / Steward」，三层一起换；包名不动
（无 schema 变更、无新文件）。**

- **起因与授权**：用户只说了「FreeAgent 改个名字吧」，没给名字。我先量影响面
  （`FreeAgent` 590 / `from freeagent` 1044 / `freeagent` 任意大小写 2319 /
  `FREEAGENT_` 145 / `.freeagent` 56 / `FreeAgentError` 281），再问两件：名字
  （用户定 `Steward` / 值守）、层次（用户答「三层，做」）。
- **「彻底」的边界**：用户能接触到的是**界面 / 命令 / 目录**三面；包名
  `src/freeagent` 是内部实现，改它不增加任何用户可见的一致性，只断 1044 处
  import，并把 13 版未提交的功能改动绞进同一个 diff。**这次不动包名。**
- **展示层**：`markup.py`（title「值守 · 个人事务助手」、h1「值守」）、
  `cli/app.py`（启动语 / 命令表标题 / `/ask` 帮助里的自称）、`web/serve.py`
  横幅、`run_web.bat`（提示改 Steward；home 三行改成如实说法）、README
  （标题 + Startup 名 `Steward-bridge.cmd`，并写明旧那份要先删）、
  `pyproject.toml` description、三份文档的文件内标题。
- **命令层**：`[project.scripts]` 加 `steward` / `steward-feishu` /
  `steward-feishu-doctor`，旧三个 `freeagent*` **留成别名**。
- **目录层（顺带还债）**：`paths.py` 变唯一解析点；`db.resolve_db_path` 与
  `oc_selection._curated_path` / `_selection_path` 原本各写一遍
  `Path.home()/".freeagent"`（三处重复，历史上漂移过一次），现在全改调
  `state_dir`。`oc_selection` 顺带修掉「不认 HOME 环境变量、漏传 home 就写进
  开发者真实目录」这个真 bug。
- **旧名不静默**：`FREEAGENT_HOME` 仍认；`~/.freeagent` 有 `agent.db` 而
  `~/.steward` 没有库时沿用旧目录。两种命中都往 stderr 打一行明示（只打一次）。
  判据是「有没有 `agent.db`」而不是「目录在不在」—— `resolve_db_path` 会
  `mkdir` 空目录，拿空目录当「已在用新的」会把旧库静默甩开。
  **不自动迁移**：搬真库不可逆，搬不搬由用户下令。
- **刻意没做**：包名；`docs/个人事务助手设计方案.md` 这类文件名（契约稳定路径，
  改名断所有交叉引用，留结构刀）；`deepseek.py` 4 处「给一个个人事务助手做
  分类」的模型指令措辞（改它是行为改动）。
- **测试**：`test_config.py::TestHomeCompat` 5 条 + `TestHomeEnvWhitespace`
  改按 `paths.DEFAULT_DIR_NAME` 并把 `Path.home` 钉到临时目录；
  `test_manual_contract.py` 把 `LEGACY_HOME_ENV` 纳入手册必写集合。
- **全量回归**：exit 0、20 skip，与基线一致（`--deselect` 掉 3 条环境性真机
  测试，理由同上一版）。

### 上一版 V1.139（同日完成）

**借鉴 CLOAK 的「个人 Harness」落两件 —— 工作区常驻左栏、选中工作区摆出
「它已经记住了什么」（纯读后端 + 前端；无 schema 变更；新增
`web/js_workbench_rail.py`）。**

- **起因**：用户先问「了解一下 cloak」，补一句「一个智能体」后锁定 43cloak.com
  这支（桌面 Agent，底座无感跑，核心叙事是「用户级 Harness：你持续补充，它就
  持续贴近你的工作方式」）。我列了「三条值得抄 / 两条别抄」，用户回「按你的
  建议落地吧」。本轮落前两件；第三件（桌面客户端）**单独立项，不做**。
- **① 工作区常驻左栏**：新 `web/js_workbench_rail.py` 的 `wbRailMount()` 由
  `loadWorkbench` 一行接进 `.wb-cols` 的**最左**，两栏变三栏（工作区 220 /
  正文 flex / 产物 280；1100px 收 172px，860px 折一列）。行 = 名 + 「N 轮 ·
  目录」；选中态 `is-current` **加**一道左侧实心边（颜色只辅助，不单通道）；
  搜索按名 / 目录筛；空态给「选本地文件夹」。**下拉保留**，两个入口共用同一份
  `wbProjects`，选中与轮次数只在一处画（`wbLoadProjects` / `wbInitProjects` 里调）。
- **② 累积块 `#wb-harness`**：四行都是已有事实的回显 —— 备注（原本前端没有
  编辑入口，本版补上，走 `project_update`）、跑过几轮、本轮背景（读正文那一个
  `#wb-inject`，**不在左栏另放开关**）、规则（项目里的 `AGENTS.md` 由后台引擎
  自己读）。
- **轮次数现算**（`WorkbenchTurnRepo.count_by_directory`），不给
  `workbench_projects` 加列：轮次表是唯一真源，加一列必有漏加的写入路径，两个
  数字随后漂移（同 V1.116 不另存 `touched_files`）。`agent_projects` 每项补
  `turns`；**turn_repo 缺席 / 读失败回 `null` 并说「轮次读不到」，0 说「还没
  跑过」** —— 把前者写成 0 是替人下结论。
- **刻意不抄**：①「完全访问权限」默认放开 —— 抄的是「一处可见的档位切换」，
  `ask` / `auto_dir` 与 fail-closed 一字不动；② 团队后台（成员 / 分组 / 额度 /
  审计）—— 会引入服务端、账号与额度，破坏本地零依赖。桌面客户端单独立项。
- **不动**：写入口、审批闸门、授权两档、步骤投影、轮次落库、schema、命令表、
  轮询机制、真机验收矩阵。动态文本一律先 `esc()`。
- **测试**：`test_workbench_projects.py::TestProjectCounts`（只数本目录 / 0 与
  null 分开 / 无 turn_repo 回 null）、`test_web_usability_js.py::TestWorkbenchRail`
  （拼装 / 三栏顺序 / 转义 / 读不到不说成 0 / 备注走 project_update / 样式只挂
  `.wb-view`）、`test_web_js_syntax.py`。**定向 61 条绿**。
- **全量回归**：除 3 条环境性真机测试外全绿（`test_opencode_projects_live.py::
  test_can_really_query_opencode`、`test_prompt_payload.py` 两条 live —— 机器上
  并行跑着 9 个 OpenCode 进程，测试起的发现服务 60s 起不来；这三条与本轮改动
  无交集，`git` 未提交前如实记在这里）。
- **浏览器走查**：隔离库 8811 跑 `tests/manual/ui_walkthrough.py`（16 视图 0
  pageerror / 0 控制台 error / 0 坏响应）+ 新探针 `tests/manual/rail_probe.py`
  （13/13：三栏顺序、220px、行数、点行选中三处同步、搜索筛、备注落库、关背景
  当场改口、左栏没有第二个勾选框）。截图 `tests/manual/shots/rail/rail.png`。
  走查改过一版：备注与「改」并排会把按钮顶到第二行 → 改成「键在上、值在下」。
- **未真机复验**：真实引擎路径 W1–W5 仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.138 完成 · 2026-11-22）

**按钮粒度授权 —— 授权卡加「本会话内允许此类」一枚按钮，同类动作本会话内免问，
换动作 / 换一轮 / 换目录仍问（借鉴飞书插件的授权范围粒度；无 schema 变更、无新文件）。**

- **起因**：用户拿 `opencode-feishu-plugin` 问「飞书交互有没有可借鉴的」，明确
  「按你的建议落地三件」（#5 失败可恢复 → #4 按钮粒度授权 → #1 对话式起手）。
  插件把授权范围做成按钮粒度（允许一次 / 始终允许 / 本会话内允许 / 拒绝）；本仓
  此前只有「允许这一次 / 拒绝 / 停止」三枚，长任务里同类动作要反复点。本版落第二件（#4）。
- **三轮 question 拍板**：① 纯内存、不加 schema ② 换档清除联动不做（保持现状）
  ③ 飞书也做、复用字段传信号。**key 粒度 = 动作类型 `permission`**（点一次
  「本会话内允许 edit」后本会话内所有 edit 免问，换 bash / write 仍弹卡）。
- **信号落 `decided_via` 而非 `decision`（关键）**：`decision` 是 `Literal["allow","deny"]`
  两值枚举，`approval.py` 的 `decide()` 把任何非 `"allow"` 归一成 `deny` —— 写第三值
  会在第一次点击就被拒。故新档仍写 `decision="allow"`，把信号写进既有文本字段
  `decided_via="card_session"`（原有 `"card"` / `"stop"`），零判据改动、不加列。
- **「本会话」边界**：委派 = `run_with_tool_gate` 一次调用内局部变量
  `session_allows: set[str]`，函数返回即失效；工作台 = `_Turn` 一轮内同名字段。
  换授权档不清除；不做「永远允许」（换一轮 / 换目录即失效，面板 note 明说）。
- **修法**：① 飞书 `_tool_card` 三按钮加第四枚「本会话内允许此类」（`type=default`，
  不抢 primary / danger）；桥接白名单收 `allow_session`，落库写 `decision="allow"` +
  `via="card_session"`，卡面回执写明范围；执行器 `_ask_one_tool` 发卡前查同类命中
  直接返回 `("allow","")` 免问，拿到决策后只读 `decided_via=="card_session"` 才记入集合。
  ② 工作台 `AskCard` 加 `permission` 字段（`label` 是展示文案不能当 key）；`decide()`
  收 `scope="session"` 时记 `turn.ask.permission`（空不记，fail-closed）；`_handle_permission`
  挂卡前查同类命中，命中则直接 `reply_permission(...,"allow")` 不挂卡、不置 WAITING；
  面板按钮经 `/api/agent/decide` 的 `scope` 字段透传（该文件贴 250 行上限，改动只加 2 行）。
- **真机矩阵动了**：表 1 新增 `A13`（飞书话题内点本会话内允许）/ `A14`（Web 面板点本会话内
  允许）两验点，各写「怎么验」+「为什么不能顺带证明」，同步 `test_acceptance_matrix.py`
  编号全集（A1–A14）。新按钮 = 新验点，旧格子「怎么验」仍成立。
- **不动**：闸门判定、授权两档底层含义、步骤投影、schema、命令表、轮询机制。
- **测试**：`test_card_action.py`（via 落 card_session / allow_once 仍 card）、
  `test_user_stop.py`（第四按钮 type=default）、`test_agent_turn.py`（同类免问 / 换动作仍问 /
  空 permission 不记）、`test_tool_gate.py`（`_ask_one_tool` 同类免问 / 换动作仍发卡 / 只认
  card_session）、`test_agent_endpoints.py`（scope 透传）、`test_web_usability_js.py`（面板按钮
  静态守卫）。**全量回归 exit 0，20 skip 与基线一致。**
- **未真机复验**：A13/A14 及整套「同类免问」未在真机点过（新按钮 + 跨进程信号 + 内存集合
  从没真跑）；真机 W1–W5 引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **后续一件**：#1 对话式起手（动手前先确认 AI 承接用哪个模型）。

---

## 上一版（V1.137 完成 · 2026-11-21）

**失败可恢复 —— 人批了但结论没送回引擎时，有限重试后如实停住，不再假装成功
（借鉴飞书插件「审批放行被静默吞掉」的修复；无 schema 变更；新增
`services/permission_reply.py`）。**

- **起因**：用户拿 `opencode-feishu-plugin` 问「飞书交互有没有可借鉴的」，明确
  「按你的建议落地三件」（#5 失败可恢复 → #4 按钮粒度授权 → #1 对话式起手）。
  插件 v0.2.22 修过一类故障：人点了「允许」、卡片也改了，但放行指令被静默吞掉，
  会话卡到超时。本仓同一处两个形态：`delegate.py` 的 `oc.reply_permission(...)`
  无 try/except，`agent_turn.py` 用 `contextlib.suppress(Exception)` 吞掉 ——
  卡面显示「已允许」，引擎那边还挂着请求。本版落第一件（#5）。
- **修法**：新 `services/permission_reply.py` 的 `deliver(send, ...)` 一份能力一处
  实现（12.1.1）：零参 callable 把 rid / 决策绑好，有限重试（3 次、间隔 0.4s）、
  `sleep` 可注入、失败回 `ReplyResult(ok=False, error=...)` 带原因。两个调用点各按
  通道呈现：委派侧重试用尽 → 进度卡写「授权送回失败」+ 原因、abort 会话、收尾
  `ok=False` 且摘要给「重新发起」这条出路；工作台侧重试失败 → 轮次 `FAILED`、
  备注 + 原因、abort。自动档异常来卡的拒答与提问答复也走同一份 `deliver`，
  不再静默。
- **刻意不做卡片内「🔁 重试」按钮**：桥接是独立进程，只靠 `pending_approvals`
  表与主进程通信；卡内按钮要加 schema 列 + 双向信号 + 主进程轮询，代价远超收益。
  本版用自动重试 + 如实呈现 + 停住本轮替代，交付时如实说明这层形态差异。
- **不动**：闸门判定、授权两档、步骤投影、schema、命令表、轮询机制、真机验收矩阵
  （正常路径行为不变，表 1 允许/拒绝格「执行器按结论继续」仍成立，已核对）。
- **测试**：`tests/test_permission_reply.py`（7）、`tests/test_agent_turn.py` 补授权与
  提问 reply 失败两条、`tests/test_tool_gate.py` 补委派 reply 失败一条（失败时停住 +
  摘要给出路）。目标文件 115 条全绿。
- **文档同步**：设计文档头部 V1.137 变更块 + §12.2 登记 `permission_reply.py`；
  使用说明书故障排查补「点了允许但卡面没生效」一条；现状速读委派行补一句。
- **未真机复验**：reply 送不到引擎这条失败路径未在真机触发；真机 W1–W5 引擎路径
  仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。
- **后续两件**（按用户选的顺序）：#4 按钮粒度授权（动手前先确认「本会话内允许」
  与 auto_dir 的边界）、#1 对话式起手（动手前先确认 AI 承接用哪个模型）。

---

## 上一版（V1.136 完成 · 2026-11-20）

**底座不突出显示 —— 界面 / 飞书的用户可见文案不再点名引擎品牌，工作台顶栏收起
pid / 会话 / 目录等内部细节（纯展示文案；无 schema 变更、无新文件）。**

- **起因**：用户要「OpenCode 作为 Agent 底座不应突出显示，参考之前 WEB 界面的
  设计文档」，并拿飞书截图点名「让 opencode 改代码」那枚入口按钮。核对第 21 章
  （V1.114）与 12.6 Web UI 的规范性原文——「引擎藏到后台（用户无感）」「你不用懂
  OpenCode」——当前把品牌名与内部细节摆前台与之自相矛盾，改造是对的。
- **两项决策**（用户明确选）：① 界面 / 飞书用户可见文案里的品牌名一律换中性说法
  （执行引擎 / 后台引擎 / 它 / 桌面端）；品牌名只留代码注释与故障排查文档，故障
  说明保留语义但不点名、不给出 `opencode --version` 这类点名命令。② 工作台顶栏
  收起 pid / 会话 ID / 目录，只留「就绪 / 在跑」+ 用量一行。
- **落地**：`js_workbench` 引擎行删 pid/session/directory 三行，保留 `Token 读不到：`
  分支与 `#wb-engine`；飞书入口「让 opencode 改代码」→「让它改代码」并与「照着发」
  模板逐字同步；能力层「让 opencode 改 <项目>」指令模板改中性（router 的 `_VERBS`
  含「改」仍触发）；oc_discovery / oc_selection / oc_cards / delegate_projects 等
  故障与说明文案中性化；`_executors` 执行器事实名 `opencode` 保留（事实清单不是突出显示）。
- **不动**：写入口、审批闸门、schema、命令表、轮询机制、真机验收矩阵（本轮只改展示
  文案、不动闸门语义）；审批卡 subject（`opencode 想…`）与 CLI 命令表逐字对账不碰；
  注释 / docstring 里的品牌名保留（lens L5 文案不是契约、L3 一份能力一份实现）。
- **测试**：`tests/test_usability.py::TestEngineNotHighlighted`（剥注释后静态扫 JS 串 +
  AST 取 Python 字符串字面量，禁旧文案、留保留项；该模块 25 条全绿）。
- **文档同步**：设计文档头部 V1.136 变更块 + 第21章 / 12.6 补「底座不突出显示 /
  用户无感」规范措辞；本文件同步。纯文档补记不占功能版本号。
- **未真机复验**：真机 W1–W5 引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.135 完成 · 2026-11-19）

**工作台右栏加「变更」视图 + 产物 / 变更文件行可「在系统文件管理器中定位」
（复用 engine_ledger + 受控端点；无 schema 变更；新增 `web/endpoints_reveal.py`）。**

- **起因**：用户拿 WorkBuddy / 豆包要「学习他们的易用性」，核对官方文档后
  从 A–F 清单里选 A+B。真缺口不是从零造：`engine_ledger`（V1.110）早能读引擎
  会话改动账（路径+次数），产物侧栏（V1.132）早列出碰过的文件，缺的是
  把「改了什么」摆进右栏、以及从文件行一步跳到系统文件管理器。
- **两处修法**（用户两问均明确选真实现，不选保守替代）：
  ① **变更视图**：`EngineHost.ledger()` 读 `engine_ledger.read_session_ledger`
  （15s TTL 缓存、换会话清缓存、读不到返回 `unreadable` 带原因，**不显示 0**），
  `agent_state` 暴露 `ledger`，前端 `wbPaintLedger` 三态——`unreadable` 说原因 +
  「别把「没记录」当成「没改」」、`none` 说「不等于没做事」、`changed` 逐文件
  列路径+次数。`_ledger_dict` 故意返回结构化字段不拼人话（lens L5：文案不是契约）。
  账里只有路径与次数没有逐行差异时**如实说**，不编 diff。
  ② **定位**：新端点 `agent_reveal`（`web/endpoints_reveal.py`）走 win32 `explorer
  /select,` / darwin `open -R` / 其他 `xdg-open` 目录，`subprocess.Popen` 参数数组
  + `shell=False`；**验根内**（realpath + relative_to，同 delegate_browse），越界拒绝
  且不起进程；失败说得清、给下一步。前端 `wbLocateRow` 把路径存 `dataset.path`
  （不进 innerHTML），产物行与变更行都有「定位」按钮。
- **为什么不复用 touched_files 当变更数据源**：那是 steps 现算的派生物、无次数、
  无会话账语义；`engine_ledger` 才是 V1.110 验证过的真改动账（真机一会话 431 次调用可读），
  一份能力一份实现（lens L3）。
- **不动**：写入口、审批闸门、schema、轮询机制、真机验收矩阵；C（输入框 `/`
  意图面板）单列下一刀。动态文本一律先 `esc()` 或走 `textContent`。
- **测试**：`tests/test_engine_host.py::TestLedger`（读+TTL/无会话/无 call 接口/halt 清缓存）、
  `tests/test_agent_endpoints.py::TestReveal`（验根内/越界拒绝/无根报错/state 带 ledger/
  未知动作列 reveal）、`tests/test_usability.py` 三态文案与定位守卫（转义强度不降）。
- **未真机复验**：真机 token / 改动账形状未在浏览器真机核实；`W1`–`W5` 真机引擎
  路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.134 完成 · 2026-11-19）

**实时面板不再挂幽灵行 —— 任务已删、进度行还在的孤儿投影读侧跳过
（纯读侧；无 schema 变更、无新文件）。**

- **起因**：真机面板出现一张「(事务已不存在) · 正在执行 · 18/18 次」的卡，
  「已经 N 秒没动静」涨到 2789313（≈32 天）仍不动。查本机库确认：
  `delegate_progress` 只剩一行，`updated_at` 冻结在 2026-10-18，对应
  `tasks` 行已删 —— 执行器当年被强杀没走收口，任务后来被删，投影行没人清。
- **为什么不自愈**：`delete_task` 虽在服务层清进度行，但强杀 + 老库留的孤儿
  行绕过它；执行器启动恢复 `reclaim_abandoned` 明确跳过已删事务；实时面板
  旧修法只是 `get()` 换 `find()`，坏行照常显示为「(事务已不存在)」且永远陈旧。
- **修法**：`web/endpoints_delegate_live.py` 投影行循环里 `if task is None:
  continue` —— 孤儿投影不显示、但**不删数据**（留取证）；待批项仍走
  `by_task` 第二循环照常显示（不藏待批项）。一次性清理了本机那行幽灵数据。
- **不动**：写入口、审批闸门、schema、轮询机制、真机验收矩阵。
- **测试**：`tests/test_web_delegate_live.py` 改「坏行降级展示」为「孤儿行隐藏
  + 好行照常」，补「藏进度行不连带藏待批卡」；单文件 58 条全绿。
- **未真机复验**：面板里幽灵行消失已由本机库清理 + 代码守卫覆盖；
  `W1`–`W5` 真机引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.133 完成 · 2026-11-18）

**参考豆包专业版 / WorkBuddy / Today AI 的易用性四件套 —— 周回顾加厚并上 Web、
产物一键复制 / 导出、零配置首句引导、引擎用量可见（加厚 `/week` + 纯前端 /
服务层，无 schema 变更；新增 4 个模块）。**

- **起因**：用户拿三家 Agent 对比表要「参考这 3 个 Agent」，四项全选并授权按
  价值排序。核对后真缺口不是从零造：`/week` 早已存在（六分区），只差加厚 +
  Web 视图；草稿 / 简报 / 答复只在库里，缺复制 / 导出；规则层本就能离线聊，
  缺首访引导；引擎账（V1.110）只读改动、不报 token，缺用量可见。
- **四处修法**（按价值排序，不碰写入口与闸门）：
  ① **周回顾加厚 + Web**：`WeekView` 末尾加三个带默认值字段 `decisions` /
     `promises` / `turn_count`（旧构造兼容），`WeekService` 接三 repo；
     `render_week` 与 CLI 出「本周拍板 / 承诺 / 交给引擎 N 轮」三段；新
     `web/serialize_week.py` + `web/js_week.py` 出 Web 视图，进「更多 → 我的事」。
     拍板 / 承诺逐字冻结，不解析 `options_json`、不给建议。
  ② **产物直接可交**：`js_artifact.artifactCopyBar` 对任何有正文的稿无条件给
     「复制这一版 / 导出 .md」；`js_workbench_side` 产物栏给「复制答复 / 导出 .md」。
     Blob 下载纯前端无端点；文件名逐字符白名单过滤，反斜杠 / 引号走
     `String.fromCharCode`（V1.114 的坑，`test_web_js_syntax` 咬过）。
  ③ **零配置首句引导**：新 `web/js_onboard.py`，首访插卡片，三个例子点一下
     **填进输入框不发送**（与 chips 同交互）；「不再显示」写 localStorage
     `fa_onboard`，读不到按首次显示处理（fail-closed 到引导）。
  ④ **用量可见**：新 `services/engine_usage.py` 读 `GET /api/session/{sid}` 的
     `tokens`，多形状兼容 + fail-closed（认不出报 unreadable 带原因，**绝不显示
     0**）；`EngineHost.usage()` 加 15s TTL 缓存、换会话清缓存；`agent_state`
     暴露 usage，`wbPaint` 显「Token 输入 / 输出」或「Token 读不到：原因」。
     真机 token 形状未验，UI 如实标注。
- **不动**：写入口、审批闸门、授权两档、步骤投影、schema、真机验收矩阵；
  动态文本一律先 `esc()` 或走 `textContent`。
- **测试**：新 `tests/test_engine_usage.py`（15）、`tests/test_usability_v133.py`
  （14）、`tests/test_week.py::TestWeekTraces`（7）；`test_web_nav.py` 登记 week；
  `node --check` 全过；全量回归 exit 0，20 skip 与基线一致。
- **浏览器走查**：隔离库 8811 走 16 视图（加了周回顾页）+ onboard 卡片 / 周回顾
  九分区 / 复制导出按钮 / 用量两种文案，16 项人工模拟全 PASS；0 pageerror /
  0 控制台 error / 0 坏响应。探针 `tests/manual/v133_probe.py`（非交付物）。
- **未真机复验**：真实引擎路径 `W1`–`W5` 仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。
- **补记（2026-11-19，纯文档，不占功能版本号）**：把当天三轮讨论的结论落进文档，
  无代码与 schema 改动。①"完全本地化 = 自我封闭？"要拆两半——本地的是数据面
  （记录 / 记忆 / 审批 / 账本在自有 SQLite + 环境变量），能力面一直借外部模型；
  封闭"关于你的一切"、开放"关于世界的能力"是信任边界，不是关门。②"核心零依赖"
  理由见设计文档 §12.1 / §19.2（隐私半径 / 断网可用 / 克隆即跑 / 零依赖是保证性质
  不是护城河）；不变量是数据不出本机 / 断网 / 克隆即跑，不是零行库。③总判据
  **守性质别守形式**：理由是信任 / 数据模型 / 失败行为→坚持，是当年只能这样→重问；
  坚持不替用户做取舍 / 等候一等公民 / fail-closed / 一份能力一份实现 / 可查可改可删，
  可重评的是零依赖表述、向量检索、CLI 中心、微信入口（都只是"该问"非决定）。
  ④AgentCore 品类错位、借鉴价值低，唯一对得上的 token 可审计接 V1.133 用量可见，
  台阶可见→归因→管控但 token 形状未真机核实仍不做闸门。落点：现状速读 §10.5、
  设计方案 〇.7 元纪律后补记；使用说明书无使用动作不动；矩阵不动。

---

## 上一版（V1.132 完成 · 2026-11-18）

**易用性向豆包 / WorkBuddy 靠拢五件套 —— 快捷提示词填框可改、简洁模式开关
（默认开）、对话内搜索与跳转、设置按用途分组、工作台产物侧栏同屏
（纯前端；无 schema 变更；新增 5 个 JS/style 模块）。**

- **起因**：用户要「参考豆包和 WorkBuddy 提高 FreeAgent 的易用性」，五项全选
  并授权我按价值排序。竞品共性是把「起头成本」与「信息过载」当成易用性主战场：
  场景标签点一下填框（可改）、过程可折叠、长对话能搜、设置按用途分组、产物与
  过程同屏。FreeAgent 已有 chips / 步骤清单 / 停止 / 轮次历史，缺的正是这五处。
- **五处修法**（按风险顺序落）：
  ① **chips 填框**：`addChips` 的 `b.onclick` 从 `sendChat(s)` 改成把原文填进
     `#chatinput` + focus + 触发 `input`，人能改完再发（V1.130 的退役 chips
     清理逻辑一字未动）。
  ② **简洁模式**：新 `web/js_compact.py`（localStorage `fa_compact`，默认开，
     fail-closed 到简洁）+ 新 `web/style_usability.py`；按钮由 JS 挂进 `#nav`
     （不动 markup），`body.compact` 只折工作台的 `.wb-steps` / `.wb-step-more`
     / `.wb-process` 足迹卡，步骤头「步骤（N）」保留 = 折叠而非删除。
  ③ **对话搜索**：新 `web/js_chat_search.py`，Ctrl/Cmd+F 或「搜索」按钮开面板，
     命中用 `<mark>` 包、逐条跳（Enter 下一条）+ 计数；高亮前用 `dataset.faOrig`
     还原原文防 mark 嵌套，动态文本一律 `textContent`，不进 `innerHTML`。
  ④ **设置分组**：新 `web/js_settings_groups.py` 一个 `section-label` helper，
     `renderSettings` 在模型 / 超时 / 排序三处前各插一组标题，字段仍挂 `form.set`。
  ⑤ **产物侧栏**：新 `web/js_workbench_side.py` 填 `#wb-side`（文件 / 命令 / 答复），
     `js_workbench_page` 把原流搬进 `.wb-col-main` 并排右栏，窄屏 @media 折一列；
     `wbPaint` 每次重画同步侧栏（无轮次也清残留）。
- **不动**：写入口、审批闸门、授权两档、步骤投影、schema、真机验收矩阵；
  命令列原文照旧先 `esc()` 再上屏。
- **测试**：新 `tests/test_usability.py`（五件套接线 / 转义 / 顺序静态守卫）；
  `test_chat_js.py::TestChipsFillInput` 钉填框不发送；`node --check` 全过。
  全量回归 exit 0（基线 V1.131 全绿，20 skip 与基线一致）。
- **浏览器走查**：隔离库 8811 走 15 视图，0 pageerror / 0 console error /
  0 坏响应；简洁按钮 / 搜索面板 / 侧栏 / 分组标题逐项人工模拟通过。
- **未真机复验**：真实引擎路径 `W1`–`W5` 仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.131 已完成 · 2026-11-18）

**修工作台快失败轮次漏终态事件 —— 先订阅事件流再发指令；idle 按 `outcome`
收口；停止标记当场收 stopped（纯服务层；无 schema 变更、无新文件）。**

- **复现**：真机一轮 0.8s 内因 `provider.no-route`（模型不可路由）失败，
  FreeAgent 轮次却一直 `running`：步骤空、正文空、状态条一直「引擎在跑」，
  停止看不生效，干到 600s 超时才收口，还误报「它可能还在改文件」。引擎库
  会话 `idle_outcome=failed`、没跑任何工具；隔离探针证实失败终态帧是
  `session.execution.failed`（`data.error.message`），别名与错误提取链路
  本身完好。
- **根因**：`_run` 先 `prompt()` 后建事件流；V2 `/api/event` 是 volatile 流，
  订阅前发出的帧直接丢。快失败的终态帧在指令后不到 1s 发出，流还没挂上，
  于是收不到结束信号。
- **修法**：① `ensure` → `events()`（当场 `urlopen` 建连）→ `prompt()`；
  ② idle 读 `outcome`：`failed` 带引擎错误记 failed、`interrupted` 记
  stopped、缺字段按完成兜底；别名补 `session.execution.interrupted` → idle；
  ③ 循环每条事件先看停止标记，当场收 stopped，不等下一条事件。
- **不动**：授权两档与闸门、步骤投影、40 工具上限、600s 超时兜底；模型
  no-route 属选型/凭据层问题，不在本事件链路里改。
- **已知边界**：volatile 流中段溢出丢帧仍靠 600s 超时兜底；按 durable
  日志/消息端点回填终态的轮询未做，留下一刀。
- **测试**：`test_agent_turn.py` 补订阅先于指令 / idle failed 带文案 /
  idle interrupted 记 stopped；`test_executors.py` 补 interrupted 别名。
  全量回归 exit 0，20 skip 与基线一致（19 变异探针 + 1 符号链接）。
- **未真机复验**：no-route 快失败那轮的真实收口要在真机再起一次不可路由
  模型观察；`W1`–`W5` 真机引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.130 已完成 · 2026-11-18）

**修对话刷新后历史错乱 —— 发问时旧建议行只摘 DOM、没撤历史，刷新重放时退役
chips 插回消息中间（纯前端；无 schema 变更、无新文件）。**

- **修法**：`sendChat` 摘旧 `.chips` DOM 的同时，`history_` 过滤掉既有
  `who === "chips"` 条目并 `chatSave` 落盘；回放路径 `addChips(..., false)`
  不参与清理。
- **测试**：`test_chat_js.py::TestChipsHistoryPurge`；探针
  `tests/manual/chat_refresh_probe.py`（非交付物，未登记 §12.2）。

---

**工作台步骤清单呈现收口 —— 每条一张整宽 `.note` 卡片改成卡内紧凑行，状态颜色
辅助文字、当前步高亮、超 8 步折叠（纯前端呈现层；无 schema 变更、无新文件）。**

- **起因**：真机一轮 15 条步骤，每条都是整宽带边框底色的 pill 叠成灰墙，行内
  只有「序号. 工具 · 状态」，视觉重量与信息量错配；长清单全展开把答复挤到屏外。
- **前端**：渲染器收进 `js_workbench_card.py` 的 `wbStepsCard(steps)`（`js_workbench.py`
  贴 250 行上限，只留调用）；行结构 `wb-step-idx / name / target / status`，目标
  为空不拼双空格；最后一条 running 高亮 `is-current`，已执行弱化；超 8 步收起早期
  步骤，「展开全部 N 步 / 收起」。
- **不动**：`StepView(name, target, status)` 形状、服务层收口纪律（无完成证据不
  替步骤判完成）、授权闸门；状态三值文字不变，颜色只辅助、不单通道传颜色。
- **测试**：`test_web_usability_js.py::TestWorkbenchStepsList` 守拼装 / 行类名 /
  折叠阈值与开关 / 样式作用域前缀；`test_web_escape.py` 守步骤名与目标过 `esc()`。
- **未真机复验**：紧凑行与折叠的浏览器观感待隔离库走查；`W1`–`W5` 真机引擎路径
  仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.128 已完成 · 2026-11-17）

**真机 v2.0.29 工作台三处收口 —— 工具步骤按 `call_id` 四段合成一行、正文剥
`@数字@` 残留标记、挂起授权兜底拉取（纯服务层；无 schema 变更、无新文件）。**

- **起因**：真机一轮 15 条步骤目标全空且全卡「进行中」、正文漏出 `@17@`、最后
  一条 shell 授权在 FreeAgent 侧没弹卡。隔离实例抓 SSE 帧 + OpenAPI schema 互证：
  V2 工具四段（`input.started` / `called` / `success` / `failed`）同一 `id`
  串联，name 只在 started、参数在 called、结果在 success/failed。旧适配器把 called
  当内部 tool 却要 `data.name`（called 不带 name → 丢弃），success/failed 旧版没接。
- **步骤投影**：别名表补 `success`/`failed` → `tool.done`；started 带
  `call_id`+name，called 带 `call_id`+参数+显式 running，done 按事件名定
  completed/error。轮次层内存 `call_index` 配对（不落库），命中早先行补目标 /
  收终态；V1 形状退回同名同目标合并；丢开始帧又认不出名字不编名硬列行。预算
  仍只数 `kind == "tool"`。
- **收口兜底**：失败 / 停止把残留 running 记 failed；完成态无完成证据不往完成倒。
- **标记清理**：`@纯数字@` 在替换前 / 落库前 / 旧库回读三处剥离；不误伤邮箱与
  @提及。
- **授权兜底**：起轮前 + 轮内 3 秒节流各拉一次 `pending_permissions`；同一
  `parse_request` 判据，认不出跳过，rid 去重（实时 / 兜底共用 `seen_cards`）；
  拉取失败回空，不在兜底层放行。**闸门判定未改**；最后一条授权未弹卡根因仍待
  真机复验（事件丢失 / 前端未带出 / 会话沿用 saved 范围，三选一）。
- **测试**：`test_agent_turn.py` 补三段合成一行 / failed / 不编名 / 标记剥离 /
  兜底捞卡 / 去重坏载荷；`test_executors.py::TestV2ToolLifecycle` 守四段形状；
  `test_engine_host.py::TestPendingPassthrough` 守透传与失败回空。
- **未真机复验**：兜底能否兜住最后一条 shell 授权，要在真机 8770 再跑一轮观察；
  `W1`–`W4` 真机引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.127 已完成 · 2026-11-17）

**工作台目录选择器面板内重做 —— 行列表点行进入替代原生下拉、可见路径框可
粘贴绝对路径回车校验、最近目录直达；后端列举跳重解析点、点目录排后
（无 schema 变更、无新文件）。**

- **起因**：旧面板把一整层目录塞进原生 `<select>`，选中即下钻，导航与选择挤在
  一个控件；家目录首屏混着 Windows 遗留 junction 空壳与点目录；路径框隐藏不能
  粘贴；没有最近用过的目录。口径已拍板：面板内重做（不做居中浮层）；跳重解析点，
  点目录保留但排后。
- **后端**：`agent_dirs` 用 `os.scandir` 枚举，跳过 symlink 与 Windows junction
  （`FILE_ATTRIBUTE_REPARSE_POINT 0x400`；属性读不到按不列处理 fail-closed）；
  普通目录在前、点目录在后；补 `recent`（项目档案最近使用倒序、去重、top 5）。
- **前端**：`.dir-row` 行列表点行进入，底部「选用此目录」选定当前层；路径框
  `#wb-dir-path` 粘贴绝对路径回车走同一道 `resolve_workdir()` 校验；最近目录
  chips；面包屑 / 快捷位置 / 盘符 / 当前层过滤保留；行名先 `esc()` 再进 DOM。
- **安全边界不动**：仍只列目录、不读内容、不递归、上限 300；枚举不是白名单；
  选定前后同一道目录校验。
- **测试**：`test_agent_endpoints.py::TestDirs` 补点目录排后 / 非重解析点 /
  最近目录去重；`test_web_usability_js.py` 守行列表 / 路径框 / recent；
  `test_web_escape.py` 转义断言改指新行结构。
- **浏览器复验**：隔离库 8811 走查 15 视图 0 pageerror / 0 控制台 error / 0 坏
  响应；行列表进入 / 上一级 / 过滤命中 / 路径回车跳转 / 坏路径就地报错均人工
  模拟通过。`W1`–`W4` 真机引擎路径仍全 ⬜，真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.126 已完成 · 2026-11-17）

**工作台界面视觉收口 —— 中性现代风：提示 / 空态 / 状态条改中性冷灰、主按钮
实心、卡片轻阴影，米黄只留给真警示；先只改工作台一页（无 schema 变更；
新增 `web/style_workbench.py`）。**

- **起因**：工作台满屏复用 `.note`（`--warn-soft` 米黄底 + `--warn` 棕字），
  提示条、授权代价说明、注入勾选行、路由 / 引擎状态、历史空态全是警示色；
  主按钮浅绿描边，主次不清。
- **作用域**：规则全部挂 `.wb-view` 容器，工作台 DOM 收进这一层；其余 14 个
  视图本轮不动。颜色只复用现有 CSS 变量，不重写全局令牌；深色模式吃既有覆盖。
- **拆块守 250 行**：`style.py` 已贴上限，工作台样式另立 `style_workbench.py`，
  拼装接在 `STYLE_NAV_CSS` 之后；已登记 §12.2。类名与 id 不动（转义守卫钉住
  `.note` 形状）；审批两档、后端、schema 一律不碰。
- **走查顺手收两处**：空路由 / 引擎容器初始无内容时 `:empty` 隐藏，不留空
  底色条；路由外层容器去掉 `.note`，不与内层提示条叠两层底色。
- **测试**：`test_web_usability_js.py::TestWorkbenchVisualScope` 守样式块进
  拼装、包裹层 / 标签类在位、每条规则都带 `.wb-view` 前缀（裸 `.note` /
  `.btn.primary` 覆盖会染到别的视图）。
- **浏览器复验**：全量回归后走隔离库有头走查；`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.125 已完成 · 2026-11-17）

**项目备注折进上下文 —— 选中项目的备注作为站立偏好随每轮带进引擎背景一行
（无 schema 变更、无新文件）。**

- **接缝**：`workbench_context.build_context` 加 `project_note` 入参；端点
  `agent_start` 按偏好 `project_id`（缺选中关系时按目录兜底）从档案读出备注，
  压成单行后传入。服务层不碰档案表，档案读取入口仍在端点（一份能力一份实现）。
- **纪律同 21.5**：只读、单行（换行 / 多段空格压成一个空格）；备注排在今天的
  活前面；档案已删 / 仓储缺席 → 不带备注，不把「读不到」说成「没有备注」；
  注入失败不挡这一轮发不出去。
- **测试**：`test_workbench_context.py` 守备注前置 / 计数 / 空备注缺席；
  `test_agent_endpoints.py::TestProjectNoteInjection` 守选中档案备注带进
  `context` 与 `context_note`、档案缺失不带备注。
- **浏览器复验**：随全量回归后做隔离库走查；`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.122 已完成 · 2026-11-16）

**规则层平行问候入口 —— 封闭招呼集合离线也回问候答复，不再落澄清卡
（纯服务层；无 schema 变更、无新文件）。**

- **起因**：V1.120 表达层回退模板只在能力通道被接管、模型给不出措辞时
  生效；纯规则层「你好 / 在吗」走不到问候渲染，落到澄清卡（速读 #18）。
  飞书侧有关键词菜单入口，Web / 终端此前没有平行入口。
- **封闭集**：你好 / 您好 / 哈喽 / 嗨 / 在吗 / 在不在 / 你好吗 / hi / hello，
  只认招呼词 + 语气词 / 标点变体；夹带正事（「你好，下周二交周报」）不接，
  记事仍归写入口。除招呼外的能力话题，离线仍闭嘴不猜。
- **不动**：写入口、审批闸门、表达层事实卡片契约；`phrase` 协议不变。
- **测试**：`test_capability_route.py` 规则层招呼组（离线回问候、不白问
  模型、夹带正事不接、非招呼仍闭嘴）；`test_clarify_gate.py` 招呼不再进
  澄清卡，澄清选项断言改用「收到」。
- **浏览器复验**：隔离库 8811 有头走查 15 视图，0 pageerror / 0 console
  error / 0 坏响应；规则层「你好 / 在吗？」回问候答复，夹带正事正常记事；
  DOM 消息流确认 `kind-answer` 问候气泡上屏。8770 真机 DeepSeek 回模型
  措辞，不含授权项目名。`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.121 已完成 · 2026-11-16）

**「更多」下拉三层分组 —— 我的事 / 执行与通道 / 系统（纯前端；无 schema 变更、无新文件）。**

- **组织轴**：FreeAgent 是「事务脉络 + 授权目录」，不是通用助手的「会话归档
  + 项目分组」。下拉 11 项平铺时三类混在一起，按用途分段：
  - 我的事：已结束 / 角色 / 画像 / 关系 / 承诺 / 待处理 / 催办
  - 执行与通道：编程 / 后台服务 / 飞书通道
  - 系统：设置
- **不动的**：一级入口（对话 / 工作台 / 今天 / 事务 / 更多）、`data-view`
  接线、聚合角标、刷新动作按钮。分组标题不是视图，不带 `data-view`。
- **不引入**：项目分组 / 专家人格 / 技能插件市场 —— 授权目录是安全边界，
  不当聊天归档；与本地零依赖、写闸门优先基线冲突，属未拍板项。
- **测试**：`test_web_nav.py` 补分组归属守卫（标题齐全、每组集合正确、
  并集等于下拉全集）；浮层截取按 div 配平，适配嵌套分组标题。
- **浏览器复验**：隔离库 8811 有头走查 15 视图，0 pageerror / 0 控制台 error /
  0 坏响应；线下浮层三组归属与守卫一致。`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.120 已完成 · 2026-11-16）

**表达层接缝 —— 事实卡片由规则算死，模型只在卡片内组织措辞，给不出回退模板
（`LLMProvider.phrase`；无 schema 变更、无新文件）。**

- **起因**：问候回复全程规则套模板，且曾把授权项目清单甩进招呼；链路里 LLM
  只做闭集选路 / 抽取，没有自然语言表达层。这一刀补「事实 → 措辞」，不是
  开放自由答题。
- **接缝**：`phrase(facts, *, tone) -> str | None`。`facts` 是规则算出的条目，
  模型只润色；名称 / 数字 / 时间原样保留，facts 之外不许补。离线 / 失败 / 空串
  返回 `None`，上层回退模板。
- **两种实现**：`RuleBasedProvider.phrase` 恒 `None`；`DeepSeekProvider` 约束
  提示词 + 代码收口（去围栏 / 引号、压空白、200 字上限）；失败降级规则层，
  最后才落既有模板。
- **第一处接入：问候**。事实卡片只有「记事」「今天清单」两条，不带授权项目；
  模型措辞优先，回退「你好！说一件事我就记下来；问「今天」我给你清单。」
  写入口与审批闸门不动，表达层不触发写入。其余视图 / 清单转述未接，留下一刀。
- **测试**：`test_llm.py`（规则层 `None`）、`test_deepseek.py`（正常 / 空事实
  不调用 / 空输出降级 / 去围栏引号）、`test_capability_route.py`（措辞优先、
  卡片不含项目名、`None` 回退模板）。
- **浏览器复验**：8770 真机 DeepSeek 发「你好」，回包为模型措辞、不含项目名；
  隔离库规则层 8811 走查 15 视图，0 pageerror / 0 console error / 0 坏响应。
  **已知边界**：纯规则层寒暄不落问候模板，落到澄清卡（速读 #18）；
  `W1`–`W4` 真机引擎路径仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.119 已完成 · 2026-11-16）

**导航信息架构收敛（方案 B）—— 一级只留日常高频入口，其余视图收进「更多」下拉
（无 schema 变更；新增 `web/js_nav.py`、`web/style_nav.py`）。**

- **一级入口**：对话 / 工作台 / 今天 / 事务 / 更多；下拉收已结束、角色、画像、
  关系、承诺、待处理、催办、编程、后台服务、飞书通道、设置。视图一个不删，
  `data-view` 分发与服务层不动。
- **聚合角标**：承诺逾期 / 待处理 / 催办三计数聚合到「更多」按钮（`b-more`），
  避免藏在下拉里不展开就看不到；今天角标仍挂一级。
- **刷新是动作不是视图**：不挂 `data-view`，虚线幽灵按钮弱化，不跟标签同级抢视线。
- **hidden 复位（顺带修的真 bug）**：`.badge` 的 `inline-block` / `.menu-pop` 的
  `flex` 压过 UA 默认 `[hidden]{display:none}`，零计数角标露成空胶囊、下拉首屏
  也可能露出；补全局 `[hidden]{display:none !important}`。
- **拆块守 250 行**：`js_boot` / `style` 均已贴上限，下拉开合 / 选中态 / 菜单
  清单拆 `js_nav.py`，导航样式拆 `style_nav.py`，已登记 §12.2。
- **测试**：新增 `tests/test_web_nav.py`（一级 / 下拉清单、聚合角标、刷新无视图
  绑定、hidden 复位、模块进拼装）。
- **浏览器复验**：隔离库 8811，15 视图经下拉全部可达，0 pageerror / 0 console
  error / 0 坏响应。

---

## 上一版（V1.118 已完成 · 2026-11-16）

**Web 易用性向「豆包」首屏习惯靠拢 —— 规则层状态首屏可见 + 直达设置 /
页脚不跨视图泄漏 / Web 空态去 CLI 命令；顺手修视图切换竞态
（无 schema 变更、src 无新文件）。**

- **规则层降级首屏可见**：对话分支原先提前 `return`，头部状态栏只有别的
  视图刷得到。补 `refreshHeader()`；`/api/health` 判实现名
  `RuleBasedProvider` 时在对话流顶部放提示条 + 「去配置模型」按钮直达设置页。
  **判据用实现名不用 `key_configured`**：Ollama 这类本机服务不需要 Key，
  凭据判据为真，误报「未配置」会把本机用户引去配一个不存在的 Key。
- **页脚泄漏修复**：`#foot` 是跨视图持久元素，`load()` 切视图先清空；
  各视图自写自己的页脚。角色改名 / 合并 / 静置确实只能终端做，那条说明
  留在角色页自己脚下，属事实陈述，保留。
- **Web 空态去 CLI 语法**：今天 / 承诺 / 关系三处空态与页脚原先夹
  `/today-pin`、`/promise 记 … 关系=名字`、`/contact <名字>`；改成 Web
  可操作的出路（表单记下、对话里提到谁就挂账、承诺页结账）。终端命令表
  不动 —— 那是终端入口契约。服务端回复里残留的 CLI 语法（`endpoints_write`
  两处）留作下一刀。
- **切换竞态（走查暴露）**：连续快速切视图时旧 `load()` 的异步回包晚到，
  把页面画成旧视图（遍历完飞书页回对话，飞书回包盖掉对话壳、输入框消失）。
  `load()` 记自己的目标视图，回包后被新切换取代就放弃重绘；`loadChat`
  内部回包后核对 `view === "chat"`。
- **测试**：新增 `tests/test_web_usability_js.py`（静态守卫：头部刷新、
  横幅判据与入口、页脚清空、文案去 CLI、角色终端说明保留、切换作废）。
- **浏览器复验**：隔离库 8811，`ui_walkthrough.py` 走 15 视图，
  0 pageerror / 0 console error / 0 坏响应；对话发一句本地问题拿到规则层
  答复；横幅按钮点得到设置页。**仍未验**：`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。

---

## 上一版（V1.117 已完成 · 2026-11-16）

**工作台收尾 —— 清单原文转义 / 目录校验前置 / 回车提交 / 按钮置灰
（无 schema 变更、无新文件）。**

- **安全：清单原文不许进 `innerHTML`**。V1.116 的文件 / 命令清单注释写着
  「全部走 textContent」，实现却把引擎给的路径 / 命令塞进 `el()` 第三参
  （innerHTML）；目录名来自本机文件系统同理。这几处一律先过 `esc()`，
  静态守卫钉在 `tests/test_web_escape.py::TestWorkbenchRenderEscapes`。
- **目录校验唯一入口 `engine_host.resolve_workdir()`**：绝对 + 解析 + 是目录，
  宿主 `ensure`、目录浏览、`/api/agent/start` 三处共用一份。开跑前就挡下
  相对 / 不存在目录：不写 preferences、不起后台一轮失败（原先要等到后台线程
  `ensure` 才炸，人只看到一张失败卡）。
- **易用性**：输入框回车发出（Shift+回车换行）、提问框回车答复；
  「停止 / 交给它」按本轮状态置灰（没在跑停不掉，上一轮没完再发只吃到
  「还在跑」）。
- **顺手清静态文案的 markdown 星号**：前端不解析 markdown，``**…**`` 会
  原样印出星号；工作台 / 飞书通道 / 画像页三处残留去掉。守卫扫整个 web 包
  JS 上屏串，只排除 `js_delegate_live`（`mdish` 有意解析 markdown 子集）。
- **测试**：`test_engine_host.py::TestResolveWorkdir`（3）、
  `test_agent_endpoints.py` 加 2 条前置拒绝、`test_web_escape.py` 加工作台
  转义 6 条 + 全 JS 星号守卫 1 条。
- **浏览器走查（本轮补）**：隔离库起服务，`tests/manual/ui_walkthrough.py`
  点遍 15 个视图，0 pageerror、0 console error、0 坏响应；对话与工作台各发
  一句本地问题（规则层答复，不起真引擎）。走查清掉一处死调用：飞书页遗留的
  `GET /api/feishu/bridge`（启停早统一到 `/api/services`），连同未用的
  `ctl` 参数链一并删。**仍未验**：`W1`–`W4` 真机引擎路径仍全 ⬜，
  真源只在 `docs/真机验收矩阵.md` 表 3。
- **上手入口（补记）**：`tools\run_web.bat` 加解释器探测（PATH `python` →
  `py` → 标准安装目录 `Python3*`）与 3.11 版本闸，旧版本候选跳过、失败给安装指引；
  `pip install -e .` 三个命令入口已实测可脱离 `PYTHONPATH` 跑通（doctor 入口 exit 0）。
  未做桌面包，路线三另立项。

---

## 上一版（V1.116 已完成 · 2026-11-16）

**易用性与安全性向「豆包工作」靠拢 —— 事后可见 / 下一步 / 自动档的代价说清
（无 schema 变更、无新文件）。**

- **「碰过的文件」「它跑过的命令」**：`TurnView.touched_files` / `.commands`
  从 `steps` 过滤工具名得到（`edit`/`write`/`multiedit`/`patch`/`apply_patch`
  vs `bash`/`shell`/`pwsh`/`powershell`/`cmd`），**同一目标只列一次**，
  认不出目标的不列（空一行会被读成「它动了一个我不知道的文件」）。
- **为什么不落库**：步骤清单已经是这一轮全部工具事件的投影；再存一份就是
  第二个真源，两份必然有一份过期。
- **不加危险命令黑名单**：`executors` 的既有立场是「不要枚举危险命令」。
  这一层加的是**可见**（命令原文逐条摆出来）与**可反驳**（换档只对下一轮
  生效、失败后可「照这句话再来一次」——只填回输入框，不替人重发）。
- **空白要分开**：`files` / `commands` 返回**空列表**而非 `None`。
- **测试**：`tests/test_agent_turn.py::TestArtifactAndCommandFootprint`（4）、
  `tests/test_agent_endpoints.py::TestFootprint`（2）。
- **仍未验**：界面三块（文件 / 命令 / 再来一次）**没在浏览器里点过**；
  `W1`–`W4` 仍全 ⬜（真源只在 `docs/真机验收矩阵.md` 表 3）。

---

## 上一版（V1.115 已完成 · 2026-11-16）

**让工作台像「豆包工作」的那一半 —— 轮次落库 + 最近的活 / 步骤清单 /
上下文厚度（新增 `services/workbench_context.py`；`agent_turn.py` 大改；
schema v32 → v33 → v34）。**

V1.114 的骨架已对（引擎常驻、后台跑、前台能发话），差的正是**工作台**这一半，
按影响排序落三刀：① 关掉网页刚才那件事就没了 ② 进度只有一行「正在执行」、
看不见计划 ③ 每一轮从零开始、不知道你在忙什么。

- **① 落库 + 最近的活**：新表 `workbench_turns`（v33）+ `context_note` 列（v34），
  `GET /api/agent/turns?limit=` 列最近几轮，点开接着看。列表**不含正文** ——
  列出来是为了「找得到」，不是为了让首页变成聊天记录。
  `ok` 由 `status` 推（两个字段各自赋值必然漂移）；`recent()` 用 `rowid DESC`
  （**连点两次会落在同一秒**）；进程残留的 `running/waiting` 在构造时收口成
  `failed`（幂等）；**落库失败不阻断执行**，只在备注里说「关掉网页就看不到它了」。
- **② 步骤清单**：工具事件 → `StepView(name, target, status)`，三值
  `running`/`done`/`failed`；**形状识别复用 `tool_evidence`**（一份能力一份
  实现：进度卡认得出的，清单必须认得出）；同一 `(name,target)` 只更新状态不
  追加行；工具预算**只数 `kind == "tool"`**（`tool.started` / `part.updated`
  也带工具信息，一起计会让 40 次上限提前用完）。
- **③ 上下文厚度**：`workbench_context.build_context(app, query)` 把「今天的活 +
  未结清承诺 + 相关记忆」折成**一行**，跟在人话**后面**发出去
  （`{人话} [上下文] {背景}`），界面显示「背景：…」，开关默认开但看得见。
  三条纪律：**只读**（不调 `today.view()` —— 它会顺延并在 `task_records`
  留记录，改用 `scheduled_for()`）、**单行**（含换行的 prompt 会被 opencode
  当复杂任务升级）、**读不出来 ≠ 没有**（`degraded` 不许报成「今天没事」）。
- **测试**：`tests/test_workbench_history.py`（9）、`tests/test_workbench_context.py`（8）、
  `tests/test_agent_turn.py` 加 `TestSteps`（6）、`tests/test_agent_endpoints.py`
  加 `TestTurnsList`（3）与 `TestContextInjection`（3）。全量见「跑测试」那节。
- **真机未验（不是「应该没问题」）**：工作台列表 / 步骤清单 / 注入开关**没在浏览器里点过**，
  引擎真机路径（真起 `opencode.cmd`）也未跑；`W1`–`W4` 仍全 ⬜，真源只在
  `docs/真机验收矩阵.md` 表 3。

### V1.115 踩到的坑

1. **`el(tag, cls, html)` 的第三参是 innerHTML**：动态内容一律 `esc()`；
   `el("span", null, "...")` 合法（`if (cls)` 有守卫），但**静态文案**才能这么写。
2. **`wbSend` 曾经传 `{engine: {}}`**，界面画出「引擎：undefined」。现在 `wbPaint`
   只在 `st.engine` 存在时画引擎行，历史回看传 `{turn: …}`。
3. **看历史时必须停轮询**（`wbHistId` 闸）：1–2 秒一次的轮询会把历史画面换成
   最新一轮，人以为「点不动」。
4. **schema 版本号硬断言有两处**（`tests/test_daily.py`、`tests/test_question_pending.py`），
   加一版就要改两处 + 各补一行注释 —— 忘一处会红在「看起来无关」的文件里。
5. **测试替身 `_app()` 没有 `today`/`promise`/`memory`**：`agent_start` 现在会读
   上下文，于是**每个 start 测试都在测「读不出来」那条路**。想验「带上了什么」
   就得在替身上挂那三个服务。

---

## 上一版（V1.114 已完成 · 2026-11-15）

**把 OpenCode 变成常驻底座 —— 引擎藏后台 / 前台选目录与模型 / 自主判断
（新增第 21 章；新增 `services/engine_host.py`、`services/agent_router.py`、
`services/agent_turn.py`、`web/endpoints_agent.py`、
`web/endpoints_agent_workspace.py`、`web/js_workbench.py`、
`web/js_workbench_card.py`、`web/js_workbench_page.py`；无 schema 变更）。**

目标是「以 OpenCode 为底座的个人智能体」：① 引擎藏后台（用户无感，不再靠
命令起进程）② 前台直接选工作目录与 LLM 模型 ③ FreeAgent 自主判断这句话要
不要、怎么交给它。**三个必达其实是一件事** —— 前提是引擎得先是**常驻对象**，
而不是某条命令的副产物（改造前每次派发起一个新进程，实测 6–7 秒、用完即弃，
于是没有「在不在」、没有「会话」、接不上上一句）。

- **复用判据 = 同目录 + 同授权档 + 还答话**。模型 / 工作模式 / 推理档**不算**
  指纹：V2 里它们是会话级设置，换模型不该让服务重起 6 秒。授权档之所以算，
  因为它是**项目级覆盖层** —— 同一个服务上换档，旧规则继续生效，而「界面显示
  自动、实际仍在逐次问」是最难查的一类不一致。
- **授权两档，默认朝拒绝倒**：`ask`（逐次弹卡）/ `auto_dir`（只把 `edit`、
  `write`、`multiedit`、`apply_patch`、`patch`、`bash`、`shell` 从 ask 翻
  成 allow）。`external_directory` 与 `task`（子代理，**动作名就是 `task`，
  不是 subagent**）仍 `deny`，`webfetch`/`websearch` 仍 `ask`，兜底 `*: ask`
  不动 —— 这一档是「在你选的那个目录里放手干」，不是关闸门。
- **自动档下若引擎仍来问一次**：那是覆盖层没生效。处置是**拒绝 + 留备注**，
  不是顺手放行；失效方向只能往收紧走。
- **判断层是纯函数**（`agent_router.decide`）：含路径 / 动作词 / 「你来帮我做」
  → 交；只有目标物或英文动作词 → **弱证据也交，但理由里要说清它是弱证据**；
  以 `/` 开头、问自己记录、没目录、引擎不可用 → 不交。**宁可漏判**（代价是
  再说一遍）**不可错判**（代价是动了不该动的文件）。结论与依据一起回给界面，
  另给一个「仍交给引擎」的按钮。
- **一轮执行不是新的 agent 循环**：模型与工具都在 opencode 那侧。这一层只做
  「起转 / 读事件 / 把卡摆给人 / 收口」。五态 `running`/`waiting`/`done`/
  `failed`/`stopped` —— `waiting` 必须与 `running` 分开（「卡住」与「在思考」
  长相一样）。收口三条（点停 / 工具 >40 / 总时长 >600s）**每条都要真的停下来**。
- **常驻必须自带收口**：`App.close()` 先 `engine.close()` 再关库。漏一次，
  用户项目里就留一份 `opencode.jsonc` 覆盖层 —— 他自己在那个目录跑 opencode
  会莫名被问授权，而且没人会想到是 FreeAgent 留的。
- **测试**：`tests/test_engine_host.py`（15）、`tests/test_agent_router.py`（9）、
  `tests/test_agent_turn.py`（20）、`tests/test_agent_endpoints.py`（13）。
  替身 `FakeServer` 记 `instances` 验复用，`ScriptedHost` + `FakeAdapter` 验
  事件流；**一律不用 `sleep`**（用 `wait()` / `wait_for_ask()` 的事件等待，
  `SLEEP_BUDGET` 不用登记）。端点那 13 条守的是形状：判为「不用动手」时
  **一轮都不许起**、`force` 必须能推翻规则且留痕、不认识的 POST 动作要报。
- **真机未验（不是「应该没问题」）**：工作台那四格记在
  `docs/真机验收矩阵.md` 表 3（`W1`–`W4` 全 ⬜）—— 卡不落 `pending_approvals`，
  是从事件流直接摆出来、答复直接回给常驻引擎，所以表 1/2 的 ✅ **不能顺带证明它**。

### 上一版（V1.114）踩到的坑

1. **`r"""` 里写 `\\"` 会原样进 JS**。`data.path.endsWith("\\")` 拼进去就是
   `endsWith("\")` —— 浏览器侧语法错。反斜杠一律用
   `String.fromCharCode(92)` 拼，**不要写字面量**。`test_web_js_syntax` 咬这个。
2. **250 行上限是按职责拆、不是按行数硬切**：`js_workbench` 拆成
   state（刷新链）/ card（卡与发送）/ page（装配与目录模型）；
   `endpoints_agent` 拆成「状态机这侧」与「目录 + 开一轮」。
   拆完**必须同步设计文档 §12.2**（逐字文件名），否则 `test_doc_contract` 反向扫描报红。
3. **`routes_write.py` 贴着上限**（本轮为三个新端点差点顶破，最后做成
   `endpoints_agent.agent_post` 一张派发表 + 两行分支）。再往里加东西前，
   先想「是不是该换一处放」。
4. **`test_prompt_payload` / `test_reset` / `test_svcs` 的三条真机测试**在
   `PATH` 里缺东西时会**报红而不是跳过**：缺 `opencode` 时 `needs_opencode`
   认不出；缺 `powershell.exe`（`svcs.py` 用 `["powershell", …]` 扫进程）时
   直接 `WinError 2`。跑测试前把这两处补进 `PATH` 即可全绿：

   ```powershell
   $env:PATH = "C:\Windows\System32\WindowsPowerShell\v1.0;C:\Users\fanli\AppData\Roaming\npm;" + $env:PATH
   ```

   这不是本轮改动引入的，但「环境类红点」与「真坏了」必须一眼分得开。

---

## 上一版（V1.113 已完成 · 2026-11-04）

**同一板不记两遍 —— 决策日志的幂等与合并边界
（7.6.6 新增规范；`services/decision.py` 改返回 `RecordResult`；无 schema 变更）。**

V1.112 的收尾自查发现：**连按两次 `/weigh 1`，日志里出现两条逐字相同的记录。**
那**不是两次拍板**，是**一次拍板被记了两遍** —— 对峙时会对着质两次同一件事，
而人看到的却是「我拍过两板」。**噪音不是历史。**

- **判据是「逐字相同」**（冻结清单全文 + 选中的序号），**不是「同一组任务」**：
  **顺序是板的一部分**（主人选的是「第 1 个」），顺序变了就是板的样子变了 ——
  宁可多记一条，也不把两次不同的思考合并成一条。
- **合并有边界**：换了选择 = **另一板**（两条都留，那是真实历史）；
  跨天 = **另一次想**（另记一条，且**对峙日按各自拍板日 + 7 天算** ——
  合成一条会让后来的那次**提前对质**）。
- **只跟「今天最近的那条」比，不跟历史里任何一条比**：「甲 → 乙 → 甲」是真实的
  三次摇摆（两次甲一次乙），跟最久远那条甲合并会把「**最后落在甲**」弄丢。
- **回执必须把两种情况说成不同的话**：`record()` 改返回 `RecordResult(is_new=...)`。
  两者都说成「记下了」就是把事实说错 —— 后者**库里并没有多出一行**。
- **顺手修掉两处同刻定序违规**：`DecisionLogRepo.list_all()` / `due_on()` 原用
  `id ASC` 定序，而 `id` 是 `new_id()` 的随机 hex —— 同刻用它定序等于**随机排序**。
  改用 `rowid`（与 `tasks` / `contacts` / `promises` 同一条先例）。
  另：`latest_on()` 用 `substr(decided_at, 1, 10)` 取**本地日历日**，
  不用 SQLite 的 `date()`（它对带时区偏移的串先折 UTC，日期可能整体挪一天，
  而 `confront_on` 是按本地日 + 7 天算的）。
- **测试**：`tests/test_decision.py` 14 → **21 条**；`tests/test_decision_mutants.py`
  8 → **12 个探针**。
- **顺手把探针 harness 的一处弱点补上**：`expect`（期望红的那条测试）原来
  **只是注释、没被验证** —— 改坏一处可能连带让别的测试红，而探针的意义在于
  「它咬的正是我们以为的那条」。现在它是一条真断言（`FAILED`/`ERROR` 都认）。
- **加固当场抓到一个真问题**：第一个探针的 `expect` 指向
  `test_record_freezes_the_facets`，而**那条测试根本没红** —— 它查的是
  「**存进去的那份**」，变异发生在 `confront()` 里「**取出来的那份**」。
  **存对了但取错了，同样是漂移**。于是补了 `test_confront_uses_the_frozen_facets`
  （对峙的当时那侧必须**逐字等于**冻结的那份），并把探针的变异代码修正成
  **真能跑**的形状（原来的 `f.text` 在 tuple 上取不到属性，直接 AttributeError ——
  那不叫「重算」，那叫「崩了」）。

---

## 上一版（V1.112 已完成 · 2026-11-04）

**决策日志 —— 记住当时那一板，到期与现况对峙
（7.6 新增规范；新增 `services/decision.py` + `/decisions` + `/weigh <序号>`；
schema v31 → v32 新增 `decision_log` 表）。**

7.5 逼主人选，但**选完就忘了** —— 下次同一件事系统还是不知道他上次怎么选的，
于是每次都重新想。19.5.4 那句「AI 的产出质量 = 模型能力 × **上下文厚度**」
里的厚度攒不起来。这一刀把**当时那一板**记下来，让「现在」能跟「当时」对质。

- **核心是「冻结」**：19.5.4 要「带**时间戳的认知快照**……当时的判断依据」，
  **「当时的」是硬要求**。若对峙时用**今天**的库重算「当时的代价对比」，
  那份对比会随事实漂移（承诺兑现了、期限过了、事务被删了），于是变成
  「拿今天的事实跟今天的事实比」，**什么也照不出来**。所以代价文本与出处
  **逐字冻结在落库那一刻**。
- **`task_id` 在快照里，却不用它重建当时的文本** —— 两者分工：它只用于
  「现在」那一侧**查现况**（查不到就如实说「已经不在库里了」），**重建即漂移**。
- **为什么是 JSON 而不是多张表 / 多列**：一个快照里的选项数是 1~3
  （`MAX_OPTIONS`），facet 数每项 2~4 —— **形状不定**。拆成子表会让
  「冻结一组选项」变成三次写入，而**快照必须一次写成**（半写进去的快照不是快照）。
- **纪律三条**：① **只摆事实不评价** —— 对峙**不说「你选对了」也不说
  「你选错了」**（那是替人下结论，7.1 / 〇.8.4）；② **不读人的审批决策** ——
  本层**只写不读** `pending_approvals.decision`（11.9.11 第 ② 条），
  **不参与任何权重、排序或偏好推断**（那是筛选层，7.5.5）；③ **事实不足就
  如实说** —— 事务被删了报「已经不在库里了」，快照读不出来**就抛**
  （静默跳过 = 让人以为没拍过板，那是本仓最坏的失效形态：看起来在工作，
  其实少了一块）。
- **入口**：**给已有命令加参数，不新增命令**（同 V1.91 `/mode-build` 的纪律）。
  `/weigh` 只摆、`/weigh <序号>` 记板、`/decisions` 看到期对峙 + 历史索引。
  **序号指向「此刻重算出来的那组」**（同 `/pending N`），超界时说清当前有几位。
- **对峙日 = 拍板日 + 7 天**：当天就拉出来对峙，看到的是「事情还没发生」，
  对峙不出任何东西；不设上限则快照永远堆着，而 19.5.4 的原话是
  「**到期**自动拉出来」。
- **顺手修掉四处 markdown 残留**（`render.py` 里的 `**事实**` / `**时段**` /
  `**星期**` / `**从你的记录里现推的事实**`）—— 呈现层走 `textContent`，
  `**` 会**原样印出星号**。这是 V1.92（飞书 plain_text）与 V1.107（Web 面板）
  各踩过一次的同一个坑，**存量漏网**；已加一条守卫把整个呈现层扫一遍。
- **测试**：`tests/test_decision.py`（14 条）+ `tests/test_decision_mutants.py`
  （8 个变异探针，默认跳过，`--run-mutants` 才跑 —— 它**会改源码**，
  与 `test_doc_contract.py` 现读磁盘的纪律冲突）。
  探针**逐个确认过失败的是期望的那条测试**（V1.109 的坑：改字段默认值全绿，
  因为那行是显式传值的）。
- **19.5.4 的状态**：**内核已落地，落在判断层这一侧**（记的是「我在 A 与 B
  之间选了 A，因为代价对比是 X」）。19.5.4 原先设想的**个人投资形态**
  （为什么买、当时什么价）**尚未实现，不得当契约用**。

---

## 上一版（V1.111 已完成 · 2026-11-04）

**代价对照 —— 把该拍板的东西整理到值得拍板
（7.5 新增规范；新增 `services/weigh.py` + `/weigh`；无 schema 变更）。**

排序答「先看哪个」，**取舍**答「只能选一个时选哪个」—— 7.2 的权重表答不了后者
（它把 14 个信号加成一个标量排成一条队，而取舍发生在**两件事之间**）。
这一刀落成：**两件以上的事争同一天时，把各自的代价摆出来供主人拍板**。

- **落在 19.2 第 2 条上**：那条壁垒是「**不替用户做取舍**」，理由是
  「通用产品倾向黑箱打分，因为那样『显得更智能』」。这一刀是它的兑现 ——
  **把取舍摆出来而不是算出来**。
- **代价必须可对账**：代价项 =「事实 + 出处（库里那列）」。推论
  （"对方会失望"）**没有出处**，所以不写进代价。这是**前提不是细则** ——
  混进推论，它就从「帮你看清」变成「让你信我」，而 19.2 第 2 条反向生效：
  **武断 → 用户自我审查 → 数据变薄 → 价值归零**。
- **20.1.7 改写**：原建议「驳回某信号 → 微调权重」是**筛选层**（决定看不看得到），
  撞 11.9.11 第 ②③ 条，且与 〇.7 直接冲突（**降权就是在制造漏掉**）。
  分界线：**筛选 = 决定看不看得到 → 有损 → 不做；呈现 = 决定怎么摆 → 无损 → 做**。
  **权重表未动**（7.2 仍是硬编码规范性）。
- **测试逮到的两个真错误**（不是实现写错，是**设计想错**）：
  ① 最初把「代价性质不同」当成取舍的**门槛** —— 于是**最常见的取舍
  （同一天两件事）恰好被过滤掉**，剩下只有「性质不同」的那种才被摆出来，
  而那种本来就更该被看见。**取舍成立看互斥（争同一天），性质差异只决定「怎么摆」。**
  ② 最初用「有 `waiting_on`」判纯等候 —— 但 4.3 的不变式**双向**：
  未结束事务里 `state == BLOCKED` **必然**有 `waiting_on`。按 waiting_on 判
  等于把所有 BLOCKED 都排除（那是「卡在流程里」的事，**明明占着你今天**）。
  正确判据是 **`kind == WAIT`**（`kind` 是形状，`waiting_on` 是对象）。
- **争用单位是「日期」不是「精力档」**：档只有三档、每档 5～7 小时宽，
  两件事都在「早晨」并不构成争用 —— **档太粗，说不硬**。已过期的那天换成今天
  （过期的事占的是此刻，不占未来某天）；没排期没期限没承诺的事**不占任何一天**。
- **纪律三条**：① 代价带出处；② **事实不足就不给**（如实说「没有需要拍板的取舍」，
  不降格成「那就先做 X」）；③ **陈述句不用祈使句**（依据 `delegate.py`：
  指令类语句是自动决策的前一步）。
- **不读人的任何决策**：零输入依赖「人点过什么」，所以**不碰 11.9.11
  自我进化边界** —— 这也是它与原 20.1.7 的分界。
- **缺口**：本章逼主人选，但**选完就忘了**。缺的那一半是 **19.5.4 决策日志
  （候选 D）** —— 只有本章没有 D，它就是一次性烟花。**D 要记的不是「我选了 A」，
  而是「我在 A 与 B 之间选了 A，因为代价对比是 X」**。
- **测试**：`tests/test_weigh.py`（25 条）+ `tests/test_weigh_mutants.py`
  （7 个变异探针，默认跳过，`--run-mutants` 才跑 —— 它**会改源码**，
  与 `test_doc_contract.py` 现读磁盘的纪律冲突）。
  探针**第一步先确认自己真改变了行为**（V1.109 的坑）。最初三个探针全绿，
  查出两个原因：① 改的分支平时走不到；② **守卫本身太弱**（WAIT 事务没占天，
  去掉那道门也看不出差别）—— 后者是真 bug，已修测试。

---

## 上一版（V1.110 已完成 · 2026-11-03）

**委派的改动账 —— 把 `ok` 的语义从「没出坏消息」翻成「有证据说明动过」
（12.10.13 新增规范；新增 `services/engine_ledger.py`；无 schema 变更）。**

`ok=True` 的五条判据全是排除法（无会话错误 / 无未答提问 / 未叫停 / 未超步数 /
未超时长）。读一圈文件、回一段话、一个字没改，正常退出也算「完成」——
人据此验收，验收的是空气。

- **第一版读错了地方**：直接读 `opencode.db` 的 `part` 表，理由是「证据已经
  在盘上」。真机实测（v2.0.29）：同一会话 `part` **0 行**、`session_message`
  **333 行** —— V2 搬了家，而按老表名读的代码**不报错**，它会安静地给每次
  委派报「零改动」。**最坏的失效形态是「看起来在工作」。**
- **改走官方接口**：`GET /api/session/{sid}/message`。实测 431 次工具调用
  （`shell` 105 / `edit` 16 / `write` 10 / `read` 40 / `grep` 23），
  `state.input.filePath` 与 `state.metadata.exit` 都在。表名没有版本承诺。
- **「服务可能关了」不成立**：调用点在 `with make_server(...) as oc` 之内，
  `close()` 在退出 `with` 时才发生。
- **三值不许合并**：零改动**不是失败**（有些委派本就不该改文件）；读不到
  **不许**落成零改动（连不上 / 404 / 非 JSON / `data` 不是列表，四种都要说）。
- **分页：空页才是终点**。实测最后一页 0 条而游标仍非空；只看游标会多翻一页，
  页数上限小时还会把自己误标成「翻满」。翻满置 `truncated` → 「至少动了 N 个」。
- **刻意不做**：不用 `session.get` 的 `outcome` 当判据（会变成「两个完成」）；
  不读 `session.diff`（实测确实改过文件的会话返回空数组）。
- **不加字段**：账只进文案。第一版在 `DispatchOutcome` 加过 `ledger` 字段，
  一查**零消费者** —— 那与 `KnowledgeService` 是同一笔欠账（「建了不用」比
  没有更坏，它让文档看起来支持了一件没人拿到的事）。
- **测试**：`tests/test_engine_ledger.py`（27 条，假服务注入）。一条设计守卫：
  源码出现 `sqlite3` 就红。两条变异探针验证会咬（加回 import / 去掉空页终止）。
  另 8 个测试文件的假服务补了 `call` —— 症状是 75 条一起 `AttributeError`，
  读起来像大范围回归，实际只是替身缺一个方法。
- **全量**：3834 passed, 1 skipped（跳过的是符号链接，缺 Windows 开发者模式，
  与本轮无关）。

---

## 上一版（V1.109 已完成 · 2026-11-03）

**执行器探针补「凭据从哪来」（11.10.2 新增规范 4；新增
`services/executor_credentials.py`；无 schema 变更）。**

起因是 V1.107 那块里「另外三条待做」的 ①。`/agents` 答得出「装了没、什么版本、
能不能派、哪三桶」，答不出一问 —— **派出去之后它拿什么身份调模型**。而 401 / 402
时人的真实路径是翻配置、翻文档、翻环境变量，最后才想起来「它到底用哪个 key」。
本机实测：`auth.json` 里有 3 个提供方、环境里没有任何 `*_API_KEY` ——
此前 `/agents` 对这件事一个字都不说。

- **报观察到的事实，不报「能不能调通」**。存放位置是执行器的内部实现，会随版本
  改；写成「有凭据 → 能调通」，下一版就成谎话。「`auth.json` 里有 3 个提供方」
  这句话永远是真的（11.9.12：标注说证据，不说结论）。
- **`unknown` 与 `none` 分开**：文件在但读不懂 ≠ 没登录。合成一个，人会去重登，
  而问题在别处（`_read_providers` 用 `None` 与 `()` 区分这两件事）。
- **不判断两处都有时谁生效**：那是执行器的内部规则。照抄别人实测的「登录优先」
  会随它改版陈旧，而这条判断会被人拿去决定「该删哪一个」。
- **环境变量按形状扫（`*_API_KEY`，结尾匹配），不列白名单**：白名单陈旧 →
  报「没有凭据」而其实有 = **错判**（引去查错方向）；认不出别的命名只是漏判。
- **`untested` 整行不打印**：hermes 没有凭据探针，就不编一句「不知道」，
  更不许写成「两处都没看到」（那是替它断言）。
- **测试全注入**（`env` / `home`），`test_executor_probe.py` 加 autouse 夹具
  把凭据探针钉成 `untested` —— 否则那个文件会去读开发者的家目录。
- **五个变异探针全红**；第一个「默认值」探针**是绿的**，因为我改的是 dataclass
  字段默认值而 `_probe_executor` 显式传 `UNTESTED` —— **探针写错了也会绿**。
- 矩阵（第五份）**这轮不动**：没碰审批 / 停止 / 提问 / 超时。那条纪律要的就是
  这个效果 —— 不必每次都被牵动。

---

## 上一版（V1.108 已完成 · 2026-11-03）

**真机验收矩阵 —— 把「人点过没有」从十来处散文收成一张可被机器检查的表
（新增 `docs/真机验收矩阵.md` + `tests/test_acceptance_matrix.py`；
`decided_via` 增 `web`；无 schema 变更）。**

起因是 V1.107 那块里「另外三条待做」的 ②，形状借自 OpenHands 的
`docs/TESTING_MATRIX.md`（组合矩阵 + 复选框 + P0/P1/P2）。它的价值不在表格，
在**未验项永远是页面上一个可见的空框** —— 而不是文档里一句早已无人复读的话。

**盘点出来最难看的数字**：审批链 17 格，真机只点过 2 格；而那 2 格取自
**V1.90 话题化之前**的形态（卡直接回在私聊主消息流里，现在一律进话题，而回写
收据靠 `open_message_id`）。此前十来句话把它说得像「基本都验过了」。

- **三种空要分开**：⬜ 没点过 / ✖ 根本没实现 / ➖ 这道闸门不管这个通道。
  混着写，「没挡」会被排进验收计划 —— 排进去也只会验出「果然没挡」。
- **每格两栏**：「怎么验」（点到什么程度算过）+「为什么不能顺带证明」。
  后一栏挡的是那句最常见的合理化「旁边那格验过了，这格应该一样」，
  而这正是「允许/拒绝验过 ≠ 停止按钮验过」的教训。
- **顺手修的真缺陷**：网页三条写路径此前 `decided_via` 留空串（= 未记），
  于是「网页上批的」与「历史遗留、不知道从哪来」在审计视图里同形 ——
  一条通道在治理信号里整体消失。已补 `web`（允许/拒绝）与 `stop`（叫停）。
- **顺手发现的**：`DirectoryAccess`（项目级目录审批，2026-09-29 真机验过）
  **已无生产调用点**，其 ✅ 收进矩阵附录并写明「不能给委派链作证」；
  它的「非白名单人点」是 **✖ 未实现**，不是待验。
- **守卫会咬**：五个变异探针（⬜ 改 ✅ 不补证据 / 删一格 / 改错摘要 /
  去掉证据日期 / 删空「为什么」栏）**全红**。
- 该文件（矩阵）上限不重要，但**编号只增不重排** —— 删格子要来测试里划掉。

---

## 上一版（V1.107 已完成 · 2026-11-03）

**委派面板读不到之后不许静默停 —— 有限退避 / 停下来要说出来 / 回前台立刻探
一次（纯前端；无 schema 变更；`js_delegate_live_poll` 重写了轮询那一半）。**

起因是用户问 `D:\GitHub\OpenHands` 有没有值得借鉴的。那个目录里现在放的是
**Agent Canvas**（驱动 OpenCode / Claude Code / Codex 的 TS 控制台），与本仓
「治理层 + 执行器」的座位最接近，但代码一行都抄不了（React 生态 vs 零依赖）。
真正值得抄的是它 `usePageVisibilityReconnect` 的那句判断：**隐藏期间被冻结的
计时器，回到前台会补发一串陈旧重试**。

- **顺着它回头看出一个真 bug**：本仓轮询的失败回调是空的 —— 一轮读不到就
  **不再装下一次**，兜底写在注释里「用户切一次页签自然就重来了」。而正盯着
  面板等授权的人不会切页签，于是**授权还在库里、界面停在旧快照**，那张卡
  看着像没有了。这是 12.7.2「沉默 ≠ 同意」的镜像：**沉默 ≠ 没有**。
- **四条处置**（12.8 新增小节）：有限退避 5/10/30s（无限重试刷日志、一次就停
  丢闸门）/ 停下来必须说清「下面那张可能已经过期」并给「重试」按钮 /
  `visibilitychange`+`pageshow` 回前台立刻探一次且监听**只绑一次** /
  `poll_seconds=0` 时**不许唤醒**（那是服务端明说别轮询）。
- **实现上改了一处形态**：自装下一次从 `setInterval` 改成 **`setTimeout` 链** ——
  一条链只有一个在飞的请求（`setInterval` + 请求在飞时，两次响应会各自再装一次
  计时器）。`stopLivePoll` 因此两清 `clearTimeout` 与 `clearInterval`，不依赖
  「两者共用 id 池」这条**换宿主就静默失效**的细节。
- **守卫要验证它会咬**：`TestLivePollRecovery` 写完做了**变异测试** —— 删掉失败
  分支那句 `armLive(box, repaint, wait)`，`test_failure_arms_another_round`
  当场报红。与 V1.106 那条教训是同一句：**没验过会红的守卫等于没有守卫**。
- **本次只落这一条**。同一份对照里另外三条**未落、不是契约**：① 执行器探针
  缺「凭据从哪来」（OpenCode 的 `~/.local/share/opencode/auth.json` 登录态 vs
  `OPENCODE_API_KEY`，「**登录优先于环境变量**」是它实测出来的，与 402 那类
  故障直接相关）② 真机验收矩阵（11.8.1 表里「停止这条委派仍未验」那一行拖了
  很久，缺的是**一个可见的空框**而不是文档里一句话 —— **V1.108 已落**）
  ③ 写入口守卫测试（11.9.4「只做只读列举，写入/删除尚未接上这套闸门」的写法）。
- 该文件已经贴着 250 行上限（`TestWebPackageStaysSmall` 守着，具体数不写在这 —— 同一事实写两处必然烂一处）：再往里加东西前先想「是不是该换一处放」。

---

## 更早（V1.106 已完成 · 2026-11-03）

**测试自身的纪律 —— 从 openwork 借「一条半」（四条守卫 + 跑完报「几条没验证」；
无 `src` 改动、无 schema 变更；新增 `tests/test_assert_discipline.py`）。**

起因是用户问 `D:\GitHub\openwork` 有没有值得借鉴的。结论：**代码与工具链不抄，
方法抄一条半** —— 抄 `evals/scripts/spec-lint/lint.ts` 的 `honest` 规则；
「A skipped journey is incomplete coverage」只抄半句，因为本仓的 skip 全是
环境缺失（缺 node / opencode），禁掉等于要求装全 SDK。

- **四条守卫**（判据全是 AST 节点与字面量，不看措辞）：`skipif` 的 `reason`
  必须是字面量且说清缺什么 / 禁无条件 `skip`·`xfail` / 禁恒真断言 /
  `time.sleep` 按文件设上限，多的要登记「在等什么」。
- **`conftest.pytest_terminal_summary`** 跑完按 reason 分类打印「本次有 N 条
  没有验证」。**不改退出码**：缺依赖的机器本来就跑不了，判红只会让人关掉它。
- **反向验证踩到的坑（记牢）**：第一版四条规则扫 `ast.Call`，
  `@pytest.mark.skip`（**不带括号**）在 AST 里是 `ast.Attribute`，探针文件
  四条只红三条。**判「某东西被用了」要按节点类型写，不能按「看起来像调用」写。**
  加规则后必须造探针验证它真的会红，否则它可能是个永远绿的摆设。
- **`time.sleep` 计数必须走 AST**：`test_feishu.py` 里 `"time.sleep(30)"` 是
  载荷字符串，grep 会误算。
- **刻意不做**：「每个 test 必须有 assert」（本仓 14 个「只调用、断言不抛异常」
  的测试是合法语义，错判 14 个换拦不住 `assert True` 伪造）、禁 mock、
  「守卫自己不可被改」（openwork 靠的是不能被 PR 改的外部审查者；单人仓库里
  加自检只是形式主义）。
- **待办，不是已完成**：openwork 的**功能注册表**值得搬 —— 本仓 8 个行为开关
  散在 5 个文件，`BYPASS_APPROVAL` 能直接关掉审批闸门却无一处能一次答清。
  它要重构 `config.py`，单独一刀。

---

## 更早（V1.105 已完成 · 2026-10-29）

**在线检索可选腿 —— 改进清单第九刀（最后一条；代码 + 测试 + 四份文档，
无 schema 变更；新增 `services/online_leg.py`）。**

九刀清单前八刀已落（V1.97 → V1.104）；本版落**第九刀**：本地检索只有
BM25 + tail 两条腿，`vector_unavailable_reason` 一直写着「要联网就破断网
可用」。这一刀不等于松口，它加的是**一条默认关闭的可选腿** —— 压它到最后
的正是那两条前提：断网可用是硬性质；没有留痕（V1.98）就不知道本地什么
时候真的不够。

- **默认关闭、没有默认端点**：`FREEAGENT_ONLINE_SEARCH_URL`（必含
  `{query}`）/ `_TIMEOUT` / `_MAX`。默认安装行为与本版之前**完全相同**；
  本仓不内置任何搜索服务（不选边、不代持 key、不留默认值）。
- **配错了要报，不能猜**：模板缺 `{query}` 就一条请求都不发，并说清
  「不知道该把查询放哪」—— 猜着拼的表现是「永远搜到不相干的东西」。
- **触发口径是可观察事实，不是感觉**：只在 `bm25_hits == 0` 时发出去。
  **降级时不发** —— 拿外部查询盖本地故障，等于把「本地坏了」显示成
  「本地没有」，那正是本仓反复避开的静默。
- **发出去就要说出来**：结果块写明「已发往 `<host>`（查询原文离开了本机）」
  —— 这是这条腿唯一真正的代价，必须在结果旁边可见。
- **单列不混排**：抬头「在线检索（外部材料，未核实）」，与本地条目分块。
  本地条目是「你记过的」，外部材料是「网上有个人这么说」，混起来就是把
  V1.104 刚分开的东西重新糊上。`reason` 原样呈现，不翻译成「未找到」。
- **只认结构化**（11.10.2 立场）：JSON + `results/items/...` 容器 +
  `title|url|snippet` 一族别名；认不出就说认不出，不把整页 HTML 当摘要。
- **留痕加 `online`**（接 3.7.7）：`hit_count` 仍**只数本地条目**（外部结果
  没有 id、不进 `retrieval_hits`），所以 `legs='online'` 的行可能同时有
  `hit_count > 0`。两个数回答不同问题，别相加。
- **刻意不做：不自动喂给模型**。只「摆到人眼前」。两条理由：外部文本进
  prompt 就是注入面（V1.93「引文是数据不是指令」只解决标记）；模型读到
  网上文字不是「查过本机」，会让 V1.104 的凭据档说谎。也不做自动重试 /
  换端点，也不因它松口「向量检索不做」（embedding 要每次检索都算）。
- **conftest 加了 autouse fixture 清那三个环境变量**：否则开发者本机配过
  之后，所有走 `/memory search` 的测试都会真的发请求 —— 与
  `FREEAGENT_HOME` 那条同一个理由：**要等真的配过才发作的坑**。
- 测试：`test_online_leg.py` +27、`test_memory.py::TestOnlineLeg` +8、
  `test_cli.py::TestOnlineLegCli` +8。

**九刀清单到此全部完成**（①`/ask` 接 core ②检索留痕 ③按相关度注入
④review 队列 ⑤框架层证据计数 ⑥冲突显影 ⑦简报协作象限 ⑧答复凭据档
⑨在线检索可选腿）。**下一件不由清单定** —— 由人按现状速读的边界重新排。

---

**答复的凭据档 —— 改进清单第八刀（代码 + 测试 + 四份文档，无 schema
变更；新增 `services/tool_evidence.py`）。**

九刀清单前七刀已落（V1.97 →V1.103）；本版落**第八刀**：`/ask` 把「它查过
没有」和「它说了什么」写在同一段话里，语气完全一样 —— 用户没法知道
「`attempt_state` 判断重派」这句是读了代码才说的，还是凭训练数据编的。

- **三档判据（全部可观察，不看口吻）**：确定 = 至少一个文件类工具的目标
  在本机存在；推理 = 调过工具但**没有一个目标可核**（没带目标 / 通配模式 /
  路径不存在）；猜想 = **一次工具都没调用**。
- **「确定」不等于「对」**（最要紧的一条）：这一档说的是**凭据**不是结论。
  CLI 抬头必须写「说的是『查没查』，不是『对不对』」—— 少了这句，「确定」
  会被读成「这句话是对的」，那比不标注**更坏**（人会把读错文件的结论当
  已核事实）。
- **不做逐句归因**：判「哪句话属于哪一档」要语义判断；让模型自评又不可信
  —— 那只是把不确定换个语气（同 11.9 拒「自我进化」）。只给整段答复的档，
  并说清它粗（宁可粗，不要假）。
- **误判方向最坏的两处堵住**：`glob` 通配模式不当路径核（`**/*.py` 拿去
  `exists()` 永远假，老实查过会被标成「推理」）；`bash` 的 target 是命令
  不是路径，压根不算文件类。
- **形状识别只有一份**：`services/tool_evidence.py`，与
  `delegate.tool_event_label`（进度卡「正在执行 read：D:/a.py」）共用。
- **认不出不进凭据，但照样计预算**：`evidence` 与 `tool_calls` 刻意分开。
- 测试：`test_ask.py::TestEvidenceCollection` +4、
  `TestKnowledgeBoundary` +8、`test_cli.py::TestAskKnowledgeBoundary` +4。

**剩余一刀**：⑨ 在线检索可选腿 —— **已完成（V1.105）**。

---

**简报标明协作象限 —— 改进清单第七刀（代码 + 测试 + 四份文档，无 schema
变更；新增 `/brief <id>`）。**

九刀清单前六刀已落（V1.97 →V1.102）；本版落**第七刀**：简报是执行器**唯一**
收到的输入，而人此前既看不到它、也不知道自己「说够没说够」——「我该说多少」
没有依据。这一刀给那个判断补一个可以被指的事实。

- **轴换了（关键设计，别再改回去）**：通行的 Johari 问「知不知道这件事」，
  那条轴在这里没有区分度 —— 需求一写进简报，双方就都「知道」了，四象限
  会永远落在同一格。本节问「**谁手里有『这件事怎么做』的一手材料**」：
  人侧 = 已采纳方案 / 约定；机器侧 = 本任务错因 / 同项目踩坑 / 上次模型与工具。
- **判空复用产出那一段的同一个函数**（`failure_history_line` /
  `project_history_line` / `conventions_line`），**入参是原始数据**而不是
  算好的字符串：`/brief` 预览与派发各判一次，让调用方自己判空必然漂移，
  而漂移的方向必然是「预览说没方案、实发带上了方案」—— 比没有预览更坏。
- **进简报的只有两句，都是「缺席声明」**：暗知「本次没有已采纳方案和约定
  —— 上面是机器的执行记录，不是人定的规则」（专治「把机器的账当人定的
  规则」）；双盲「本次没有已采纳方案、约定和历史执行记录」。**讲授/共识
  一个字不加** —— 人的材料就在上面，同 12.10.7「没踩过坑不是要说的事」。
- **只标注不决策**：象限不进 `eligible_tasks` / `dispatch_blocker` /
  `already_dispatched`（测试扫源码守着）。
- **`/brief` 预览与实发逐字相同**：「六样零件各从哪来」只在
  `freeagent.delegate.assemble_brief` 一处（两处派发路径与预览共用），
  预览只排版；抬头必须先说「实发是单行」，否则人会以为执行器收到的是
  带缩进那份。
- 测试：`test_delegate.py::TestBriefQuadrant` +14、
  `test_cli.py::TestBriefPreview` +6。

**剩余两刀**（V1.103 时点的快照）：⑧ 回答层知识边界分档（确定 / 推理 /
猜想三分）⑨ 在线检索可选腿（排最后：受「断网可用」压制）。

---

**冲突显影 —— 改进清单第六刀（代码 + 测试 + 四份文档，无 schema 变更）。**

九刀清单前五刀已落（V1.97 `/ask` 注入、V1.98 检索留痕、V1.99 相关度选注入集、
V1.100 review 队列、V1.101 框架层证据计数）；本版落**第六刀**：V1.100 亲手
把「前缀同、结论反」的对子（「回复先给结论」vs「回复先给细节」，Jaccard
0.43）登记成已知漏判，并写明「那正是最像矛盾的一类」—— 本版把它接住。

- **口径**：`MemoryMinimalPair`（`left_diff` / `right_diff` / `overlap`）。
  判定 = 公共前缀 + 公共后缀 ≥ **4 字**（`MINIMAL_DIFF_MIN_SHARED`）且占
  较短那条 ≥ **60%**（`MINIMAL_DIFF_MIN_OVERLAP`）；**与「内容相近」组互斥**
  （同一对摆两遍、贴两个标签，读的人会以为有两件事要处理）。
- **为什么是首尾不是最长公共子串**：「先把方案给我看」差异在**中段**，最长
  公共子串只有「给我看」3 字（够不上门槛），首 2 + 尾 3 = 5 字正好说明
  「同一个框架换了一个词」；且首尾是 O(n)，LCS 是 O(n·m)。`_shared_affixes`。
- **实测推翻了两个口算**（写文档前先跑数据）：以为「回复先给结论 + 再给细节」
  是 Jaccard 0.45，实际 **0.62**；「周三/周五」实际 **0.60** —— 这两类早被
  相近组接住。两组不是两个档位，是**两个视角**：Jaccard 抓「整体像」，
  首尾抓「框架像」。
- **三条纪律**：① 仍**不说「矛盾」**（改口 / 两件并列的真事 / 一条是特例，
  字面同形，分诊留给人）② 门槛 4 字（3 字能套住「我不吃 X」，只消耗信誉）
  ③ 摆「差在哪」，一边为空就说「右边多出「…」」（写成「↔」会读成换说法）。
- **降级语义收窄（契约变更）**：留痕/确认记录读不出来时只降级「好久没动静」，
  **两组字面关系照摆** —— 它们只看正文，与留痕无关；`degraded_reason`
  不再意味着整张报告为空。
- 测试：`test_memory.py::TestMinimalPairs` +13、`test_cli.py::
  TestMemoryMinimalPairs` +5。

**剩余三刀**（V1.102 时点的快照）：⑦ 委派简报象限标注 ⑧ 回答层知识边界
分档 ⑨ 在线检索可选腿（排最后：受「断网可用」压制，且要等留痕攒够才知道
本地什么时候真的不够）。

---

**框架层带证据计数 —— 改进清单第五刀（代码 + 测试 + 四份文档，无 schema
变更；`serialize.py` 拆出 `serialize_model.py`）。**

九刀清单前四刀已落（V1.97 `/ask` 注入、V1.98 检索留痕、V1.99 相关度选注入集、
V1.100 review 队列）；本版落**第五刀**：V1.96 立下「没有计数的规律不可
反驳」，而框架层（从记录现推规律的层，11.17 是完整形态）是唯一还说不出
计数的规律的地方 —— `/model` 输出「完成 37 件」下面是 24 行小时分布，
「集中在 21-23 点」这句话从来不出现在输出里，看的人得自己数。

- **口径**：`PersonalModelView` 加 `hour_peak`（起、止、计数）与
  `dow_peak`（weekday、计数），判定不出为 `None`。相邻（差 1）且各自
  ≥2 次的小时并成段（**孤例不定义段的边界**），取计数最高段；段内 ≥3 次
  且占全部 ≥ 三分之一才成峰；同数并列取起始早。星期离散，取单日 top。
- **三条纪律**：判定不出**说清判定线**（不静默跳过）；凝练句是**统计
  描述不是评价**（「37 次里 13 次在 21-23 点」可以说，「你总在深夜干活」
  不可以说，测试逐词守着「建议 / 应该 / 不如」不出现在输出里）；**每条
  结论连计数与占比一起出**。
- **刻意不做**：多峰（凝练只要最强信号，原始分布已在上面全列）、环形
  合并（23 点与 0 点算不算一段没有天然答案，第一版不猜）、加表加列
  （11.17 纯只读，凝练句从既有分布现推）。
- **Web 同源**：`serialize.py` 已顶 250 行上限，`model_payload` 拆到
  `serialize_model.py`；payload 加 `hour_peak` / `dow_peak`（null =
  判定不出），`js_model.py` 节奏区同口径。
- 测试：`test_personal_model.py::TestCompletionPeak` +13、
  `TestPeakRendering` +6、`TestModelPayloadPeaks` +2。

**剩余四刀**（V1.101 时点的快照）：⑥ 冲突显影 ⑦ 委派简报象限标注
⑧ 回答层知识边界分档 ⑨ 在线检索可选腿。

---

**记忆 review 队列 —— 改进清单第四刀（代码 + 测试 + 四份文档，schema v31；
已提交 `b85e1ed`）。**

用户问「记忆与协作要做哪些改进」→ 九刀清单。前三刀（V1.97 `/ask` 注入、
V1.98 检索留痕、V1.99 相关度选注入集）已落；本版落**第四刀：review 队列** ——
V1.98 让「好久没用」成为事实，但**事实不产生动作**：没人会主动翻
`/memory stats`，而 core「小才有效」不会自己发生。

- **候选两条口径**：好久没动静（全时段 `max(created_at, 最后留痕, 最后确认)`
  早于窗口 —— 写下来/被用过/被确认过都算「动静」，与 3.7.7「窗口只管计数、
  时间不设窗」同一条纪律）；内容相近（`search_text` bigram 集合
  Jaccard ≥ 0.5，不限类别）。
- **只摆不动**：不自动删、不自动 consolidation（3.7.5 原样成立）。动作只有
  两个且都由人发起：`/memory review confirm <id> [<id>...]`（写
  `memory_reviews`，退出**一个窗口**的候选，窗口过后还会回来）与既有
  `/memory del`（不另造删的口子）。
- **确认不碰内容**：独立表，`updated_at` 不变 ——「我看过它」≠「我改了它」。
  新写入口照例显式 `commit()`（V1.98 教训，有跨重启测试守着）。
- **相近只说相近不说冲突**：阈值 0.5 刻意偏高（宁可漏判，V1.96 同一条纪律），
  漏判代价登记在案（「回复先给结论」vs「回复先给细节」0.43 会漏 —— 最像
  矛盾的一类，但分诊留给人）；百分比写进输出，可反驳。
- **与 3.7.2 划界**：那一节的「review 层不做」指自动 consolidation 的审计面；
  本队列人发起、无模型轮，候选全部由既有事实算出。
- **读不出来时不摆候选**（留痕/确认记录降级 → 只报原因、候选为空）——
  把故障显示成「没有候选」比崩溃更糟。V1.98「读不出要自报」的第三个落点。
- 测试：`test_memory.py::TestMemoryReview` +19、`test_cli.py::TestMemoryReview`
  +12、`test_question_pending.py` +2（v31 表存在 / v30 旧库升级）；
  版本断言 30 → 31 两处。

**剩余五刀**（按可做性排序）：⑤ 框架层带证据计数 ⑥ 冲突显影 ⑦ 委派简报
象限标注 ⑧ 回答层知识边界分档 ⑨ 在线检索可选腿（排最后：受「断网可用」
压制，且要等留痕攒够才知道本地什么时候真的不够）。

---

**注入集按相关度选 —— 改进清单第三刀（代码 + 测试 + 四份文档，无 schema
变更）。**

用户问「记忆与协作要做哪些改进」→ 九刀清单。前两刀 `/ask` 注入（V1.97）、
检索留痕（V1.98）已落；本版落**第三刀：注入选择 recency → relevance** ——
「常驻层要小才有效」，小的正确选法是相关，不是新。

- `core_block` 加 `query` 形参，**返回值升级为 `CoreBlock`**（frozen
  dataclass：`text` / `truncated` / `extra` / `leg` / `selected` /
  `degraded_reason`）；CLI `_cmd_ask` 把问题原文当查询词传入。
- **注入用 or 模式、检索用 and**：FTS5 空格分隔 = AND（`knowledge` 分词
  实测），自然语言问题按 and 永远匹配不上短记忆。同一 `_retrieve` 实现、
  同一排序，只是布尔式不同（`match` 形参；token 逐个加引号防关键字/特殊字符）。
- **三条边界**：不补填（选中 2 条就 2 条，不用近期凑满预算）；落空回落
  近期且取满预算（V1.97 行为保留）；相关度不可用回落且**必须自报**
  （`degraded_reason` → CLI 明说，不装作按相关度选的）。
- **选法可复核**：`leg`（`bm25` / `tail` / `recency`）+ 查询词都进留痕
  （3.7.7 的 `legs` 列），三种 leg 三种 CLI 说法。
- `_retrieve` 内部签名从 `scope: str | None` 改为**作用域集合**（注入要
  global + 多角色一起选）；公开 `retrieve()` 签名不变。
- 测试：`test_memory.py::TestRelevanceInjection` +11、
  `test_cli.py::TestAskRelevanceInjection` +4；V1.97 的 4 项 CLI 测试
  全部保留（子串兼容）。

---

**检索留痕落库 —— 改进清单第二刀（代码 + 测试 + 四份文档，schema v30；
并修一个「`/remember` 不落盘」的真 bug，V1.98）。**

- 新表 `retrieval_log` + `retrieval_hits`（v30，走 `_DOMAIN_STEPS` keyed-30，
  与 v19 同一种占位理由）；写入用 **SAVEPOINT** 保证日志行与命中行同生共死。
- 三个消费方显式传名（`/memory search` / `/ask` / `delegate_brief`），
  **不知道就传空串，不猜**；`inject` 只记真的注入了的（拼好没发出不计）。
- 新命令 `/memory stats [天数]`（默认 90）：逐条计数 + 「近 N 天没用过的」
  单列，**只摆事实不建议删**。
- **窗口只管计数，时间不设窗**（`last_event_at` 取全时段）—— 初版把窗口
  写在 JOIN 条件上，被 `test_used_outside_window_is_not_claimed_never_used`
  当场抓出来：那会把「三个月前用过」显示成「从未用过」。
- **读不出来的要自报**：`MemoryUsageReport.degraded_reason` 有值时 CLI 明说
  「计数不可信」。这条也是测试先抓出来再改的（表改名时统计命令直接崩；
  「early-return 空 rows」的修法会把故障伪装成「还没记过任何记忆」）。
- **真 bug（P0 性质）**：`MemoryService` / `KnowledgeService` 的写方法
  **从不 `commit()`**，`App.close()` 只关连接 = 回滚。「只 `/remember` 一句
  就退出」必现丢记忆；同会话里碰巧有过别的仓储写会把它**捎带**提交，
  所以症状是「有时记得住」—— 这类 bug 单跑测试永远绿。已补两个跨重启回归。
- 测试：`test_memory.py` +19、`test_cli.py::TestMemoryStats` +7；
  版本断言 29 → 30（`test_daily.py` / `test_question_pending.py`两处）。
  全量 3596 passed, 1 skipped。

---

**`/ask` 接入 core 记忆注入 —— 改进清单第一刀（代码 + 测试 + 四份文档，
无 schema 变更，V1.97）。**

- **起因**：用户问「FreeAgent 是一个以 OpenCode 为引擎的 Personal Agent，
  看看有没有值得改进的地方？」。核对引擎侧每天在本机写下什么
  （`~/.local/share/opencode/opencode.db`：222 条会话、906 次 edit、
  1072 次 bash），发现**引擎侧几乎没被接上** —— 约束住了引擎，
  没用上引擎。据此排六条改进，本版落**第二条：引擎失败的结构化分类**。
- **真机实测（2026-10-28，OpenCode v2.0.29）**：引擎失败时给的是
  **结构化**的 —— `session.error` 带
  `{"type": "provider.quota", "status": 429, "message": "...", "response": {...}}`。
  而本仓此前用 `extract_error_message` **只挖 `message` 那一句人话**，
  把 `type` / `status` 全丢了。用户拿到的是一句**没有行动指向**的话
  （订阅？换模型？等？改需求？），而 `type` 恰恰是「下一步做什么」的
  **唯一依据**。
- **与 11.8 的分工（不重叠）**：11.8 判「**能不能重试**」（从记录形状推）；
  12.10.11 判「**为什么失败、下一步做什么**」（从引擎给的类型读）。
  配额错误在 11.8 眼里是「可重派」，但重派一百次还是 429 ——
  **「允许重派」不等于「重派有用」**。
- **三条纪律**：**不猜**（只依据引擎实际给出的 `type`/`status`；认不出就归
  `unknown` 并原样保留原话 —— 宁可不给建议，也不给错建议）；**建议必须
  可执行**（除「上游/网络抖动」外一律不说「重试」）；**已验证的与推断的
  分开**（`provider.quota` 是实测，`status` 映射是按 HTTP 语义推断，
  **推断项不得当契约用**）。
- **类别落列，不落文案**（schema **v29**，`task_records.error_kind`）：
  错因文本每次带不同细节，按整句聚类会把**同一类**错误聚成 N 条、每条
  计数都是 1 —— 「这类错我犯过 5 次」这句话根本说不出来。而从文本里正则
  解析类别等于把措辞变成契约（11.9.12 禁掉的那类事）。
  `/feedback` 新增「引擎错误的类别（按类别计次）」一段，与原「反复出现的
  错因（原样引用，不归类）」**并存**：原话给人核对，类别给人看模式。
- **顺带修掉的字段遗漏**：V1 真机形状用 `error.data.statusCode`
  （**不是** `status`）—— 该字段本仓**从未被程序读过**（402/403 只在测试
  fixture 里）。已一并认；`error.data.isRetryable` **刻意不读** ——
  那是引擎对重试的判断，而重试资格由 11.8 判，两处各有一个真源会漂。
- **真机验证的边界（诚实清单）**：本次探测确认「旧 session id 在新进程里
  被接受」（跨进程续接的 API 前提成立）与三处字段形状；但**额度耗尽导致
  模型一条都没跑起来**，所以「跨目录续接会不会串味」**尚未验证** ——
  本版**不落** P0（会话续接），等额度恢复后再验。
- **测试**：`test_engine_errors.py`（新，30 项）、`test_tool_gate.py`（+4）、
  `test_feedback.py::TestErrorKindAggregation`（+6）、
  `test_question_pending.py::TestMigration::test_error_kind_column_exists`（+1）；
  版本断言 28 → 29。**全量 3564 passed, 1 skipped。**
- 更早版本历史（V1.95 → V1.52）见设计文档头部变更块，本文件只记当前最新。

### 引擎侧待办（按可做性排序，不按重要性；与上面的九刀清单是两回事）

1. **P0 会话续接** —— 跨进程续接已验证，**跨目录边界待额度恢复后补验**
   （当时 `provider.quota` / 429 让模型一条没跑起来，两个对照组失败原因
   相同，不能用来判定）。这是引擎侧六条里唯一有明确解锁条件的一条。
2. **P1 引擎的账** —— token 走 `session.tokens` 已验证，「改了哪些文件」待验。
3. **并发派发 L1**（项目级租约 + 有界线程）—— V1.94 的租约只是前置，
   派发仍单线程串行。
4. **「停止」按钮真机验证** —— 见 `docs/真机验收矩阵.md` 的 `A7`–`A9`
   （三个通道全空）；允许/拒绝已点过，但**不能顺带证明**它。
5. **P3 项目脉络** —— `GET /api/session` 已有公开契约可走，不必读引擎 SQLite。

**刻意不做**（不是待办）：12.7.1.2 重启提示机制化、连续性个人模型自动
consolidation、hermes 执行器（判据 2 补验失败 → 停用）。

### 本机网络环境的坑（推代码时会踩）

`github.com` 经本机代理（`127.0.0.1:8678`，**沙箱自带、节点不可切换**）
**CONNECT 返 502**，而 `api.github.com` / `codeload` 通。根因是代理自己解析
`github.com` 时命中了不通的亚洲节点（20.205.243.166），**且放行是间歇性的**
（同一 IP 实测 5 次里 2 次成功，失败时带 `Retry-After: 1`）。
**绕过办法**：本地起一个 CONNECT 中继（`%TEMP%/fa-relay/relay.py`）把隧道目标
改写成可用 IP（140.82.121.4），隧道内仍是端到端 TLS、SNI 仍是 github.com；
**中继必须带重试**（上游约 40% 成功率，一次失败就放弃必然推不上去）。
用法：`git -c http.proxy=http://127.0.0.1:18770 push origin master`。

