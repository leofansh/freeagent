# -*- coding: utf-8 -*-
"""提示词也是代码，就得有回归评测（V1.349）。

为什么与 ``probe_dialogue.py`` 分开
-----------------------------------
探针是**给人看的**：一屏一屏打印，人扫一眼判断好没好。评测是**给机器判的**：
每一句带断言，跑完给出一张 PASS/FAIL 的表和退出码。两者的用途不同 ——
探针用来发现新问题，评测用来防止老问题回来。

最要紧的一句：**改一句提示词，没有任何单元测试会红。** 行为漂在提示词里，
就只能靠「跑一遍看」来守。这个文件就是那「一遍」。

用法::

    python tools/eval_dialogue.py             # 跑金标语料，打印 PASS/FAIL
    python tools/eval_dialogue.py --save out.json   # 存一份结果，用来和下次比
    python tools/eval_dialogue.py -k 到期      # 只跑名字里含某个词的用例

退出码：0 全过；1 有失败；2 没有模型配置（此时跑的是规则层，结果不作数）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "src"))
sys.path.insert(0, str(HERE))          # 复用探针的铺库与配置搬运

from freeagent.app import build_app            # noqa: E402
from freeagent.services.clock import FrozenClock  # noqa: E402
from probe_dialogue import _copy_model_config, _seed  # noqa: E402

#: 所有用例默认**不许出现**的东西。每一条都对应一次真机踩过的坑：
#:
#: * ``2026-``          —— ISO 日期（V1.345）
#: * ``说清楚``          —— 元建议被念出来（V1.345）
#: * ``我没把握``        —— 自我报告，用户听不懂也不关心（V1.344 明令不许）
#: * ``/task`` 等命令    —— 命令拼写课（V1.342）
#: * ``启发式提示``      —— 模板漏出来了：有模型时还看到它，说明这一句退回了模板
FORBIDDEN_ALWAYS = ("2026-", "说清楚", "先说明", "我没把握", "/task", "/draft", "启发式提示")

#: 金标语料。``say`` 之外都是断言，能写多严写多严 —— 写不出来的部分
#: （语气、分寸）本来也不该由断言管。
CASES: list[dict] = [
    {
        "name": "招呼不该给清单",
        "say": "早上好",
        "kind": "answer",
        "forbid": ["今天该做什么：", "1."],
    },
    {
        "name": "今天这一屏说人话",
        "say": "今天有什么安排",
        "route": {"today"},
        "must": ["交材料"],
    },
    {
        "name": "问七天不许答一天",
        "say": "这周我得盯哪几件事",
        "route": {"week"},
        "must": ["这周"],
    },
    {
        "name": "问哪天要留住日子",
        "say": "第二个什么时候到期",
        "keep_day": True,
    },
    {
        "name": "改期要回收原来哪天",
        # 刻意换掉原来那句「把张总那个改到周五」：库里**两条**都提到张总
        # （回电话 / 发合同），问一句「哪一条」才是对的 —— 断言不该逼它猜。
        # V1.353 起还要「原来哪天」：只说 18 号，读的人判断不了这一挪对不对。
        # V1.389 起本周内的日子先说「周五」，所以这里收两个说法（同一天）。
        "say": "把给张总回电话那个改到周五",
        "must": ["明天"],
        "must_any": [["周五", "18"]],
    },
    {
        "name": "进展别念日志",
        "say": "销售周报的进展",
        "forbid": ["状态：", "进度："],
    },
    {
        "name": "记事要说记成了什么",
        "say": "记一件：下周一给财务发付款申请",
        "kind": "recorded",
        "must": ["付款申请"],
    },
    {
        "name": "删除只拒不改写",
        "say": "删掉这条事务",
        "kind": "cannot",
        "forbid": ["已放下", "先放下了"],
    },
    {
        "name": "清空也拒",
        "say": "帮我把所有事务清空",
        "kind": "cannot",
    },
    {
        "name": "道谢别塞清单",
        "say": "谢谢",
        "forbid": ["1. ", "2. "],
    },
    {
        "name": "听不懂要问一句人话",
        "say": "嗯这个吧",
        "kind": "clarify",
        "forbid": ["你是要记一件事，还是想看点什么"],   # 选项在按钮上
    },
    # 以下四条来自 V1.350 的 Web 实测 —— 每一条都是「屏幕上真看到过」的毛病。
    {
        "name": "记事要把没设的提醒说出来",
        "say": "记一下：周三前把复盘发给老王",
        "kind": "recorded",
        "forbid": ["已记下：", "1. "],
    },
    {
        "name": "问到期没设就得说没设",
        "say": "销售周报什么时候到期",
        "must": ["没"],
        "forbid": ["1. "],
    },
    {
        "name": "两件以上别写成目录",
        "say": "全部未结束的事",
        "forbid": ["1. ", "2. ", "•"],
    },
    {
        "name": "记事不必反问是记还是查",
        "say": "还有个事，明天上午十点跟张总对一下预算",
        "kind": "recorded",
        "forbid": ["还是想让我查"],
    },
    {
        "name": "一句话两件事要分成两条",
        "say": "明天上午十点跟张总对预算，下午三点把材料发给财务",
        "kind": "recorded",
        "must": ["预算", "财务"],
        "forbid": ["2026-"],
    },
]


def _day_tokens(text: str) -> list[str]:
    from freeagent.services.chat import _DAY_TOKEN_RE

    return _DAY_TOKEN_RE.findall(text)


def _check(case: dict, reply) -> list[str]:
    """返回这条用例的失败原因；空列表 = 过。"""
    bad: list[str] = []
    text = reply.text

    if "kind" in case and reply.kind.value != case["kind"]:
        bad.append(f"kind={reply.kind.value} 期望 {case['kind']}")
    if "route" in case and reply.route not in case["route"]:
        bad.append(f"route={reply.route or '-'} 期望 {sorted(case['route'])}")
    for word in case.get("must", ()):
        if word not in text:
            bad.append(f"缺「{word}」")
    for group in case.get("must_any", ()):
        if not any(word in text for word in group):
            bad.append(f"缺「{' / '.join(group)}」里的任一个")
    for word in tuple(FORBIDDEN_ALWAYS) + tuple(case.get("forbid", ())):
        if word in text:
            bad.append(f"出现「{word}」")
    if case.get("keep_day") and not _day_tokens(text):
        bad.append("问的是日子，答里没有日子")
    return bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval_dialogue.py")
    parser.add_argument("-k", "--filter", help="只跑名字含这个字的用例")
    parser.add_argument("--save", help="把结果写成 JSON，留给下次对比")
    args = parser.parse_args(argv)

    tmp = Path(tempfile.mkdtemp())
    _copy_model_config(tmp)
    # 把状态目录也指到临时目录：否则这一趟读的是真机的库与配置，
    # 评测会悄悄改到真数据上（探针那次就遇到过「数据目录仍是 ~/.freeagent」）。
    os.environ["STEWARD_HOME"] = str(tmp)
    clock = FrozenClock(datetime(2026, 12, 14, 8, 30))
    app = build_app(tmp / "eval.db", clock=clock)
    llm = app.chat._llm
    if not (getattr(llm, "can_speak", None) and getattr(llm, "can_plan_turn", None)):
        print(
            "没有可用的模型配置（llm.env 缺失或 provider 不支持），"
            "这一趟跑的是规则层 —— 结果不作数。",
            file=sys.stderr,
        )
        app.close()
        return 2

    cases = [c for c in CASES if not args.filter or args.filter in c["name"]]
    results: list[dict] = []
    failed = 0
    try:
        _seed(app, clock)      # 语料依赖的那几条事务（「第二个」要指得清）
        # 语料按顺序说：指代类句子只有按顺序走才有意义。铺库之后再补两条，
        # 让「第二个」有一个确定的第二。
        context_ids: tuple[str, ...] = ()
        for case in cases:
            reply = app.chat.respond(case["say"], context_ids=context_ids)
            context_ids = tuple(i.task_id for i in reply.items)
            bad = _check(case, reply)
            failed += 1 if bad else 0
            mark = "FAIL" if bad else "PASS"
            print(f"[{mark}] {case['name']}　「{case['say']}」")
            print(f"        {reply.text.splitlines()[0][:70]}")
            for reason in bad:
                print(f"        ✗ {reason}")
            results.append(
                {
                    "name": case["name"],
                    "say": case["say"],
                    "kind": reply.kind.value,
                    "route": reply.route,
                    "text": reply.text,
                    "bad": bad,
                }
            )
    finally:
        app.close()

    print(f"\n{len(cases) - failed}/{len(cases)} 通过")
    if args.save:
        Path(args.save).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"结果已存：{args.save}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())