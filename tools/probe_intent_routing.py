"""量一量：真模型意图粗分类 vs 规则基线，谁更准。

**这不是测试。** 它要真凭据、结果不确定，放进 CI 只会变成随机红灯。
存在的理由是 12.1.2 那条纪律：**开关默认取值必须有探针数字支撑**，量出
模型没赢就保持默认关。

跑法::

    set PYTHONIOENCODING=utf-8
    python tools\\probe_intent_routing.py

语料与测试同源（``tests/intent_golden.py`` 的 ``GOLDEN``，不复制一份），
对两条路径各跑一遍：

1. 规则基线（``is_greeting`` + ``read_intent``，离线，零网络）
2. 真模型意图路由（``LLMProvider.classify_intent``，读 ``~/.freeagent/llm.env``）

并排打印三件事：

- **五类准确率**：模型在开放说法上有没有真的更懂；
- **误记率（必须两套都是 0）**：招呼 / 提问被分到「记事 / 改已有 / 委派」
  这种会动数据的格子 —— 这是唯一不给下界、必须恒为 0 的指标；
- **模型返回 unknown 的比例**：模型敢不敢承认不知道。不给出这个出口，
  它会每次都自信地挑一个，「不确定」被渲染成「自信答错」。

总分之外再出**分项准确率**（按类别拆规则 / 模型 / 对账三套）：总准确率
是平均数，掩盖「委派全输 / 提问不输」这类结构差异；分项看清模型赢在哪
一格。模型有随机性，复测应连跑两轮对照分数区间，别凭单次数字翻默认。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from freeagent.app import build_app                          # noqa: E402
from freeagent.config import Config                          # noqa: E402
from freeagent.services.clock import FrozenClock             # noqa: E402
from freeagent.services.evals import passes, report_lines, score_cases  # noqa: E402
from freeagent.services.llm import build_provider           # noqa: E402
from freeagent.services.llm.rules import RuleBasedProvider  # noqa: E402
from freeagent.services.intent import is_greeting            # noqa: E402
from freeagent.services.llm.provider import (                # noqa: E402
    InputIntent,
    IntentKind,
    read_intent,
    reconcile_intent,
)

from intent_golden import GOLDEN                             # noqa: E402

NOW = datetime(2026, 9, 26, 14, 0)

#: 会动数据的格子。落到这些格子的招呼 / 提问就是误记。
WRITING_KINDS = {IntentKind.RECORD, IntentKind.UPDATE, IntentKind.DELEGATION}
NON_WRITING_KINDS = {IntentKind.GREETING, IntentKind.QUESTION}


def rules_intent(text: str) -> IntentKind:
    """规则基线的粗分类。规则层不判委派 / 拿不准，落 RECORD / UNKNOWN。"""
    if is_greeting(text):
        return IntentKind.GREETING
    intent = read_intent(text)
    if intent is InputIntent.QUESTION:
        return IntentKind.QUESTION
    if intent is InputIntent.MUTATE:
        return IntentKind.UPDATE
    return IntentKind.RECORD


def make_app(llm, name: str, *, intent_routing: bool = False):
    home = Path(tempfile.mkdtemp())
    return build_app(
        home / f"{name}.db",
        clock=FrozenClock(NOW),
        llm=llm,
        config=Config(llm_intent_routing=intent_routing),
    )


class CountingLLM:
    """数 ``classify_intent`` 被调了几次 —— 证明被测代码真的跑了。

    探针在 view_routing 上已经两次报出「差值 0」而其实没跑：一次是开关
    默认关、两条路径跑同一基线；一次是漏改调用点。所以必须能证明模型被
    真的问到了，否则数字只是装饰。
    """

    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    @property
    def can_classify_intent(self):
        return getattr(self._inner, "can_classify_intent", False)

    def classify_intent(self, text):
        self.calls += 1
        return self._inner.classify_intent(text)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def main() -> int:
    print("=== 建两套环境（临时库，不碰真数据）===")
    rules_app = make_app(RuleBasedProvider(), "rules")
    rules_actual = {c.text: rules_intent(c.text) for c in GOLDEN}

    try:
        cfg = Config()
        real = build_provider(cfg)
    except Exception as exc:
        print(f"!! 拿不到真模型：{exc}")
        print("   先在设置页配好 Key 再跑本探针。")
        return 2

    print(f"真模型：{type(real).__name__}  can_classify_intent="
          f"{getattr(real, 'can_classify_intent', '?')}")
    if not getattr(real, "can_classify_intent", False):
        print("!! 这个实现不参与意图路由，探针没有意义。")
        return 2

    counting = CountingLLM(real)
    llm_app = make_app(counting, "llm", intent_routing=True)
    llm_guesses = {}
    for c in GOLDEN:
        llm_guesses[c.text] = counting.classify_intent(c.text)

    if counting.calls == 0:
        print("!! 真模型一次都没被问到 —— 这次的差值毫无意义，先修接线")
        return 2
    print(f"（接线自检：真模型被调用 {counting.calls} 次，数字有效）")

    # 模型原始意见，与过规则后置对账后的意见，并排各量一套。
    llm_raw = {text: g.kind for text, g in llm_guesses.items()}
    llm_reconciled = {
        text: reconcile_intent(g, text).kind for text, g in llm_guesses.items()
    }

    n = len(GOLDEN)
    print("\n=== 并排对照（期望 → 规则基线 / 模型原始 / 对账后）===")
    for case in GOLDEN:
        r = rules_actual[case.text]
        l = llm_raw[case.text]
        rc = llm_reconciled[case.text]
        mark = lambda ok: "OK " if ok else "MISS"
        print(
            f"  {case.text!r:24} 期望 {case.expect.value:11}"
            f" 规则 {mark(r == case.expect)}{r.value:11}"
            f" 模型 {mark(l == case.expect)}{l.value:11}"
            f" 对账 {mark(rc == case.expect)}{rc.value}"
        )

    # 打分口径与测试**同一个内核**（`services/evals.py`）：探针里再算一遍
    # 准确率 / 分项 / 误记，就是三把尺子量同一件事，改了一处另一处不会跟着变。
    scored = {
        name: score_cases(
            GOLDEN, actual, label=name,
            writing_ok=WRITING_KINDS, non_writing=NON_WRITING_KINDS,
            unknown_mark=IntentKind.UNKNOWN,
        )
        for name, actual in (
            ("规则基线", rules_actual),
            ("模型原始", llm_raw),
            ("对账后", llm_reconciled),
        )
    }
    for name, sc in scored.items():
        print()
        for line in report_lines(sc):
            print("  " + line if not line.startswith("【") else line)

    r_ok = scored["规则基线"].correct
    l_ok = scored["模型原始"].correct
    rc_ok = scored["对账后"].correct
    print(f"\n  原始差值：{l_ok - r_ok:+d}　对账差值：{rc_ok - r_ok:+d}")

    #: **主线口径**：委派在**意图分类之前**就被接走了 —— Repl 走
    #: ``_maybe_delegation``、Web 走 ``wants_code_change``，两边都问模型
    #: 「这是不是要我改代码」。所以「对账把委派压回记事」这 10 条**不会
    #: 发生在主线上**，把它们算进对账失分，量的是一个不存在的路径。
    #: 剔掉这一格再看对账命中率，才是用户实际感受到的那个数。
    main_cases = [c for c in GOLDEN if c.expect is not IntentKind.DELEGATION]
    main_rules = sum(1 for c in main_cases if rules_actual[c.text] == c.expect)
    main_reconciled = sum(
        1 for c in main_cases if llm_reconciled[c.text] == c.expect
    )
    print(
        f"  主线口径（不含委派 {len(GOLDEN) - len(main_cases)} 条）："
        f"规则 {main_rules}/{len(main_cases)}　"
        f"对账 {main_reconciled}/{len(main_cases)}"
    )

    #: 分项对账表：看清模型赢在哪一格、规则输在哪一格。总准确率只给一个
    #: 平均数，掩盖「委派全输 / 提问不输」这类结构差异；分项是翻默认决策的依据。
    cats = sorted(set().union(*(set(s.per_category) for s in scored.values())))
    print("\n=== 分项准确率（规则 / 模型 / 对账）===")
    for cat in cats:
        cells = []
        for name in ("规则基线", "模型原始", "对账后"):
            ok, n = scored[name].per_category.get(cat, (0, 0))
            cells.append(f"{ok}/{n}" if n else "-")
        print(f"  {cat:11} 规则 {cells[0]:>5}  模型 {cells[1]:>5}  对账 {cells[2]:>5}")

    # 误记是唯一不给下界、必须恒为 0 的指标；用内核的 passes 判，不再靠肉眼看打印。
    print("\n=== 误记闸门（必须三套都过）===")
    for name, sc in scored.items():
        ok, reasons = passes(sc)
        print(f"  {name}：{'通过' if ok else '不通过 —— ' + '；'.join(reasons)}")

    print(f"\n  模型返回 unknown 比例：{scored['模型原始'].unknown_ratio:.0%}")

    json.dump(
        {
            "accuracy": {
                "rules": r_ok, "llm": l_ok, "reconciled": rc_ok, "total": len(GOLDEN),
            },
            "per_category": {
                "rules": {k: f"{a}/{b}" for k, (a, b) in scored["规则基线"].per_category.items()},
                "llm": {k: f"{a}/{b}" for k, (a, b) in scored["模型原始"].per_category.items()},
                "reconciled": {k: f"{a}/{b}" for k, (a, b) in scored["对账后"].per_category.items()},
            },
            "rules_misrecord": list(scored["规则基线"].misrecord),
            "llm_misrecord": list(scored["模型原始"].misrecord),
            "reconciled_misrecord": list(scored["对账后"].misrecord),
            "llm_unknown_ratio": scored["模型原始"].unknown_ratio,
        },
        open(ROOT / "intent_routing_probe.json", "w", encoding="utf-8"),
        ensure_ascii=False, indent=2,
    )
    print("\n（结果已写 intent_routing_probe.json）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
