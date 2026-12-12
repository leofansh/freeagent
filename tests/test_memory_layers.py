"""记忆分层：常驻层 + 按需层（V1.287）。

守的是什么
----------
常驻层（``core_block``）是按相关度选的小窗口（12 条）。题目一多，排在后面的
**相关**条目就被挤出局 —— 此前它们只体现在一句「还有 M 条未注入」上：用户知道有，
助手看不见。按需层（``recall_block``）补的正是这个缺口，但有四条硬约束：

1. **必须传查询**：没有查询依据时，第二层只是把常驻层没带上的近期条目再抄一遍；
2. **排除常驻层已带上的**：同一句话出现两次，模型会当成两条事实；
3. **不补填**：排除后不足预算就是不足；
4. **预算比常驻层小**：它的作用是「想起来了」，不是第二份清单。

另外两件事也在测：常驻层必须如实交出自己带了哪几条（没有 id 就没法去重），
以及上下文组装时两层的顺序（常驻在前，按需在后）。
"""

from __future__ import annotations

from freeagent.app import App
from freeagent.services.context import core_memory_text, memory_text
from freeagent.services.memory import CORE_BUDGET, RECALL_BUDGET, MemoryService


def _fill(mem: MemoryService, n: int, *, word: str = "周报") -> list:
    """记 n 条都带同一个词，保证按查询能把它们一起捞出来。"""
    return [mem.add(f"{word}相关第{i}条：先给结论再给细节", kind="偏好") for i in range(n)]


class TestCoreBlockExposesIds:
    def test_ids_given(self, app: App) -> None:
        mem = app.memory
        entries = _fill(mem, 3)
        block = mem.core_block(query="周报")
        assert len(block.ids) == block.selected
        assert set(block.ids) <= {e.id for e in entries}

    def test_empty_block_has_no_ids(self, app: App) -> None:
        assert app.memory.core_block().ids == ()


class TestRecallBlock:
    def test_no_query_no_recall(self, app: App) -> None:
        mem = app.memory
        _fill(mem, 3)
        # 没查询就没有「想起」的依据：空块，且不记注入留痕
        assert mem.recall_block("").text == ""
        assert mem.recall_block("   ").text == ""

    def test_excludes_core_ids(self, app: App) -> None:
        mem = app.memory
        # 必须**多于**常驻预算，否则常驻层全接走、第二层本就无话可说
        _fill(mem, CORE_BUDGET + RECALL_BUDGET)
        core = mem.core_block(query="周报")
        assert core.selected == CORE_BUDGET
        more = mem.recall_block("周报", exclude_ids=core.ids)
        assert more.ids, "题目多于常驻预算时，按需层应当能补上几条"
        assert not (set(more.ids) & set(core.ids)), "同一句话不许出现两次"
        assert "另外想起" in more.text

    def test_budget_is_respected(self, app: App) -> None:
        mem = app.memory
        _fill(mem, CORE_BUDGET + RECALL_BUDGET + 5)
        core = mem.core_block(query="周报")
        more = mem.recall_block("周报", exclude_ids=core.ids)
        assert more.selected <= RECALL_BUDGET

    def test_all_taken_returns_nothing(self, app: App) -> None:
        mem = app.memory
        entries = _fill(mem, 2)
        # 全部排除：不补填、不拿别的凑
        more = mem.recall_block("周报", exclude_ids=tuple(e.id for e in entries))
        assert more.text == ""
        assert more.selected == 0

    def test_recall_is_recorded_as_inject(self, app: App) -> None:
        mem = app.memory
        _fill(mem, CORE_BUDGET + 2)
        more = mem.recall_block("周报", exclude_ids=mem.core_block(query="周报").ids)
        assert more.selected > 0
        row = app.conn.execute(
            "SELECT COUNT(*) FROM retrieval_log WHERE layer='memory' AND event='inject'"
        ).fetchone()[0]
        assert row >= 2, "常驻层 + 按需层各算一次注入，少记就是少算"


class TestContextLayers:
    def test_core_first_then_recall(self, app: App) -> None:
        mem = app.memory
        _fill(mem, CORE_BUDGET + 3)
        text = memory_text(mem, "周报", consumer="test")
        assert "以下是关于这个人的偏好" in text
        assert "另外想起几条" in text
        # 常驻段在前：身份/状态之后先读常驻记忆，再读「顺带想起的」
        assert text.index("以下是关于这个人的偏好") < text.index("另外想起几条")

    def test_tolerates_memory_without_recall(self) -> None:
        class OnlyCore:
            def core_block(self, *, consumer="", query="", role_ids=()):
                class B:
                    text = "常驻一段"
                    ids = ()
                return B()

        assert memory_text(OnlyCore(), "周报", consumer="test") == "常驻一段"

    def test_missing_memory_returns_empty(self) -> None:
        assert memory_text(None, "周报", consumer="test") == ""

    def test_core_block_called_once(self, app: App) -> None:
        """常驻层只调一次：每次调用都写一行注入留痕，调两次就多算一次「被注入」。"""
        mem = app.memory
        _fill(mem, CORE_BUDGET + 2)
        before = app.conn.execute(
            "SELECT COUNT(*) FROM retrieval_log WHERE event='inject'"
        ).fetchone()[0]
        memory_text(mem, "周报", consumer="test")
        after = app.conn.execute(
            "SELECT COUNT(*) FROM retrieval_log WHERE event='inject'"
        ).fetchone()[0]
        # 常驻 + 按需各一行，不该是 3 行
        assert after - before == 2

    def test_core_memory_text_unchanged(self, app: App) -> None:
        mem = app.memory
        _fill(mem, 2)
        # 旧入口保持只给常驻层（其它调用点用它，不该被第二层改变）
        assert "另外想起" not in core_memory_text(mem, "周报", consumer="test")