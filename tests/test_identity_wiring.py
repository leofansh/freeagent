"""Step 0 的接线：**飞书那边的脸，认得出是谁**（架构文档 §10）。

## 验收原话

「一个人用飞书和 OpenMOS 账号各问一句，审计里归到同一个 ``user_id``。」

要做到这句，两个前提缺一不可：

1. 身份表里这两张脸确实指向同一个人 —— 由 ``/link`` 负责（见
   ``test_cli_link.py``）；
2. **每次飞书消息都在审计里写下他是谁** —— 由 ``FeishuBridge._note_identity``
   负责，就是本文件钉的东西。

## 为什么单独钉「未登记」这条

未登记**不是错误**：白名单（谁能指挥本机）和身份表（他是谁）是两件事，
一个没过白名单的人可能已经登记过，一个过了白名单的人也可能还没登记。
把「没登记」写成 ``ERROR`` 会让人以为出了故障；写在 ``INFO`` 又什么都不说
—— 所以这里钉的是**那句话说得清楚**：「未登记（不在身份表里）」。
"""

import logging

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl
from freeagent.feishu.bridge import FeishuBridge


class _Msg:
    """``_note_identity`` 只读一个字段，不必造整条 ``IncomingMessage``。"""

    def __init__(self, open_id: str | None) -> None:
        self.sender_open_id = open_id


def _bridge(principal=None) -> FeishuBridge:
    # channel / sender / config 在 _note_identity 里一个都不用，传 None 就够。
    return FeishuBridge(None, None, None, principal=principal)


@pytest.fixture()
def app(tmp_path):
    a = build_app(tmp_path / "a.db")
    yield a
    a.close()


def test_registered_face_writes_identity_line(app, caplog):
    app.principal.create("范里", "feishu:ou_abc", evidence="测试")
    bridge = _bridge(app.principal)

    with caplog.at_level(logging.INFO, logger="freeagent.feishu"):
        bridge._note_identity(_Msg("ou_abc"))

    line = next(r.getMessage() for r in caplog.records if "【身份】" in r.getMessage())
    assert "范里" in line
    assert "user_id=" in line
    assert "feishu:ou_abc" in line


def test_unknown_face_says_so_without_error(app, caplog):
    bridge = _bridge(app.principal)

    with caplog.at_level(logging.INFO, logger="freeagent.feishu"):
        bridge._note_identity(_Msg("ou_nobody"))

    line = next(r.getMessage() for r in caplog.records if "【身份】" in r.getMessage())
    assert "未登记" in line
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def test_no_principal_means_no_line_and_no_crash(caplog):
    """离线测试 / 没装配时：静默跳过，不是崩溃也不是噪音。"""

    with caplog.at_level(logging.INFO, logger="freeagent.feishu"):
        _bridge(None)._note_identity(_Msg("ou_abc"))
    assert not [r for r in caplog.records if "【身份】" in r.message]


def test_missing_open_id_is_skipped(caplog):
    with caplog.at_level(logging.INFO, logger="freeagent.feishu"):
        _bridge(object())._note_identity(_Msg(None))
    assert not [r for r in caplog.records if "【身份】" in r.message]


# --------------------------------------------------------------------------- #
# /openmos 用身份表兜底：mos 脸只有一处真源
# --------------------------------------------------------------------------- #
def test_openmos_falls_back_to_the_sole_mos_face(app):
    app.principal.create("范里", "feishu:ou_abc", evidence="测试")
    user = app.principal.everyone()[0]
    app.principal.link(user.id, "mos:49", evidence="同名")

    repl = Repl(app, out=None)
    assert repl._sole_mos_alias() == "mos:49"
    assert "范里" in repl._who_is("mos:49")


def test_openmos_refuses_to_guess_between_two_people(app):
    """两个人各有一张 mos 脸 —— 替谁查都不对，宁可空着。"""

    for name, alias in (("甲", "mos:1"), ("乙", "mos:13")):
        app.principal.create(name, f"feishu:ou_{alias[-1]}", evidence="测试")
        user = next(u for u in app.principal.everyone() if u.display_name == name)
        app.principal.link(user.id, alias, evidence="测试")

    assert Repl(app, out=None)._sole_mos_alias() == ""


def test_who_is_returns_empty_for_strangers(app):
    assert Repl(app, out=None)._who_is("mos:999") == ""


