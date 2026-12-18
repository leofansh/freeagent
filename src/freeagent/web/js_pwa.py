"""把页面注册成可安装的应用（V1.511）。

一条规则：**注册失败不报错、也不提示**。装不上就还是网页 —— 这不是功能
缺失，是浏览器版本/网络不够。为这件事弹一句 toast 只会让人以为坏了。

``/sw.js`` 是空实现（见 ``web/pwa.py``）：注册它只为过「可安装」这一关，
它不缓存任何东西，所以这里也不必处理「有新版本，请刷新」那种流程。
"""

from __future__ import annotations

__all__ = ["JS_PWA"]

JS_PWA = r"""
// PWA（V1.511）：把界面装到主屏。SW 不缓存，因此不需要更新流程。
if ("serviceWorker" in navigator && location.protocol.startsWith("http")) {
  navigator.serviceWorker.register("/sw.js").catch(() => {
    // 装不上就还是网页 —— 不提示、不重试、不影响任何功能。
  });
}
"""