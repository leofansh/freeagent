"""会话的 Web 写口：开新线 / 切回去 / 改名（设计文档 §〇.10.6 / V1.244）。

## 为什么这三件在 Web、删除不在

按「后果能不能撤销」判（〇.9.3）：开新线**可撤销**（`/session use` 就切回来，
会话本身不删不改）、改名可改回 —— 都属「撤销得掉」，三端都能做。删除不可
撤销，仍在 Web 但**这一刀不做**（先把「看得见、切得动」做实）。

## 只绑本通道的会话

`use` 拒绝把 Web 位置指到一条**飞书**的会话上。理由不是安全，是诚实：
流水会合并（同一份账本），但 `Repl` 的指代状态（`_last_items` / `_pending`）
按会话分桶、不跨进程，于是用户会看到「上下文突然断了」却不知道原因。
等 `Repl` 状态能持久化再放开 —— 那时跨端续聊才是真的。这条写在这里，
免得后来者把它当成一个漏判。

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

__all__ = ["session_new", "session_rename", "session_use", "session_not_found"]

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
    """把这个位置指回某条已有会话。只接受本通道的会话（见模块说明）。"""
    log = _log(app)
    with app.lock:
        conv = log.by_id(conversation_id)
        if conv is None:
            raise FreeAgentError("没有这条会话")
        if conv.channel != CHANNEL_WEB:
            raise FreeAgentError(
                f"这条会话来自「{conv.channel}」，只能在它的原通道里接着说"
            )
        log.bind(CHANNEL_WEB, KEY, conv.id)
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
            and parts[3] in ("use", "rename")):
        if parts[3] == "use":
            return HTTPStatus.OK, session_use(app, parts[2])
        return HTTPStatus.OK, session_rename(app, parts[2], read_body())
    return None


def session_not_found() -> dict[str, Any]:
    raise FreeAgentError("没有这条会话")


def _forget(app: App) -> None:
    """切过线就把 Web 那个 Repl 的指代清掉（与 `/session` 命令同一口径）。"""
    repl = getattr(app, "web_repl", None)
    if repl is None:
        return
    try:
        repl.forget_references()
    except Exception:  # noqa: BLE001 - 清不掉指代不该让写操作失败
        pass