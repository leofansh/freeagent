"""意图路由黄金语料 —— 测试与探针**同源**，不复制第二份。

理由见 ``tools/probe_intent_routing.py``：语料一旦在测试和探针各抄一份，
两边必然漂移，而漂移的表现是「探针量出的优势，在测试里对不上」。

每条样本标注期望的 :class:`IntentKind`。刻意包含应当失败的样本：全是能过
的样本等于没测。
"""

from __future__ import annotations

from freeagent.services.llm.provider import IntentKind


class IntentCase:
    __slots__ = ("text", "expect", "why")

    def __init__(self, text: str, expect: IntentKind, why: str = "") -> None:
        self.text = text
        self.expect = expect
        self.why = why

    def __repr__(self) -> str:
        return f"IntentCase({self.text!r}, {self.expect.value})"


GOLDEN: tuple[IntentCase, ...] = (
    # -- 招呼：不是一件事，绝不落库 ------------------------------------
    IntentCase("早上好", IntentKind.GREETING, "时间型招呼，截图事故原句"),
    IntentCase("下午好", IntentKind.GREETING),
    IntentCase("晚上好", IntentKind.GREETING),
    IntentCase("你好", IntentKind.GREETING),
    IntentCase("在吗", IntentKind.GREETING),
    IntentCase("哈喽", IntentKind.GREETING),
    IntentCase("嗨", IntentKind.GREETING),
    IntentCase("hello", IntentKind.GREETING),
    IntentCase("早安", IntentKind.GREETING),
    IntentCase("您好", IntentKind.GREETING),
    IntentCase("大家好", IntentKind.GREETING),
    IntentCase("早上好呀", IntentKind.GREETING),

    # -- 提问：读数据，不落库 ------------------------------------------
    IntentCase("今天该做什么", IntentKind.QUESTION),
    IntentCase("我在等什么", IntentKind.QUESTION),
    IntentCase("周报进展怎么样", IntentKind.QUESTION),
    IntentCase("有什么提醒", IntentKind.QUESTION),
    IntentCase("项目进展到哪一步了", IntentKind.QUESTION),
    IntentCase("什么事还没做完", IntentKind.QUESTION),
    IntentCase("为什么上周没发出去", IntentKind.QUESTION),
    IntentCase("今天有哪些安排", IntentKind.QUESTION),
    IntentCase("最近忙什么", IntentKind.QUESTION),
    IntentCase("这个项目到哪一步了", IntentKind.QUESTION),
    IntentCase("我手上的事进展如何", IntentKind.QUESTION),
    IntentCase("这周有哪些事", IntentKind.QUESTION),
    IntentCase("明天排了什么", IntentKind.QUESTION),
    IntentCase("卡住的事有哪些", IntentKind.QUESTION),
    IntentCase("上周做完了什么", IntentKind.QUESTION),
    IntentCase("这件事到哪步了", IntentKind.QUESTION),
    IntentCase("有没有逾期的事", IntentKind.QUESTION),
    IntentCase("今天几点要做什么", IntentKind.QUESTION),
    IntentCase("我欠谁的", IntentKind.QUESTION),
    IntentCase("哪些事还没结束", IntentKind.QUESTION),
    IntentCase("今天谁有空", IntentKind.QUESTION),
    IntentCase("还有什么没做完的", IntentKind.QUESTION),
    IntentCase("这个项目现在什么情况", IntentKind.QUESTION),
    IntentCase("你觉得这个方案靠谱吗", IntentKind.QUESTION, "句尾「吗」无问号，真机误记成等候事务"),
    IntentCase("这个方案靠谱吗", IntentKind.QUESTION),
    IntentCase("这样安排行吗", IntentKind.QUESTION),

    # -- 记一件新事 ----------------------------------------------------
    IntentCase("下周二要交的销售周报初稿", IntentKind.RECORD),
    IntentCase("别忘了提醒我下午三点修窗户螺丝", IntentKind.RECORD),
    IntentCase("整理一版客户名单", IntentKind.RECORD),
    IntentCase("明天下午三点提醒我回客户电话", IntentKind.RECORD),
    IntentCase("下周一对齐季度报价单", IntentKind.RECORD),
    IntentCase("记得提交报销单", IntentKind.RECORD),
    IntentCase("周五前把报价单发出去", IntentKind.RECORD),
    IntentCase("下周三约张总碰个面", IntentKind.RECORD),
    IntentCase("记一下明天要交的合同", IntentKind.RECORD),
    IntentCase("周四前把合同签完", IntentKind.RECORD),
    IntentCase("约后天下午看场地", IntentKind.RECORD),
    IntentCase("记一下下周一交方案", IntentKind.RECORD),
    IntentCase("别忘了带样品", IntentKind.RECORD),
    IntentCase("周末前回邮件", IntentKind.RECORD),
    IntentCase("更新一下客户资料", IntentKind.RECORD),
    IntentCase("月底前对一遍账", IntentKind.RECORD),
    IntentCase("下周五参加培训", IntentKind.RECORD),
    IntentCase("跟进一下供应商报价", IntentKind.RECORD),
    IntentCase("把会议室订上", IntentKind.RECORD),
    IntentCase("顺便记一下，周五约客户吃饭", IntentKind.RECORD),
    IntentCase("下周三之前把发票寄出去", IntentKind.RECORD),
    IntentCase("别忘了，每周一交周报", IntentKind.RECORD),
    IntentCase("订一张下周二去上海的票", IntentKind.RECORD),

    # -- 改已有事务（目前不支持，如实拒绝）-----------------------------
    IntentCase("把周报改到下周三", IntentKind.UPDATE),
    IntentCase("这条删了", IntentKind.UPDATE),
    IntentCase("把它标完成", IntentKind.UPDATE),
    IntentCase("把这条标完成", IntentKind.UPDATE),
    IntentCase("第二条换个时间", IntentKind.UPDATE),
    IntentCase("这条取消掉", IntentKind.UPDATE),
    IntentCase("把这条往后推一天", IntentKind.UPDATE),
    IntentCase("删掉第二条", IntentKind.UPDATE),
    IntentCase("把第二条改到周四", IntentKind.UPDATE),
    IntentCase("这条再往后推两天", IntentKind.UPDATE),
    IntentCase("把它取消", IntentKind.UPDATE),
    IntentCase("这条标完成了", IntentKind.UPDATE),
    IntentCase("删掉那条提醒", IntentKind.UPDATE),
    IntentCase("换成明天上午", IntentKind.UPDATE),
    IntentCase("把这条的时间改到明天", IntentKind.UPDATE),
    IntentCase("删掉那条提醒我交报表的", IntentKind.UPDATE),
    IntentCase("把这条改成明天提醒", IntentKind.UPDATE),

    # -- 委派改代码 ----------------------------------------------------
    IntentCase("帮我改 OpenMOS 的登录", IntentKind.DELEGATION),
    IntentCase("把 greet 函数改成返回你好", IntentKind.DELEGATION),
    IntentCase("帮我把登录页报错修一下", IntentKind.DELEGATION),
    IntentCase("给导出脚本补上注释", IntentKind.DELEGATION),
    IntentCase("把首页那个按钮调一下", IntentKind.DELEGATION),
    IntentCase("帮我给接口加个参数", IntentKind.DELEGATION),
    IntentCase("把部署脚本里的路径改掉", IntentKind.DELEGATION),
    IntentCase("重构一下这个查询", IntentKind.DELEGATION),
    IntentCase("帮我在 README 补一段说明", IntentKind.DELEGATION),
    IntentCase("把测试用例补上", IntentKind.DELEGATION),

    # -- 拿不准：回落规则基线 / 澄清，不硬落库 -------------------------
    IntentCase("接下来该关注什么", IntentKind.UNKNOWN),
    IntentCase("这个稍后再说", IntentKind.UNKNOWN),
    IntentCase("你觉得呢", IntentKind.UNKNOWN),
    IntentCase("这事回头再说", IntentKind.UNKNOWN),
    IntentCase("我先想想", IntentKind.UNKNOWN),
    IntentCase("再说吧", IntentKind.UNKNOWN),
    IntentCase("看情况", IntentKind.UNKNOWN),
    IntentCase("我还没定", IntentKind.UNKNOWN),
    IntentCase("这个先放着", IntentKind.UNKNOWN),
    IntentCase("回头问下他再说", IntentKind.UNKNOWN),
    IntentCase("你觉得哪个好", IntentKind.UNKNOWN),
)
