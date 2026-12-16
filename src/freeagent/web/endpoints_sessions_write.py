"""会话的 Web 写口：开新线 / 切回去 / 改名 / 归档（§〇.10.6、〇.10.12）。

## 为什么这些在 Web、删除不在

按「后果能不能撤销」判（〇.9.3）：开新线**可撤销**（`/session use` 就切回来，
会话本身不删不改）、改名可改回、归档可 `unarchive` —— 都属「撤销得掉」，
三端都能做。删除不可撤销，仍只在 Web 且要显式确认 —— 那是下一刀。

## 可以跨通道切（V1.247）

`use` 不再拒绝别处的会话。V1.244 拒的理由是「状态按会话分桶、不跨进程，
切过去上下文就断了」；v43 起状态键是**会话 id**，于是 Web 切到飞书那条线，
读到的就是它自己的 `_pending` / `_last_items` / Plan —— 跨端续聊成立，
拒绝的理由随之消失。

代价写明：两端同时活跃时是**最后说话的那一端赢**（每次写都是整行覆盖）。
这与「换一块屏幕接着看」的真实用法一致；同时打字时另一端的下一句会再盖
回去，不会互相删数据。

## 并发

三件都是「读-改-写」的短动作，全部持进程级 `app.lock`：`list` 与 `use` 之间
若被另一条请求插进来，序号就对不上它所指向的那屏了（`/session` 命令侧
用同一份计算解决同一件事，见 `Repl._session_rows`）。
"""

from __future__ import annotations

from typing import Any

from http import HTTPStatus

from ..app import App
from ..cli.app import CHANNEL_WEB
from ..domain import FreeAgentError
from .commands import WEB_CHAT_ID
import logging

log = logging.getLogger(__name__)

__all__ = [
    "session_new", "session_rename", "session_use", "session_archive",
    "session_purge", "session_not_found",
]

#: 与 `commands.WEB_CHAT_ID` 同值：Web 只有一个位置，键就是它。
KEY = WEB_CHAT_ID

MAX_TITLE = 60


def _log(app: App) -> Any:
    log = getattr(app, "conversations", None)
    if log is None:  # 没启用流水的 App（老测试）：如实说，不假装成功
        raise FreeAgentError("这个实例没有会话账本")
    return log


def _payload(conv: Any) -> dict[str, Any]:
    return {
        "id": conv.id,
        "channel": conv.channel,
        "title": conv.title,
        "updated_at": conv.updated_at,
    }


def session_new(app: App, body: dict[str, Any]) -> dict[str, Any]:
    """把 Web 这个位置挪到一条**新**会话上。旧会话不删、不改。"""
    title = str(body.get("title") or "").strip()[:MAX_TITLE]
    with app.lock:
        conv = _log(app).reopen(CHANNEL_WEB, KEY, title=title)
    _forget(app)
    return {"ok": True, "conversation": _payload(conv)}


def session_use(app: App, conversation_id: str) -> dict[str, Any]:
    """把这个位置指回某条已有会话 —— **可以是任何通道的**（见模块说明）。"""
    log = _log(app)
    with app.lock:
        conv = log.by_id(conversation_id)
        if conv is None:
            raise FreeAgentError("没有这条会话")
        log.bind(CHANNEL_WEB, KEY, conv.id)
        # 切到一条归档线 = 要用它了，顺手放回列表：否则「现在」标记指向一条
        # 默认视图里看不见的会话，用户会以为切换没生效（V1.248）。
        if conv.archived_at:
            log.unarchive(conv.id)
            conv = log.by_id(conv.id) or conv
    _forget(app)
    return {"ok": True, "conversation": _payload(conv)}


def session_archive(app: App, conversation_id: str, *, undo: bool = False) -> dict[str, Any]:
    """把一条线收进抽屉 / 放回来（V1.248）。

    **这不是删除**：流水、绑定、待答状态一样都不动，所以它撤得回来 ——
    因此它三端都有（〇.9.3）。真正撤不回来的「删」，仍只在 Web 且要确认。

    正被 Web 这个位置指着的那条被收起来时，**位置先挪到一条新线**：否则
    这个页面指着一条列表里看不见的线，用户只会看到「现在」标记消失，
    而没有任何一句话解释它去哪了（与 `/session archive` 同一处理）。
    """
    log = _log(app)
    with app.lock:
        conv = log.by_id(conversation_id)
        if conv is None:
            raise FreeAgentError("没有这条会话")
        if undo:
            log.unarchive(conv.id)
        else:
            log.archive(conv.id)
            bound = log.by_key(CHANNEL_WEB, KEY)
            if bound is not None and bound.id == conv.id:
                log.reopen(CHANNEL_WEB, KEY)
                conv = log.by_id(conversation_id) or conv
        conv = log.by_id(conv.id) or conv
    _forget(app)
    return {"ok": True, "conversation": _payload(conv)}


def session_rename(app: App, conversation_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """改名。空标题拒绝 —— 删掉名字与「没取过名」在列表里长得一样。"""
    title = str(body.get("title") or "").strip()[:MAX_TITLE]
    if not title:
        raise FreeAgentError("标题不能为空")
    log = _log(app)
    with app.lock:
        conv = log.by_id(conversation_id)
        if conv is None:
            raise FreeAgentError("没有这条会话")
        log.rename(conv.id, title)
        conv = log.by_id(conv.id) or conv
    return {"ok": True, "conversation": _payload(conv)}


def session_purge(app: App, conversation_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """**真删**一条会话（V1.249）。两步走：先看后果，再确认。

    * ``{"confirm": false}``（默认）→ 不删，回「会删掉什么」；
    * ``{"confirm": true}`` → 真删。

    两道闸门都是硬的：

    1. **有位置指着它就不删**。绑定是「这个位置接着哪条线」，删绑定等于悄悄
       改了一个身份；删除不可撤销，那一步得由人先显式切走（`use` 别的线或
       `new`）。回执把通道与位置说出来，用户才知道该去哪儿切。
    2. **必须带 confirm**。与 `/task-del <id> confirm` 同款：先看后果是安全的
       一半，而「一条 37 句的线」与「一条空会话」在按钮上长得一模一样。
    """
    log = _log(app)
    with app.lock:
        conv = log.by_id(conversation_id)
        if conv is None:
            raise FreeAgentError("没有这条会话")
        turns, roots = log.purge_preview(conv.id)
        where = log.bound_locations(conv.id)
        preview = {
            "id": conv.id,
            "title": conv.title,
            "channel": conv.channel,
            "turns": turns,
            "roots": roots,
            "locations": [{"channel": c, "key": k} for c, k in where],
        }
        if where:
            raise FreeAgentError(
                "这条会话还接着一个位置，删了就没法撤销。"
                "先切到别的会话（或开一条新线）再来删。"
            )
        if not bool(body.get("confirm")):
            return {"ok": False, "need": "confirm", "will_delete": preview}
        deleted_turns = log.purge(conv.id)
    _forget(app)
    return {"ok": True, "deleted": {**preview, "turns": deleted_turns}}


def route(
    app: App, parts: list[str], read_body: Any
) -> tuple[int, dict[str, Any]] | None:
    """三条 POST 路径的派发；不认识返回 ``None``。

    **派发放在这里而不是 `routes_write`**：那个文件贴着 250 行守卫，而这三条
    路径与端点函数是一件事（同一份规格），分开放只会让两边各改一次。
    """
    if parts == ["api", "sessions", "new"]:
        return HTTPStatus.CREATED, session_new(app, read_body())
    if (len(parts) == 4 and parts[:2] == ["api", "sessions"]
            and parts[3] in ("use", "rename", "archive", "unarchive", "purge")):
        if parts[3] == "use":
            return HTTPStatus.OK, session_use(app, parts[2])
        if parts[3] == "archive":
            return HTTPStatus.OK, session_archive(app, parts[2])
        if parts[3] == "unarchive":
            return HTTPStatus.OK, session_archive(app, parts[2], undo=True)
        if parts[3] == "purge":
            return HTTPStatus.OK, session_purge(app, parts[2], read_body())
        return HTTPStatus.OK, session_rename(app, parts[2], read_body())
    return None


def session_not_found() -> dict[str, Any]:
    raise FreeAgentError("没有这条会话")


def _forget(app: App) -> None:
    """切过线就把 Web 那个 Repl 接上**新线**的状态（与 `/session` 命令同一口径）。

    为什么是 `switch_conversation()` 而不是 `forget_references()`：后者在 v43
    之前等于「清空」——切过去之后 Web 这一侧什么都记不住，而那正是「切回来
    也接不上」的另一半。现在它先清本地指代、再从盘上读新线自己的状态。
    """
    repl = getattr(app, "web_repl", None)
    if repl is None:
        return
    try:
        repl.switch_conversation()
    except Exception as exc:  # noqa: BLE001 - 接不上状态不该让写操作失败
        log.warning("【_forget】出错了（%s）：%s", type(exc).__name__, exc, exc_info=True)
        pass