"""窄屏断点（V1.511）：手机浏览器上「能用」，而不是「能看」。

## 只覆盖、不改写

所有规则都在 ``@media (max-width: 760px)`` 里，且只调**布局与尺寸**
（padding / 换行 / 溢出 / 触控尺寸），不改任何颜色与信息层级 —— 桌面上看到的
东西，手机上一个不少、一个不多。这与「视图切换只是换个角度读同一份数据」
是同一条纪律：窄屏不该变成另一套界面。

## 四条踩过的坑，写在这里免得再踩

1. **导航一行横滑，不折成三排**。原本 ``flex-wrap: wrap``，手机上 8 个入口
   折成三排，正文被推到半屏以下 —— 第一屏看不到内容，等于打开就要滑。
2. **输入框字号必须 ≥16px**。iOS Safari 对 ``font-size < 16px`` 的输入框
   会在获得焦点时整页放大，而那一放大用户再也缩不回去。
3. **三栏外壳改成上下排**。``.chat-shell`` 是左栏 210 / 中栏 / 右栏 260 的
   横向 flex，手机宽度下中栏被压到 100px 以下（文字逐字竖排）。
4. **高度用 ``100dvh`` 不用 ``100vh``**。手机浏览器的地址栏会伸缩，
   ``100vh`` 是最高的那一档，结果输入栏藏在工具栏底下。
"""

from __future__ import annotations

__all__ = ["STYLE_MOBILE_CSS"]

STYLE_MOBILE_CSS = r"""  @media (max-width: 760px) {
    .wrap { padding: 14px 12px calc(56px + env(safe-area-inset-bottom)); }
    .wrap:has(.chat-shell) { padding: 10px 8px calc(10px + env(safe-area-inset-bottom)); }
    h1 { font-size: 18px; }
    nav {
      flex-wrap: nowrap; overflow-x: auto; gap: 4px; margin: 12px 0;
      padding-bottom: 2px; scrollbar-width: none;
    }
    nav::-webkit-scrollbar { display: none; }
    nav .spacer { display: none; }
    nav button, .btn { flex: none; padding: 8px 14px; font-size: 14px; }
    .menu-pop { left: auto; right: 0; max-width: calc(100vw - 24px); }
    .card { padding: 14px 14px; }
    dl { grid-template-columns: 76px 1fr; }
    .chat-shell { flex-direction: column; height: calc(100dvh - 132px); gap: 8px; }
    .chat-rail, .chat-side { width: auto; max-height: 38vh; }
    .msg .bubble { max-width: 88%; }
    #chatinput, input, textarea, select { font-size: 16px; }
    table { display: block; width: 100%; overflow-x: auto; }
    .disclaimer { max-width: none; }
  }
"""