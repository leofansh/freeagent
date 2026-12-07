"""设置页折叠清单的样式（V1.195）。

为什么单开一个文件：`style.py` 正好 250 行（`TestWebPackageStaysSmall`），而设置
这一套是**新的呈现形状**（一行一组、右侧现值、点开才见控件），不是给已有元素换个
观感 —— 那类才该走 `style_chat_plain.py` 那种覆盖层。这里放新类名，跟谁都不冲突。

审美沿用 V1.192 的判据：无描边、层级靠底色与留白，不让每条线都喊「我是个框」。
"""
from __future__ import annotations

__all__ = ["STYLE_SETTINGS_CSS"]

STYLE_SETTINGS_CSS = r"""
  /* 设置页：一行一组，右侧现值（V1.195） */
  /* 6px 在 1440 宽下还看得出是「几条」，更宽时行高没变、缝却没变，
     五条白卡会连成一整片 —— 宽屏上靠 8px 才留得住「一行一组」的读法。 */
  .setg { margin-bottom: 8px; }
  .setg > summary {
    display: flex; align-items: center; gap: 10px;
    padding: 12px 14px; background: var(--card);
    border-radius: var(--radius); cursor: pointer; list-style: none;
  }
  .setg > summary::-webkit-details-marker { display: none; }
  .setg-t { font-size: 13px; font-weight: 600; color: var(--ink); flex: 0 0 auto; }
  /* 现值是「扫一眼」用的：单行截断，宁可省略也别折成两行把整列读成一段话 */
  .setg-v {
    margin-left: auto; font-size: 12px; color: var(--ink-3);
    max-width: 62%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
    text-align: right;
  }
  .setg-x { font-size: 12px; color: var(--ink-3); flex: 0 0 auto; }
  .setg[open] > summary { border-radius: var(--radius) var(--radius) 0 0; }
  .setg-body {
    padding: 2px 14px 12px; background: var(--card);
    border-radius: 0 0 var(--radius) var(--radius);
  }
  /* 组里再套一张卡（日常可选模型、恢复出厂）时，别再画第二层白底与边框 ——
     两层白卡叠起来像「箱子里的箱子」，而这里层级本来就只该有一层。 */
  .setg-body details.card, .setg-body .card {
    background: transparent; box-shadow: none; border: 0; padding: 4px 0;
  }
  .setg-fact { display: flex; flex-wrap: wrap; gap: 8px; padding: 6px 0; font-size: 12px; }
  .setg-fact-l { color: var(--ink-2); min-width: 84px; }
  .setg-fact-v { color: var(--ink); word-break: break-all; flex: 1 1 200px; }
  .setg-fact .hint { flex: 1 1 100%; margin: 0; }
"""
