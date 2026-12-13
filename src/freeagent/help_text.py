# -*- coding: utf-8 -*-
"""命令帮助的结构化真源。

## 为什么它要从 ``cli/app.py`` 里出来

``/help`` 的 50 多条命令原来是一整段字符串。CLI 要它排版成纯文本，飞书要它
排版成一张分区卡片 —— 两处各自维护一份，必然会漂：改了命令、只更新了一边，
另一边就成了假话，而**假话不会报错**（设计文档 §12.12 讲的就是这类）。

所以命令表在这里只有一份，两种载体各自渲染：

- CLI：:func:`render_help` 拼回原来那段文本（**逐字不变**，有测试比对基线）；
- 飞书：:mod:`freeagent.feishu.sender` 的 ``help_card`` 按 :data:`HELP_SECTIONS`
  一组一个折叠面板。

## 为什么 ``heading`` 和 ``title`` 分成两个字段

``"  ── 视图 ──"`` 的 ``──`` 前有空格，而
``"  ── 交互模式（设计文档 12.7.2）──"`` 没有 —— 原文就是这两种收尾。
统一成一个模板会改掉 CLI 输出里的一个字符，而那正是「发出去的东西变了却没人
发现」的开端。所以 ``heading`` 存**整行原文**，``title`` 只给卡片用。
"""

from __future__ import annotations

from typing import NamedTuple

__all__ = ["HELP_TITLE", "HELP_SECTIONS", "HELP_EPILOGUE", "render_help", "Section"]


class Section(NamedTuple):
    """一个命令分组。"""

    #: 卡片里的组名（不带 ``──`` 装饰），也用于「视图 · 14 条」这类摘要。
    title: str
    #: CLI 里的整行原文（含前导两空格与装饰）。
    heading: str
    #: 组内各行原文（含前导空格），顺序即展示顺序。
    lines: tuple[str, ...]


HELP_TITLE = "值守 · 命令"

HELP_SECTIONS: tuple[Section, ...] = (
    Section(
        title="视图",
        heading="  ── 视图 ──",
        lines=(
            "  /today              今天视图（含顺延标记与每条信号的理由）",
            "  /weigh              代价对照：两件以上的事争同一天时，把各自的代价（带出处）摆出来供你拍板",
            "                      （只摆事实不替你决定，不排序；没有真取舍时如实说没有）",
            "  /weigh <序号>       记下这一板：冻结「当时那板」，7 天后拿出来跟现在并排对质",
            "  /decisions          决策日志：拍过哪些板，以及今天到期的那些（当时那板 vs 现在，只摆事实）",
            "  /week               本周回顾（完成了什么 / 卡在哪 / 下周承诺了什么，只摆事实）",
            "  /feedback           留痕：审批分账（把「没人看」从「拒绝」里拆开）、委派履历、",
            "                      改版差异、以及没派出去的各自卡在哪一步",
            "  /model              连续性个人模型：从记录现推的规律（完成时段 / 常顺延 / 卡住的等候 / 角色活跃度，只摆事实）",
            "  /pending [N|drop N]  待处理收集器：飞书收下的图片/文件，列出来、一键澄清成事务",
            "  /capture            批量倾倒：粘贴一大坨文本，空行结束，每行进待处理队列",
            "  /mail               邮件入口：粘贴邮件正文，空行结束，整段一条进待处理队列（首行当标题）",
            "  /promise [记|keep|break|withdraw|postpone]  对外承诺：我答应别人的（只显式记录，不自动推断）",
            "  /contact [名字 [备注]]  关系对象：事务背后的人（与角色脉络是两个维度）",
            "  /nudge [序号]       该催的事务；给序号出草稿（只铺事实、正文留白，绝不代发）",
            "  /scorecard          秘书自评：漏没漏事、记没记错、越没越权，各报一项当下的数（只读，不算评分）",
            "  /care [<角色> <关注面> [每周X|每月X号]|done <序号>]  人生角色关注面：该周期性关心的东西，到点进每日总览",
            "  /standing [list|show|add|run|revoke]  常设指令：定期按同一口径交一次账（不是定时任务；show 回看上次）",
            "  /all [open|closed|all]  全部事务（默认只列未结束）",
            "  /roles [all]        角色脉络（默认只列活跃；all 含静置）",
            "  /role <名字|id>      某个角色下的事务",
            "  /task <id>          打开事务，返回恢复契约",
        ),
    ),
    Section(
        title="建事务",
        heading="  ── 建事务 ──",
        lines=(
            "  /new <角色> | <描述> 显式创建（跳过角色推断）",
            "  /draft <id> [要求]   让助手起一个结构化草稿骨架",
            "  /revise <id> <内容>  局部重做（产生新版本，旧版保留）",
            "  /artifact <id> [版本] 查看草稿版本",
            "  /accept <id> [版本]  采纳某一版",
            "  /steps <id>          拆成几步（只拆，不排序）",
            "  /plan <id>           按命中信号给排期参考",
        ),
    ),
    Section(
        title="交互模式（设计文档 12.7.2）",
        heading="  ── 交互模式（设计文档 12.7.2）──",
        lines=(
            "  /mode-plan           进入规划：只沟通、不落库、可多轮",
            "  /mode-build          退出规划并出确认卡（还不执行）：",
            "                       ok 确认建事务｜cancel 先留着｜discard 计划丢掉、回正常模式",
        ),
    ),
    Section(
        title="状态与调度",
        heading="  ── 状态与调度 ──",
        lines=(
            "  /start <id>         开始做",
            "  /pause <id>         等会再做",
            "  /done <id>          做完啦",
            "  /drop <id>          算了",
            "  /kind <id> <形状> [等谁]  改形状：action / wait / reminder",
            "  /wait <id> <等谁>   放一放（记下在等什么）",
            "  /followup <id> <日期>  设跟进时间（驱动「该催了」提示）",
            "  /today-pin <id> [日期|off]  排进今天 / 指定日期 / 移出排期",
            "  /note <id> <内容>   记一笔进度",
            "  /dod <id> <标准|off> 改这条事务的完成标准",
        ),
    ),
    Section(
        title="委派（交给 opencode 改代码）",
        heading="  ── 委派（交给 opencode 改代码）──",
        lines=(
            "  /delegate <项目绝对路径> | <角色> | <需求>",
            "        建一条委派事务。必须 /start 之后执行器才会动它；",
            "        项目路径要在 config.json 的 delegate.projects 白名单里。",
            "        另开终端跑：python -m freeagent.delegate --dry-run",
            "  /redispatch <id> [原因]",
            "        让这条委派可以「重新派发」。「派发前就被拒」（白名单不符 / 没闸门）",
            "        不会自动重试 —— 改配置前重试多少次都是同一个结果。",
            "        改好配置后跑这条，执行器下次扫到就会再派一次。",
            "  /brief <id>",
            # V1.91 清过 6 处 ``**``，这一处是漏网的 —— 整理了命令表才看见：
            # 终端与飞书文本气泡都不解析 markdown，星号会原样印给用户。
            "        看这条委派实发的那份简报（逐字，含协作象限）：",
            "        象限告诉你「还说少了什么」，正文告诉你「它已经知道什么」。",
        ),
    ),
    Section(
        title="记忆（设计文档 3.7）",
        heading="  ── 记忆（设计文档 3.7）──",
        lines=(
            "  /remember <内容>          记一条全局偏好（= /memory add 偏好 <内容>）",
            "  /memory list [global|角色] 列出记过什么（全貌）",
            "  /memory add <类别> <内容>  记一条：类别是 偏好 / 约定 / 修正 / 目标",
            "  /memory add-role <角色> <类别> <内容>   记到某个角色名下",
            "  /memory search <关键词>    检索记忆（返回「怎么找到的」，可反驳）",
            "  /memory stats [天数]       哪些记忆好久没用了（默认近 90 天，只摆事实不建议删）",
            "  /memory review [天数]       哪些记忆好久没确认了（默认近 90 天；列候选，不自动删）",
            "  /memory review confirm <id>...  确认这条还留着（可一次多条；删仍用 /memory del）",
            "  /memory edit <id> <新内容> 改内容（类别与范围不可改）",
            "  /memory del <id>          删掉这条",
            "  /memory merge <留> <并>  把近义条目收拢成一条（不带 confirm 只列后果）",
        ),
    ),
    Section(
        title="上下文（设计文档 〇.10.51）",
        heading="  ── 上下文（设计文档 〇.10.51）──",
        lines=(
            "  /context            这一轮真送进模型的是什么、裁剪掉了什么",
            "  先看「裁了什么」：句子没带上，和模型没用好，是两件事",
        ),
    ),
    Section(
        title="服务对象（设计文档 3.4 / 〇.10.46）",
        heading="  ── 服务对象（设计文档 3.4 / 〇.10.46）──",
        lines=(
            "  /subject            现在服务的是谁、这台机器上还有谁、怎么切过去",
            "  /subject archive    把不再用的对象挪进 archive/（不删；不带 confirm 只列后果）",
            "  切换靠环境变量：设 STEWARD_SUBJECT=名字 再重启；不设=默认对象（老库）",
            "  换对象换的是库：新对象从空库开始，旧账仍在原库，切回去就看得见",
        ),
    ),
    Section(
        title="角色归属",
        heading="  ── 角色归属 ──",
        lines=(
            "  /move <id> <角色>   只挂到这个角色  /unrole <id> <角色> 摘掉这个角色标签",
            "  /role-add <名字> [备注]              新建/更新角色（备注用于角色推断）",
            "  /role-rename <名字> <新名字>",
            "  /role-silence <名字> [on|off]        折叠/静置（数据保留）；on 恢复",
            "  /role-dod <名字> <完成标准|off>      设该脉络默认完成标准",
            "  /role-del <名字>                     删除（要求该角色下无事务）",
            "  /task-del <id> confirm               删除事务（不可恢复；先输一次只看后果）",
            "  /merge <源> <目标>    合并角色（原子重定向，不丢历史）",
        ),
    ),
    Section(
        title="会话（设计文档 〇.10）",
        heading="  ── 会话（设计文档 〇.10）──",
        lines=(
            "  /session            最近 8 条会话（新→旧，标出「现在」这条）",
            "  /session list all   连已归档的一起看（归档的标「（已归档）」）",
            "  /session new [标题]  开一条新线；旧线不删，随时能切回去",
            "  /session use <序号>  切回第几条（序号取自上一屏）",
            "  /session rename <标题>  给当前这条改个名字",
            "  /session archive <序号>  收起来 —— 流水一句不删，只是不再出现在默认列表里",
            "  /session unarchive <序号>  放回列表",
            "  注：飞书里还有两条不用命令的路 —— 私聊右键「创建话题」＝从这句话分叉，",
            "      话题群「新建话题」＝天然一条新线；它们与 /session new 同义。",
        ),
    ),
    Section(
        title="其它",
        heading="  ── 其它 ──",
        lines=(
            "  /tick               手动检查提醒",
            "  /llm                当前智能层与配置（不显示 Key）",
            "  /agents             执行器探针：装了没、什么版本、能不能派（只看不派）",
            "  /openmos            业务系统接通了没有、能查哪些报表（只读一次目录，不查数据）",
            "  /link               一个人的几张脸绑到一起（飞书 open_id ↔ 业务系统工号）；",
            "                      不带参数 = 列出所有人和他们的脸",
            "  /name <脸> <称呼>   补录 / 更正这个人怎么称呼；留改名记录，不改绑脸",
            "  /ask <问题>         问执行器一句就回来（只读：不改文件、不建事务、不问审批；会带上你记下的记忆）",
            "  /pair <配对码>      把飞书某个人加进白名单（码来自 bot 私聊发的那张卡）",
            "  /reset-data <确认口令>",
            "                      「恢复出厂」：清空全部事务数据（角色脉络/配置/Key 保留），",
            "                      执行前强制自动备份。口令不带时只打印说明、不执行。",
            "                      执行器或桥接在跑时会拒绝。慎用。",
            "  /help               这份帮助",
            "  /quit               退出",
        ),
    ),
)

HELP_EPILOGUE: tuple[str, ...] = (
    "直接说一句话即可新建事务，例如：",
    "  下周二要交的销售周报初稿，先理一版",
    "  别忘了提醒我下午三点修窗户螺丝",
    "  等对方回复合同条款",
    "",
    "`<id>` 都可以只输前几位。角色推断靠角色名 + 备注里的词。",
)


def render_help() -> str:
    """拼回 CLI 用的整段文本。

    排版必须与 V1.205 的 ``_HELP`` **逐字相同** —— 这是「一份真源、两种渲染」
    的代价：拼装规则一变，CLI 的输出就悄悄变了，而没有任何测试会因此报红
    （除非有人专门比对基线，`tests/test_help_card.py` 就是那条基线）。
    """
    parts: list[str] = [HELP_TITLE]
    for i, sec in enumerate(HELP_SECTIONS):
        if i:
            parts.append("")
        parts.append(sec.heading)
        parts.extend(sec.lines)
    parts.append("")
    parts.extend(HELP_EPILOGUE)
    return "\n".join(parts) + "\n"
