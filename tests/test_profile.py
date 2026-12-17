# -*- coding: utf-8 -*-
"""个人档案（V1.506）：对话里摊开「你了解我什么」并可按序号删错。"""
from __future__ import annotations

from datetime import datetime

from freeagent.app import build_app
from freeagent.services.clock import FrozenClock


def _app(tmp_path):
    app = build_app(tmp_path / "p.db", clock=FrozenClock(datetime(2026, 12, 17, 9, 0)))
    app.memory.add("我今年重点是拿下华东客户", kind="目标")
    app.memory.add("汇报要短，先给结论", kind="偏好")
    app.memory.add("以后报价单一律发给财务", kind="约定")
    app.memory.add("不要叫我范总，叫我里哥", kind="偏好")
    return app


class TestProfileAsk:
    def test_你了解我什么_分组列出全部(self, tmp_path):
        app = _app(tmp_path)
        try:
            reply = app.chat.respond("你了解我什么")
            assert "共 4 条" in reply.text
            assert "【偏好】" in reply.text and "【目标】" in reply.text and "【约定】" in reply.text
            # 偏好组排在目标组前面，组内保持老的在先
            assert reply.text.index("汇报要短") < reply.text.index("不要叫我范总")
            assert reply.text.index("【偏好】") < reply.text.index("【目标】")
            assert "删掉档案里第" in reply.text
        finally:
            app.close()

    def test_你记得我什么_也走档案(self, tmp_path):
        app = _app(tmp_path)
        try:
            reply = app.chat.respond("你记得我什么")
            assert "我记着的关于你的" in reply.text
        finally:
            app.close()

    def test_规矩清单照旧只列约定偏好(self, tmp_path):
        app = _app(tmp_path)
        try:
            app.memory.add("张三是我最重要的客户", kind="修正")
            reply = app.chat.respond("你记住了什么")
            assert "你定过的规矩" in reply.text
            assert "张三是我最重要的客户" not in reply.text
        finally:
            app.close()

    def test_空档案说不慌(self, tmp_path):
        app = build_app(tmp_path / "e.db", clock=FrozenClock(datetime(2026, 12, 17, 9, 0)))
        try:
            reply = app.chat.respond("我的档案")
            assert "什么都没记下" in reply.text
        finally:
            app.close()

    def test_没接记忆如实说(self, tmp_path):
        app = _app(tmp_path)
        try:
            app.chat._memory = None
            reply = app.chat.respond("你了解我什么")
            assert "没接上" in reply.text
        finally:
            app.close()


class TestProfileForget:
    def test_按档案序号删且同一份计算(self, tmp_path):
        app = _app(tmp_path)
        try:
            # 偏好两条在前（1 汇报要短，2 不要叫范总），目标第 3
            reply = app.chat.respond("删掉档案里第 2 条")
            assert "删掉了：不要叫我范总，叫我里哥" in reply.text
            left = [e.content for e in app.memory.list_oldest_first()]
            assert "不要叫我范总，叫我里哥" not in left
            assert len(left) == 3
        finally:
            app.close()

    def test_越界澄清不猜(self, tmp_path):
        app = _app(tmp_path)
        try:
            reply = app.chat.respond("删掉档案里第 9 条")
            assert "没有这一条" in reply.text
            assert len(app.memory.list_oldest_first()) == 4
        finally:
            app.close()

    def test_不带档案二字仍归规矩那条(self, tmp_path):
        # 「忘掉第 2 条」只认规矩清单，不能顺手删到档案里的目标
        app = _app(tmp_path)
        try:
            before = len(app.memory.list_oldest_first())
            reply = app.chat.respond("忘掉第 2 条")
            assert "忘掉了：" in reply.text
            assert "以后报价单一律发给财务" in reply.text
            assert len(app.memory.list_oldest_first()) == before - 1
        finally:
            app.close()

    def test_只是问不删(self, tmp_path):
        app = _app(tmp_path)
        try:
            reply = app.chat.respond("档案里第2条是什么")
            assert "删掉" not in reply.text or "删掉档案" in reply.text
            assert len(app.memory.list_oldest_first()) == 4
        finally:
            app.close()