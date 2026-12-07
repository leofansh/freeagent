# 值守两产品架构：OpenMOS 业务面 · FreeAgent AI 面

> 跨仓设计文档（`freeagent` + `openmos`）。**不是实现契约**——实现契约仍是
> `个人事务助手设计方案.md`；这份文档定的是「两个产品各管哪一段」以及边界怎么判。
>
> 状态：设计稿（2026-12-07 修订）。无代码变更、无 schema 变更。
>
> **文件名为什么还叫「三层架构」**：它已被设计文档 V1.215、AGENTS.md、openmos 侧指针
> 三处引用。改名要同时动三处，收益是名字好看，代价是三处链接一起断。**头部这句
> 就是代价**——读的时候以本文件为准，不以文件名为准。
>
> **本次修订的实质**：V1.215 写的是「Engine 一份规格／实现两份、Core 一份」，即
> **一个 Agent、两个 scope**。修订后是**两个产品、一条边界**：OpenMOS 是业务系统，
> FreeAgent 是 AI 面。后者更简单（不造第三条腿）、更省（两个仓而不是三个），
> 并且用户已确认三个前置决定（见 §13）。

---

## 0. 一句话

> **OpenMOS 提供确定性的数据与规则；FreeAgent 提供理解、编排与解释；两者之间只有
> 一条 REST 边界，没有共享运行时。**

三句话补充，每句都封死一个常见的错解：

- **OpenMOS 不含对话能力。** 内置 Agent 退役（§9），它对外只回答「这个主体能查到什么」。
- **FreeAgent 不含业务知识。** 它不知道自己连的是工厂还是别处；业务口径全部来自接口（§6）。
- **跨机是以后的事。** 当前同机回环，只有一条私有边界，不设计证书体系（§5.1）。

---

## 1. 为什么现在做

### 1.1 重复是实测的

| 能力 | OpenMOS | FreeAgent |
|---|---|---|
| agent 循环 | `agents/services/agent_loop.py`（920 行，自述「翻译自 OpenCode session/processor.ts」） | `services/engine_host.py` + `opencode_server.py` |
| 飞书通道 | `agents/adapters/feishu_adapter.py`（385 行） | `feishu/`（bridge · sender · 卡片 · 审批 · 点击留痕） |
| 技能 | 20 余个 `skill_*` 服务（marketplace / canary / 事务 / 锁） | OpenCode 的 `SKILL.md` 目录 |
| 记忆 | `memory_provider` / `unified_memory` / `dream_consolidator` | 四层记忆 + `daily_memory` |
| 审批 | `approval_workflow` / `tool_permission` / `kill_switch` | `services/approval.py` + 卡片授权 |

四类各两份。这不是「资源浪费」，是**同一个问题答两遍、答案还不一样**。

### 1.2 两边都还没上线

决定性窗口期。上线之后再统一不是重构，是**带历史数据的迁移**——用户习惯、
权限配置、审计记录都已经分叉。**现在是唯一一次可以「先定边界再加功能」的机会。**

### 1.3 规模对照（为什么要减）

- `openmos/backend`：1495 个 py 文件、约 40.6 万行
- `freeagent/src`：220 个 py 文件、约 5.6 万行
- 维护者：一人

在这个约束下，**「最佳实践」不是业界共识，是「哪个选择让下一次改动更便宜」。**
所以本文档砍掉了 V1.215 里的第三条腿（独立的 Core 仓），只留两个产品。

### 1.4 与 31 号文档的关系（别重复论证）

`openmos/docs/01-设计篇/AI-Agent/31-引擎层OpenCode翻译设计.md`（v1.4）已论证
OpenCode 是单用户/本地/交互式/高信任工具，企业组件要分叉四项产品语义
（权限、循环预算、会话生命周期、可靠性）。**本文档接受该结论，但收窄它的适用范围**：

- 它论证的是**「引擎实现要不要共用」**——答案是：不必共用。
- 本文档不再主张「Engine 两份实现」，而是**只有一份引擎在 FreeAgent 侧**，
  OpenMOS 不再保留 `agent_loop.py`。**分叉问题因此消失，不是被解决。**

---

## 2. 结构

```
渠道   飞书 · 车间终端 · Web · 手机
         │  自然语言 + 身份
         ▼
┌─────────────────────────────────────────────┐
│ FreeAgent（AI 面，每岗位一份）                │
│  理解意图 · 编排工具 · 解释结果 · 三层记忆     │
│  引擎（OpenCode）· 审批闸门 · 审计留痕        │
└──────────────────┬──────────────────────────┘
                   │  REST + X-Principal-Id + X-Turn-Id
                   ▼
┌─────────────────────────────────────────────┐
│ OpenMOS（业务面）                             │
│  30 个报表 Resource · 业务 service · 主档数据  │
│  行级权限过滤 · 确定性计算 · 业务审计          │
└──────────────────┬──────────────────────────┘
                   ▼
              MySQL · Fanuc FOCAS 直连
```

### 2.1 三条硬规则（越界长什么样）

1. **业务数据不复制到 FreeAgent。** 越界：FreeAgent 建了一张 `work_orders` 镜像表；
   或者把整段查询结果缓存进记忆。
2. **权限判断必须确定性。** 越界：prompt 里出现「你是管理员所以可以看成本」；
   或者代码里出现 `if user.role == 'manager'`。
3. **AI 不做算术。** 越界：模型输出里出现由它加法/乘法算出的金额、数量、税率。

第 3 条最容易被违反，因为它看起来「模型算得对」。**模型会在 Excel 上算错三位数，
而老板会信。** 金额、库存结存、报工数量、税额一律由代码算，AI 只做三件事：
选口径、解释结果、发现异常。

### 2.2 一句话的反面

| 不要这么理解 | 它是这样 |
|---|---|
| 「OpenMOS 加个 AI 模块」 | OpenMOS 一个 AI 代码都不留（§9） |
| 「FreeAgent 是个聊天机器人」 | 它是每个岗位一个的执行入口，不是客服 |
| 「AI 帮我查报表」 | 报表本来就有；AI 组合报表、解释报表（§7） |

---

## 3. 六个必答题（验收的真标准）

设计完整 = 这六行全部有确定答案，一行不能空。

| # | 问题 | 答案落在哪 |
|---|---|---|
| 1 | **谁在问？** | canonical principal（§4） |
| 2 | **它能看什么？** | OpenMOS 按 principal 行级过滤（§5） |
| 3 | **它能做什么？** | 工具声明 + 权限点 + approval（§8.3） |
| 4 | **做错了会怎样？** | `idempotent` 键，重试不重复（§8.3） |
| 5 | **答案能发给谁？** | 可见范围 ≤ 提问者权限；个人 scope 不外泄（§5.4） |
| 6 | **新开一家厂改哪？** | deployment 配置，core 零改动（§8.4） |

**任何一次评审，只要有一条答不上来，就不许开工。** 这比「架构漂亮」有用。

---

## 4. 身份：canonical principal

### 4.1 为什么它是承重墙

企业里有老板、车间主任、质检员、采购。**FreeAgent 用谁的权限去问 OpenMOS？**
这一条不定，后面全部站不住——不是「以后补」，是「补不了」，因为所有审计记录
都会归到一个不存在的主体上。

QM 的实现（`src/identity/principal-links.ts`）证明这条路走得通：一个人有多个
登录标识，折叠成一个 canonical principal；所有同人检查（`personKey` / `samePerson`）
都折到 canonical；凭据、授权、会话、审批、审计全部归「人」。

### 4.2 本项目的形态

```
users(id UUID, primary_alias)          ← 人
user_links(alias_id → user_id)         ← 每个登录都是 alias
```

一个 principal 可以有多个 alias：

| alias 类型 | 例子 | 来源 |
|---|---|---|
| `feishu:<open_id>` | `feishu:ou_f4f16a…` | 飞书登录 |
| `mos:<user_id>` | `mos:1024` | OpenMOS 账号 |
| `phone:<11位>` | `phone:138…` | 手工绑定 |

### 4.3 三条规则（照抄 QM，每条都是踩过的坑）

1. **link 不创造权限。** 把 A 链到 B，不会让 A 获得 B 的权限；只能把「同一人」
   的多张脸合成一张。否则一次错误的关联就是一次提权。
2. **必须留证据。** 谁链的、依据是什么（工号？手机号？管理员确认？）落一行。
3. **必须可逆。** 拆掉 link 要能恢复成两个独立主体；拆之前写下的记录留在原主体下，
   不搬到另一个。**错的关联是事故，不是删一行就完事。**

### 4.4 「每人一份」是已定的

企业版 = 装 N 份 FreeAgent，每份绑一个 canonical principal。

**代价照实说**：N 份意味着 N 份进程、N 份记忆、N 次升级。**这是为权限隔离付的代价，
不是缺陷。** 如果哪天要「一份服务多人」，那是另一个产品，不是这份文档的延伸。

---

## 5. 安全边界

### 5.1 当前：同机回环

```
127.0.0.1:8000  FreeAgent
127.0.0.1:5000  OpenMOS
```

- 不设计证书体系、不做服务发现、不做断线重连——**网络不可达就没这问题**。
- 但仍要一个共享密钥（`X-Internal-Token`），因为本机还有其他进程。
- **不许直连数据库。** 同机不等于可以绕接口。权限过滤在 OpenMOS 里，绕过去就没有过滤。

**代价**：OpenMOS 挂了，FreeAgent 全废。接受——但要 `fail-closed` 且说清原因
（「业务系统不可达，报表取不到」），不许编一个数字出来。

### 5.2 已定的决定：内网可以连外部模型 API

**这条把安全从「物理隔离」变成「策略控制」。** 必须重新定义边界——不是
「数据不出网络」，而是**「什么数据能出去」**。

三档：

| 档 | 内容 | 处理 |
|---|---|---|
| **可以出去** | 问题本身、表结构、字段名、口径文字、聚合后的数字、报表 code | 直接发 |
| **脱敏后出去** | 金额（区间或指数）、人名（`员工A`）、料号（哈希前缀）、客户（`客户1`） | 先替换再发 |
| **不许出去** | 客户名称、供应商单价明细、图纸、工艺参数原文、员工真实姓名、手机号 | 发出去之前就要拦 |

**实现方式**：外部模型拿到的是**结构化摘要**，不是原始行。

```python
# 不要这样：把报表原始行喂进去
model.call(prompt, rows=report_rows)          # ✗ 供应商单价全出去了

# 要这样：先聚合，再发
summary = {"period": "2026-11", "total_cost": 1280000, "unit_cost_index": 1.12,
           "top_driver": "material(+8.3%)", "supplier_count": 12}
model.call(prompt, summary=summary)           # ✓ 只有结论和指数
```

### 5.3 双模型策略

| 场景 | 模型 | 理由 |
|---|---|---|
| 敏感分析（成本、供应商、图纸） | 本地模型 | 原始数据不出机 |
| 通用推理（格式、总结、翻译、写文档） | 外部 API | 能力够，且不涉敏感数据 |
| 敏感但需要强推理 | 外部 API + 脱敏摘要 | 只能给摘要，不能给原行 |

**选择由 deployment 配置决定，写在工具/场景级，不是全局开关。** 同一个岗位
可以「查成本走本地、写周报走外部」。

### 5.4 答案的可见范围 ≤ 提问者的权限范围

这条是 QM 从血里换来的（`principal-links.md:137-157`）：**attest 只在个人 scope 内，
绝不在别人能读到答案的地方。**

对应本项目：

- 老板问成本 → 只能回老板的飞书私聊，**不能回车间群**
- 同一句话、同一个人，私聊能说，群里不能说
- 定时任务（cron）的答案，发到哪里就按那里的权限判断

**这条不写进设计，上线后一定会漏。**

### 5.5 出网审计

每次外部模型调用记一行：

```
turn_id · principal · 模型 · 送出的字段名 · token 数 · 时间
```

不记内容（记内容等于又存一份敏感数据），只记「送了什么字段、多少」。出了事能回答
「那天它把什么发出去了」。

---

## 6. 工具：1 + N

### 6.1 为什么不是 26 个工具

OpenMOS 现有约 26 个 `xxx_tool.py`，大部分是「一个查询一个工具」。
**工具越多，模型选错概率越高**——二十多个都叫 `get_xxx` / `query_xxx`，它只能猜。

### 6.2 三类工具

```
query_report(report_code, params)      ← 1 个，覆盖全部报表
query_detail(entity, filters)          ← 报表看不了细节时才用
act(action_code, params)               ← 写操作：报工 / 下采购 / 改库存
```

**给模型一张目录，不给它四十个工具。** 两步（先查目录、再查报表）比四十选一准。

### 6.3 动作工具必须声明幂等

```python
@tool(
    name="act.report_work",
    params={"work_order": str, "operation": str, "qty": float, "operator": str},
    permission="mes.work_order.report",   # 权限点，不是角色
    idempotent="work_order+operation+operator+shift",   # 幂等键
    approval="always",                    # 按数量分级见 §6.4
    timeout_s=10,
)
```

**没有幂等键的写工具不许重试。** 重试一次就多一条报工，库存和成本全错。

### 6.4 写操作三档

| 档 | 例子 | 处理 |
|---|---|---|
| 读 | 查进度、查成本、查库存 | 直接执行 |
| 写·不改金额 | 加备注、建草稿单、改排产建议 | AI 执行，事后飞书告知 |
| 写·改金额/改库存/对外承诺 | 下采购单、报工、发货 | **必须人确认**，记人名+时间+原话 |

**理由很朴素**：什么都让人确认，人就会闭眼点同意。**审批一旦疲劳，等于没有审批。**

---

## 7. 报表目录：声明层的现成载体

### 7.1 关键事实

OpenMOS 已有 **30 个可登记的报表/统计 Resource**，覆盖成本、月末结账、OEE、设备状态、
工装寿命、点检、维修、质量、SPC、采购/销售执行、库存六类、产量、工序报工。
它们是确定性代码，多数带 `@permission_required`。

> **2026-12-07 校正**：这里原写「43 个」，那是没数过的估计。实测口径：
> `--scan` 在 1039 条 Resource 路由里粗筛出 68 条报表类，逐条核对后**只有 30 条能进目录**。
> 剩下 38 条的排除理由都是硬的：13 条是 `/api/agents/*`（Step 4 要退役的内置 Agent）、
> 8 条带 `<int:id>` 路径参数（调用方得先知道 ID，就不是「先查目录再查报表」）、
> 8 条是 CRUD 列表/详情、3 条是动作（月结反冲 / 发起缺陷报告 / 工序报工）、
> 4 条是系统监控与任务统计（不是业务报表）、1 条是目录自身、1 条是导出。
> **而 30 条里只有 12 条带权限点** —— 其余 18 条只校验登录，这是个真缺口，已逐条写进 `gaps`。

**所以「AI 查报表」价值接近零**——那 30 个报表在界面上点两下就有。


### 7.2 报表回答「是多少」，AI 回答「为什么」

| 报表已能回答 | AI 要回答的 |
|---|---|
| 本月工单成本 128 万，加权单件 42.3 元 | 为什么比上月高 12%：材料、工时、还是良率 |
| 本月不良率 2.3% | 集中在哪台机、哪个班、哪个批次料 |
| 这单交期 12-15 | 会不会延？卡在采购、外协、还是产能 |
| 库存 320 万 | 哪 80 万是死库存 |
| OEE 78% | 22% 丢在换模、待料、还是小停机 |

**差异不在「多一张报表」，在维度**：报表的维度是人预先定义的，AI 的维度是问出来的。

### 7.3 目录表（一张表，三处用）

```
report_code | 名称 | URL | 参数 | 口径 | 权限点 | 能回答什么问题
```

示例：

| report_code | 名称 | URL | 参数 | 口径 | 权限点 |
|---|---|---|---|---|---|
| `cost.work_order` | 工单实际成本 | `/api/cost/work-order` | 期间 | 含材料+人工，不含制造费用 | `finance:cost:read` |
| `cost.standard` | 标准成本清单 | `/api/cost/standard` | 产品 | 标准工时×费率，非实际 | `finance:cost:read` |
| `prod.statistics` | 产量统计 | `/api/work-orders/statistics/production` | 期间+产线 | 按完工数，不含返修 | 无（只校验登录） |

> 上面三行是举例；**真源是 `backend/app/services/report_catalog.py` 的 `CATALOG`**（30 条）。
> 举例表里的口径写得比实现粗 —— 以代码里那条为准，这里只用来演示七列的填法。

**一张表三处用**：AI 的工具路由、界面的报表导航、审计的追溯（「这 42.3 元是哪个
报表算的」）。

### 7.4 为什么这就是「声明层」

前面讨论的第三层（口径/声明）不需要从零建——**30 个报表本身就是一份现成能力清单**，
只是没登记成表。补上这张表即可。**口径是工艺员的判断，不是 AI 的判断**，
所以目录归 OpenMOS 维护，FreeAgent 只读。

### 7.5 报表自带的好习惯，AI 必须继承

`WorkOrderCostListResource` 返回 `material_priced_count` / `labor_configured_count`
——**数据不全时明说「有几条没定价」，不给假精确的加权均价**。

AI 要照做：**不知道就说不知道，不许用「大约」「应该是」把一个缺数据的数字说圆。**

### 7.6 它已经真的接在 opencode 上了（2026-12-07）

三段：

1. **`src/freeagent/services/openmos_mcp.py`** —— 零依赖 stdio MCP。
   `tools/list` 的 `report_code.enum` **现拉** `GET /api/reports/catalog`，
   本文件不写死任何报表（写死就是第二真源，漂移的症状是「工具在、调用却 404」）。
2. **`tools/mcp_openmos.py`** —— opencode 起子进程用的入口壳。
   它从 OpenMOS 的 `backend/.env` 取内部令牌，**因为把令牌写进 `opencode.jsonc`
   就是把密钥放进配置文件**（那个文件的归宿是被复制、被同步）。
   换机器只改两处：`OPENMOS_HOME` 与 principal（都可用同名环境变量覆盖）。
3. **`~/.config/opencode/opencode.jsonc`**：

```jsonc
"mcp": {
  "servers": {                       // ← 这一层不能省
    "openmos": {
      "type": "local",
      "command": ["<python.exe>", "D:\\PycharmProjects\\freeagent\\tools\\mcp_openmos.py"],
      "enabled": true
    }
  }
}
```

**踩过的坑**：opencode v2 的格式是 `mcp.servers.<name>`，不是 `mcp.<name>`。
手写错成后者时 JSON 完全合法、不报错，只有 `opencode mcp list` 会说
"No MCP servers configured" —— **不生效而不报错**，正是最贵的那类错误。
拿不准时用 `opencode mcp add <name> --global -- <cmd...>` 让它自己写格式。

**已验证**：`opencode mcp list` → `openmos connected`；
`tools/call quality.dashboard` 返回真实生产数据（29 个检验任务、一次成型率 97.06%、
13 个未结缺陷）。

---

## 8. 接口约定

### 8.1 turn 状态机

```
queued ──▶ running ──┬──▶ done
                     ├──▶ failed          （原因必填，不许静默回退）
                     ├──▶ paused ──▶ running   （等审批 / 等补充信息）
                     └──▶ cancelled
```

**`failed` 不许回退到别的路径**。OpenMOS `AgentService.chat` 现在有
`except → 回退到 V1`，同一个问题两条路径表现不同、外面看不出来——这条在新架构里禁止。

### 8.2 事件类型

| 事件 | 载荷 | 谁写 |
|---|---|---|
| `turn.started` | turn_id, scope, model | FreeAgent |
| `token` | 增量文本 | FreeAgent |
| `tool.start` | tool, args_digest, call_id | FreeAgent |
| `tool.end` | call_id, ok, duration, result_digest | FreeAgent |
| `approval.required` | call_id, tool, 风险摘要 | FreeAgent |
| `ask.required` | 问题、候选项 | FreeAgent |
| `turn.paused` / `turn.resumed` | 原因 | FreeAgent |
| `turn.done` / `turn.failed` / `turn.cancelled` | 结论、用时、工具次数 | FreeAgent |

`args_digest` / `result_digest` **存摘要不存原文**：原文含业务敏感数据，事件流
是给多个订阅者看的（手机、看板）。要看原文走有权限的详情接口。

### 8.3 工具声明

见 §6.3。四条硬规矩：

1. `permission` 写权限点，不写角色（**反例现成**：`tool_permission.py` 的旧版
   `TOOL_PERMISSIONS` 里写着 `required_roles: ['admin','manager','analyst']`）。
2. 写工具必须有 `idempotent`。
3. `approval` 三态：`never` / `policy` / `always`。
4. `timeout_s` 必填——没有超时的工具会把 turn 挂死。

### 8.4 权限继承：组织定基线，scope 只能收紧

借 QM 的 `composePolicy`（`src/policy/command-policy.ts`），语义直接照搬：

```ts
const mode = orgFloor.mode === "allowlist" ? "allowlist" : scope.mode;
return { mode, rules: [...orgFloor.rules, ...scope.rules] };
```

**组织是 allowlist 时，scope 不能放宽成 denylist。** 这是代码约束，不是文档约定。

### 8.5 存储分界

| 数据 | 现在 | 目标 |
|---|---|---|
| turn / 事件 / 队列 | SQLite（`agent.db`） | MySQL（OpenMOS 已有） |
| 业务数据 | MySQL | 不动，FreeAgent 只读 |
| 引擎会话 | OpenCode 自己的存储 | 不动 |

**为什么挪**：队列与事件是多写多读（手机、看板、飞书同时订阅），SQLite 单写锁会串起来。
**业务数据不挪**，因为它是 OpenMOS 的真源。

---

## 9. 归属表

### 9.1 退役（OpenMOS 侧）

| 模块 | 处理 |
|---|---|
| `agent_loop.py`（920 行）+ `agent_service_v2` 循环部分 | **退役**。分叉问题随之消失（§1.4） |
| `agents/adapters/feishu_adapter.py` | 退役；飞书只在 FreeAgent 侧 |
| `memory_provider` / `unified_memory` / `dream_consolidator` | 退役 |
| `skill_registry` / `curator` / `canary` / `marketplace` / `transaction_manager` / `execution_lock` | **退役**。技能是提示文本，不需要事务和锁 |
| `report_generator.py` | 保留（它是 Agent 性能报告，不是业务报表） |

### 9.2 保留在 OpenMOS（不动）

- 业务 service、模型、路由、前端（40 万行的绝大部分）
- **30 个报表 Resource**（AI 的取数来源，已登记进目录）
- **四个垂直 agent 的 prompt 与工具集**（已定：管理员维护，以后放给业务主管）
- 设备直连（FOCAS / OPC UA）、权限中间件、审计

**四个垂直 agent 的定位**：它们是**被 FreeAgent 调用的专家**，不是入口。
FreeAgent 判断「这是质量问题」→ 调 quality agent（有自己的 prompt 和工具体）。
角色像「科室」，FreeAgent 像「前台分诊」。

### 9.3 升格进 FreeAgent

| 模块 | 现在做 | 之后 |
|---|---|---|
| `services/engine_host.py` / `opencode_server.py` | 起引擎、探活、发指令、读事件 | 引擎适配层 |
| `services/approval.py` | 审批闸门 | 审批 |
| `services/tool_evidence.py` | 步骤投影 | 事件投影 |
| `feishu/` | 飞书通道 | 通道适配 |
| `workbench_turns` | 轮次落库 | turn 表 |

### 9.4 下沉为 deployment 工具（个人侧）

`tasks` · `promise` · `today` · `note` · `role` · `artifact` · 四层记忆。

**它们不是架构能力，是「个人」这份 deployment 的工具。** 一个工厂不会因为
没有待办清单就不能用 agent。

---

## 10. 迁移六步（每步可独立验收）

顺序本身是结论：**先定身份，再让工具可声明，然后 turn 可恢复，最后才动循环。**

### Step 0 · 定 canonical principal（前置，不许跳）· ✅ 已落地（V1.217 / V1.218 / V1.223）

三张表 + 三条规则（§4）。**验收**：一个人用飞书和 OpenMOS 账号各问一句，
审计里归到同一个 `user_id`。

实际形态：`users` + `user_links`（V1.217）；飞书启动时把白名单登记成「人」
（V1.218）；**`/link <已有的脸> <要加的脸> <依据>` 把两张脸绑到一起**，
不带参数列全部人与脸（V1.223）。消息路径上 `FeishuBridge._note_identity`
每条消息写一行 `【身份】feishu:ou_xxx → 名字 user_id=<uuid> 脸=[...]`；
`/openmos` 在 `OPENMOS_PRINCIPAL` 没设时回退到身份表里**唯一**那张 mos 脸
（多个人时不猜 —— 错的 principal 不报错，只是答案是别人权限内的）。

钉在 `tests/test_cli_link.py`（7 条：必填依据 / 不搬脸 / 不猜通道 / 幂等 /
列全貌）与 `tests/test_identity_wiring.py`（7 条：已登记写名字与 user_id、
未登记说清且不是 ERROR、没装配不崩、`/openmos` 回退与拒绝猜）。

**代价照实说**：显示名留空（不拿标识冒充名字）；消息路径**只记审计**，
还不带 principal 去查业务数据（飞书侧暂无可查数的入口）。

### Step 1 · 抽工具声明 + 报表目录

工具逐个写成声明，执行体仍走现有路径；30 个报表已登记成目录。
**验收**：工具清单能从声明生成，且与实际可调用的工具集合完全一致（测试逐字对账）。

### Step 2 · turn 落库 + 事件流 · ✅ 已落地（V1.114 / V1.115；V1.222 补钉验收）

实际形态是 `POST /api/agent/start`（**不是** `/api/turns`）：`AgentTurnService.start()`
**立即返回** `view.turn_id`，执行在后台线程。前端丢掉连接不影响它；
重开用 `GET /api/agent/turn?id=` 拉回同一个现场，`GET /api/agent/turns`
列最近的活（列表不带正文）。

**验收**：关掉浏览器，turn 仍在跑；重开能拉到完整事件。

钉在 `tests/test_agent_turn.py::TestStep2TurnSurvivesDroppedClient` 两条：
① 0.6s 的慢脚本下 `start()` 必须在 0.5s 内返回；② 丢掉引用、1.2s 不碰
service，再 `view()` 仍拿到 `DONE` + 正文 + 工具清单。

**剩下的差别照实说**：进度是**轮询快照**（`view`），不是 SSE 增量帧 ——
功能等价（看得到进度），代价是空转请求；「每步写事件」落的是内存里的
步骤投影，收口时才落库 `steps_json`，所以**进程重启后**进行中的轮次不可
恢复（已结束的从 `workbench_turns` 读回，那是「最近的活」）。

### Step 3 · 接通 REST 边界

FreeAgent 通过 HTTP 调 OpenMOS 报表，带 `X-Principal-Id`。
**验收**：车间主任（无 `finance:cost:read`）问成本，返回明确的权限拒绝，不是空数据。

### Step 4 · OpenMOS 侧退役 agent 循环 · ✅ 已落地（2026-12-07，OpenMOS `72d19c876`）

原计划写的是「只删不加：`agent_loop.py`、`agent_service_v2` 循环、飞书适配、记忆实现」。
实际做成的是**退役 AI 管理的对外面**，没有删掉 `agent_loop.py` —— 差别写在下面，
因为「以为删掉了」比「知道哪条链还在」危险得多。

**删掉的**：

- `create_agent_blueprint()` 断开：279 个 `/agents/*` Resource 不再注册。
  真机核对：`/agents/skills`、`/agents/config`、`/agents/mcp/config` → 404。
- `app/agents/routes/__init__.py`（39KB 注册表）与 `app/routes/agent_routes.py` 删除。
- 98 个零引用模块（-28831 行）：41 个 resources、50 余个 services
  （`conversation_*` 八件套、`config_manager`、`deployment`、`doc_generator`、
  `prompt_assembly`、`tts_engine` 等）、`models/vector_embedding`。
- 前端：23 个 agent 路由块、32 个 AI 管理页面（-20355 行）、功能导航 12 个入口、
  `main.js` 的前端错误自愈上报；`agentsApi` 320 → 96 行、`agents` store 1182 → 142 行。
- 业务能力一条没丢：通知、审批流编辑器、系统配置、知识库四个页面与 `agents_bp`
  原样保留（`/api/agents/system-configs`、`/api/agents/notifications/config` 仍 401 需 JWT）。

**没删的，以及为什么**：

- `agent_loop.py` / `agent_service.py` / `agent_service_v2.py` 还活着：`agent_service`
  被 `llm/service.py`、`session/event_v2.py` 引用；`agent_service_v2` 被 `ptc/` 与
  `mcp_server_service.py` 引用；`mcp_server_service` 又是 `openmos_mcp_resource.py`
  的底座（MCP 能力要暴露给外部）。删它们等于拆掉还在用的 LLM / 工具执行链。
- `agents/models` 28 个模型全部保留：每个都被活的 service 引用（`knowledge_bus`、
  `notification_tool`、知识提取器、`audit_logger` 等），且 `maintenance_knowledge`
  963 行、`notification_configs` / `notification_logs` 合计 2090 行都是业务数据。
- 15 张空 `agent_*` 表**未 DROP**：表在、代码不再写。删表是独立动作，要先有人确认。

**验收怎么对**：

- `grep -r "agent_loop" openmos/backend` → 只剩测试、注释与 `agent_service_v2`
  的真实调用（即上面「没删的」那条活链），**不是**「一处都没有」。
- `/api/health` 200、退役路由 404、业务路由 401，均为真机核对。
- OpenMOS `unit` 档仍有既有基线失败（`openmos_test` 是生产库克隆、测试假设空库，
  `test_weighing_service` / `test_weight_calculator` 那批），与本刀无关。

**踩过的坑（值得记）**：第一版零引用扫描用字符串匹配，把 `from .engine import`
这类单级相对导入全判成「零引用」——`rpa/engine.py`、`models/agent_ab_test.py`
差点被删（它们被各自包的 `__init__.py` 引用）。改成解析相对导入的绝对路径后才可信。
**「零引用」是扫描器的结论，不是事实**；删之前先问一句「这个包自己会 import 它吗」。

### Step 5 · deployment 化 · ✅ 已落地（2026-12-07，OpenMOS `9983006c5` + `30c9ba091`）

「一家工厂需要什么」收成一份 YAML：`backend/configs/factory.yaml`
（`OPENMOS_FACTORY_CONFIG` 可指到别的文件），加载器 `backend/app/deployment.py`。
五项：`factory` / `reports` / `roles` / `models` / `addresses`。

**报表清单真的生效**：`report_catalog.for_user` 先按 `reports.enabled` 过滤，再按
`has_permission` 过滤。`enabled: [cost.standard]` 时连 admin 也只看得到一条。
配置读不出来时**退回全部** —— 报表整体消失比多几条糟得多（多出来最多 404，
少掉一整页没人会发现）。

**三块装配，三种力度**（这条分法本身是结论）：

- `addresses`：启动时解析进 `app.extensions['openmos']['addresses']`，
  **不进 `app.config`** —— 里面有数据库密码与内部令牌，而 `app.config` 会被
  错误页 / debug dump / `print(app.config)` 整份打出来。
- `roles`：`--plan-roles` 只读打印差异，`--apply-roles` 才写库，幂等；
  引用不存在的权限 code **整批回滚**。启动时**不写库** —— 启动改权限会让
  「谁改的」无从追溯。
- `models`：**只校验不自动建**。没有 api_key 的模型记录看起来能用、调用必失败，
  症状是「模型管理里明明有一个却调不动」；配模型是配密钥的事，不是建一行记录。

**可选地址语法 `env?:NAME`**：这家厂不推飞书，就不该让整份自检失败。
`env?:` 缺了只提示「可选能力未配置」；必填项（database / internal_token）照报 ——
可选语法没有放松必填。

**一个必须记住的教训**：第一版 factory.yaml 的权限 code 是**编的**
（`prod:read` / `wo:read` 在库里 0 条），角色名用中文「管理员」也和库里
`roles.name` 的英文 key 对不上。`--check` 只校验「非空列表」，所以**全绿**。
真 apply 的后果是给同一件事建第二套角色、绑一堆不存在的权限。
现在 `--plan-roles` 会报 `[未知权限]`，配置改用真名（admin / workshop_leader /
operator）真 code（production / quality / maintenance / workorder）。
**配置项写过来的时候，先对着库点一遍名字。**

**验收怎么对**：`--check` 通过（可选能力列出 FEISHU_APP_ID/SECRET 未配置）、
`--plan-roles` 三个角色「一致」/「跳过」（admin 全权限由种子数据负责）、
`--plan-models` 两条已存在、`/api/health` 200、`/api/reports/catalog` 200 `total=30`、
单元测试 12 条。

**换成第二家厂**：复制 `factory-b.yaml`，改 `factory.code`、按需收窄
`reports.enabled`、写自己的角色与模型档位，`OPENMOS_FACTORY_CONFIG` 指过去重启 ——
代码零改动。

---

## 11. 验收判据（五条）

1. **同一个问题问三次，三次同一个数字**（说明没走「AI 现算」）。
2. **能说清口径**：「42.3 元来自 `cost.work_order`，含材料+人工，不含制造费用」。
3. **能追溯到人**：审计里有 `user_id`、时间、原话。
4. **高频问题 3 秒内出数**：先调报表出数字，再流式出解释（§7.2）。
5. **无权限的人问不出数据**：返回明确拒绝，不是「查不到」。

第 5 条最容易「看起来过了」——空数据和不许看，界面上长得一样。

---

## 12. 风险与代价（照实说）

1. **隔离强度降级。** QM 每 scope 一个容器沙箱；这里只能进程内隔离 + 权限点 + 审计，
   因为工厂那台 Windows 要直连 Fanuc FOCAS DLL、非 Docker-first。
   **代价**：恶意工具调用挡不住，只能事后追。
2. **每人一份 = N 份进程。** N 次升级、N 份记忆、N 个故障点。这是为权限隔离付的钱。
3. **允许出网后，安全从「隔离」变「策略」。** 脱敏做错一次就是一次泄露；
   **三档清单必须由人评审，不能靠模型判断「这个敏不敏感」。**
4. **AI 会自信地错。** 所以金额必须回到确定性代码（§2.1 第 3 条）。
   这条不是保险，是**唯一的**保险。
5. **第一个月会有人说「还不如直接问人」。** 口径没校准完，这是正常的，别在这个
   阶段改方向。
6. **OpenMOS 386 个 agent 文件要逐个归类。** 归类工作，没有捷径：
   `agent_service` 与 `agent_service_v2` 并存、`test_*.py` 混在 services 里。
7. **两份引擎实现的问题消失了，但换来一个依赖**：FreeAgent 绑死了 OpenCode。
   OpenCode V2 换掉了服务器 API 契约（`/event` → `/api/event`、
   `/session/{id}/abort` → `/api/session/{id}/interrupt`）。现有
   `detect_opencode_version` + `detect_adapter` + 探测失败即 `raise` 的处理是对的，
   **不许改成「探不到就按 V1 试」**——那是静默失效。

---

## 13. 已定的三个决定与剩余未决

### 13.1 已定（2026-12-07）

| 决定 | 后果 |
|---|---|
| **部署：先同机，以后跨机** | 回环 + 共享密钥；不做证书、服务发现、重连（§5.1） |
| **内网可连外部模型 API** | 安全从物理隔离变策略控制；三档数据 + 双模型 + 出网审计（§5.2–5.5） |
| **四个垂直 agent 归管理员维护**，以后给业务主管 | 留在 OpenMOS 侧，作「被调用的专家」；FreeAgent 不复制 prompt（§9.2） |

### 13.2 剩余未决

1. **`query_detail` 要不要做。** 报表看不了细节时（比如「这条不良的图片」），
   是暴露一个通用明细查询，还是逐个补专用工具？倾向：**先不做，逼问题回到报表**。
2. **记忆与业务数据的边界。** 「这家厂的外协电镀交期普遍偏长」算事实记忆（存），
   还是每次现查？倾向：**存判断、不存数据**。
3. **跨机时的身份传递。** 同机靠共享密钥 + 私有网络；跨机要签名的
   `X-Principal-Id`（防伪造）。现在不做，但要留出这个字段的位置。
4. **第一批场景的边界。** 已选成本归因、交期风险、异常聚类三项，但每项的
   「答对了长什么样」还没写死——**这三条要在开工前各写一行验收样例**。
