"""近期上下文快照：组装给模型的对话历史（Context 层，Harness 第一层）。

守的是什么
----------
本模块只负责「把这条线最近说过什么按预算剪裁成一段可回喂的文本」，不判意图、
不写库、不补事实。这里钉六件事：

1. 账本没启用 / 没绑会话 / 流水为空 → 空快照，门面不为读数失败陪葬；
2. 取最近 N 句、按时间正序；
3. 单句裁剪到预算内，超长写明截断；空话丢弃；
4. 说话人翻成「我 / 助手」，不把账本角色名喂成指令；
5. 待答追问作为独立一行带出；
6. 空快照渲染为空串 —— 不拼一段废话进模型上下文。
"""

from __future__ import annotations

from pathlib import Path

from types import SimpleNamespace

from freeagent.app import App
from freeagent.services.context import (
    MAX_TURNS,
    TURN_CHARS,
    assemble_context,
    build_snapshot,
    core_memory_text,
    render_context,
    resolve_items,
)
from freeagent.services.conversation_log import ROLE_BOT, ROLE_USER


class _FakeTasks:
    """duck-type TaskService：按 id 给标题与归属角色，读不到抛 KeyError。

    行值可以是纯标题字符串，或 ``(标题, 角色id序列)`` 二元组。
    """

    def __init__(self, rows: dict[str, object]) -> None:
        self._rows = rows

    def get(self, task_id: str) -> SimpleNamespace:
        if task_id not in self._rows:
            raise KeyError(task_id)
        value = self._rows[task_id]
        if isinstance(value, tuple):
            title, role_ids = value
            return SimpleNamespace(title=title, role_ids=tuple(role_ids))
        return SimpleNamespace(title=value, role_ids=())


def _exchange(app: App, channel: str, key: str, said: str, reply: str) -> None:
    app.conversations.exchange(channel, key, said, reply)


class TestSnapshot:
    def test_no_log_returns_empty(self) -> None:
        snap = build_snapshot(None, channel="feishu", external_key="oc_1")
        assert snap.empty
        assert render_context(snap) == ""

    def test_unbound_key_returns_empty(self, app: App) -> None:
        _exchange(app, "feishu", "oc_other", "别的会话", "别的回答")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1"
        )
        assert snap.empty
        # 待答文案即使空也原样保留；渲染自行判断是否输出。
        assert render_context(snap) == ""

    def test_pending_is_kept_when_empty(self, app: App) -> None:
        snap = build_snapshot(
            app.conversations,
            channel="feishu",
            external_key="oc_1",
            pending="是哪个脉络？",
        )
        assert snap.turns == ()
        assert snap.pending == "是哪个脉络？"
        rendered = render_context(snap)
        assert "是哪个脉络？" in rendered

    def test_memory_block_is_passed_and_rendered_first(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        snap = build_snapshot(
            app.conversations,
            channel="feishu",
            external_key="oc_1",
            memory="之前记下的偏好：早上先看报价",
        )
        rendered = render_context(snap)
        lines = rendered.splitlines()
        assert lines[0] == "近期对话："
        # 记忆块排在近期流水之前。
        assert lines[1] == "之前记下的偏好：早上先看报价"
        assert "我：登录页怎么改" in rendered

    def test_blank_memory_is_not_injected(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1", memory="   "
        )
        rendered = render_context(snap)
        assert "偏好" not in rendered
        assert "我：登录页怎么改" in rendered

    def test_pending_label_marks_unresolved(self, app: App) -> None:
        snap = build_snapshot(
            app.conversations,
            channel="feishu",
            external_key="oc_1",
            pending="下午三点给张总打电话",
        )
        rendered = render_context(snap)
        assert "待归属的事" in rendered
        assert "下午三点给张总打电话" in rendered

    def test_recent_turns_are_ordered_and_clipped(self, app: App) -> None:
        for i in range(MAX_TURNS + 2):
            _exchange(app, "feishu", "oc_1", f"用户第 {i} 句", f"助手第 {i} 句")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1"
        )
        # 只取最近 MAX_TURNS 句，正序（最早在前、最近在后）。
        assert len(snap.turns) == MAX_TURNS
        def _num(text: str) -> int:
            return int(text.split("第")[1].split("句")[0])
        nums = [_num(t.text) for t in snap.turns]
        assert nums == sorted(nums)
        # 角色原样保留（渲染时再翻称呼）。
        assert snap.turns[0].role in (ROLE_USER, ROLE_BOT)

    def test_single_turn_is_clipped_to_budget(self, app: App) -> None:
        long_text = "字" * (TURN_CHARS + 30)
        _exchange(app, "feishu", "oc_1", long_text, "答")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1",
            turn_chars=TURN_CHARS,
        )
        assert len(snap.turns[0].text) <= TURN_CHARS + 1
        assert snap.turns[0].text.endswith("…")

    def test_empty_turn_is_dropped(self, app: App) -> None:
        conv = app.conversations.open("feishu", "oc_1")
        app.conversations.append(conv.id, ROLE_USER, "   ")
        app.conversations.append(conv.id, ROLE_BOT, "答")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1"
        )
        assert [t.text for t in snap.turns] == ["答"]

    def test_render_labels_me_and_assistant(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        snap = build_snapshot(
            app.conversations,
            channel="feishu",
            external_key="oc_1",
            pending="改哪个项目？",
        )
        rendered = render_context(snap)
        assert "我：登录页怎么改" in rendered
        assert "助手：这是委派" in rendered
        assert "改哪个项目？" in rendered

    def test_resolve_items_skips_missing_and_dedupes(self) -> None:
        tasks = _FakeTasks({"t1": "写周报", "t2": "订会议室"})
        items = resolve_items(tasks, ["t1", "t2", "t1", "ghost", ""])
        assert [(i.id, i.title) for i in items] == [
            ("t1", "写周报"),
            ("t2", "订会议室"),
        ]

    def test_resolve_items_clips_long_title(self) -> None:
        tasks = _FakeTasks({"t1": "字" * (TURN_CHARS + 20)})
        items = resolve_items(tasks, ["t1"])
        assert len(items[0].title) <= TURN_CHARS + 1
        assert items[0].title.endswith("…")

    def test_resolve_items_empty_tasks_or_ids(self) -> None:
        assert resolve_items(None, ["t1"]) == ()
        assert resolve_items(_FakeTasks({}), []) == ()

    def test_resolve_items_carries_and_cleans_role_ids(self) -> None:
        tasks = _FakeTasks({
            "t1": ("写周报", ("r1", "r1", "  ", "")),
            "t2": ("订会议室", ()),
        })
        items = resolve_items(tasks, ["t1", "t2"])
        assert items[0].role_ids == ("r1",)
        assert items[1].role_ids == ()

    def test_core_memory_text_passes_role_ids(self) -> None:
        seen: dict[str, object] = {}

        class _FakeMemory:
            def core_block(self, *, consumer: str, query: str, role_ids: tuple[str, ...]):
                seen["consumer"] = consumer
                seen["query"] = query
                seen["role_ids"] = role_ids
                return SimpleNamespace(text="角色约定：先看报价")

        text = core_memory_text(
            _FakeMemory(), "周报怎么写", consumer="repl", role_ids=["r1", "r1"]
        )
        assert "角色约定：先看报价" in text
        assert seen["role_ids"] == ("r1",)
        assert seen["consumer"] == "repl"

    def test_assemble_context_collects_role_ids_for_memory(self) -> None:
        seen: dict[str, object] = {}

        class _FakeMemory:
            def core_block(self, *, consumer: str, query: str, role_ids: tuple[str, ...]):
                seen["role_ids"] = role_ids
                return SimpleNamespace(text="")

        fake_app = SimpleNamespace(
            conversations=None,
            memory=_FakeMemory(),
            tasks=_FakeTasks({
                "t1": ("写周报", ("r1",)),
                "t2": ("订会议室", ("r2", "r1")),
            }),
        )
        assemble_context(
            fake_app, channel="feishu", external_key="oc_1",
            query="接着说", item_ids=["t1", "t2"], consumer="repl",
        )
        # 两条事务的角色合并去重、保序。
        assert seen["role_ids"] == ("r1", "r2")

    def test_items_are_rendered_after_pending(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        tasks = _FakeTasks({"t1": "写周报"})
        snap = build_snapshot(
            app.conversations,
            channel="feishu",
            external_key="oc_1",
            pending="改哪个项目？",
            items=resolve_items(tasks, ["t1"]),
        )
        rendered = render_context(snap)
        assert "上一条提到的事" in rendered
        assert "· 写周报" in rendered
        # items 段排在近期流水之前、pending 之后。
        lines = rendered.splitlines()
        assert lines.index("（还有一条待归属的事：改哪个项目？）") < lines.index(
            "（上一条提到的事：）"
        ) < lines.index("我：登录页怎么改")

    def test_empty_items_do_not_render(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1"
        )
        rendered = render_context(snap)
        assert "上一条提到的事" not in rendered
        assert "我：登录页怎么改" in rendered

    def test_render_empty_is_blank(self, app: App) -> None:
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1"
        )
        assert render_context(snap) == ""

    def test_speaker_renders_first(self, app: App) -> None:
        _exchange(app, "feishu", "oc_1", "登录页怎么改", "这是委派")
        snap = build_snapshot(
            app.conversations, channel="feishu", external_key="oc_1",
            memory="早上先看报价", speaker="范里",
        )
        lines = render_context(snap).splitlines()
        # 身份锚点排在记忆与流水之前：先认清对面是谁。
        assert lines[0] == "近期对话："
        assert lines[1] == "（对方：范里）"
        assert lines[2] == "早上先看报价"

    def test_assemble_context_resolves_speaker_alias(self) -> None:
        class _Principal:
            def __init__(self, user: object | None) -> None:
                self._user = user
                self.called = ""

            def resolve(self, alias: str):
                self.called = alias
                return self._user

        principal = _Principal(SimpleNamespace(display_name="范里"))
        fake_app = SimpleNamespace(
            conversations=None, memory=None, tasks=None, principal=principal,
        )
        text = assemble_context(
            fake_app, channel="feishu", external_key="oc_1",
            query="接着说", principal_alias="feishu:ou_123",
        )
        assert "（对方：范里）" in text
        assert principal.called == "feishu:ou_123"

    def test_assemble_context_unknown_speaker_is_blank(self) -> None:
        class _Principal:
            def resolve(self, alias: str):
                return None  # 没登记：不编名字

        fake_app = SimpleNamespace(
            conversations=None, memory=None, tasks=None, principal=_Principal(),
        )
        text = assemble_context(
            fake_app, channel="feishu", external_key="oc_1",
            query="接着说", principal_alias="feishu:ou_999",
        )
        assert "对方" not in text
