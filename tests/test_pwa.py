"""装到主屏 + 窄屏可用（V1.511）。

四条守的东西，每条对应一个真实会坏的形状：

1. **三条静态路由真的在**（manifest / 图标 / service worker）—— 少了任何一条，
   表现都是「页面正常、但装不上」，浏览器只在控制台留一句话；
2. **图标是合法 PNG 且尺寸对**（IHDR 里的宽高）—— 画错的大小在安装界面里
   是拉伸的方图，肉眼不报错；
3. **service worker 一个缓存都不写** —— 这套界面读的是实时数据，缓存一层
   就等于让昨天那份清单冒充今天；
4. **窄屏断点进了页面，且排在最后** —— 顺序反了它压不住桌面尺寸，
   而那种失败在桌面上完全看不出来。
"""

from __future__ import annotations

import json
import re
import struct
import threading
from http.client import HTTPConnection

import pytest

from freeagent.app import App
from freeagent.web import pwa
from freeagent.web.page import INDEX_HTML
from freeagent.web.server import create_server
from freeagent.web.session import SESSION_HEADER, SESSION_TOKEN


@pytest.fixture()
def served(app: App):
    server = create_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def get(addr: str, path: str):
    host, port = addr.split(":")
    conn = HTTPConnection(host, int(port), timeout=10)
    try:
        conn.request("GET", path, headers={SESSION_HEADER: SESSION_TOKEN})
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), res.read()
    finally:
        conn.close()


def png_size(raw: bytes) -> tuple[int, int]:
    """从 IHDR 读宽高。**用真的解析器**，不是查一眼签名。"""
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "不是 PNG"
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


class TestStaticRoutes:
    def test_manifest_is_served_as_json(self, served):
        status, headers, body = get(served, "/manifest.webmanifest")
        assert status == 200
        assert "manifest+json" in headers["Content-Type"]
        payload = json.loads(body.decode("utf-8"))
        assert payload["display"] == "standalone", "不然装起来还是浏览器窗口"
        assert payload["start_url"] == "/"
        assert payload["name"] and payload["short_name"]

    def test_manifest_lists_the_icons_it_serves(self, served):
        _s, _h, body = get(served, "/manifest.webmanifest")
        icons = json.loads(body.decode("utf-8"))["icons"]
        sizes = {icon["sizes"] for icon in icons}
        assert {"192x192", "512x512"} <= sizes
        for icon in icons:
            status, headers, raw = get(served, icon["src"])
            assert status == 200, icon["src"]
            assert headers["Content-Type"] == "image/png"
            assert png_size(raw) == tuple(int(n) for n in icon["sizes"].split("x"))

    def test_apple_touch_icon_is_a_real_png(self, served):
        """iOS 只认这个固定名字，尺寸 180 —— 它不看 manifest。"""
        status, _headers, raw = get(served, "/apple-touch-icon.png")
        assert status == 200
        assert png_size(raw) == (180, 180)

    def test_service_worker_is_served(self, served):
        status, headers, body = get(served, "/sw.js")
        assert status == 200
        assert "javascript" in headers["Content-Type"]
        assert 'addEventListener("fetch"' in body.decode("utf-8")

    def test_unknown_static_path_is_still_404(self, served):
        assert get(served, "/icon-999.png")[0] == 404


class TestServiceWorkerDoesNotCache:
    @staticmethod
    def _code_only() -> str:
        """去掉注释再判 —— 注释里写着「刻意不写 caches」，那是说明不是实现。"""
        return "\n".join(
            line for line in pwa.SW_JS.splitlines() if not line.strip().startswith("//")
        )

    def test_no_cache_api_anywhere(self):
        """**一个缓存都不许写**。这条守的是「看到的是旧清单」那类错 —— 它不报错。"""
        assert "caches" not in self._code_only()
        assert "CacheStorage" not in self._code_only()

    def test_fetch_handler_never_responds(self):
        """空 fetch 监听 = 请求照常走网络；写了 respondWith 就有第二份响应源。"""
        assert "respondWith" not in self._code_only()


class TestPageWiring:
    def test_page_points_at_the_manifest(self):
        assert 'rel="manifest"' in INDEX_HTML
        assert "/manifest.webmanifest" in INDEX_HTML

    def test_ios_metas_are_present(self):
        # iOS 不看 manifest 的 display，只认这条 meta。
        assert 'name="apple-mobile-web-app-capable"' in INDEX_HTML
        assert 'name="apple-mobile-web-app-title"' in INDEX_HTML

    def test_service_worker_registration_is_in_the_single_script(self):
        # 页面只许一块脚本（tests/test_web.py 的守卫），注册也必须在里面。
        assert INDEX_HTML.count("<script>") == 1
        assert 'serviceWorker.register("/sw.js")' in INDEX_HTML

    def test_csp_allows_manifest_and_worker(self):
        """``default-src 'none'`` 会把这两样一起挡掉，而失败只在控制台。"""
        from freeagent.web.server import CSP

        assert "manifest-src 'self'" in CSP
        assert "worker-src 'self'" in CSP
        # 地基不动：其余仍旧一律不放。
        assert CSP.startswith("default-src 'none'")


class TestNarrowScreen:
    def test_breakpoint_is_in_the_page(self):
        assert "@media (max-width: 760px)" in INDEX_HTML

    def test_it_is_assembled_last(self):
        """拼在最后才压得住桌面尺寸 —— 顺序反了等于没写。"""
        from freeagent.web.style_chat_plain import STYLE_CHAT_PLAIN_CSS
        from freeagent.web.style_mobile import STYLE_MOBILE_CSS

        assert INDEX_HTML.index(STYLE_CHAT_PLAIN_CSS) < INDEX_HTML.index(STYLE_MOBILE_CSS)

    def test_touch_targets_and_io_zoom(self):
        """输入框字号 ≥16px：否则 iOS 一聚焦就整页放大，用户缩不回来。"""
        css = INDEX_HTML[INDEX_HTML.index("@media (max-width: 760px)"):]
        assert "font-size: 16px" in css
        assert "100dvh" in css, "用 100dvh，不然输入栏藏在手机工具栏底下"

    def test_nav_scrolls_instead_of_wrapping(self):
        """导航折成三排会把正文推到半屏以下 —— 打开就要滑，等于白装。"""
        css = INDEX_HTML[INDEX_HTML.index("@media (max-width: 760px)"):]
        assert "overflow-x: auto" in css


class TestIconDrawing:
    def test_sizes_are_exact(self):
        for size in pwa.ICON_SIZES:
            assert png_size(pwa.icon_png(size)) == (size, size)

    def test_is_deterministic_and_cached(self):
        assert pwa.icon_png(192) is pwa.icon_png(192), "同一尺寸该命中缓存"

    def test_rejects_absurd_sizes(self):
        with pytest.raises(ValueError):
            pwa.icon_png(4)

    def test_no_binary_assets_in_the_repo(self):
        """图标是画出来的：仓库里不该有 png 文件（它 diff 不出改了什么）。"""
        from pathlib import Path

        root = Path(pwa.__file__).resolve().parents[3]
        assert not list((root / "src").rglob("*.png"))