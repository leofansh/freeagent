"""``/link`` —— 一个人的几张脸绑到一起（架构文档 §10 Step 0）。

## 这个命令的承重墙只有一条

**「他们是同一个人」必须带依据，且不许静默搬脸。**
抄 QM 的 link 三规则，这里钉住其中能自动查的两条：

1. 缺依据 → **一行都不许落库**。塞一句 "cli" 当依据等于没有依据，
   因为将来没人能从 "cli" 推出「当初凭什么把这两个人并成一个」。
2. 脸已在别人名下 → 报冲突、**不搬**、两人都原样还在。
   自动搬的症状是「查询照常成功，只是答案是别人的」，没有任何报警。

另外钉住「建人只在 ensure 一次」：同一对脸连绑两次，表里仍然只有一个人。
"""

import io

import pytest

from freeagent.app import build_app
from freeagent.cli.app import Repl


@pytest.fixture()
def repl(tmp_path):
    app = build_app(tmp_path / "a.db")
    r = Repl(app, out=io.StringIO())
    yield r, app
    app.close()


def _run(repl: Repl, *lines: str) -> str:
    buf = repl.out
    buf.truncate(0)
    buf.seek(0)
    for line in lines:
        repl.handle(line)
    return buf.getvalue()


def test_empty_table_says_how_to_start(repl):
    r, app = repl
    out = _run(r, "/link")
    assert "空的" in out
    assert "feishu:ou_xxx" in out  # 给出示例，不是只说一句「为空」
    assert app.principal.everyone() == ()


def test_link_creates_one_person_with_two_faces(repl):
    r, app = repl
    out = _run(r, "/link feishu:ou_abc mos:49 飞书 open_id 与 OpenMOS 的 users.id=49 同名")
    assert "已绑成同一个人" in out

    everyone = app.principal.everyone()
    assert len(everyone) == 1, "绑两张脸不该长出两个人"
    user = everyone[0]
    faces = {ln.alias_id for ln in app.principal.aliases(user.id)}
    assert faces == {"feishu:ou_abc", "mos:49"}
    assert user.primary_alias == "feishu:ou_abc"

    # 依据真的落库了，而且是人写的那一句
    link = next(ln for ln in app.principal.aliases(user.id) if ln.alias_id == "mos:49")
    assert "users.id=49" in link.evidence


def test_missing_evidence_refuses_without_touching_the_table(repl):
    """少给依据 = 用法提示，**一个用户都不许建**。"""

    r, app = repl
    out = _run(r, "/link feishu:ou_abc mos:49")
    assert "用法：" in out
    assert app.principal.everyone() == ()


def test_bare_alias_without_prefix_is_refused_clearly(repl):
    """``mos49`` 这种没前缀的写法：报错并教怎么补，**不猜通道**。"""

    r, app = repl
    out = _run(r, "/link ou_abc mos49 依据")
    assert "kind:value" in out or "前缀" in out
    assert app.principal.everyone() == ()


def test_second_link_is_idempotent(repl):
    r, app = repl
    _run(r, "/link feishu:ou_abc mos:49 同名")
    out = _run(r, "/link feishu:ou_abc mos:49 同名")
    assert "本来就在他名下" in out
    assert len(app.principal.everyone()) == 1
    assert len(app.principal.aliases(app.principal.everyone()[0].id)) == 2


def test_face_owned_by_someone_else_is_not_moved(repl):
    """最大的一条：不静默搬脸。两个人要都还在。"""

    r, app = repl
    _run(r, "/link feishu:ou_aaa mos:49 A 说的是同一个人")
    _run(r, "/link feishu:ou_bbb mos:7 B 说的是同一个人")

    out = _run(r, "/link feishu:ou_aaa mos:7 想把 7 也挂过来")
    assert "绑不了" in out

    # 两人都还在，各自的脸上一个没少、一个没多
    people = {u.primary_alias: u for u in app.principal.everyone()}
    assert set(people) == {"feishu:ou_aaa", "feishu:ou_bbb"}
    a_faces = {ln.alias_id for ln in app.principal.aliases(people["feishu:ou_aaa"].id)}
    b_faces = {ln.alias_id for ln in app.principal.aliases(people["feishu:ou_bbb"].id)}
    assert a_faces == {"feishu:ou_aaa", "mos:49"}
    assert b_faces == {"feishu:ou_bbb", "mos:7"}


def test_roster_lists_everyone_with_faces(repl):
    r, app = repl
    _run(r, "/link feishu:ou_abc mos:49 同名")
    out = _run(r, "/link")
    assert "共 1 个人、2 张脸" in out
    assert "feishu:ou_abc" in out and "mos:49" in out
    assert "（主）" in out  # 主标识标出来，否则「哪张脸是主」看不出
