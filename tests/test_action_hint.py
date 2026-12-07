"""自然语言 → 状态动作的识别（V1.209）。

## 这一层最要紧的是「认不出」时的行为

用户说「周报做完了」，不该被逼着去记 ``/done <id>``；但把这句话当成
「新建一条事务」，库里就会多出一条叫「周报做完了」的待办，而用户以为它被
标成完成了 —— **静默的错**。

所以判据都往「保守」那边倒：

- 祈使句（帮我 / 请）、问句（吗 / ？）、命令（``/`` 开头）、超长散文一律不接；
- 找事务靠**标题与整句的最长公共连续片段**，且要求**唯一最大** —— 两条一样像
  就不发卡（发哪条都是猜，而猜错会改错数据）；
- 认出来也**不直接执行**：发一张确认卡，人点了才生效。
"""

from __future__ import annotations

import pytest

from freeagent.app import build_app
from freeagent.feishu import bridge as B
from freeagent.feishu.config import ENV_ALLOWED, ENV_APP_ID, ENV_APP_SECRET, load_config
from freeagent.feishu.events import IncomingMessage
from freeagent.feishu.sender import task_action_card
from freeagent.services.channel import ChannelService

CHAT = "oc_chat"
WHO = "ou_owner"


def _cfg():
    return load_config({
        ENV_APP_ID: "cli_x",
        ENV_APP_SECRET: "secret",
        ENV_ALLOWED: WHO,
    })


class _Sender:
    def __init__(self) -> None:
        self.texts: list[tuple[str, str]] = []

    def send_text(self, chat_id: str, text: str) -> None:
        self.texts.append((chat_id, text))


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    app = build_app(tmp_path / "a.db")
    role = app.roles.create("工作")
    task = app.tasks.create("下周二要交的销售周报初稿", [role.id])
    channel = ChannelService(app, allowed_senders=frozenset({WHO}))
    sender = _Sender()
    monkeypatch.setattr(B, "_card_conn", app.conn, raising=False)
    sent: list[dict] = []

    def fake_card(sender_, **kw):
        sent.append(kw)
        return "om_fake"

    monkeypatch.setattr(B, "send_task_action_card", fake_card)
    yield app, channel, sender, sent, task
    app.close()


# --------------------------------------------------------------------------- #
# 纯函数：认得出什么、认不出什么
# --------------------------------------------------------------------------- #
class TestActionHint:
    @pytest.mark.parametrize("text,cmd", [
        ("周报做完了", "/done"),
        ("那个报价弄完了", "/done"),
        ("门锁搞定了", "/done"),
        ("开始弄周报了", "/start"),
        ("这个先放一放", "/pause"),
    ])
    def test_statement_is_recognized(self, text, cmd):
        hit = B.action_hint(text)
        assert hit is not None, f"陈述句没被认出来：{text}"
        assert hit[0] == cmd

    @pytest.mark.parametrize("text", [
        "帮我把它弄完",          # 请求，不是报告
        "请把周报做完了发我",     # 祈使 + 请求
        "周报做完了吗",          # 提问
        "怎么把它搞定",          # 提问
        "/done 312af536",       # 命令
        "提醒我周报做完了要说",   # 转述给自己的提醒
        "",                     # 空
    ])
    def test_request_question_and_command_are_refused(self, text):
        assert B.action_hint(text) is None, f"不该接的一句被接了：{text}"

    def test_overlong_text_is_refused(self):
        """超长散文不接 —— 那种句子该走正常理解，不是动作识别。"""
        text = (
            "今天上午跟客户对了一下版本，下午又改了两版，晚上加班把最后那份"
            "周报做完了，但还是有点不放心，明天想再找老张看一眼"
        )
        assert len(text) > B.ACTION_HINT_MAX_CHARS
        assert B.action_hint(text) is None


class TestLongestCommonRun:
    def test_common_run(self):
        assert B._longest_common_run("销售周报初稿", "周报做完了") == 2
        assert B._longest_common_run("门锁维修", "门锁搞定了") == 2
        assert B._longest_common_run("完全不相干", "周报做完了") == 1

    def test_empty(self):
        assert B._longest_common_run("", "周报") == 0
        assert B._longest_common_run("周报", "") == 0


class TestMatchOpenTask:
    def test_single_match(self, wired):
        _, _, _, _, task = wired
        hit = B.match_open_task("周报做完了")
        assert hit is not None, "唯一像的那条没被找出来"
        assert hit[0] == task.id
        assert hit[1] == "下周二要交的销售周报初稿"

    def test_tie_is_refused(self, tmp_path, monkeypatch):
        """两条一样像 → 不发。分不出胜负时发哪条都是猜。"""
        app = build_app(tmp_path / "b.db")
        role = app.roles.create("工作")
        app.tasks.create("销售周报初稿", [role.id])
        app.tasks.create("技术周报初稿", [role.id])
        monkeypatch.setattr(B, "_card_conn", app.conn, raising=False)
        try:
            assert B.match_open_task("周报做完了") is None
        finally:
            app.close()

    def test_no_match(self, wired):
        assert B.match_open_task("今天天气不错") is None


# --------------------------------------------------------------------------- #
# 桥接：认出来只发卡，一个字都不改
# --------------------------------------------------------------------------- #
class TestRouteActionHint:
    def test_sends_card_and_changes_nothing(self, wired):
        app, channel, sender, sent, task = wired
        bridge = B.FeishuBridge(channel, sender, _cfg(), bot_open_id="ou_bot")
        try:
            bridge._process(IncomingMessage(
                event_id="ev-1", chat_id=CHAT, sender_open_id=WHO,
                text="周报做完了", is_group=False, mentioned=True,
            ))
        finally:
            bridge.stop()

        assert sent, "认出来了却没发确认卡"
        card = sent[0]
        assert card["task_id"] == task.id, "卡指向了别的事务"
        assert "你说的是这条吗" in card["prompt"], "卡上没说清楚为什么冒出来"
        assert not sender.texts, "发了卡还塞正文 —— 双份说明"
        assert app.tasks.get(task.id).state == task.state, (
            "不点按钮就把状态改了 —— 这一层只许摆按钮"
        )

    def test_unrecognized_text_passes_through(self, wired):
        """不认的那句要**原样**交给正常流程（会走建事务），不许吞掉。"""
        app, channel, sender, sent, task = wired
        bridge = B.FeishuBridge(channel, sender, _cfg(), bot_open_id="ou_bot")
        try:
            bridge._process(IncomingMessage(
                event_id="ev-2", chat_id=CHAT, sender_open_id=WHO,
                text="下周三要交的报价单", is_group=False, mentioned=True,
            ))
        finally:
            bridge.stop()

        assert not sent, "不认的一句也发了动作卡"
        assert sender.texts, "不认的一句被吞掉了 —— 应该照常建事务并回话"

    def test_stranger_gets_nothing(self, wired):
        """白名单外的人说同一句话：不许替他弹卡。"""
        app, channel, sender, sent, task = wired
        bridge = B.FeishuBridge(channel, sender, _cfg(), bot_open_id="ou_bot")
        try:
            bridge._process(IncomingMessage(
                event_id="ev-3", chat_id=CHAT, sender_open_id="ou_stranger",
                text="周报做完了", is_group=False, mentioned=True,
            ))
        finally:
            bridge.stop()

        assert not sent, "白名单外的人触发了动作卡"
        # 白名单外仍会走 channel.handle 的标准拒绝路径（回一句「没有权限」）——
        # 那是既有行为，这里只钉「不许替他弹卡」，不重复钉拒绝文案。


# --------------------------------------------------------------------------- #
# 分不出胜负 / 不知道是哪条 → 发「哪一条？」选择卡
# --------------------------------------------------------------------------- #
class TestPickCard:
    def _bridge(self, app, monkeypatch):
        channel = ChannelService(app, allowed_senders=frozenset({WHO}))
        sender = _Sender()
        monkeypatch.setattr(B, "_card_conn", app.conn, raising=False)
        return channel, sender

    def test_tie_sends_pick_card(self, tmp_path, monkeypatch):
        """两条一样像 → 发**选择卡**，一条动作卡都不许直接发。

        这是「把命令改成选择」那一半：用户说了动作、没说对象，该点不该猜。
        """
        app = build_app(tmp_path / "c.db")
        role = app.roles.create("工作")
        first = app.tasks.create("销售周报初稿", [role.id])
        second = app.tasks.create("技术周报初稿", [role.id])
        channel, sender = self._bridge(app, monkeypatch)
        picked: list[dict] = []
        cards: list[dict] = []

        def fake_menu(_sender, **kw):
            picked.append(kw)
            return "om_pick"

        def fake_card(_sender, **kw):
            cards.append(kw)
            return "om_card"

        monkeypatch.setattr(B, "send_menu_card", fake_menu)
        monkeypatch.setattr(B, "send_task_action_card", fake_card)
        bridge = B.FeishuBridge(channel, sender, _cfg(), bot_open_id="ou_bot")
        try:
            bridge._process(IncomingMessage(
                event_id="ev-9", chat_id=CHAT, sender_open_id=WHO,
                text="周报做完了", is_group=False, mentioned=True,
            ))
        finally:
            bridge.stop()

        assert not cards, "分不出胜负却直接发了动作卡 —— 那是猜了一条"
        assert picked, "分不出胜负时该把候选摆出来"
        choices = {choice for _label, choice in picked[0]["items"]}
        assert choices == {f"task:{first.id}", f"task:{second.id}"}
        assert not sender.texts, "发了选择卡还塞正文"
        app.close()

    def test_pick_then_action_card(self, wired, monkeypatch):
        """点「哪一条」→ 只出那张的动作卡，**状态一个都不改**。"""
        app, channel, sender, sent, task = wired
        monkeypatch.setattr(B, "_card_sender", sender, raising=False)
        monkeypatch.setattr(B, "_card_channel", channel, raising=False)
        out = B._run_menu({"choice": f"task:{task.id}", "chat": CHAT}, who=WHO)
        assert out["toast"]["type"] == "success"
        assert sent and sent[0]["task_id"] == task.id, "点完没出那条的动作卡"
        assert app.tasks.get(task.id).state == task.state, (
            "点了「哪一条」就改了状态 —— 第一下只回答对象，不回答做什么"
        )


# --------------------------------------------------------------------------- #
# 一句话 → 卡 → 点按钮：**一整条链**，不是三段各自为政
# --------------------------------------------------------------------------- #
class TestSayThenClick:
    """把「说一句话 → 出确认卡 → 点卡上的按钮 → 状态真的改了」钉成一条用例。

    ## 为什么这条必须存在（V1.214）

    前面几组各钉一段：识别钉「认不认得出」、`_route_action_hint` 钉「卡发没发」、
    `_run_card_command` 钉「白名单与回话」。但**它们之间的接缝没人管** ——
    卡上的 ``value`` 是发卡那边写的，点击是收卡那边读的，两边一旦对不上
    （改字段名、改 ``cmd`` 的写法、改 ``chat`` 的来源），每一段自己的测试
    都还是绿的，而人手指点下去什么也不会发生。

    这正是 V1.213 那两行日志要回答的症状。日志能事后查出「哪一段断了」，
    这条用例则让**断在发卡与收卡之间**这件事在提交前就红。

    ## 为什么不手写点击载荷

    载荷**从卡里读**（``elements`` 里那个「做完啦」按钮的 ``value``），
    而不是在测试里另抄一份 ``{"action": ..., "cmd": "/done", ...}`` ——
    抄一份就等于允许两边漂移，而这条用例存在的全部意义就是不许漂移。
    """

    def test_say_card_click_reaches_done(self, tmp_path, monkeypatch):
        app = build_app(tmp_path / "chain.db")
        role = app.roles.create("工作")
        task = app.tasks.create("销售周报初稿", [role.id])
        channel = ChannelService(app, allowed_senders=frozenset({WHO}))
        sender = _Sender()
        cards: list[dict] = []

        def fake_send(_sender, **kw):
            # 用**真的**发卡函数造卡：只有真卡里的 value 才值得拿来点。
            card = task_action_card(
                kw["title"], kw["task_id"],
                chat_id=kw["chat_id"], state=kw["state"], prompt=kw["prompt"],
            )
            cards.append(card)
            return "om_chain"

        monkeypatch.setattr(B, "_card_conn", app.conn, raising=False)
        monkeypatch.setattr(B, "_card_sender", sender, raising=False)
        monkeypatch.setattr(B, "_card_channel", channel, raising=False)
        monkeypatch.setattr(B, "send_task_action_card", fake_send)

        bridge = B.FeishuBridge(channel, sender, _cfg(), bot_open_id="ou_bot")
        try:
            bridge._process(IncomingMessage(
                event_id="ev-chain-1", chat_id=CHAT, sender_open_id=WHO,
                text="周报做完了", is_group=False, mentioned=True,
            ))
        finally:
            bridge.stop()

        assert cards, "说了「做完了」却没发确认卡"
        assert app.tasks.get(task.id).state == task.state, "还没点就改了状态"

        value = _button_value(cards[0], "/done")
        assert value["id"] == task.id, "按钮上带的事务不是那条"

        out = B._card_action({
            "header": {"event_id": "ev-chain-click"},
            "event": {
                "action": {"value": value, "tag": "button"},
                "operator": {"open_id": WHO},
                "context": {"open_chat_id": CHAT},
            },
        })

        assert out["toast"]["type"] == "success", f"点了没成：{out}"
        assert app.tasks.get(task.id).state.value == "done", (
            "卡上点了「做完啦」，库里状态没变 —— 发卡与收卡之间断了"
        )
        assert sender.texts, "点了没回一句人话（窗口里看不出发生过什么）"
        app.close()


def _button_value(card: dict, cmd: str) -> dict:
    """从**真卡**里取某个命令按钮的 value。

    取不到就直接抛 —— 按钮没了、``value`` 改名了、命令串换了，这条用例
    都该红，而「返回 None 然后跳过断言」正是让这种事悄悄溜过去的写法。
    """
    for element in card["elements"]:
        for action in element.get("actions", []):
            if action.get("value", {}).get("cmd") == cmd:
                return action["value"]
    raise AssertionError(f"卡上没有 {cmd} 这个按钮：{card}")
