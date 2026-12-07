"""导航收敛的静态守卫（V1.119 起，V1.193 重新收口）。

一级只留日常高频（对话 / 今天 / 事务），低频收进「更多」。
V1.193 把「更多」从 **12 个平级入口** 收到 **6 项**：记忆的四个侧面、事务的
三个状态、回顾两件各自合成一个组页（进去页内分段），下拉只列组页 + 真正
独立的三页。守的就是这个形状：

- 菜单里**不许**再出现那 9 个具体视图名（它们仍是可用 view，只是不再是入口）
- 每个组页的段必须覆盖全原来的视图（合成不是删掉）
- 分段条 ``#groupbar`` 必须在 ``#root`` **之前** —— 段函数进场会清空 ``#root``，
  条子放里面第一段就把它冲掉了
- 聚合角标挂在「等着的」与「更多」两处

真机开合走 ``tests/manual/ui_walkthrough.py``。
"""
from __future__ import annotations

import re

from freeagent.web.js_boot import JS_BOOT
from freeagent.web.js_nav import JS_NAV
from freeagent.web.js_nav_groups import JS_NAV_GROUPS
from freeagent.web.markup import PAGE_MARKUP
from freeagent.web.page import INDEX_HTML
from freeagent.web.style_nav import STYLE_NAV_CSS

PRIMARY_VIEWS = {"chat", "today", "all"}
# V1.193 之后下拉里实际列出的入口。
MENU_VIEWS = {"know", "review", "owing", "services", "feishu", "settings"}
# 下拉内的三层分组：标签只做视线分组，不是可点视图。
MENU_GROUPS = {
    "我的": {"know", "review", "owing"},
    "运行": {"services", "feishu"},
    "系统": {"settings"},
}
# 组页内部的段 —— 全是原来的视图名，一个没删，只是不再是平级入口。
GROUP_PARTS = {
    "know": {"harness", "model", "roles", "contacts"},
    "review": {"week", "closed"},
    "owing": {"promises", "pending", "nudge"},
}


def _views_in(fragment: str) -> set[str]:
    return set(re.findall(r'data-view="([a-z]+)"', fragment))


def _pop_fragment() -> str:
    """下拉浮层内部那一段（more-pop 开标签到它的闭合 </div>）。

    浮层里有分组 ``<div class="menu-group">``，嵌套 div 不能按第一个
    ``</div>`` 截断 —— 否则第一组之后的按钮会被切掉。这里按 div 配平取整段。
    """
    after = PAGE_MARKUP.split('id="more-pop"', 1)[1]
    depth = 1
    pos = 0
    while depth:
        open_i = after.find("<div", pos)
        close_i = after.find("</div>", pos)
        if close_i == -1:
            break
        if open_i != -1 and open_i < close_i:
            depth += 1
            pos = open_i + 4
        else:
            depth -= 1
            pos = close_i + 6
    return after[: pos - 6]


class TestPrimaryEntries:
    def test_primary_views_stay_at_top_level(self):
        for view in PRIMARY_VIEWS:
            assert f'data-view="{view}"' in PAGE_MARKUP, f"一级入口缺 {view}"

    def test_primary_views_are_not_inside_the_menu(self):
        leaked = PRIMARY_VIEWS & _views_in(_pop_fragment())
        assert not leaked, f"一级视图被收进了下拉：{leaked}"

    def test_more_menu_button_exists(self):
        assert 'id="more-btn"' in PAGE_MARKUP
        assert 'id="more-pop"' in PAGE_MARKUP


class TestMenuStaysShort:
    """下拉长度本身是守卫：12 项那堵墙不许回来。"""

    def test_menu_lists_exactly_the_six_entries(self):
        in_menu = _views_in(_pop_fragment())
        assert in_menu == MENU_VIEWS, f"下拉项与登记不符：{in_menu}"
        assert len(in_menu) == 6, (
            "下拉只该有 6 项：三个组页 + 后台服务 / 飞书通道 / 设置。"
            "再多就是从「找一件事」变回「逛所有页」"
        )

    def test_merged_views_are_not_menu_entries(self):
        merged = set().union(*GROUP_PARTS.values())
        leaked = merged & _views_in(_pop_fragment())
        assert not leaked, f"这些视图已并进组页，不该再平级列出：{leaked}"

    def test_no_removed_pages_come_back(self):
        """V1.185 / V1.186：工作台与委派总览两页已整页删除。"""
        for gone in ("workbench", "oc"):
            assert f'data-view="{gone}"' not in PAGE_MARKUP, f"{gone} 页被加回导航了"
            assert f'"{gone}"' not in JS_NAV, f"{gone} 被写回 MENU_VIEWS"
            assert f'view === "{gone}"' not in JS_BOOT, f"boot 又开始分发 {gone}"


class TestMenuGroups:
    def test_all_group_labels_present(self):
        for label in MENU_GROUPS:
            assert f'<div class="menu-group">{label}</div>' in PAGE_MARKUP

    def test_views_land_in_the_right_group(self):
        pop = _pop_fragment()
        segments = re.split(r'<div class="menu-group">([^<]+)</div>', pop)
        by_label: dict[str, set[str]] = {}
        for i in range(1, len(segments) - 1, 2):
            by_label[segments[i]] = _views_in(segments[i + 1])
        assert set(by_label) == set(MENU_GROUPS)
        for label, views in MENU_GROUPS.items():
            assert by_label.get(label) == views, f"分组「{label}」归属不符：{by_label.get(label)}"

    def test_groups_union_equals_menu_views(self):
        assert set().union(*MENU_GROUPS.values()) == MENU_VIEWS


class TestGroupPages:
    """合成不是删掉：每组必须把原来的视图都接上。"""

    def test_each_group_covers_its_original_views(self):
        for group, parts in GROUP_PARTS.items():
            for view in parts:
                assert f'"{view}"' in JS_NAV_GROUPS, f"组 {group} 丢了 {view}"

    def test_group_pages_call_existing_renderers(self):
        # 一段 = 原来那个 render 函数，不另写一份页面
        for fn in ("renderHarness", "renderModel", "renderRoles", "renderContacts",
                   "renderWeek", "renderPromises", "renderPending", "renderNudge"):
            assert f"{fn}(" in JS_NAV_GROUPS, f"组页没有复用 {fn}"

    def test_groupbar_sits_outside_root(self):
        bar = PAGE_MARKUP.index('id="groupbar"')
        root = PAGE_MARKUP.index('id="root"')
        assert bar < root, (
            "分段条必须在 #root 之前：段函数进场先清空 #root，条子放里面会被第一段冲掉"
        )

    def test_boot_dispatches_groups_before_legacy_branches(self):
        assert "groupIsActive(view)" in JS_BOOT
        assert "await loadGroup(view)" in JS_BOOT
        assert "hideGroupBar()" in JS_BOOT
        # 组分支要在老分支之前，否则组名落到最后一个 else（画成未结束事务列表）
        assert JS_BOOT.index("groupIsActive(view)") < JS_BOOT.index('view === "settings"')

    def test_legacy_views_remain_loadable(self):
        # 视图名一个没删：深链 / 脚本 / 旧测试仍能直接 load 它们
        for view in ("harness", "model", "roles", "contacts", "week", "closed",
                     "promises", "pending", "nudge"):
            assert f'"{view}"' in JS_NAV, f"{view} 从 MENU_VIEWS（选中态）里丢了"

    def test_modules_are_assembled(self):
        assert "const NAV_GROUPS" in INDEX_HTML
        assert "function loadGroup" in INDEX_HTML
        assert "const MENU_VIEWS" in INDEX_HTML
        assert "function closeMore" in INDEX_HTML


class TestMenuBadge:
    def test_more_button_carries_aggregate_badge(self):
        assert 'id="b-more"' in PAGE_MARKUP
        assert 'setBadge("b-more"' in JS_BOOT
        assert "s.promises_overdue" in JS_BOOT
        assert "s.pending" in JS_BOOT
        assert "s.nudge" in JS_BOOT

    def test_owing_entry_carries_aggregate_badge(self):
        # 三个计数合成一个入口后，角标也只剩一处 —— 否则展开后还是三个红点
        assert 'id="b-owing"' in PAGE_MARKUP
        assert 'setBadge("b-owing"' in JS_BOOT

    def test_old_per_item_badges_are_gone(self):
        for badge in ("b-promises", "b-pending", "b-nudge"):
            assert f'id="{badge}"' not in PAGE_MARKUP, (
                f"{badge} 是三个平级入口时代的角标，收成「等着的」后不该再挂"
            )


class TestMenuLooksPlain:
    def test_menu_items_are_not_pills(self):
        # 12 个描边胶囊叠起来就是一堵墙（V1.193 去掉的正是这个）
        css = STYLE_NAV_CSS
        assert ".menu-pop button {" in css
        assert "border-color: transparent" in css


class TestRefreshIsActionNotView:
    def test_refresh_button_has_no_view_binding(self):
        refresh_line = next(
            line for line in PAGE_MARKUP.splitlines() if 'id="refresh"' in line
        )
        assert "data-view" not in refresh_line, "刷新是动作按钮，不该被当成视图"


class TestHiddenAttributeRespected:
    def test_hidden_reset_rule_present(self):
        assert "[hidden]" in STYLE_NAV_CSS
        assert "display: none !important" in STYLE_NAV_CSS
