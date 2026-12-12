"""身份表（V1.217 / schema v38）：一个人有几张脸，只有一处答案。

## 这个文件守的不是 CRUD，是四条规矩

- **认不出的脸不许被当成新人**：每次拼错都静默多出一个人，而多出来的人
  不出现在任何报错里，只会在某天「他怎么看不到自己的数据」时被发现。
- **已经在别人名下的脸不许被静默搬走**：两个人的数据混成一个，
  查询照常返回，答案是别人的 —— 这种错没有症状。
- **没有证据的合并不许落库**：断言要能回指「谁说的、凭什么」。
- **合并必须可逆**：搬过来的脸保留原始证据，追加一行合并记录。
"""

from __future__ import annotations

import pytest

from freeagent.app import App
from freeagent.domain import ConflictError, NotFoundError, ValidationError
from freeagent.services.principal import split_alias
from freeagent.storage import db


class TestAliasFormat:
    def test_splits_kind_and_value(self) -> None:
        assert split_alias("feishu:ou_abc") == ("feishu", "ou_abc")

    @pytest.mark.parametrize(
        "bad",
        ["", "ou_abc", "feishu:", ":ou_abc", "feishu:ou abc", "feisu:ou_abc"],
    )
    def test_rejects_malformed(self, bad: str) -> None:
        # 未知通道（feisu）也在拒绝之列：拼错通道 = 凭空多一张脸
        with pytest.raises(ValidationError):
            split_alias(bad)


class TestResolve:
    def test_create_then_resolve(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        assert app.principal.resolve("feishu:ou_zhang") == user

    def test_unknown_alias_is_none_not_a_new_user(self, app: App) -> None:
        assert app.principal.resolve("feishu:ou_nobody") is None
        assert app.principal.everyone() == ()

    def test_create_duplicate_alias_conflicts(self, app: App) -> None:
        app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ConflictError):
            app.principal.create("李四", "feishu:ou_zhang")


class TestLink:
    def test_two_faces_one_person(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "mos:1024", evidence="工号 1024，本人确认")
        assert app.principal.resolve("feishu:ou_zhang") == user
        assert app.principal.resolve("mos:1024") == user
        assert len(app.principal.aliases(user.id)) == 2

    def test_link_is_idempotent(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "mos:1024", evidence="工号 1024")
        app.principal.link(user.id, "mos:1024", evidence="工号 1024")
        assert len(app.principal.aliases(user.id)) == 2

    def test_link_refuses_to_steal_a_face(self, app: App) -> None:
        zhang = app.principal.create("张三", "feishu:ou_zhang")
        li = app.principal.create("李四", "mos:2048")
        # 把张三的主标识挂到李四名下：不是「加一张脸」，是「偷一张脸」
        with pytest.raises(ConflictError):
            app.principal.link(li.id, "feishu:ou_zhang", evidence="想合并")
        # 关键：拒绝之后，那张脸**还在原主名下**（没有半途搬走）
        assert app.principal.resolve("feishu:ou_zhang") == zhang
        assert app.principal.resolve("mos:2048") == li

    def test_link_requires_evidence(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ValidationError):
            app.principal.link(user.id, "mos:1024", evidence="   ")

    def test_system_actor_rejects_extra_faces(self, app: App) -> None:
        bot = app.principal.create("引擎", "cli:engine", kind="system")
        with pytest.raises(ValidationError):
            app.principal.link(bot.id, "feishu:ou_engine", evidence="给引擎挂个飞书")


class TestMerge:
    def test_merge_moves_faces_and_keeps_evidence(self, app: App) -> None:
        a = app.principal.create("张三", "feishu:ou_zhang")
        b = app.principal.create("张三(工号)", "mos:1024")
        app.principal.link(b.id, "phone:13800000000", evidence="本人报的手机号")

        merged = app.principal.merge(b.id, a.id, evidence="工号 1024 是张三")

        assert app.principal.resolve("mos:1024") == merged
        assert app.principal.resolve("phone:13800000000") == merged
        # source 行没了
        with pytest.raises(NotFoundError):
            app.principal.get(b.id)
        # 原始证据还在，且追加了合并记录（可逆的依据）
        link = next(
            x for x in app.principal.aliases(merged.id) if x.alias_id == "phone:13800000000"
        )
        assert "本人报的手机号" in link.evidence
        assert "[merge" in link.evidence
        assert "工号 1024 是张三" in link.evidence

    def test_merge_rejects_different_kinds(self, app: App) -> None:
        person = app.principal.create("张三", "feishu:ou_zhang")
        bot = app.principal.create("引擎", "cli:engine", kind="system")
        with pytest.raises(ValidationError):
            app.principal.merge(bot.id, person.id, evidence="并一起")

    def test_merge_rejects_self(self, app: App) -> None:
        a = app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ValidationError):
            app.principal.merge(a.id, a.id, evidence="自己并自己")


class TestUnlink:
    def test_unlink_non_primary(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "mos:1024", evidence="工号")
        app.principal.unlink("mos:1024")
        assert app.principal.resolve("mos:1024") is None
        assert app.principal.get(user.id).primary_alias == "feishu:ou_zhang"

    def test_unlink_primary_needs_a_successor(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "mos:1024", evidence="工号")
        with pytest.raises(ValidationError):
            app.principal.unlink("feishu:ou_zhang")
        # 拒绝之后什么都没变
        assert app.principal.get(user.id).primary_alias == "feishu:ou_zhang"

    def test_unlink_primary_with_successor(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "mos:1024", evidence="工号")
        app.principal.unlink("feishu:ou_zhang", new_primary="mos:1024")
        assert app.principal.get(user.id).primary_alias == "mos:1024"
        assert app.principal.resolve("feishu:ou_zhang") is None

    def test_successor_must_already_belong_to_him(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.link(user.id, "phone:13800000000", evidence="本人报的手机号")
        other = app.principal.create("李四", "mos:2048")
        with pytest.raises(ValidationError):
            app.principal.unlink("feishu:ou_zhang", new_primary="mos:2048")
        assert app.principal.get(user.id).primary_alias == "feishu:ou_zhang"
        assert app.principal.get(other.id).primary_alias == "mos:2048"

    def test_last_face_rejects_a_successor(self, app: App) -> None:
        # 人马上就要消失，指定接班人无从落地 —— 报错而不是静默忽略
        user = app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ValidationError):
            app.principal.unlink("feishu:ou_zhang", new_primary="mos:2048")
        assert app.principal.get(user.id).primary_alias == "feishu:ou_zhang"

    def test_unlink_last_face_removes_the_person(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.unlink("feishu:ou_zhang")
        with pytest.raises(NotFoundError):
            app.principal.get(user.id)
        assert app.principal.everyone() == ()

    def test_unlink_unknown_alias(self, app: App) -> None:
        with pytest.raises(NotFoundError):
            app.principal.unlink("feishu:ou_nobody")


class TestEnsure:
    def test_ensure_is_idempotent(self, app: App) -> None:
        user, created = app.principal.ensure("feishu:ou_a", evidence="飞书白名单")
        assert created is True
        again, created_again = app.principal.ensure("feishu:ou_a", evidence="飞书白名单")
        assert created_again is False
        assert again.id == user.id
        assert len(app.principal.everyone()) == 1

    def test_ensure_keeps_the_given_evidence(self, app: App) -> None:
        user, _ = app.principal.ensure(
            "feishu:ou_a", evidence="飞书白名单（config.allowed_users）"
        )
        link = app.principal.aliases(user.id)[0]
        assert "飞书白名单" in link.evidence


class TestBootstrap:
    """飞书启动时把白名单登记成人（V1.218）。

    这组测试守的是「建人只发生在启动这一处」：白名单是**人写死的配置**，
    所以建人有依据；消息路径不建人，否则拼错一次就多一个人。
    """

    def test_registers_every_whitelisted_face(self, app: App) -> None:
        from freeagent.feishu.bridge import bootstrap_principals

        created = bootstrap_principals(app, ["ou_a", "ou_b"])
        assert len(created) == 2
        assert app.principal.resolve("feishu:ou_a") is not None
        assert app.principal.resolve("feishu:ou_b") is not None

    def test_running_twice_creates_nobody(self, app: App) -> None:
        from freeagent.feishu.bridge import bootstrap_principals

        bootstrap_principals(app, ["ou_a"])
        assert bootstrap_principals(app, ["ou_a"]) == ()
        assert len(app.principal.everyone()) == 1

    def test_blank_entries_are_skipped(self, app: App) -> None:
        from freeagent.feishu.bridge import bootstrap_principals

        assert bootstrap_principals(app, ["", "   "]) == ()
        assert app.principal.everyone() == ()

    def test_unknown_channel_is_not_guessed(self, app: App) -> None:
        # 带未知前缀的白名单条目原样交给 split_alias 报错，不在这里猜
        from freeagent.feishu.bridge import bootstrap_principals

        with pytest.raises(ValidationError):
            bootstrap_principals(app, ["wechat:abc"])


class TestSchema:
    def test_v38_tables_exist(self, app: App) -> None:
        names = {
            r["name"]
            for r in app.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"users", "user_links"} <= names

    def test_v45_name_events_table_exists(self, app: App) -> None:
        names = {
            r["name"]
            for r in app.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "user_name_events" in names

    def test_reconcile_restores_missing_final_table(self, tmp_path) -> None:
        """版本号已最新、中途迁移未落表导致缺终态表时，migrate 对账补回。"""
        conn = db.connect(tmp_path / "agent.db")
        db.migrate(conn)
        conn.execute("DROP TABLE user_name_events")
        conn.commit()

        # 版本号仍停在 45，再跑一次 migrate（循环空转，靠对账兜底）。
        db.migrate(conn)
        names = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "user_name_events" in names
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


class TestRename:
    def test_rename_by_alias_updates_display_name(self, app: App) -> None:
        app.principal.ensure("feishu:ou_zhang", evidence="飞书白名单")
        user = app.principal.rename_by_alias(
            "feishu:ou_zhang", "范里", evidence="本人自报"
        )
        assert user.display_name == "范里"
        assert app.principal.resolve("feishu:ou_zhang").display_name == "范里"

    def test_event_keeps_old_and_new(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        app.principal.rename(user.id, "李四", evidence="更正为登记名")
        events = app.principal.name_events(user.id)
        assert len(events) == 1
        assert events[0]["old_name"] == "张三"
        assert events[0]["new_name"] == "李四"
        assert "更正为登记名" in events[0]["evidence"]

    def test_rename_requires_evidence(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ValidationError):
            app.principal.rename(user.id, "李四", evidence="   ")

    def test_rename_rejects_empty_name(self, app: App) -> None:
        user = app.principal.create("张三", "feishu:ou_zhang")
        with pytest.raises(ValidationError):
            app.principal.rename(user.id, "  ", evidence="空名不算")

    def test_rename_rejects_system_actor(self, app: App) -> None:
        bot = app.principal.create("引擎", "cli:engine", kind="system")
        with pytest.raises(ValidationError):
            app.principal.rename(bot.id, "机器人", evidence="给引擎改名")

    def test_unknown_alias_is_not_created(self, app: App) -> None:
        with pytest.raises(NotFoundError):
            app.principal.rename_by_alias("feishu:ou_nobody", "范里", evidence="自报")
        assert app.principal.everyone() == ()
