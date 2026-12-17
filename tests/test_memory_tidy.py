# -*- coding: utf-8 -*-
"""口语版记忆整理（V1.507）：只摆不动，编号与档案同一份。"""
from __future__ import annotations

from datetime import datetime

from freeagent.app import build_app
from freeagent.services.clock import FrozenClock


def _app(tmp_path):
    clock = FrozenClock(datetime(2026, 12, 17, 9, 0))
    app = build_app(tmp_path / "m.db", clock=clock)
    app.memory.add("我今年重点是拿下华东客户", kind="目标")
    app.memory.add("汇报要短，先给结论", kind="偏好")
    app.memory.add("以后报价单一律发给财务", kind="约定")
    app.memory.add("不要叫我范总，叫我里哥", kind="偏好")
    clock.advance(days=120)
    return app, clock


class TestMemoryTidy:
    def test_整理了只摆不动且用档案序号(self, tmp_path):
        app, clock = _app(tmp_path)
        try:
            before = [e.content for e in app.memory.list_oldest_first()]
            reply = app.chat.respond("帮我整理一下记忆")
            assert "整理清单" in reply.text
            assert "第 1 条「汇报要短，先给结论」" in reply.text
            assert "删掉档案里第 N 条" in reply.text
            assert "档案里第 N 条还留着" in reply.text
            after = [e.content for e in app.memory.list_oldest_first()]
            assert after == before, "只摆不动：一条都不许删"
        finally:
            app.close()

    def test_问句变体也认(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            for saying in ("记忆里有什么该清理的？", "记忆里哪些好久没用了"):
                reply = app.chat.respond(saying)
                assert "整理清单" in reply.text, saying
        finally:
            app.close()

    def test_内容相近成对摆出来(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            app.memory.add("汇报要短，先给结论", kind="偏好")
            reply = app.chat.respond("整理一下记忆")
            assert "内容相近的" in reply.text
            assert "相近度" in reply.text
        finally:
            app.close()

    def test_挺干净就直说干净(self, tmp_path):
        clock = FrozenClock(datetime(2026, 12, 17, 9, 0))
        app = build_app(tmp_path / "c.db", clock=clock)
        try:
            app.memory.add("汇报要短，先给结论", kind="偏好")
            reply = app.chat.respond("整理一下记忆")
            assert "挺干净" in reply.text
        finally:
            app.close()

    def test_空档案如实说(self, tmp_path):
        app = build_app(tmp_path / "e.db", clock=FrozenClock(datetime(2026, 12, 17, 9, 0)))
        try:
            reply = app.chat.respond("整理一下记忆")
            assert "还没记过任何东西" in reply.text
        finally:
            app.close()

    def test_没接记忆如实说(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            app.chat._memory = None
            reply = app.chat.respond("整理一下记忆")
            assert "没接上" in reply.text
        finally:
            app.close()

    def test_确认还留着后退出候选(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            # 档案顺序：偏好 1 汇报 / 2 不要叫，目标 3，约定 4
            reply = app.chat.respond("档案里第 1 条还留着")
            assert "第 1 条还留着" in reply.text
            assert "汇报要短，先给结论" in reply.text
            assert len(app.memory.list_oldest_first()) == 4, "确认不删、不改内容"
            report = app.memory.review_candidates()
            assert all(r.entry.content != "汇报要短，先给结论" for r in report.candidates)
        finally:
            app.close()

    def test_越界编号澄清(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            reply = app.chat.respond("档案里第 99 条还留着")
            assert "没有这一条" in reply.text
        finally:
            app.close()

    def test_删字仍走删除不是确认(self, tmp_path):
        app, _ = _app(tmp_path)
        try:
            reply = app.chat.respond("删掉档案里第 2 条")
            assert "删掉了：不要叫我范总" in reply.text
            assert len(app.memory.list_oldest_first()) == 3
        finally:
            app.close()