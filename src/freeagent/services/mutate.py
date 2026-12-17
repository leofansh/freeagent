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
    "UNREMIND",
    "WAIT",
    "Mutation",
    "apply_mutation",
    "delete_target_hint",
    "is_delete_request",
    "move_only_the_clock",
    "pick_target",
    "plan_mutation",
    "refresh_deadline_in_title",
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
#: 「明天那个会先不提醒了」—— 撤提醒，**不是**放下（V1.409）。
#:
#: 这句话此前一路掉进 :data:`_DROP_RE` 的「取消」家族里：真机回执写着
#: 「先放下了：「跟张总对预算」」。事一个字没变，却被挪出了「今天要做的」——
#: 秘书**替他改了主意**。用户说的是「别叫我了」，不是「不办了」。
UNREMIND = "unremind"
#: 「报价单那事做到一半了」—— **报进展**（V1.420）。
#:
#: 不是完成、不是放下、不是改期：那几个都改的是「它在哪一列」，而报进展
#: 改的是「它走到哪儿了」。此前这句话掉进澄清（「你是想让我记下来，还是
#: 想查它现在的进展？」）—— 一句话里事和进展都有，反问等于没听见。
NOTE = "note"

#: 等候类声明（V1.381）。真机原话「张总那边我等他回复」被答成「张总那边
#: 还有 1 件」—— 那是在念清单，而老板是在**交代状态**：这件事推不动了，
#: 球在对方手里。秘书要做的就是把那一条挪进「等别人」，而不是复述它。
#: 判据收「等 + 具体的等法」和「在等」这两族；单一个「等」字太松
#: （「等一下」「等等我」都不是），所以不收。
#:
#: V1.444 补「等 <谁> 回话」这一族：原先把人名卡在「等」和「回话」之间就
#: 漏了，于是「这事先放下，等张总回话」落到下面 :data:`_DROP_RE` 的
#: 「放下」上 —— 它被判成**放弃**，库里那条真事务差点被挪出清单，而老板
#: 说的是「先放着，等他回话」。有名字的等待比光秃秃的「等回话」更常见。
_WAIT_RE = re.compile(
    r"(?:在等|我等他|我等你|等他回|等她回|等他们|等对方|等那边|等回信"
    r"|等回复|等答复|等消息|等回话|等回音|等审批"
    r"|等[\u4e00-\u9fff]{1,4}?(?:回话|回复|答复|回信|回音|消息|审批|签字|批|确认))"
)

#: 退回自己手上（V1.382）。两种说法，都要带「然后我干什么」：
#: ① 对方给了回音（回话/回信/回复/答复/回了/批了/同意了）—— 多半后面跟
#:    「接着/继续」，但也有只说「张总回话了」的；
#: ② 明说要接回来（「那件我接着跟」「这条我继续做」）。
#: 刻意**不收**「他同意了」这类光秃秃的三字话：那可能是在记一件新事。
_RESUME_RE = re.compile(
    r"(?:回话了|回信了|回复了|答复了|回了|批了|批下来了|同意了|给回音了"
    r"|回过来了)[^。！？]{0,8}(?:接着|继续|跟|办|办下去|推进|做|处理)"
    r"|(?:那件|这件|这条|这一条|上一条|它)[^。！？]{0,4}(?:接着|继续)(?:跟|办|做|推进)"
    # ③ 连指代都不带（V1.410）：「接着跟吧」「这件我接着跟」。「接着跟」
    #    三个字本身就是在续接某件已有的事，没有别的意思可用。
    r"|(?:接着|继续)(?:跟|办|做|推进)"
)

#: 「把它标完成」「这件事做完了」—— 完成态的动词都在这里。
#: 刻意**不收**「完成率」「完成了几件」这种名词/疑问用法，那由疑问道闸挡。
#:
#: 收的还有**已经办完的报账说法**（V1.436）：「预算表发出去了」「合同签了」
#: 「材料交上去了」。老板不会用「标完成」这种词，他说的是刚做完那件事。
#: 全句里一个完成态都没有就不认（V1.410 的「把报价单发给财务」正是这一族
#: 的反面：那是**交代**，不是**报账**）。
_DONE_RE = re.compile(
    r"(标完成|标记完成|标记为完成|做完了|办完了|弄完了|搞定了|完成了|已做好"
    r"|(?:发|递|送|交|报)(?:出去|过去|上去)了"
    r"|签(?:好|完|下来)了|已经办妥了|办妥了"
    r"|已经[^，。！？]{0,8}(?:发|交|送|递|报)给[^，。！？]{0,4}了)"
)

#: 撤提醒（V1.409）。必须**排在放下之前**：「取消提醒」里的「取消」会先
#: 撞上 :data:`_DROP_RE`，而放下 = 这件事我不做了。收的词都带「提醒/叫」
#: 这一半，单一个「取消」不算（「取消这个会」才可能是真取消）。
_UNREMIND_RE = re.compile(
    r"(?:先不提醒|不用提醒|别提醒|不要提醒|不提醒了|取消提醒|把提醒(?:撤|关|去)掉"
    r"|先别叫|不用叫了|先不叫了|不用叫我)"
)

#: 一批（V1.411）：「都做完了」「全部标完成」。「都」必须紧挨着动词 ——
#: 「都是我在做」不是改动。
_BULK_DONE_RE = re.compile(
    r"(?:都|全部|全都|统统|一律)(?:标完成|标了完成|做完了|办完了|弄完了|搞定了"
    r"|干完了|完成了|做完|办完)"
)

#: **明确的批量指令**（V1.411）：「都标完成」是我上一句问「是这些都算完吗」
#: 的那句回答，不再问第二遍；而「都做完了」是含糊的（可能只指今天那几件），
#: 要按上一屏判。区别就在「标」这个动作词上。
_BULK_EXPLICIT_RE = re.compile(
    r"(?:都|全部|全都|统统|一律)(?:标完成|标记完成|标为完成|标记为完成|标成完成)"
)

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

#: 一批改期（V1.418）：「今天没做完的都挪到明天」「剩下的都推到下周一」。
#: 收工语末尾会问「手上这几件要不要今晚先排一下」，而此前**没有任何一句话
#: 能回答它** —— 「都挪到明天」落到逐条改期，`pick_target` 挑一条，剩下的
#: 留在原地，而回执只报了一条，看着像全挪了。
_BULK_RESCHEDULE_RE = re.compile(
    r"(?:都|全部|全都|统统|一律)\s*(?:往后|向后)?\s*(?:挪|改|推|顺延|放|排)"
    r"|(?:没做完的|剩下的|今天没弄完的|今天没做完的|今天没办的)(?:也)?(?:都|全部)?"
    r"(?:挪|改|推|顺延|放到|排到)"
    # 「明天的事往后推一推」—— 说的是**哪一天的那批**（V1.460）。此前这条
    # 落不进来，于是「帮我把明天的事往后推一推」被当成记事/澄清。
    r"|(?P<bday>今天|明天|后天|大后天|本周末|这周末|下周[一二三四五六日天]"
    r"|本周[一二三四五六日天]|这周|本周|下周|周[一二三四五六日天])\s*的?\s*"
    r"(?:事|事情|安排|活|活儿|那些事|那些安排)(?:也|都|全部)?\s*"
    r"(?:往后|向后|整体)?\s*(?:挪|改|推|顺延|放|排)"
)

#: 一批改期说的是**哪一天**的那批（V1.460）。此前 `_move_all` 一律按
#: 「今天还没结束的」，于是「明天的事都挪到后天」答「今天没有没做完的事 ——
#: 不用挪」：它动了错的那一批，而且回执听上去像做完了。
_BULK_DAY_RE = re.compile(
    r"(?P<day>今天|明天|后天|大后天|本周末|这周末|下周[一二三四五六日天]"
    r"|本周[一二三四五六日天]|这周|本周|下周|周[一二三四五六日天])\s*的?\s*"
    r"(?:事|事情|安排|活|活儿|那些事|那些安排)"
)

#: 「整体推迟一天 / 往后挪两天」—— 没给绝对日子时按**天数**算（V1.460）。
#: 认不出天数就是 `None`，上层问一句，不替他把「推一推」当成一天。
_BULK_SHIFT_RE = re.compile(
    r"(?:往后|向后|后移|整体)?\s*(?:推|挪|延后|顺延|推迟)\s*"
    r"(?P<n>一|1|两|2|三|3|几)\s*(?:天|个工作日)"
    r"|(?:往后|向后|后移)\s*(?:推|挪)\s*(?:一推|一挪|一下)?"
)
_CN_SHIFT = {"一": 1, "1": 1, "两": 2, "2": 2, "三": 3, "3": 3, "几": 2}

#: 改期。日期由 `parse_date_expr` 抽 —— 与记事的解析**同一份**。
_RESCHEDULE_RE = re.compile(
    r"(改到|改在|推迟到|推到|挪到|延到|顺延到|改期到|放到|排到|推迟|延后"
    r"|往后推|往后挪|向后推|后移)"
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
    #: 这句是**一批**（「都做完了」「全部标完成」），不是某一条（V1.411）。
    #:
    #: 判据只是语言：句子里说的是「都/全部」。**它不决定动几条** ——
    #: 动几条要看上一屏是不是正好摆着那些件（见 ``chat.mutate``），
    #: 这里只把「这是一批」这件事带上来。
    bulk: bool = False
    #: 记进进展笔记的那句话（只有 ``NOTE`` 用，V1.420）。
    content: str = ""
    #: 一批改期动的是**哪一天**的那批（V1.460；``None`` = 今天及以前）。
    #:
    #: 「明天的事都挪到后天」与「今天没做完的都挪到明天」是两批不同的件。
    #: 此前只有后者，前者会挪错人 —— 而且挪的是别的日子，用户还以为挪对了。
    from_day: date | None = None
    #: 目标日子是**按天数推出来的**（「整体推迟一天」），不是他说的某一天（V1.460）。
    #: 回执要写明「按一天算」—— 估了不说，与猜错一样难发现。
    shifted: bool = False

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


#: 「X 做到一半了」「X 卡在法务」——**报进展**（V1.420）。
#:
#: 老板随时会顺口交代一句进展，秘书的活是**记在案**，不是反问「你是想
#: 记下来还是查进展」。真机原话「报价单那事做到一半了」此前被答成这句
#: 反问 —— 一句话里既有事也有进展，没有任何歧义。
#:
#: 认的是**整句**（``match`` 不是 ``search``）、且进展词必须是句尾：认宽了
#: 会把「把报价单做到一半发出去」这种记事抢走。问句（含「进度/多少/吗」）
#: 一律不认 —— 那是查，不是报。
_PROGRESS_TAIL_RE = re.compile(
    r"^(?P<target>.+?)\s*(?:那事|这事|这件事|那件事|那个|这个)?\s*"
    r"(?P<what>做到一半了?|做了一半了?|弄了一半了?|写了?一半了?"
    r"|推进到(?P<to1>.{1,20})|进行到(?P<to2>.{1,20})|走到(?P<to3>.{1,20})"
    r"|(?:谈|聊|议|沟通)(?:到|至)(?P<to4>.{1,12})了?"
    r"|卡在(?P<at>.{1,20})|卡住了|遇到(?:了点)?问题|有进展了?|出结果了?)$"
)

#: 「谈/聊」那一条尾巴要用的**时间词筛查**（V1.459）。真机「合同谈到第二条
#: 了」是报进展，而「明天跟张总谈到合同」是**记事** —— 同一个「谈到」，
#: 一个有日子一个是当下。带日子的一律不认进展。
_PROGRESS_TIME_WORDS = (
    "明天", "后天", "下周", "下个月", "今天", "上午", "下午", "晚上", "周", "号", "点"
)


def parse_bulk_day(text: str, today: date) -> date | None:
    """「明天的事都挪到后天」里的那个**明天**（V1.460）。没说日子返回 ``None``。"""
    from ..cli.parse import parse_date_expr

    match = _BULK_DAY_RE.search(text or "")
    if match is None:
        return None
    day = (match.group("day") or "").strip()
    if not day:
        return None
    return parse_date_expr(day, today)


def parse_bulk_shift(text: str) -> int | None:
    """「整体推迟一天 / 往后挪两天」里的天数（V1.460）。认不出返回 ``None``。

    「往后推一推」这类**没说几天**的按一天算（``_CN_SHIFT`` 之外的默认值），
    回执里要写出来「按一天算」—— 秘书可以估，但不能估了不说。
    """
    match = _BULK_SHIFT_RE.search(text or "")
    if match is None:
        return None
    token = (match.group("n") or "").strip()
    if not token:
        return 1
    return _CN_SHIFT.get(token)


def plan_progress(text: str) -> Mutation | None:
    """这句话是不是在**报某一条的进展**？是就返回 ``NOTE`` 计划。

    只认句尾那几种说法（见 ``_PROGRESS_TAIL_RE``），认不出就 ``None`` ——
    上层还有记事、查询、澄清三条路，这里多认一句就是把话改成了我的事。
    """
    raw = (text or "").strip().rstrip("。.!！…")
    if not raw:
        return None
    if any(word in raw for word in _QUESTION_WORDS):
        return None
    match = _PROGRESS_TAIL_RE.match(raw)
    if match is None:
        return None
    target = (match.group("target") or "").strip()
    what = (match.group("what") or "").strip()
    if len(target) < 2 or not what:
        return None
    detail = ""
    for key in ("to1", "to2", "to3", "to4", "at"):
        detail = (match.group(key) or "").strip()
        if detail:
            break
    if match.group("to4") and any(w in raw for w in _PROGRESS_TIME_WORDS):
        # 「明天跟张总谈到合同」是记事，不是进展（见 `_PROGRESS_TIME_WORDS`）。
        return None
    content = what if not detail else f"{what[: what.index(detail)]}{detail}"
    return Mutation(
        NOTE,
        keywords=target.lstrip(_LEADING_FILLER),
        source=raw,
        content=content.strip(),
    )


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

    if _BULK_RESCHEDULE_RE.search(raw) and _RESCHEDULE_RE.search(raw):
        # 「都挪到明天」是一批（V1.418）：与「都做完了」一样**不带目标**，
        # 动哪几条由上层按下面那两种说法决定 —— 给了日子就动那一天的那批，
        # 否则按「今天还没结束的那些」。放在逐条改期之前 ——「都挪到明天」
        # 逐条看就是「挪到明天」，只会挪一条。
        from ..cli.parse import parse_date_expr as _parse_day

        from_day = parse_bulk_day(raw, today)
        # 先把「明天的事」这半截摘掉再去抽目标日子：整句里两个日子都在，
        # `parse_date_expr` 按词表顺序取第一个，会把目标日子认成来源日子。
        rest = _BULK_DAY_RE.sub(" ", raw)
        when = _parse_day(rest, today)
        shifted = False
        if when is None:
            shift = parse_bulk_shift(raw)
            if shift and from_day is not None:
                when = from_day + timedelta(days=shift)
                shifted = True
        return Mutation(
            RESCHEDULE,
            when=when,
            ordinal=ordinal,
            deictic=deictic,
            keywords=_strip_words(raw, _BULK_RESCHEDULE_RE),
            source=raw,
            bulk=True,
            from_day=from_day,
            shifted=shifted,
        )
    if _RESCHEDULE_RE.search(raw):
        from ..cli.parse import parse_date_expr

        when = parse_date_expr(raw, today)
        return Mutation(
            RESCHEDULE, when=when, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _RESCHEDULE_RE), source=raw,
        )
    if _BULK_DONE_RE.search(raw):
        # 「都做完了」是一批（V1.411）。它**不带目标**：动几条由上层按
        # 「上一屏摆的是不是这些件」决定，这里只把「这是一批」说出来。
        # 放在逐条 DONE 之前：「都做完了」逐条看就是「做完了」，只改一条。
        return Mutation(
            DONE, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _BULK_DONE_RE), source=raw, bulk=True,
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
    # 「明天那个会先不提醒了」—— 撤提醒、事留着（V1.409）。排在放下之前：
    # 「取消提醒」的「取消」原本先撞上放下，整件事被挪走了。
    if _UNREMIND_RE.search(raw):
        return Mutation(
            UNREMIND, ordinal=ordinal, deictic=deictic,
            keywords=_strip_words(raw, _UNREMIND_RE), source=raw,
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


#: 人名后缀（V1.453）。判据刻意窄：只有**带称谓的那几个字**才算名字 ——
#: 裸两字词（「合同」「材料」）太宽，认成名字就会把别人的事改了。
_PERSON_TAIL = ("总", "董", "经理", "总监", "老师", "主任", "先生", "女士")


def _person_words(text: str) -> list[str]:
    """从一句话里取出「带称谓的人名」（V1.453）。只给 :func:`pick_target` 兜底用。"""
    found = re.findall(
        r"[\u4e00-\u9fff]{1,2}(?:" + "|".join(_PERSON_TAIL) + r")", text
    )
    # 同一个人在一句里出现两次（「张总说……张总」）只算一次，且长的排前面。
    seen: list[str] = []
    for word in sorted(set(found), key=len, reverse=True):
        if not any(word in kept for kept in seen):
            seen.append(word)
    return seen


#: 纯时间词（整词）—— 不参与「标题里找名字」（V1.483）。
_TIME_TOKEN_RE = re.compile(
    r"(?:今天|明天|后天|大后天|昨天|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]"
    r"|这周|下周|上周|本周|这星期|下星期|本月|这个月|下个月|上午|下午|晚上|中午|早上|凌晨|傍晚|今晚|今早"
    r"|[0-9一二三四五六七八九十]{1,2}\s*[点:：](?:半|一刻|三刻)?(?:之前|前|钟)?)"
)
_KW_SUFFIXES = ("的截止", "截止时间", "的期限", "的日期", "截止", "的会", "的会议")
#: 关键词开头的日子/半天（「今天的会」「明天下午的会」里的那一截）—— V1.490。
_KW_LEADING_RE = re.compile(
    r"^(?:今天|明天|后天|大后天|昨天|前天|周[一二三四五六日天]|星期[一二三四五六日天]"
    r"|礼拜[一二三四五六日天]|这周|下周|上周|本周|上午|下午|晚上|中午|早上|凌晨|傍晚)"
    r"(?:上午|下午|晚上|中午|早上|凌晨|傍晚)?的?"
)
#: 判「字面重合」时先把时间词剥掉 —— 「周五」撞「这周五前」是时间撞时间，不是名字。
_SOURCE_TIME_RE = re.compile(
    r"(?:今天|明天|后天|大后天|昨天|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]"
    r"|这周|下周|上周|本周|本月|这个月|下个月|上午|下午|晚上|中午|早上|凌晨|傍晚|改到|改在|改期到)"
)


def _norm_keyword_word(word: str) -> str:
    # 「今天的会」（V1.490）：日子那截是**哪天**，不是名字 —— 不剥就只能拿
    # 整串比标题，永远认不出「跟张总过一下合同」。
    trimmed = _KW_LEADING_RE.sub("", word, count=1)
    if trimmed:
        word = trimmed
    for suffix in _KW_SUFFIXES:
        if word.endswith(suffix) and len(word) >= len(suffix):
            word = word[: -len(suffix)]
            break
    return word


def _shared_run(a: str, b: str) -> int:
    """两个字串最长的公共连续片段长度（V1.481）。只用于「哪天哪一件」的兜底。"""
    best = 0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


#: 半天词 → (起钟点, 止钟点)，闭区间（V1.481）。「取消明天下午的会」。
_MUTATION_PART = (
    ("凌晨", 0, 6),
    ("早上", 5, 11),
    ("上午", 6, 12),
    ("中午", 11, 14),
    ("下午", 12, 18),
    ("傍晚", 17, 20),
    ("晚上", 18, 24),
)


def _day_scoped_target(
    source: str, open_tasks: Sequence[Any], today: Any
) -> Any | None:
    """句子里点名了某天（可带半天）时，在**那一天**的未结束里挑唯一一件（V1.481）。

    真机：「取消明天下午的会」→「认不出你说的是哪件」列了三件；可明天下午
    只有一件。判据层层收：先是那天 → 再是半天（靠 ``due_time or reminder_time``
    的钟点，落在区间内）→ 最后拿句子的字面去比标题（最长公共片段 ≥ 2 且唯一
    最长）。任一层剩下不是恰好一条就不挑 —— 改期/取消是动库，猜错比多问贵。
    """
    if not source or today is None:
        return None
    from ..cli.parse import parse_date_expr

    day = parse_date_expr(source, today)
    if day is None or day == today:
        return None
    # 只看「改到…」**之前**那半句（V1.490）：「把明天的会改到上午十一点」
    # 里的「上午」说的是**新钟点**，不是旧事所在的半天 —— 拿整句去滤，
    # 会把明天唯一那件 10:00 的电话当成「上午的会」改了（真探针抓到）。
    head = re.split(r"改到|改在|推到|挪到|改期到|改成|换成", source)[0] or source
    pool = [t for t in open_tasks if getattr(t, "scheduled_for", None) == day]
    part = next((p for p in _MUTATION_PART if p[0] in head), None)
    if part is not None:
        _, lo, hi = part
        pool = [
            t
            for t in pool
            if (t.due_time or t.reminder_time) is not None
            and lo <= (t.due_time or t.reminder_time).hour <= hi
        ]
        # 带了半天：那天那半天只剩一件，就是它（「取消明天下午的会」）。
        if len(pool) == 1:
            return pool[0]
    if len(pool) < 2:
        # 没带半天、那天又只有一件：**不挑**（V1.483）。「把周报的截止改到
        # 周五」那天恰有一件别的，按天挑就会把别人的事改了 —— 只在半天已
        # 收窄时才许「唯一即它」，否则要名字对得上（下面那步）。
        return None
    bare = _SOURCE_TIME_RE.sub(" ", head)
    runs = [(_shared_run(t.title, bare), t) for t in pool]
    top = max(r for r, _ in runs)
    winners = [t for r, t in runs if r == top]
    if top >= 2 and len(winners) == 1:
        return winners[0]
    return None


def pick_target(
    mutation: Mutation,
    *,
    context_ids: Sequence[str],
    open_tasks: Sequence[Any],
    today: Any = None,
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
    # 「帮我把周报的截止改到周五」（V1.483）：关键词里那个「周五」不是名字，
    # 是时间 —— 拿它去比标题会把「这周五前把…」那条改掉（改的还是别人的事）。
    # 纯时间词一律不参与挑目标；「周报的截止」去掉「的截止」再比。
    substantive = [w for w in words if not _TIME_TOKEN_RE.fullmatch(w)]
    words = [
        w
        for w in (_norm_keyword_word(w) for w in substantive)
        if len(w) >= 2
    ]  # 归一化后只剩单字（「明天的会」→「会」）不拿来比标题：太宽，
      # 「跟客户开会」会被当成「明天的会」（V1.490 真探针抓到错放）
    # 归一化之前确实点了名（「周四的会」）但归一化后一个字不剩：仍算
    # 「认不出是哪件」（走 cannot 列出候选），不能当成「什么都没说」。
    had_words = bool(substantive)
    hits: list[Any] = []
    if words:
        hits = [t for t in open_tasks if all(w in t.title for w in words)]
        if not hits:
            # 退一步：任一词命中。用户说得比标题简略是常态（「周报」）。
            hits = [t for t in open_tasks if any(w in t.title for w in words)]
        if not hits:
            # 「把合同的会改到下午两点」（V1.489）：关键词带着口语尾巴
            # 「的会 / 的事」，标题里是「跟张总过一下合同」—— 把「的」两边
            # 两字以上的片段拿出来比（「合同」），单字「会」不参与（太宽）。
            parts = [
                seg for w in words for seg in w.split("的") if len(seg) >= 2
            ]
            if parts:
                hits = [t for t in open_tasks if any(p in t.title for p in parts)]
    # **退第二步：认人**（V1.453）。真机「张总说明天来不了，改到后天」：
    # 关键词是整句「张总说明天来不了」，标题里当然没有那一串，于是答成
    # 「没找到你说的那一条」—— 而库里只有一条跟张总有关的事。
    #
    # 只在上面两轮**全空**时才认人：名字是比整句更稳的那一半，但它也比
    # 「周报」这类名词宽，能先命中名词就该让名词先说话。**必须唯一** ——
    # 同一个人名下两件事时不许猜（改期是动库，猜错比多问一句贵）。
    if not hits:
        named = _person_words(mutation.source or "")
        if named:
            picked = [t for t in open_tasks if any(w in t.title for w in named)]
            if len(picked) == 1:
                return picked[0], ()
    if len(hits) == 1:
        return hits[0], ()
    # 点了名却没命中（库里没有「周报」这条）→ 按天兜底也只在句子本身
    # 点出了那天的那一件时才行（带半天 / 名字对得上），见 `_day_scoped_target`。
    if not hits:
        scoped = _day_scoped_target(mutation.source or "", open_tasks, today)
        if scoped is not None:
            return scoped, ()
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
            # 但上一屏指着的那条**不在未结束里**（放下的、做完的）时，
            # 不许落到「唯一那条」（V1.410）：真机里「把放下的那件捡回来」
            # 被指成了屏上另一件——用户没说的那条被动了。
            if context_ids and not any(i in by_id for i in context_ids):
                return None, ()
            return open_tasks[0], ()
        return None, tuple(hits) if hits else tuple(open_tasks)
    if not words and not had_words:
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
        if mutation.action is UNREMIND:
            # 撤提醒，事不动（V1.409）。三格都要清：重复规则、一次性提醒、
            # 以及「延后十分钟」那笔 —— 少了任何一格，明天还会叫。
            if task.reminder_rule is not None:
                tasks.set_reminder_rule(task.id, None)
            if task.reminder_time is not None:
                tasks.set_reminder_time(task.id, None)
            return tasks.get(task.id)
        if mutation.action is WAIT:
            # 等候类必须带 waiting_on（``set_kind`` 会校验）。写成「对方」
            # 也不编名字 —— 屏上写错一个人比写「对方」更糟。
            from ..domain.enums import WaitingKind
            from ..domain.models import WaitingOn

            clock = getattr(tasks, "_clock", None)
            since = clock.now() if clock is not None else datetime.now()
            # 跟进时刻与记事那条路同一个默认值（V1.444）：否则「挪进等候」
            # 和「等他们回话」是同一个动作的两种结果 —— 前者永远不再回来问，
            # 而回执还写着「这条我不再催你」，听起来像放下了。
            from .capture import _default_follow_up

            return tasks.set_kind(
                task.id,
                "wait",
                waiting_on=WaitingOn(
                    kind=WaitingKind.PERSON,
                    who_or_what=mutation.waiting or "对方",
                    since=since,
                    follow_up_at=_default_follow_up(since),
                ),
            )
        if mutation.action is RESUME:
            # 退回「我得做」。`set_kind` 里那条「BLOCKED 回 INBOX」正好
            # 是这里要的 —— 不必自己算状态。
            #
            # 但**放下过**的件不行（V1.410）：``set_kind`` 只切 kind 字段、
            # 不动 state，于是「这件我接着跟」在已放下的件上**静默无效**
            # —— 回执写着「回到你手上了」，第二天它照样不在清单里。
            # 放下的要 ``reopen`` 才算真的回来。
            from ..domain.enums import TaskState

            if task.state is TaskState.DROPPED:
                return tasks.reopen(task.id)
            return tasks.set_kind(task.id, "action")
        if mutation.action is RESCHEDULE and mutation.when is None:
            # 只说了钟点、没说日子（V1.391）：「把设计那个改到十点半」。
            # 此前这种情况一律回「改到哪天？」，等于把他刚说的时间丢回给他 ——
            # 他点的是一条已经排在大后天的事，指的就是那天改到 10:30。
            if at_time is not None:
                return move_only_the_clock(tasks, task, at_time, today)
            return tasks.get(task.id)
        if mutation.action is RESCHEDULE and mutation.when is not None:
            # 「那天前得完」这种交期是**跟着排期一起来**的（V1.403：只有日子没
            # 钟点的截止词落成那天 23:59）。改期只搬排期、不搬它，就会自相矛盾：
            # 「不是周五，是下周一」之后回执写着下周一，可问「什么时候交」还
            # 答「后天截止」（真机第八批逮到）。判据收得很窄 —— **截止日正好
            # 等于旧排期日**才跟着走：那是一对，动一个必须动另一个。
            # 独立交期（「周五前交」而排在下周三）不跟着走，跟着走就是把他的
            # 截止日期擅自改了。
            paired_due = None
            if (
                task.due_time is not None
                and task.scheduled_for is not None
                and task.due_time.date() == task.scheduled_for
            ):
                paired_due = task.due_time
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
            if paired_due is not None:
                saved = tasks.set_due_time(
                    task.id,
                    paired_due.replace(
                        year=mutation.when.year,
                        month=mutation.when.month,
                        day=mutation.when.day,
                    ),
                )
            if paired_due is not None and today is not None:
                # 标题里那句「周五前」也是这对数的一半（V1.408）：改了日子
                # 不改它，同一条事务就有两种交期，而用户听到的往往是标题那句。
                refreshed = refresh_deadline_in_title(
                    saved.title, mutation.when, today
                )
                if refreshed is not None and refreshed != saved.title:
                    saved = tasks.set_title(task.id, refreshed)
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


#: 「日子词 + 前/之前」——标题里那种**截止**说法（「周五前」「下周一之前」）。
#: 长词排在前面：先撞「周一」会把「下周一前」拆成「下周一」+ 残留。
_DEADLINE_IN_TITLE_RE = re.compile(
    r"(大后天|后天|明天|今天|下周[一二三四五六日天]|本周[一二三四五六日天]"
    r"|这周|下周|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天])"
    r"(前|之前)"
)


def refresh_deadline_in_title(title: str, new_day: Any, today: Any) -> str | None:
    """标题里那句「周五前」变成了假话时，换成**新日子**的同一句话（V1.408）。

    只在调用方**已经确认**「这条的截止日就是排期日」时调用（`apply_mutation`
    里 `paired_due` 那条路）：那说明标题里这个截止说法当初就是从排期来的，
    改期之后它必须跟着走，否则同一条事务自相矛盾 —— 回执写「改到下周一」，
    标题还写着「周五前必须给到」，用户问「什么时候交」听到的是**旧的**那一句。

    三条克制：只换**第一个**截止短语（再往后可能是别的意思）；换不出来
    （说不清新日子）就不动；换完与原样相同也不动。
    """
    if today is None:
        return None
    found = _DEADLINE_IN_TITLE_RE.search(title or "")
    if found is None:
        return None
    from .receipt import speak_day

    when = speak_day(new_day, today)
    if not when:
        return None
    return title[: found.start()] + when + found.group(2) + title[found.end():]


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
