"""参谋面板前端接入守卫（P2.1 / V1.258）。

后端端点 ``/api/advisor`` 已就位，本测试盯前端真接上了：today 分支拉报告、
挂参谋块、两组与周计数齐全，字段名与 ``serialize_advisor`` 投影一致。不允许
出现「端点立了、面板没消费」的半截接入。
"""

from __future__ import annotations

from freeagent.web.js_advisor import JS_ADVISOR
from freeagent.web.js_boot import JS_BOOT
from freeagent.web.page import INDEX_HTML

#: 服务层五个出处标签，前端必须都翻得出人话。
_SOURCES = ("promise_overdue", "wait_overdue", "today", "slip", "unscheduled")


def test_advisor_injected_into_page():
    assert "renderAdvisor" in INDEX_HTML
    assert "mountAdvisor" in INDEX_HTML
    assert "/api/advisor" in INDEX_HTML
    # 参谋块头部 / 分组样式类随 CSS 一起进页面。
    assert "advisor-head" in INDEX_HTML
    assert "advisor-group" in INDEX_HTML


def test_boot_today_branch_mounts_advisor():
    # today 分支在 renderList 之后挂参谋块；端点拉取在 js_advisor 里，
    # boot 只负责调用 mountAdvisor。
    assert "mountAdvisor(root" in JS_BOOT
    assert JS_ADVISOR.count("/api/advisor") == 1
    assert JS_BOOT.count("/api/advisor") == 0


def test_frontend_fields_match_payload():
    for field in ("task_id", "title", "source", "fact", "reason"):
        assert field in JS_ADVISOR
    for week_field in ("closed", "slips", "next", "unscheduled", "waiting"):
        assert week_field in JS_ADVISOR


def test_source_labels_cover_all_sources():
    for src in _SOURCES:
        assert src in JS_ADVISOR
