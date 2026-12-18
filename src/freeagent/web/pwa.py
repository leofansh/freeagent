"""可安装的网页（PWA）：manifest、图标、service worker。**零外部资源、零二进制资产。**

## 为什么是 PWA 而不是 App

App 的三张牌（常驻面板 / 直接操作 / 推送）已经分别由 Web、服务层、飞书承担
（设计方案 §〇.9）。剩下真正缺的只有一件小事：**手机上打开要像打开一个应用**
—— 有图标、全屏、不用每次敲地址。manifest 加一个 meta 就能给到这个，
而原生 App 要签名、审核、发版、兼容 iOS 26，那些成本换不来新能力。

## 图标是代码画的

仓库里没有 PNG 文件：图标由 :func:`icon_png` 用 ``zlib`` + ``struct`` 现画
（深底 + 白色对勾），按需生成、按尺寸缓存。理由与本包「零依赖」一致 ——
一张 512×512 的二进制图进了仓库就再也 diff 不出改了什么，而它不过是
两个矩形和一条折线。

## service worker **不缓存任何东西**

:data:`SW_JS` 只有一个空 ``fetch`` 监听。它存在的唯一理由是「可安装」
（Chrome 要求注册过带 fetch 处理器的 SW）。**刻意不缓存**：这套界面读的是
本机实时数据，缓存一层就等于给「你看到的是旧的」开一扇后门，而那种失效
不抛异常、只让人对着昨天的清单做今天的决定。

## 这一层不改变绑定策略

服务器仍只绑回环（``server.create_server`` 直接拒绝别的地址）。手机能不能
打开取决于有没有一条可达路径（隧道 / 同网反代），那是另一件事 ——
**「想装个图标」不该成为放宽 127.0.0.1 的理由**。
"""

from __future__ import annotations

import json
import struct
import zlib
from functools import lru_cache

__all__ = [
    "MANIFEST_PATH",
    "ICON_SIZES",
    "SW_PATH",
    "manifest_bytes",
    "icon_png",
    "icon_paths",
    "SW_JS",
]

MANIFEST_PATH = "/manifest.webmanifest"
SW_PATH = "/sw.js"

#: 144 给 iPad 主屏，180 是 iOS 的 apple-touch-icon，192/512 是 manifest 要求。
ICON_SIZES: tuple[int, ...] = (180, 192, 512)

#: 深底（与 `--ink` 同色系），白勾。
_BG = (28, 32, 39)
_INK = (255, 255, 255)
#: 勾的粗细（占边长的比例）与折线三点（归一化坐标，y 向下）。
_STROKE = 0.085
_POINTS = ((0.27, 0.52), (0.43, 0.68), (0.74, 0.30))


def icon_paths() -> dict[str, int]:
    """路径 → 尺寸。三条路由由 :mod:`server` 一次接完，不各写一遍。"""
    out = {f"/icon-{size}.png": size for size in ICON_SIZES}
    # iOS 只认 ``apple-touch-icon`` 这个固定名字（不看 manifest）。
    out["/apple-touch-icon.png"] = 180
    return out


def manifest_bytes() -> bytes:
    """``/manifest.webmanifest`` 的正文。

    ``display: standalone`` 是「装起来像应用」的全部内容；不写
    ``orientation``（横竖都该能用），不写 ``screenshots``（那要真实截图，
    编一张反而误导安装界面）。
    """
    payload = {
        "name": "值守 · 个人事务助手",
        "short_name": "值守",
        "description": "个人事务助手：记一条、看今天、问一句。",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f6f7f9",
        "theme_color": "#2f6f4f",
        "lang": "zh-CN",
        "icons": [
            {
                "src": f"/icon-{size}.png",
                "sizes": f"{size}x{size}",
                "type": "image/png",
                "purpose": "any maskable" if size >= 512 else "any",
            }
            for size in ICON_SIZES
            if size >= 192
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def _segment_distance(px: float, py: float, a, b) -> float:
    """点到线段的距离（浮点，调用方自己缩放到像素）。"""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    span = dx * dx + dy * dy
    if span <= 0.0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = ((px - ax) * dx + (py - ay) * dy) / span
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    qx, qy = ax + t * dx, ay + t * dy
    return ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5


@lru_cache(maxsize=8)
def icon_png(size: int) -> bytes:
    """画一张 ``size × size`` 的 PNG（RGB，无透明）。

    边缘做一步抗锯齿：先把「到折线的距离」换算成 0–1 的覆盖率，再按覆盖率
    在白与底之间插值。不这么做的话 180px 的图标上那条斜边全是台阶。
    """
    size = int(size)
    if size < 16 or size > 1024:
        raise ValueError(f"图标尺寸不合理：{size}")
    half = _STROKE / 2.0
    rows: list[bytes] = []
    for y in range(size):
        py = (y + 0.5) / size
        row = bytearray()
        for x in range(size):
            px = (x + 0.5) / size
            near = min(
                _segment_distance(px, py, _POINTS[0], _POINTS[1]),
                _segment_distance(px, py, _POINTS[1], _POINTS[2]),
            )
            # 覆盖率：距离越小于半宽，越白。1px 的软边足够。
            cover = (half - near) * size + 0.5
            cover = 0.0 if cover < 0.0 else (1.0 if cover > 1.0 else cover)
            row += bytes(
                int(round(_BG[i] + (_INK[i] - _BG[i]) * cover)) for i in range(3)
            )
        rows.append(bytes(row))
    raw = b"".join(b"\x00" + row for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def static_response(path: str) -> tuple[bytes, str] | None:
    """静态响应 ``(字节, Content-Type)``；不是这几条路就返回 ``None``。

    **不走令牌**：它们是「装到主屏」的公开资产，不含任何用户数据（图标是画
    出来的，manifest 只有名字与颜色）。放进 ``READ_ROUTES`` 反而不对 ——
    那张表是 JSON 端点，这里要给的是字节与各自的 Content-Type。

    图标**按需生成**（:func:`icon_png` 带缓存）：在 import 时把 512 那张画出来
    会让每次启动都白等一秒，而绝大多数进程一次都不会被请求图标。
    """
    if path == MANIFEST_PATH:
        return manifest_bytes(), "application/manifest+json; charset=utf-8"
    if path == SW_PATH:
        # 不缓存 SW：它将来真要改（比如加离线），旧副本会一直生效。
        return SW_JS.encode("utf-8"), "text/javascript; charset=utf-8"
    size = icon_paths().get(path)
    if size is not None:
        return icon_png(size), "image/png"
    return None


SW_JS = r"""// FreeAgent service worker —— 只有一个空 fetch 监听，**不缓存任何东西**。
//
// 它存在的唯一理由：Chrome 把「注册过带 fetch 处理器的 SW」当作可安装的
// 条件之一。这里刻意不写 caches.*：这套界面读的是本机实时数据，缓存一层
// 就等于让「昨天的那份清单」冒充今天，而那种错误不报错。
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
// 不调用 respondWith：请求照常走网络，SW 只是站在旁边。
self.addEventListener("fetch", () => {});
"""