"""飞书「一句话起手」的守卫（V1.231）。

两段：

1. :mod:`feishu.intake` 的会话状态 —— arm / advance / claim / discard 的形状
   与「按人隔离、取即删」的不变量。
2. :meth:`FeishuBridge._route_intake` 的端到端判定 —— **复用**
   ``services.delegate_intake.plan`` 真逻辑，只把模型换成假模型，验证：
   首句缺字段→追问、追问按规则消费（不重复调模型）、认全→发确认卡、
   非委派→放行且不卡死。
"""

from __future__ import annotations

import json

import pytest

from freeagent.feishu import intake as st
from freeagent.feishu import bridge as B
from freeagent.feishu.events import IncomingMessage
from freeagent.services.capability import CapabilityView
from freeagent.services.llm.provider import DelegationIntent


@pytest.fixture(autouse=True)
def _clear():
    st._SESSIONS.clear()
    B.brief_pending._PENDING.clear()
    yield
    st._SESSIONS.clear()
    B.brief_pending._PENDING.clear()


# ── 1. 会话状态机 ────────────────────────────────────────────────────── #

def test_arm_requires_open_id():
    with pytest.raises(ValueError):
        st.arm("", chat_id="oc")


def test_arm_overwrite_starts_fresh():
    st.arm("ou", chat_id="oc1")
    st.advance("ou", carry={"need": "brief", "project": "P", "brief": ""})
    st.arm("ou", chat_id="oc2")
    assert st.peek("ou").carry == {}
    assert st.peek("ou").chat_id == "oc2"


def test_advance_without_session_returns_none():
    assert st.advance("nobody", carry={"need": "brief"}) is None


def test_claim_is_single_consumption():
    st.arm("ou", chat_id="oc")
    assert st.claim("ou") is not None
    assert st.claim("ou") is None
    assert st.peek("ou") is None


def test_discard_reports_whether_there_was_anything():
    assert st.discard("nobody") is False
    st.arm("ou", chat_id="oc")
    assert st.discard("ou") is True


def test_sessions_are_isolated_per_person():
    st.arm("ou_a", chat_id="oc1")
    st.arm("ou_b", chat_id="oc2")
    assert st.peek("ou_a").chat_id == "oc1"
    assert st.peek("ou_b").chat_id == "oc2"


# ── 2. 路由判定（真 delegate_intake + 假模型） ──────────────────────── #

class _LLM:
    def __init__(self, intent=None, *, error=None):
        self.intent = intent
        self.error = error
        self.calls = 0

    def parse_delegation(self, text, known_projects):
        self.calls += 1
        if self.error:
            raise self.error("boom")
        return self.intent


class _Sender:
    def __init__(self):
        self.texts = []
        self.cards = []

    def send_text(self, chat_id, text, **kw):
        self.texts.append((chat_id, text))

    def _receive_id_type(self, open_id):
        return "open_id"

    class config:
        base_url = "https://open.feishu.cn"

    timeout = 5
    token = staticmethod(lambda: "t")

    def _transport(self, url, payload, headers, timeout):
        self.cards.append(json.loads(payload["content"]))
        return b'{"code":0,"data":{"message_id":"om_test"}}'


class _Allowed:
    def is_allowed(self, ids):
        return True

    def allowlist_mismatch(self, ids):
        return "ok"


class _Denied:
    def is_allowed(self, ids):
        return False

    def allowlist_mismatch(self, ids):
        return "denied"


class _Dedup:
    def __init__(self):
        self.seen = set()

    def is_duplicate(self, key):
        if key in self.seen:
            return True
        self.seen.add(key)
        return False


class _Roles:
    def list_roles(self):
        return [type("R", (), {"name": "默认脉络"})()]


class _Chat:
    def __init__(self, view):
        self.capabilities = view


class _App:
    def __init__(self, view, llm):
        self.chat = _Chat(view)
        self.llm = llm
        self.roles = _Roles()
        self.lock = __import__("threading").Lock()


class _Channel:
    def __init__(self, view, llm):
        self.app = _App(view, llm)
        self.allowed = _Allowed()
        self.dedup = _Dedup()

    def is_allowed(self, ids):
        return self.allowed.is_allowed(ids)

    def allowlist_mismatch(self, ids):
        return self.allowed.allowlist_mismatch(ids)


def _bridge(view, llm, sender):
    cfg = B.FeishuConfig(
        app_id="cli_test",
        app_secret=__import__("freeagent.secrets", fromlist=["as_secret"]).as_secret("t"),
        allowed_users=frozenset({"ou"}),
        domain="feishu", reminder_poll=60.0,
    )
    return B.FeishuBridge(_Channel(view, llm), sender, cfg, bot_open_id="ou_bot")


def _view():
    return CapabilityView(
        projects=("D:/alpha", "D:/beta"),
        project_names=("Alpha", "Beta"),
    )


def _msg(text, event_id="ev1", sender="ou"):
    return IncomingMessage(
        event_id=event_id, chat_id="oc", sender_open_id=sender, text=text,
        is_group=False, mentioned=True,
    )


def test_first_turn_missing_brief_prompts_without_confirm():
    st.arm("ou", chat_id="oc")
    llm = _LLM(DelegationIntent("Alpha", "", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("改一下 Alpha 项目"))

    assert "Alpha" in reply                 # 追问里带了已认出的项目
    assert llm.calls == 1                   # 首句只调一次模型
    assert st.peek("ou").carry == {"need": "brief", "project": "Alpha", "brief": ""}
    assert sender.cards == []               # 没认全，绝不发确认卡


def test_followup_answer_is_consumed_by_rules_not_model():
    st.arm("ou", chat_id="oc")
    st.advance("ou", carry={"need": "brief", "project": "Alpha", "brief": ""})
    llm = _LLM(DelegationIntent("Alpha", "把按钮改成蓝色", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("把按钮改成蓝色"))

    assert reply == ""                      # 认全了，回话走确认卡（文本为空）
    assert llm.calls == 0                   # 追问的回答不调模型 —— 这是硬约束
    assert len(sender.cards) == 1           # 发了一张确认卡
    card = sender.cards[0]
    assert "把按钮改成蓝色" in json.dumps(card, ensure_ascii=False)
    assert st.is_done(st.peek("ou"))        # 标记完成，等确认；不清态（挡重投）


def test_non_delegation_is_released_without_sticking():
    st.arm("ou", chat_id="oc")
    llm = _LLM(DelegationIntent("", "", False))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("今天天气不错"))

    assert reply and "不像" in reply        # 如实说不是委派
    assert st.peek("ou") is None            # 清态，不让用户陷在追问里
    assert sender.cards == []


def test_lazy_arm_delegation_starts_without_button():
    """没点按钮、直接打一句委派 → 当场懒 arm，认全就发确认卡（V1.255）。"""
    llm = _LLM(DelegationIntent("Alpha", "把按钮改成蓝色", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("让它改 Alpha 把按钮改成蓝色"))

    assert reply == ""                      # 认全了，回话走确认卡
    assert llm.calls == 1                   # 首句调一次模型
    assert len(sender.cards) == 1
    assert st.is_done(st.peek("ou"))


def test_lazy_arm_partial_delegation_prompts():
    """没点按钮、首句缺简报 → 懒 arm 后按既有追问链路回问。"""
    llm = _LLM(DelegationIntent("Alpha", "", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("改一下 Alpha 项目"))

    assert "Alpha" in reply
    assert llm.calls == 1
    assert st.peek("ou").carry == {"need": "brief", "project": "Alpha", "brief": ""}
    assert sender.cards == []


def test_lazy_arm_non_delegation_released_without_session():
    """不像委派：不留会话、不卡住，放行给正常理解。"""
    llm = _LLM(DelegationIntent("", "", False))
    b = _bridge(_view(), llm, _Sender())

    assert b._route_intake(_msg("今天天气不错")) is None
    assert llm.calls == 1                   # 首句仍试了一次识别，判不像即放行
    assert st.peek("ou") is None


def test_lazy_arm_stranger_is_released_to_standard_rejection():
    """白名单外首句：不在懒 arm 里静默，交回 handle 回「没有权限」（V1.256 修）。

    回归钉住：懒 arm 曾在白名单外 ``return ""``，把陌生人首句吞成无回执，
    连标准拒绝都收不到。这里必须 ``None`` 交回，且不花模型请求、不留会话。
    """
    llm = _LLM(DelegationIntent("Alpha", "把按钮改成蓝色", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)
    b.channel.allowed = _Denied()

    reply = b._route_intake(
        _msg("让它改 Alpha 把按钮改成蓝色", sender="ou_stranger"),
    )

    assert reply is None                    # 交回 channel.handle 走标准拒绝
    assert llm.calls == 0                   # 白名单外不调模型
    assert sender.cards == []
    assert st.peek("ou_stranger") is None


def test_command_clears_intake_session():
    st.arm("ou", chat_id="oc")
    b = _bridge(_view(), _LLM(), _Sender())

    assert b._route_intake(_msg("/today")) is None
    assert st.peek("ou") is None            # 用户改主意打命令，会话作废


def test_unmatched_project_keeps_asking():
    st.arm("ou", chat_id="oc")
    st.advance("ou", carry={"need": "project", "project": "", "brief": "做事"})
    llm = _LLM()                            # 追问阶段根本不该调
    sender = _Sender()
    b = _bridge(_view(), llm, sender)

    reply = b._route_intake(_msg("不存在的名字"))

    assert "没认出" in reply
    assert llm.calls == 0
    assert st.peek("ou") is not None        # 还在追问，保留会话


def test_duplicate_event_does_not_replay_confirm():
    st.arm("ou", chat_id="oc")
    st.advance("ou", carry={"need": "brief", "project": "Alpha", "brief": ""})
    sender = _Sender()
    b = _bridge(_view(), _LLM(), sender)
    msg = _msg("把按钮改成蓝色", event_id="ev_dup")

    assert b._route_intake(msg) == ""
    # 重投：起手态已完成，直接清态放行；不重复发卡。生产环境重投仍由
    # channel.handle 自己的去重闸门挡（首句已把 event_id 记进去重表）。
    assert b._route_intake(msg) is None
    assert len(sender.cards) == 1


def test_done_session_passthrough_does_not_mark_dedup_or_rewrite_brief():
    """确认卡发出后，自由文本放行给正常理解（#36）。

    起手态已完成（等用户点确认卡）：这句改说别的，清起手态、不记去重键、
    不消费。若在这里记键，下游简报路由 / handle 会把同一条消息判成重复
    事件静默吞掉；也不得把这句写进待定点的委派简报。
    """
    st.arm("ou", chat_id="oc")
    st.advance("ou", carry={"need": "brief", "project": "Alpha", "brief": ""})
    llm = _LLM(DelegationIntent("Alpha", "把按钮改成蓝色", True))
    sender = _Sender()
    b = _bridge(_view(), llm, sender)
    # 首句认全 → 发确认卡，起手态完成，待填简报已填。
    assert b._route_intake(_msg("把按钮改成蓝色", event_id="ev_first")) == ""
    assert st.is_done(st.peek("ou"))
    pending = B.brief_pending.peek("ou")
    assert pending is not None and pending.brief == "把按钮改成蓝色"

    reply = b._route_intake(_msg("你觉得呢", event_id="ev_second"))

    assert reply is None                      # 放行给正常理解
    assert st.peek("ou") is None, "完成态起手态应清掉"
    assert B.brief_pending.peek("ou").brief == "把按钮改成蓝色", (
        "待定点的委派简报被一句闲聊覆盖了"
    )
    assert len(sender.cards) == 1, "不得为闲聊重发确认卡"
    assert "ev_second" not in b.channel.dedup.seen, (
        "放行前不该把这句记进去重表，否则下游会判成重复吞掉"
    )
