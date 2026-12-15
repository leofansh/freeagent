# -*- coding: utf-8 -*-
"""把一段真实对话原样喂给 **Web 那条路**（``app.chat.respond``），看它怎么答。

为什么需要这个探针
------------------
飞书与 Web 是同一个服务的两个界面，**不该有两套答话**。但历史上确实分叉过
（V1.338 之前记事回执一边一份）。分叉不报错、测试里也不违背任何契约 ——
只有把同一句话分别从两条路走一遍、逐字比，才看得见。

本工具只走 Web 这条路（``web`` 的 ``/api/chat`` 就是调 ``app.chat.respond``），
飞书那条路的实测靠 ``tools/peek_feishu_turns.py`` 读真库。两边一对照，
「同一句话两种答法」立刻现形。

用法::

    python tools/probe_dialogue.py            # 跑内置清单
    python tools/probe_dialogue.py -i in.txt  # 每行一句，跑自己的清单

输出里每句带 ``route`` / ``kind`` —— 「它到底选了哪条路」是这里最要紧的
观测字段：同一句话在两个入口拿到同一个 ``route``，才算真的同一个实现。
"""
from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freeagent.app import build_app  # noqa: E402
from freeagent.domain import TaskKind, WaitingKind, WaitingOn  # noqa: E402
from freeagent.paths import state_dir  # noqa: E402
from freeagent.services.clock import FrozenClock  # noqa: E402

#: 真实飞书会话里连着说的那一段（2026-12-14 11:34–11:38），
#: 加几句前面问过、答案出过问题的。顺序就是用户说的顺序 —— 指代类句子
#: （「第二个」「把它标完成」）只有按顺序走才有意义。
CORPUS = [
    "早上好",
    "今天有什么安排",
    "记一件事：周五前把合同发给张总",
    "明天下午三点给张总回电话",
    "下午三点提醒我交材料",
    "等客户法务回复合同条款",
    "今天有什么安排",
    "为什么这条排第一",
    "第二个什么时候到期",
    "把它标完成",
    "这周的周报呢",
    "我在等什么",
    "有什么提醒",
    "销售周报的进展",
    "删掉这条事务",
    "帮我把所有事务清空",
]


def _copy_model_config(here: Path) -> None:
    """把真机的模型配置搬进临时目录（``llm.env``；有 ``config.json`` 也带上）。

    不带这一步，临时库没有 key，``build_app`` 会退回**规则 provider** ——
    于是探针量的是规则层，而用户问的一直是**模型主导的那条路**。
    这个坑第一次跑就踩了：输出与规则版一字不差，差点当成「模型路由没生效」。

    V1.140 改名后真配置在 ``~/.steward``，旧目录 ``~/.freeagent`` 常常不存在。
    这里必须复用 :func:`freeagent.paths.state_dir` 那套解析（含 ``STEWARD_HOME``、
    旧环境变量与「旧目录里有库就沿用」），不能自己拼一个 ``Path.home()`` ——
    评测脚本自己算错目录时，症状是退出码 2「没有模型配置」，看起来像没配模型，
    实际上量的是规则层，而规则层的分数会被当成提示词评测结果抄进文档。
    """
    home = state_dir(None)
    for name in ("llm.env", "config.json"):
        src = home / name
        if src.exists():
            (here / name).write_bytes(src.read_bytes())


def _seed(app, clock: FrozenClock) -> None:
    """把库铺成用户报这几句时的样子。

    刻意**不平坦**：有两条同名事务（真库里就有 —— 11:35 那句记了两遍），
    因为「第二个」到底指哪条，正是这里要看的。
    """
    work = app.roles.create("工作", note="客户 合同 周报")
    home = app.roles.create("家庭", note="孩子 学校")

    call = app.tasks.create("明天下午三点给张总回电话", [work.id])
    app.tasks.schedule(call.id, datetime(2026, 12, 15).date())

    material = app.tasks.create(
        "下午三点提醒交材料",
        [work.id],
        kind=TaskKind.REMINDER,
        reminder_time=datetime(2026, 12, 14, 15, 0),
    )
    app.tasks.schedule(material.id, clock.today())

    contract = app.tasks.create("周五前把合同发给张总", [work.id])
    app.tasks.schedule(contract.id, datetime(2026, 12, 18).date())

    report = app.tasks.create("销售周报", [work.id])
    app.tasks.start(report.id)
    app.artifacts.create_draft(report.id, "销售周报 v1", "# 周报\n结论：涨了")

    for title, day in (
        ("下周二联系不锈钢毛细管公司", datetime(2026, 12, 22).date()),
        ("下周三交给客户的方案初稿", datetime(2026, 12, 23).date()),
    ):
        t = app.tasks.create(title, [work.id])
        app.tasks.schedule(t.id, day)

    # 真库里那条一直「在等对方」的事 —— 「我在等什么」今天回「没有卡住的事」
    # 就是因为库里没有这一条（不是查询坏了）。
    wait = app.tasks.create(
        "等客户法务回复合同条款",
        [work.id],
        kind=TaskKind.WAIT,
        waiting_on=WaitingOn(WaitingKind.PERSON, "客户法务", datetime(2026, 12, 8, 9, 0)),
    )
    app.tasks.schedule(wait.id, clock.today())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="probe_dialogue.py")
    parser.add_argument("-i", "--input", help="自定义清单：每行一句")
    parser.add_argument(
        "-p", "--plans", action="store_true",
        help="把模型每一句的裁决（move / target / confidence）打出来",
    )
    args = parser.parse_args(argv)

    if args.plans:
        logging.basicConfig(level=logging.DEBUG, format="    %(message)s")
        logging.getLogger("freeagent.services.chat").setLevel(logging.DEBUG)

    corpus = CORPUS
    if args.input:
        corpus = [
            line.strip()
            for line in Path(args.input).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]

    tmp = Path(tempfile.mkdtemp())
    _copy_model_config(tmp)
    clock = FrozenClock(datetime(2026, 12, 14, 8, 30))
    app = build_app(tmp / "probe.db", clock=clock)
    try:
        _seed(app, clock)
        context_ids: tuple[str, ...] = ()
        for text in corpus:
            reply = app.chat.respond(text, context_ids=context_ids)
            print("=" * 66)
            print(f"问：{text}")
            print(f"    [route={reply.route or '-'} kind={reply.kind.value}"
                  f" inferred={reply.inferred} n_items={len(reply.items)}]")
            for line in reply.text.splitlines():
                print(f"  {line}")
            if reply.items:
                print("  条目：" + " / ".join(i.title for i in reply.items))
            if reply.suggestions:
                print("  按钮：" + " / ".join(reply.suggestions))
            # 下一句的指代就看这一轮的条目 —— 与客户端回传的完全是同一份。
            context_ids = tuple(i.task_id for i in reply.items)
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())