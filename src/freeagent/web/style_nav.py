"""导航专属样式（V1.119）。

``style.py`` 已顶到 250 行上限；「更多」下拉与刷新动作按钮这几条规则随
``js_nav.py`` 一起拆到本块，拼装时接在 ``STYLE_CSS`` 之后。
"""

from __future__ import annotations

__all__ = ["STYLE_NAV_CSS"]

STYLE_NAV_CSS = r"""  /* hidden 属性复位：作者样式的 display（inline-block/flex）会压过 UA
     默认的 [hidden]{display:none}，零计数角标会渲染成空胶囊、下拉首屏
     也可能露出来。这里用 !important 把 hidden 重新抬回最高优先级。 */
  [hidden] { display: none !important; }
  /* 「更多」下拉：容器相对定位，浮层绝对定位压在内容之上。 */
  .menu { position: relative; }
  .menu-pop {
    position: absolute; top: calc(100% + 6px); left: 0; z-index: 30;
    /* 短窗口下别让底部条目被裁掉（提过三次才补）：超高就内部滚动。 */
    max-height: calc(100vh - 130px); overflow-y: auto;
    display: flex; flex-direction: column; gap: 4px; min-width: 160px; padding: 6px;
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    box-shadow: 0 8px 24px rgba(20, 24, 30, .14);
  }
  .menu-pop button { text-align: left; width: 100%; }
  /* 菜单项不要药丸（V1.193）：一栏 12 个描边胶囊叠起来就是一堵墙 ——
     每个都在喊「我是个按钮」，反而谁都不突出。改成无框文字行，
     选中 / 悬停才给底色；条目少了（6 项）之后，行距本身就够分得清。 */
  .menu-pop button {
    border-color: transparent; background: transparent;
    border-radius: 8px; padding: 7px 10px;
  }
  .menu-pop button:hover, .menu-pop button[aria-selected="true"] {
    background: var(--card-2); color: var(--ink); border-color: transparent;
  }
  /* 六个字一行就够，160px 会把「飞书通道」和角标挤在一起。 */
  .menu-pop { min-width: 200px; }

  /* 组页的分段条（V1.193）：一条细字横行，不是第二排导航。
     它挂在 #root 之外（段函数会清空 #root），所以样式独立于 .wrap 的宽度。 */
  #groupbar {
    display: flex; align-items: center; gap: 4px; flex-wrap: wrap;
    margin: 0 0 12px;
  }
  #groupbar .grp-title { color: var(--ink-3); font-size: 12px; margin-right: 6px; }
  .grp-tab {
    font: inherit; font-size: 13px; cursor: pointer; transition: .12s;
    border: 0; background: transparent; color: var(--ink-2);
    padding: 5px 10px; border-radius: 999px;
  }
  .grp-tab:hover { background: var(--card-2); color: var(--ink); }
  .grp-tab[aria-selected="true"] { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  /* 分段标题：只做视线分组，不是可点视图；字号与字色压到比按钮弱一级。
     上间距 10px 是量出来的：4px 时「运行」紧贴「等着的」下沿，三组读成
     一条九行长清单 —— 去掉描边之后，组与组之间只剩这点留白可分。 */
  .menu-group { margin: 10px 4px 2px; color: var(--ink-3); font-size: 12px; }
  .menu-group:first-child { margin-top: 2px; }
  /* 「现在」标记（V1.243）：一行小字级的状态点，不做成按钮、不用重色块 ——
     它回答的是「某个位置正指着这条」，不是「这条最新」。最新已经由排序说了，
     再涂一遍就是同一件事说两次。 */
  .now-tag {
    margin-left: 8px; padding: 1px 7px; border-radius: 999px;
    background: var(--accent-soft); color: var(--accent);
    font-size: 11px; letter-spacing: .04em;
  }
  /* 次级按钮（刷新 / 搜索）：实线细边 + 常规字色，不跟主按钮同级抢视线。
     统一成 .btn.ghost 而不是只认 nav button —— 聊天栏里的搜索与导航条上的
     刷新是同一类「工具」，样式必须跨区域一致（V1.148）。
     虚线（原 dashed）像没填内容的占位符，V1.162 改实线并把字色从 ink-3 提到
     ink-2：弱化靠字号与颜色层级，不靠让按钮看起来没画完。 */
  .btn.ghost { color: var(--ink-2); }
  .btn.ghost:hover { color: var(--accent); }
"""
