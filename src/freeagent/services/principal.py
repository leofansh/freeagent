"""canonical principal（V1.217）：一个人有几张脸，「哪张脸是谁」只有一处答案。

## 为什么这一层要先于一切

QM 787 个 src 文件里，``identity/`` 7 个、``policy/`` 1 个、``audit/`` 一整摞，
而**没有一个文件在操心「用哪个模型」**。多用户 agent 的承重墙是身份，不是循环。

FreeAgent 现在只服务一个人，但同一件事会有不同的脸来问：飞书有 ``ou_xxx``、
OpenMOS 有工号、以后还有手机号。如果「这三张脸是同一个人」只活在提示词里，
那么「答案可见范围 ≤ 提问者权限」这条在第一次遇到第二张脸时就会失效 ——
系统会把老板的工号当成陌生人，或者更糟：把两个同名的人当成一个。

## 三条规则（抄 QM 的 link 三规则，改写成本仓口径）

1. **link 不创造权限**。这里不存任何 role / scope / 权限位。把两张脸合成
   一张，只表示「这是同一个人」，不表示他因此得到了什么 —— 权限由被调用方
   （OpenMOS）按 principal 自己判。所以本模块里找不到一个 ``grant``。
2. **必须留证据**。``user_links.evidence`` NOT NULL，服务层还拒绝空白。
   「他们是同一个人」是一个断言，断言要能回指「谁说的、凭什么」；
   没有证据的合并在将来无法回答「当初为什么把他们并成一个」。
3. **必须可逆**。``unlink`` 能拿下一张脸；``merge`` 搬过来的每一张脸，
   其 evidence 里**追加**一行 ``[merge ...]``，原始证据不覆盖 ——
   拆的时候还知道当初为什么合。

## 为什么不自动按名字合并

同名的人同一个厂里就有好几个。自动合并会把两个人的数据混成一个，而
**混错之后没人会发现**：查询照常返回，只是答案是别人的。所以 ``link``
遇到「这张脸已经在别人名下」时**不静默搬**，报 :class:`ConflictError`，
要求调用方显式走 :meth:`PrincipalService.merge`。

## 为什么 SQL 写在这里而不进 repos.py

这两张表只有本模块一个消费者，且写操作都在**一个事务里跨两张表**
（create 同时写 users + user_links，merge 改 N 行 link 再删 1 行 user）。
加一层 repo 只是转发，还得把「不提交」的约定再抄一遍。roles.py 之所以走
repo，是因为它要在 tasks / records 上做跨仓储原子操作 —— 这里没有第二个仓储。

## 为什么没有 deactivated_at

那是离职语义。现在加列，就得先回答「停用之后历史轮次归谁」，
而那个答案还没有。等真有实体要停用再说 —— 加列是一件单独的事。
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

from ..domain import ConflictError, NotFoundError, ValidationError
from ..storage.db import transaction
from .clock import Clock

__all__ = ["PrincipalService", "Link", "User", "split_alias"]

#: 已知的 alias 通道。**新增一个通道就往这里加一行** —— 这点摩擦是有意的：
#: 拼错的通道（``feisu:ou_x``）会让这个人凭空多出一张脸，
#: 而那种多出来的脸在查询里看起来和真的一模一样。
_KNOWN_KINDS = frozenset({"feishu", "mos", "phone", "web", "cli"})

#: 人的种类。``system`` 是引擎 / 定时任务这类没有身体的执行者。
_USER_KINDS = frozenset({"person", "system"})


@dataclass(frozen=True, slots=True)
class User:
    """一个人（或一个系统执行者）。"""

    id: str
    display_name: str
    kind: str
    primary_alias: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Link:
    """一张脸，挂在某个人名下。"""

    alias_id: str
    user_id: str
    kind: str
    evidence: str
    linked_by: str
    linked_at: str


def split_alias(alias: str) -> tuple[str, str]:
    """把 ``feishu:ou_xxx`` 拆成 ``("feishu", "ou_xxx")``，格式不对就报错。

    格式只认 ``kind:value`` 一种形状。不猜、不兜底 —— 一个认不出的标识
    如果被当成「一个新人」，那么每次拼错都会静默地建出一个新人，
    而这些多出来的人不会出现在任何报错里。
    """

    text = (alias or "").strip()
    kind, sep, value = text.partition(":")
    kind, value = kind.strip(), value.strip()
    if not sep or not kind or not value:
        raise ValidationError(f"alias 必须形如 kind:value，收到 {text!r}")
    if kind not in _KNOWN_KINDS:
        raise ValidationError(
            f"未知的 alias 通道 {kind!r}；新增通道要往 _KNOWN_KINDS 加一行"
        )
    if any(ch.isspace() for ch in value):
        raise ValidationError(f"alias 的值不能含空白，收到 {text!r}")
    return kind, value


def _require_evidence(evidence: str, action: str) -> str:
    """证据必填：没有依据的「他们是同一个人」不许落库。"""

    text = (evidence or "").strip()
    if not text:
        raise ValidationError(f"{action} 必须写清依据（evidence 不能为空）")
    return text


def _to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        display_name=row["display_name"],
        kind=row["kind"],
        primary_alias=row["primary_alias"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_link(row: sqlite3.Row) -> Link:
    return Link(
        alias_id=row["alias_id"],
        user_id=row["user_id"],
        kind=row["kind"],
        evidence=row["evidence"],
        linked_by=row["linked_by"],
        linked_at=row["linked_at"],
    )


class PrincipalService:
    """身份表：建人、认脸、并人、拆脸。"""

    def __init__(self, conn: sqlite3.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    # -- 读 ---------------------------------------------------------------- #

    def get(self, user_id: str) -> User:
        row = self._conn.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("user", user_id)
        return _to_user(row)

    def resolve(self, alias: str) -> User | None:
        """这张脸是谁？没有登记过就返回 ``None``（不建人、不猜）。"""

        kind, value = split_alias(alias)
        row = self._conn.execute(
            "SELECT u.* FROM user_links l JOIN users u ON u.id = l.user_id "
            "WHERE l.alias_id = ?",
            (f"{kind}:{value}",),
        ).fetchone()
        return _to_user(row) if row is not None else None

    def aliases(self, user_id: str) -> tuple[Link, ...]:
        rows = self._conn.execute(
            "SELECT * FROM user_links WHERE user_id = ? ORDER BY linked_at, alias_id",
            (user_id,),
        ).fetchall()
        return tuple(_to_link(r) for r in rows)

    def everyone(self) -> tuple[User, ...]:
        """列全部人。排查「为什么他看不到数据」时要看全貌，不能只看搜到的。"""

        rows = self._conn.execute("SELECT * FROM users ORDER BY created_at, id").fetchall()
        return tuple(_to_user(r) for r in rows)

    # -- 写 ---------------------------------------------------------------- #

    def create(
        self,
        display_name: str,
        primary_alias: str,
        *,
        kind: str = "person",
        evidence: str = "created",
    ) -> User:
        """建一个人，并把 ``primary_alias`` 定为他的主标识。

        两张表必须一起写：user 行有 ``primary_alias``，link 行有同一个别名 ——
        只写一半，解析就会「有人但认不出脸」或「有脸但查不到人」。

        ``evidence`` 默认 ``"created"``（这张脸就是这个人本身）；从外部登记的
        调用方应传真实依据（如「飞书白名单」），让「他是谁」和「凭什么是」
        落在同一个位置。
        """

        if kind not in _USER_KINDS:
            raise ValidationError(f"未知的用户类型 {kind!r}；只认 person / system")
        alias_kind, alias_value = split_alias(primary_alias)
        alias_id = f"{alias_kind}:{alias_value}"
        now = self._clock.now().isoformat(timespec="seconds")
        user_id = str(uuid.uuid4())

        with transaction(self._conn):
            taken = self._conn.execute(
                "SELECT user_id FROM user_links WHERE alias_id = ?", (alias_id,)
            ).fetchone()
            if taken is not None:
                raise ConflictError(
                    f"{alias_id} 已经挂在 {taken['user_id']} 名下；"
                    "要给现有的人加脸请走 link，要并人请走 merge"
                )
            self._conn.execute(
                "INSERT INTO users (id, display_name, kind, primary_alias, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, display_name.strip(), kind, alias_id, now, now),
            )
            self._conn.execute(
                "INSERT INTO user_links (alias_id, user_id, kind, evidence, "
                "linked_by, linked_at) VALUES (?, ?, ?, ?, ?, ?)",
                (alias_id, user_id, alias_kind, evidence, "system", now),
            )
        return User(
            id=user_id,
            display_name=display_name.strip(),
            kind=kind,
            primary_alias=alias_id,
            created_at=now,
            updated_at=now,
        )

    def ensure(
        self, alias: str, *, display_name: str = "", evidence: str
    ) -> tuple[User, bool]:
        """确保这张脸在：已登记就原样返回，没有就按这张脸建一个人。

        返回 ``(user, 是否新建)``。

        ## 只许对「配置里的确切值」调用，不对用户输入调用

        白名单（``config.allowed_users``）、环境变量这类**是人写的、确定的**
        标识，拼错只会在配置里错一次、且启动时就能看出来。而用户随手打的
        一个 id 拼错，就会静默多出一个「人」—— 它不出现在任何报错里，
        只会在某天「我怎么看不到自己的数据」时被翻出来。

        所以这个方法**不是**「不认识就建」的通用兜底，而是「把已知的主人
        登记进表」的一次性动作；消息处理路径不要拿它当 recognize-or-create 用。
        """

        existing = self.resolve(alias)
        if existing is not None:
            return existing, False
        return self.create(display_name, alias, evidence=evidence), True

    def rename(
        self,
        user_id: str,
        display_name: str,
        *,
        evidence: str,
        linked_by: str = "",
    ) -> User:
        """补录 / 更正一个人的显示名，留一条 append-only 事件。

        与 link / merge 同款：「这个人叫什么」也是断言，依据必填，
        事件记 old / new / 谁改的 / 时间，不覆盖旧值。系统执行者的
        标识在创建时定死，不接受改名。
        """

        target = self.get(user_id)
        if target.kind == "system":
            raise ValidationError(
                f"{user_id} 是系统执行者；系统标识在创建时定死，不接受改名"
            )
        new_name = (display_name or "").strip()
        if not new_name:
            raise ValidationError("显示名不能为空；要清空名字请先确认是不是建错了人")
        reason = _require_evidence(evidence, "rename")
        now = self._clock.now().isoformat(timespec="seconds")
        event_id = str(uuid.uuid4())

        with transaction(self._conn):
            self._conn.execute(
                "UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?",
                (new_name, now, user_id),
            )
            self._conn.execute(
                "INSERT INTO user_name_events (id, user_id, old_name, new_name, "
                "evidence, linked_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    user_id,
                    target.display_name,
                    new_name,
                    reason,
                    linked_by,
                    now,
                ),
            )
        return self.get(user_id)

    def rename_by_alias(
        self,
        alias: str,
        display_name: str,
        *,
        evidence: str,
        linked_by: str = "",
    ) -> User:
        """按一张脸找到这个人再改名；没登记过就报 NotFoundError，不建人。"""

        user = self.resolve(alias)
        if user is None:
            raise NotFoundError("alias", alias)
        return self.rename(user.id, display_name, evidence=evidence, linked_by=linked_by)

    def name_events(self, user_id: str) -> tuple[dict, ...]:
        """列出一个人的改名留痕（按时间正序）。排查「当初凭什么这么叫」时用。"""

        rows = self._conn.execute(
            "SELECT old_name, new_name, evidence, linked_by, created_at "
            "FROM user_name_events WHERE user_id = ? ORDER BY created_at, id",
            (user_id,),
        ).fetchall()
        return tuple(dict(r) for r in rows)

    def link(
        self,
        user_id: str,
        alias: str,
        *,
        evidence: str,
        linked_by: str = "",
    ) -> User:
        """给已有的人加一张脸。已经在他名下则幂等；在别人名下就拒绝。

        在别人名下必须拒绝而不是搬 —— 见模块文档「为什么不自动合并」。
        """

        target = self.get(user_id)
        if target.kind == "system":
            raise ValidationError(
                f"{user_id} 是系统执行者；系统标识在创建时定死，不接受追加的脸"
            )
        reason = _require_evidence(evidence, "link")
        kind, value = split_alias(alias)
        alias_id = f"{kind}:{value}"
        now = self._clock.now().isoformat(timespec="seconds")

        with transaction(self._conn):
            row = self._conn.execute(
                "SELECT user_id FROM user_links WHERE alias_id = ?", (alias_id,)
            ).fetchone()
            if row is not None:
                if row["user_id"] == user_id:
                    return target  # 幂等：同一张脸重复挂，不报错也不重复插
                raise ConflictError(
                    f"{alias_id} 已经挂在 {row['user_id']} 名下；"
                    "确认是同一个人的话请走 merge"
                )
            self._conn.execute(
                "INSERT INTO user_links (alias_id, user_id, kind, evidence, "
                "linked_by, linked_at) VALUES (?, ?, ?, ?, ?, ?)",
                (alias_id, user_id, kind, reason, linked_by, now),
            )
        return self.get(user_id)

    def merge(
        self,
        source_id: str,
        target_id: str,
        *,
        evidence: str,
        linked_by: str = "",
    ) -> User:
        """把 ``source`` 整个人并进 ``target``：脸全搬过去，source 行删掉。

        搬过来的每条 link 都在 evidence 里**追加**一行合并记录，原始证据保留 ——
        这是「可逆」的落点：将来要拆，能看见当初凭什么合的。
        """

        if source_id == target_id:
            raise ValidationError("不能把自己并进自己")
        source, target = self.get(source_id), self.get(target_id)
        if source.kind != target.kind:
            raise ValidationError(
                f"{source.kind} 不能并进 {target.kind}："
                "系统执行者和自然人不是同一种东西"
            )
        reason = _require_evidence(evidence, "merge")
        now = self._clock.now().isoformat(timespec="seconds")
        stamp = f"\n[merge {now} by {linked_by or 'system'}] {reason}"

        with transaction(self._conn):
            self._conn.execute(
                "UPDATE user_links SET user_id = ?, evidence = evidence || ? "
                "WHERE user_id = ?",
                (target_id, stamp, source_id),
            )
            self._conn.execute("DELETE FROM users WHERE id = ?", (source_id,))
        return self.get(target_id)

    def unlink(self, alias: str, *, new_primary: str | None = None) -> None:
        """拿下一张脸。

        拿掉主标识时必须同时指定新的主标识 —— **除非这是最后一张脸**：
        人马上要消失，没有「新的主标识」可给，要求它只会让人卡死在这里
        （一条永远无法执行的规则，等于没有规则）。
        """

        kind, value = split_alias(alias)
        alias_id = f"{kind}:{value}"
        row = self._conn.execute(
            "SELECT * FROM user_links WHERE alias_id = ?", (alias_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("alias", alias_id)
        owner = self.get(row["user_id"])
        now = self._clock.now().isoformat(timespec="seconds")

        with transaction(self._conn):
            total = self._conn.execute(
                "SELECT COUNT(*) AS n FROM user_links WHERE user_id = ?", (owner.id,)
            ).fetchone()["n"]
            # 主标识 + 还有别的脸 → 必须先指定接班人。
            # 主标识 + 最后一张脸 → 不做这项检查，直接连人删（下面 left == 0）。
            if alias_id == owner.primary_alias and total > 1:
                if new_primary is None:
                    raise ValidationError(
                        f"{alias_id} 是 {owner.display_name} 的主标识；"
                        "拿掉它必须同时用 new_primary 指定新的主标识"
                    )
                new_kind, new_value = split_alias(new_primary)
                new_primary_id = f"{new_kind}:{new_value}"
                if new_primary_id == alias_id:
                    raise ValidationError("新的主标识不能是要拿掉的那张脸")
                successor = self._conn.execute(
                    "SELECT 1 FROM user_links WHERE alias_id = ? AND user_id = ?",
                    (new_primary_id, owner.id),
                ).fetchone()
                if successor is None:
                    raise ValidationError(
                        f"{new_primary_id} 不在 {owner.display_name} 名下；"
                        "新的主标识必须是他已经有的另一张脸"
                    )
                self._conn.execute(
                    "UPDATE users SET primary_alias = ?, updated_at = ? WHERE id = ?",
                    (new_primary_id, now, owner.id),
                )
            elif new_primary is not None:
                # 最后一张脸还传接班人：人马上就没了，这个参数无从落地。
                # 静默忽略它比报错更坏 —— 调用方会以为「已经指定了接班人」。
                raise ValidationError(
                    f"{alias_id} 是 {owner.display_name} 仅剩的一张脸；"
                    "删完这个人就不在了，不需要也不接受新的主标识"
                )
            self._conn.execute("DELETE FROM user_links WHERE alias_id = ?", (alias_id,))
            left = self._conn.execute(
                "SELECT COUNT(*) AS n FROM user_links WHERE user_id = ?", (owner.id,)
            ).fetchone()["n"]
            if left == 0:
                self._conn.execute("DELETE FROM users WHERE id = ?", (owner.id,))
