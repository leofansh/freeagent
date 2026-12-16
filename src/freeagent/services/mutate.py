"""改已有的一条：「说完了就做完」，不再要求用户打命令（V1.339）。

## 为什么要有这个模块

真机测试里，用户在飞书说了三句再普通不过的话：

* 「把它标完成」
* 「删掉这条事务」
* 「这条先放放」

三句都得到同一段回复：

    我还没学会「改已有的一条」—— 现在只能新建事务。
    改排期用 /today-pin <id> <日期>，放弃用 /drop <id>，
    改形状用 /kind <id> <action|wait|reminder>。

**这段话里有三个问题，一个比一个重**：

1. 它说的是「还不会」—— 而这些动作库里**早就会**（`tasks.complete` /
   `drop` / `schedule`），只是没给语言留入口；
2. 它在推送通道里教人拼命令。飞书里没有命令行，那三行对用户是**读不懂的
   噪声**（产品定义 2.7：能点的东西再教拼写就是拼写课）；
3. 最重的一条：用户**已经说了要改哪一条**（「它」＝上一句里那条），
   系统却答「我还不会」—— 这不是能力缺失的坦白，是**把话说岔了**。

## 三层分开，各有各的判据

* :func:`plan_mutation` —— 纯规则，只说「他想要哪一种改动、改了哪天」。
  **认封闭集**（完成 / 放下 / 改期），认不出的返回 ``None``，交回上层按
  原来的路走。夹带疑问（「完成了几件？」）一律不算改动。
* :func:`pick_target` —— 纯规则，从「指代 / 序号 / 标题里的词」挑出**一条**。
  挑不唯一就返回 ``None`` 并给出候选，让上层问一句「哪一条」——
  **猜错比问一句贵得多**（猜错是改坏数据，且用户不会立刻发现）。
* :func:`apply_mutation` —— 唯一的写入口。放下用 ``drop``（放弃）而**不是**
  ``delete_task``：前者撤得回来（还在「全部」里），后者撤不回来。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Sequence

log = logging.getLogger(__name__)

__all__ = [
    "DONE",
    "DROP",
    "RESCHEDULE",
    "RESUME",
    "WAIT",
    "Mutation",
    "apply_mutation",
    "delete_target_hint",
    "is_delete_request",
    "move_only_the_clock",
    "pick_target",
    "plan_mutation",
    "stale_day_in_title",
]

DONE = "done"
DROP = "drop"
RESCHEDULE = "reschedule"
#: 「张总那边我等他回复」—— 把一条从「我得做」改成「我在等」（V1.381）。
WAIT = "wait"
#: 「张总回话了，那件我接着跟」—— 从等候退回自己手上（V1.382）。
#:
#: 等候如果只能进不能出，那条事会永远挂在「等别人」里：对方回了话，
#: 用户最自然的说法就是这一句。而它此前落到模型手里，被判成 **DONE**
#: —— 「标完成了：跟张总碰头聊合同」。那件事一个字都没办，只是球回来了。
RESUME = "resume"

#: 等候类声明（V1.381）。真机原话「张总那边我等他回复」被答成「张总那边
#: 还有 1 件」—— 那是在念清单，而老板是在**交代状态**：这件事推不动了，
#: 球在对方手里。秘书要做的就是把那一条挪进「等别人」，而不是复述它。
#: 判据收「等 + 具体的等法」和「在等」这两族；单一个「等」字太松
#: （「等一下」「等等我」都不是），所以不收。
_WAIT_RE = re.compile(
    r"(?:在等|我等他|我等你|等他回|等她回|等他们|等对方|等那边|等回信"
    r"|等回复|等答复|等消息|等回话|等回音|等审批)"
)

#: 退回自己手上（V1.382）。两种说法，都要带「然后我干什么」：
#: ① 对方给了回音（回话/回信/回复/答复/回了/批了/同意了）—— 多半后面跟
#:    「接着/继续」，但也有只说「张总回话了」的；
#: ② 明说要接回来（「那件我接着跟」「这条我继续做」）。
#: 刻意**不收**「他同意了」这类光秃秃的三字话：那可能是在记一件新事。
_RESUME_RE = re.compile(
    r"(?:回话了|回信了|回复了|答复了|回了|批了|批下来了|同意了|给回音了"
    r"|回过来了)[^。！？]{0,8}(?:接着|继续|跟|办|办下去|推进|做|处理)"
    r"|(?:那件|这条|这一条|它)[^。！？]{0,4}(?:接着|继续)(?:跟|办|做|推进)"
)

#: 「把它标完成」「这件事做完了」—— 完成态的动词都在这里。
#: 刻意**不收**「完成率」「完成了几件」这种名词/疑问用法，那由疑问道闸挡。
_DONE_RE = re.compile(r"(标完成|标记完成|标记为完成|做完了|办完了|弄完了|搞定了|完成了|已做好)")

#: 放下（放弃）。**刻意不收「删掉 / 删除」**（V1.340）——
#: 那两个词是「清掉，别留痕」，不是「先不做」。把它们降级成 ``drop``
#: 是**替用户改了主意**：真机里一句「删掉这条事务」被安静执行成
#: 「先放下了：销售周报」，两个动作的后果完全不同，而回执读起来像做成了。
#: 删除一律走 :func:`is_delete_request` 那条路 —— 明确说不做，并给去处。
_DROP_RE = re.compile(
    r"(放弃|不做了|不干了|取消|先放放|放一放|放下|搁置|不用做了)"
)

#: 删除 / 清空。**这是本仓唯一一类「说出来也不做」的动作**（设计方案 〇.9.3：
#: 后果撤不回来的动作，只在 Web 里做，且要两次点头）。
_DELETE_WORDS = ("删掉", "删除", "清空", "清除", "移除", "全删", "都删", "delete")

#: 剥关键字用（「删掉这条事务」→ 只剩虚词被清空）。
_DELETE_RE = re.compile("|".join(_DELETE_WORDS))

#: 改期。日期由 `parse_date_expr` 抽 —— 与记事的解析**同一份**。
_RESCHEDULE_RE = re.compile(
    r"(改到|改在|推迟到|推到|挪到|延到|顺延到|改期到|放到|排到|推迟|延后)"
)

#: 指代：**强**的那几个说得清是「某一条事务」（这条 / 这件 / 上一条）；
#: **弱**的那几个（它 / 这个 / 那个）也可能是「这个话题先放放」——
#: 弱指代不构成「这是改动」的充分条件，还要看那句话是不是暂缓表态。
_TASK_DEICTIC = ("这条", "这件", "那件", "这一条", "上一条", "刚才那条", "刚记的")
_WEAK_DEICTIC = ("它", "这个", "那个")
_DEICTIC = _TASK_DEICTIC + _WEAK_DEICTIC

#: 序号：「第 2 个」「第二条」。
_ORDINAL_RE = re.compile(r"第\s*([0-9一二三四五六七八九十])\s*[个条件]")

#: 句中那个钟点（「改到十点半」）。剥关键字时要去掉 —— 时间不是标题里的词。
_CLOCK_ONLY_RE = re.compile(
    r"(?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    r"[0-9〇零一二两三四五六七八九十]{1,3}\s*(?:点|[:：])\s*"
    r"(?:[0-9〇零一二两三四五六七八九十]{1,3}|半)?\s*分?"
)

_CN_ORDINAL = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

#: 疑问标记：句子里有这些就不是「动手」，是「问」。
#: 判据取**不对称**：多认一个疑问只是少改一次（用户再说一遍就行），
#: 少认一个疑问会在用户只是想看看的时候**真的改掉一条**。
_QUESTION_WORDS = (
    "吗", "呢", "?", "？", "几件", "多少", "哪些", "什么", "怎么", "为什么",
    "是不是", "有没有", "完成了多少", "进度",
)


@dataclass(frozen=True, slots=True)
class Mutation:
    """一句「改已有的一条」落成的意图。"""

    action: str
    #: 改到哪天（只有 ``RESCHEDULE`` 有）。
    when: date | None = None
    #: 「第 2 个」里的 2；没有序号为 ``None``。
    ordinal: int | None = None
    #: 有没有用指代（它 / 这条）。
    deictic: bool = False
    #: 去掉动词与指代之后剩下的词 —— 用来在标题里找那一条。
    keywords: str = ""
    #: 原话。判「强指代」时要用原句里的那两个字（「这条」/「它」）。
    source: str = ""
    #: 在等谁（只有 ``WAIT`` 用）。抽不出来就是「对方」，不编名字。
    waiting: str = ""

    @property
    def needs_when(self) -> bool:
        return self.action == RESCHEDULE and self.when is None

    @property
    def has_strong_target(self) -> bool:
        """这句话有没有**指得出那一条**的把手（序号 / 「这条」 / 标题里的词）。

        「这个先放放」也有指代，但那可能是「这个话题先别聊」—— 弱指代要
        让位给暂缓表态闸（``is_deferred``）。判据取**保守**：含糊的那几种
        不在这里算数，宁可回一句「先不急」也不错改一条。
        """
        return (
            self.ordinal is not None
            or any(word in self.source for word in _TASK_DEICTIC)
            or bool(self.keywords)
        )


#: 剥完动词之后剩下的虚词：「把它标完成了」→ 只剩「了」不该拿去标题里搜。
_STOP_WORDS = frozenset(
    "了 的 吧 啊 哈 呢 就 先 把 给 我 你 那 这 一 下 好 啦 呗 呀 事 事务 这条 一条".split()
)

#: 中文短语开头的虚词：「把周报」→「周报」。
_LEADING_FILLER = "把将给帮请你先那这它我的了麻烦"


def _strip_words(text: str, *patterns: re.Pattern[str]) -> str:
    out = text
    for pattern in patterns:
        out = pattern.sub(" ", out)
    # 钟点不是标题里的词（V1.391）：「把跟设计对方案那件改到十点半」剥完
    # 还留着「十点半」，拿去标题里搜就永远搜不到 —— 于是一条明明点得出名
    # 的改动被答成「没找到你说的那一条」。
    out = _CLOCK_ONLY_RE.sub(" ", out)
    for word in _DEICTIC:
        out = out.replace(word, " ")
    out = _ORDINAL_RE.sub(" ", out)
    out = re.sub(r"[\s，。、！!：:]+", " ", out).strip()
    kept = [w for w in out.split(" ") if w and w not in _STOP_WORDS]
    # 中文没有空格，「把周报标完成」剥完是一个整块「把周报」。把开头的
    # 虚词再剥掉，「周报」才在标题里搜得到 —— 这一步漏了，模糊匹配就
    # 永远命中不了中文标题。
    return " ".join(w.lstrip(_LEADING_FILLER) for w in kept)


#: 「等谁」的三种说法：等 X 回…、X 那边、等 X 审批。
#: 「我等他回复」里的「他」是**代词**，指不回具体人 —— 那一格宁可写
#: 「对方」，也别在屏上写个「在等他」。前一句里通常已点了名（「张总那边」），
#: 所以先从整句里找人名，找不到才认代词。
_WAIT_WHO_AFTER_RE = re.compile(
    r"等\s*([\u4e00-\u9fff]{2,4}?)\s*(?:回复|回话|答复|消息|回信|回音|审批|批)"
)
_WAIT_WHO_TOPIC_RE = re.compile(r"([\u4e00-\u9fff]{2,4}?)(?:那边|那头)")
#: 「改成在等张总」「在等李总」——「等 X」收尾，后面没有「回复」两个字。
_WAIT_WHO_TAIL_RE = re.compile(r"等\s*([\u4e00-\u9fff]{2,4})\s*$")
#: 「张总回话了」「李总批下来了」—— 退回来的那一句里谁给的回音。
_WAIT_WHO_REPLY_RE = re.compile(
    r"([\u4e00-\u9fff]{2,4}?)(?:回话了|回信了|回复了|答复了|回了|批了|给回音了)"
)
_WAIT_PRONOUNS = frozenset({"他", "她", "他们", "对方", "人", "谁", "回复", "答复"})
#: 「等 X」收尾时容易误把动词当人名，这几个词不算。
_WAIT_NOT_A_NAME = frozenset(
    {"回复", "答复", "回话", "消息", "回信", "回音", "审批", "对方", "他", "她"}
)


def _wait_who(raw: str) -> str:
    """这句话在等谁 / 谁给的回音。抽不出具体的人就返回空串，绝不写「他」。"""
    for pattern in (
        _WAIT_WHO_AFTER_RE,
        _WAIT_WHO_TOPIC_RE,
        _WAIT_WHO_REPLY_RE,
        _WAIT_WHO_TAIL_RE,
    ):
        match = pattern.search(raw)
        if match:
            name = match.group(1).strip()
            if not name or name in _WAIT_PRONOUNS:
                continue
            # 「等他回复」会被末尾那条抓成「他回复」—— 只要尾巴是等法本身，
            # 这一格就没抽到人，继续试下一个正则（最后宁可是「对方」）。
            if any(name.endswith(tail) for tail in _WAIT_NOT_A_NAME):
                continue
            if name in _WAIT_NOT_A_NAME:
                continue
            return name
    return ""


def plan_mutation(text: str, today: date) -> Mutation | None:
    """这句话是不是「改已有的一条」？是就返回计划，不是返回 ``None``。

    **认封闭集**：只认完成 / 放下 / 改期三种。认不出就不动 —— 上层原本还有
    「问一句」或「当成新事务记」两条路，这里抢着认反而会把记事改成别的。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    # 「完成了几件?」「这周做了什么吗」是问，不是动手。
    if any(word in raw for word in _QUESTION_WORDS):
        return None

    ordinal = None
    match = _ORDINAL_RE.search(raw)
    if match:
        token = match.group(1)
        ordinal = int(token) if token.isdigit() else _CN_ORDINAL.get(token)

    deictic = any(word in raw for word in _DEICTIC)

    if _RESCHEDULE_RE.search(raw):
        from ..cli.parse import parse_date_expr

        when = parse_date_expr(raw, today)
        return Mutation(
            RESCHEDULE, when=when, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _RESCHEDULE_RE), source=raw,
        )
    if _DONE_RE.search(raw):
        return Mutation(
            DONE, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _DONE_RE), source=raw,
        )
    # 放在改期之后：「这条先放放，改到下周」这种句子，改期是更具体的那一半。
    # 「我在等张总回复」是与放下**互斥**的另一种去向（V1.381）：放下是
    # 「这件事我不做了」，等待是「这件事还要做，只是现在卡在别人手上」。
    # 两者都从「我得动」里拿走，但「等别人」那半张屏还在提醒他去跟。
    if _WAIT_RE.search(raw):
        who = _wait_who(raw)
        # 挑目标用的关键词**只放人名**（V1.381）：`_strip_words` 会把
        # 「张总那边我等他回复」剥成「张总那边 回复」，而标题里写的是
        # 「明天上午十点跟张总碰头聊合同和报价」—— 两段都不沾，于是挑不出
        # 那一条，最后落到「没找到你说的那一条」。两个字的人名就够定位了。
        keywords = who if who else _strip_words(raw, _WAIT_RE)
        return Mutation(
            WAIT,
            ordinal=ordinal,
            deictic=deictic,
            keywords=keywords,
            source=raw,
            waiting=who or "对方",
        )
    # 退回自己手上（V1.382）：必须排在完成之前 —— 「张总回话了，那件我接着跟」
    # 里一个「完成」的字都没有，可它此前被模型判成 DONE，回执写着
    # 「标完成了」。那件事一个字没办，只是球回来了。
    if _RESUME_RE.search(raw):
        who = _wait_who(raw)
        back = who if who else _strip_words(raw, _RESUME_RE)
        return Mutation(
            RESUME,
            ordinal=ordinal,
            deictic=deictic or any(w in raw for w in ("那件", "这条", "它")),
            keywords=back,
            source=raw,
            waiting=who,
        )
    if _DROP_RE.search(raw):
        return Mutation(
            DROP, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _DROP_RE), source=raw,
        )
    return None


def is_delete_request(text: str) -> bool:
    """这句话是在**删**吗？是就返回 ``True``，上层一律不动手、只解释去处。

    判据与 :func:`plan_mutation` 同一条疑问道闸：「这条什么时候删？」是问，
    不是让我删。收「删掉 / 删除 / 清空 / 移除 / 全删」这一族 ——
    它们共同的意思是「别留痕」，而 ``drop`` 是「先不做，还留着」。

    **为什么单独一个函数**：这句判断的结论不是「做哪种改动」，而是
    「这类改动不做」。混进 :func:`plan_mutation` 会让它返回一个
    「动作 = 不做」的假动作，调用方还得再分辨一次 —— 那种设计里
    总会有人顺手把它当 DROP 用掉，而它恰恰不能当 DROP 用。
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if any(word in raw for word in _QUESTION_WORDS):
        return False
    return any(word in raw for word in _DELETE_WORDS)


def delete_target_hint(text: str) -> Mutation:
    """把一句删除请求翻译成**挑目标用**的 ``Mutation``（动作恒为 ``DROP``）。

    为什么需要它：拒绝也要说清是哪一条（「「给张总回电话」我不删」比
    「我不删」有用得多），而挑目标要用到序号 / 指代 / 标题词这三把把手 ——
    那是 :func:`pick_target` 的活。**`action` 只用于挑，绝不用来执行**：
    真正的执行路径是 :func:`apply_mutation`，而删除到不了那儿。
    """
    raw = (text or "").strip()
    ordinal = None
    match = _ORDINAL_RE.search(raw)
    if match:
        token = match.group(1)
        ordinal = int(token) if token.isdigit() else _CN_ORDINAL.get(token)
    return Mutation(
        DROP,
        ordinal=ordinal,
        deictic=any(word in raw for word in _DEICTIC),
        keywords=_strip_words(raw, _DELETE_RE),
        source=raw,
    )


def pick_target(
    mutation: Mutation,
    *,
    context_ids: Sequence[str],
    open_tasks: Sequence[Any],
) -> tuple[Any | None, tuple[Any, ...]]:
    """挑出那一条。返回 ``(选中的, 候选)``；挑不唯一时 ``选中的`` 为 ``None``。

    三条路按**确定性**从高到低排，前一条给出唯一答案就不再往下走：

    1. **序号**（「第 2 个」）—— 指上一屏的第 2 条，顺序即用户看到的那一屏；
    2. **指代**（「它」）—— 指上一个回答里排第一的那条；
    3. **标题里的词**（「把周报标完成」）—— 在未结束的事务里找包含这些词的那条。
    """
    by_id = {task.id: task for task in open_tasks}
    if mutation.ordinal is not None:
        index = mutation.ordinal - 1
        if 0 <= index < len(context_ids):
            task = by_id.get(context_ids[index])
            if task is not None:
                return task, ()
        return None, tuple(by_id[i] for i in context_ids if i in by_id)
    # **名字比指代更确定**（V1.391）：一句「把跟设计对方案那件改到十点半」
    # 既点了名又带着「那件」。此前指代先走，上一屏是空的 → 明明点得出名的
    # 一件被答成「你说的是哪一条？」。名字命中了就用名字，指代只在名字
    # 落空时兜底。
    words = [w for w in mutation.keywords.split(" ") if w] if mutation.keywords else []
    hits: list[Any] = []
    if words:
        hits = [t for t in open_tasks if all(w in t.title for w in words)]
        if not hits:
            # 退一步：任一词命中。用户说得比标题简略是常态（「周报」）。
            hits = [t for t in open_tasks if any(w in t.title for w in words)]
    if len(hits) == 1:
        return hits[0], ()
    if mutation.deictic:
        # 「它」 = 上一屏第一条。**只取一条**：两条都算「它」就等于没指。
        for task_id in context_ids:
            task = by_id.get(task_id)
            if task is not None:
                return task, ()
        # 上一屏是空的（换通道、刚重启、句子本身没带屏），而**手里只有一条
        # 未结束**（V1.393）：这一条就是「那件事」，不必再问一句「是哪一件」
        # —— 用户没有第二件可指，反问只是把确定的事变成一次往返。
        # 反过来，两条以上时这一问是必要的（猜错就是把别人的事改了）。
        if len(open_tasks) == 1:
            return open_tasks[0], ()
        return None, tuple(hits) if hits else tuple(open_tasks)
    if not words:
        # 既没指代也没说是什么（光一句「完成了」）：**不猜**。用户可能是在
        # 答我上一个问题，也可能是说某件具体的事 —— 猜错就是把别人的事改了。
        return None, tuple(open_tasks)
    return None, tuple(hits)


def move_only_the_clock(tasks: Any, task: Any, at_time: Any, today: Any) -> Any:
    """只改钟点，日子原样留着（V1.391）。

    落在哪一格看这条事务**本来靠什么提醒**：一次性提醒改 ``reminder_time``，
    其它改 ``due_time``（那是「几点之前办完」，与记事时的规则一致）。
    带周期的由规则自己算，这里不动。
    """
    hour, minute = at_time
    if task.reminder_rule is not None:
        return tasks.get(task.id)
    if task.reminder_time is not None:
        return tasks.set_reminder_time(
            task.id, task.reminder_time.replace(hour=hour, minute=minute)
        )
    day = task.scheduled_for or (today if today is not None else date.today())
    base = task.due_time
    if base is None:
        base = datetime.combine(day, dtime(hour, minute))
    return tasks.set_due_time(task.id, base.replace(hour=hour, minute=minute))


def apply_mutation(
    tasks: Any,
    task: Any,
    mutation: Mutation,
    lock: Any,
    today: Any = None,
    at_time: Any = None,
) -> Any:
    """真正动那一条。**唯一的写入口**。

    * ``DONE`` → :meth:`TasksService.complete`；
    * ``DROP`` → :meth:`TasksService.drop`（放弃，撤得回来；**不删**）；
    * ``RESCHEDULE`` → :meth:`TasksService.schedule`，并把**一次性提醒**
      按同一个时刻搬到新日子（V1.353）。

    最后这一步是被实测逼出来的：一句「改到周五」之后，排期挪到了 12 月 18 日，
    提醒还留在**明天 15:00** —— 明天照样响，周五什么都不会响。用户看见的
    回执写着「改到 12 月 18 日了」，就再也不会回来核，这条事务等于废了。
    只搬**日期**、不动**时刻**：他改的是哪天办，不是几点。
    重复提醒规则（``reminder_rule``）不在这里搬，它自己算下一次。

    ``today`` 给了才顺手收拾标题（V1.354）—— 标题里那句「明天」是用户
    当初的原话，改到别处之后它就成了假话，而且紧挨着一个真的日子。
    """
    with lock:
        if mutation.action is DONE:
            rule = _rule_of(task)
            if rule is not None:
                # 带周期的一条「做完了」是**这一次**做完了（V1.363）。
                # 置成 done 会把明天、后天一起结束掉 —— 而用户说的是
                # 「今天这份看完了」，第二天早上八点还得响。
                return _advance_a_recurring(tasks, task, rule)
            return tasks.complete(task.id)
        if mutation.action is DROP:
            return tasks.drop(task.id)
        if mutation.action is WAIT:
            # 等候类必须带 waiting_on（``set_kind`` 会校验）。写成「对方」
            # 也不编名字 —— 屏上写错一个人比写「对方」更糟。
            from ..domain.enums import WaitingKind
            from ..domain.models import WaitingOn

            clock = getattr(tasks, "_clock", None)
            since = clock.now() if clock is not None else datetime.now()
            return tasks.set_kind(
                task.id,
                "wait",
                waiting_on=WaitingOn(
                    kind=WaitingKind.PERSON,
                    who_or_what=mutation.waiting or "对方",
                    since=since,
                ),
            )
        if mutation.action is RESUME:
            # 退回「我得做」。`set_kind` 里那条「BLOCKED 回 INBOX」正好
            # 是这里要的 —— 不必自己算状态。
            return tasks.set_kind(task.id, "action")
        if mutation.action is RESCHEDULE and mutation.when is None:
            # 只说了钟点、没说日子（V1.391）：「把设计那个改到十点半」。
            # 此前这种情况一律回「改到哪天？」，等于把他刚说的时间丢回给他 ——
            # 他点的是一条已经排在大后天的事，指的就是那天改到 10:30。
            if at_time is not None:
                return move_only_the_clock(tasks, task, at_time, today)
            return tasks.get(task.id)
        if mutation.action is RESCHEDULE and mutation.when is not None:
            saved = tasks.schedule(task.id, mutation.when)
            reminder = saved.reminder_time
            # ``at_time`` = 原话里**明说了钟点**的那一次改期（V1.374）：
            # 「给张总打电话聊合同改到明天四点」。此前只搬日子，「四点」被
            # 丢掉，回执还写「本来就排在明天，还是那天」—— 用户以为改好了，
            # 四点不会响。只动**一次性提醒**；带周期的由规则自己算下一次。
            if at_time is not None and saved.reminder_rule is None:
                hour, minute = at_time
                if reminder is not None:
                    return tasks.set_reminder_time(
                        task.id, reminder.replace(hour=hour, minute=minute)
                    )
                # 没有提醒那一格：钟点落到**截止**上（V1.391）。原先这一支
                # 只认提醒，于是「把设计那个改到十点半」这种（只有排期、没有
                # 提醒）句子把十点半整段丢掉了，回执还写着「还是那天」。
                base = saved.due_time or datetime.combine(
                    mutation.when, dtime(hour, minute)
                )
                return tasks.set_due_time(
                    task.id,
                    base.replace(
                        year=mutation.when.year,
                        month=mutation.when.month,
                        day=mutation.when.day,
                        hour=hour,
                        minute=minute,
                    ),
                )
            if (
                reminder is not None
                and saved.reminder_rule is None
                and reminder.date() != mutation.when
            ):
                saved = tasks.set_reminder_time(
                    task.id,
                    reminder.replace(
                        year=mutation.when.year,
                        month=mutation.when.month,
                        day=mutation.when.day,
                    ),
                )
            if today is not None:
                cleaner = stale_day_in_title(saved.title, mutation.when, today)
                if cleaner is not None:
                    saved = tasks.set_title(task.id, cleaner)
            return saved
    return task


def _rule_of(task: Any) -> Any:
    """这条事务的周期规则，没有或坏了都返回 ``None``。"""
    from .recurrence import RecurrenceError, parse_rule

    try:
        return parse_rule(task.reminder_rule)
    except RecurrenceError:
        log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
        return None


def _advance_a_recurring(tasks: Any, task: Any, rule: Any) -> Any:
    """「这次做完了」：把指针推到下一次，事务继续活着（V1.363）。

    ``reminder_time`` 一直是**下一次触发的瞬时**，所以「做完这一次」在数据
    上就是「问规则要下一个」。排期跟着挪到那天，否则一条今天是「昨天」的
    周期任务会一直挂在「逾期」里。

    指针为空（规则在但没人推过）或规则算不出来时，退回 ``complete()``：
    那时把它结束掉至少不是错的，而留着一条永远不会响的任务才是。
    """
    from .recurrence import RecurrenceError

    moment = task.reminder_time
    if moment is None:
        return tasks.complete(task.id)
    try:
        nxt = rule.next_after(moment)
    except RecurrenceError:
        log.warning("库里这条的周期规则读不出来（task=%s）", task.id)
        return tasks.complete(task.id)
    # 先记账再推进（V1.364）。顺序有意：留痕是**这一次**的证据，
    # 它必须在指针挪走之前写下原定时刻，否则下一条记录只能写「刚刚」。
    #
    # 留痕失败**不许**阻断推进 —— 账本少一行是遗憾，提醒停一天是事故
    # （与 V1.245「发卡钩子抛异常不许把消息带崩」同一条：账是账，事是事）。
    note = getattr(tasks, "note_occurrence_done", None)
    if callable(note):
        try:
            note(task.id, moment)
        except Exception:      # noqa: BLE001 —— 见上
            # 「不阻断」不等于「不留痕」（V1.394）：账本少一行要查得出来，
            # 否则「这周做了几次」少算一次而没人知道为什么。
            log.warning("这一轮做完的痕迹没记上（task=%s）", task.id, exc_info=True)
    saved = tasks.set_reminder_time(task.id, nxt)
    if saved.scheduled_for != nxt.date():
        saved = tasks.schedule(task.id, nxt.date())
    return saved


#: 标题开头的相对日子：``明天上午十点跟张总对预算`` 里那两个字。
_LEADING_DAY_RE = re.compile(r"^(今天|明天|后天|大后天|昨天|前天)")
_DAY_OFFSETS = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3, "昨天": -1, "前天": -2}


def stale_day_in_title(title: str, new_day: Any, today: Any) -> str | None:
    """标题开头那个日子说不动新日期时，返回去掉它的标题；否则 ``None``。

    只在**开头**动，且**只删日子那两个字**：``明天上午十点跟张总对预算``
    → ``上午十点跟张总对预算``，钟点与内容一个字不改。三条克制：

    * 说对了就不动（改回明天的那条，标题里写「明天」是真话）；
    * 去掉之后**没剩东西**就不动（「明天回电话」→「回电话」可以，但
      「明天」两个字自成的标题不许变成空标题）；
    * 只认开头。句子中间那句「明天」可能是别人说的期限，删了会改意思 ——
      宁可留着，也不猜。
    """
    match = _LEADING_DAY_RE.match(title)
    if match is None:
        return None
    said = today + timedelta(days=_DAY_OFFSETS[match.group(1)])
    if said == new_day:
        return None
    rest = title[match.end():].lstrip("，,、:： ")
    return rest or None
