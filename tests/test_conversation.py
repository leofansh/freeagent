"""统一会话焦点的判定契约。

## 为什么单独测这一层

``bridge._process`` 曾经是五条各自为政的路由，每条消息都重新猜一遍意图。
焦点模块把「用户此刻在哪一步」提升为一等状态，让路由先问状态再猜意图。
它本身是**纯函数**，所以这里的测试不走桥接、不发卡，只钉住判定规则：

- BRIEF 优先于 ANSWER（交简报不能被更早的委派提问打断）；
- 没有 open_id 一律 IDLE（不让空键变成全体共享的槽）；
- 焦点存在时，调用方据此跳过关键词猜测路径。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freeagent.feishu.conversation import Focus, focus_of  # noqa: E402


def test_idle_when_no_active_flow():
    state = focus_of("ou_owner", has_brief=False, has_question=False)
    assert state.focus is Focus.IDLE
    assert state.reason  # 日志要能自证，不能只给枚举


def test_brief_wins_over_answer():
    """同时有简报和提问时，交简报优先 —— 更早的提问不能吞掉当前简报。"""
    state = focus_of("ou_owner", has_brief=True, has_question=True)
    assert state.focus is Focus.BRIEF
    assert "简报" in state.reason


def test_answer_when_only_question_pending():
    state = focus_of("ou_owner", has_brief=False, has_question=True)
    assert state.focus is Focus.ANSWER
    assert "提问" in state.reason


def test_empty_open_id_is_idle_even_with_state():
    """空 open_id 绝不判成有焦点 —— 那是「全体共享一个槽」的入口。"""
    state = focus_of("", has_brief=True, has_question=True)
    assert state.focus is Focus.IDLE


def test_focus_values_are_stable_strings():
    """日志与前端直接消费这些值，字符串不许随便改。"""
    assert {f.value for f in Focus} == {"idle", "brief", "answer"}
