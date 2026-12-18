"""页面骨架与静态标记。

导航、页脚、静态提示都在这里；动态部分由脚本填。
"""

from __future__ import annotations

__all__ = ["PAGE_MARKUP"]

PAGE_MARKUP = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>值守 · 个人事务助手</title>
<!-- 装到主屏（V1.511）：manifest 给安卓，下面四条 meta 给 iOS ——
     iOS 不看 manifest 的 display，只认 apple-mobile-web-app-capable。
     viewport-fit=cover 让全屏时能吃到刘海与圆角，安全区由 CSS 的
     env(safe-area-inset-*) 补。 -->
<link rel="manifest" href="/manifest.webmanifest">
<meta name="theme-color" content="#2f6f4f">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="值守">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
</head>
<body>
<div class="wrap">
  <header>
    <h1>值守</h1>
    <span class="meta" id="hdr"></span>
  </header>
  <nav id="nav" hidden>
    <!-- 一级入口只放日常高频视图；其余低频视图收进「更多」下拉（V1.119）。
         视图本身一个不删，只是入口下沉 —— 下拉项仍带 data-view，接线同走 boot。 -->
    <button data-view="chat" aria-selected="true">对话</button>
    <button data-view="today">今天<span class="badge" id="b-today" hidden></span></button>
    <button data-view="all">事务</button>
    <div class="menu" id="more-menu">
      <button id="more-btn" aria-haspopup="true" aria-expanded="false">更多<span class="badge" id="b-more" hidden></span></button>
      <div class="menu-pop" id="more-pop" hidden>
        <!-- V1.193：从 12 项收到 6 项。
             原来「我的事」一栏 9 个入口，把记忆的四个侧面（记住什么 / 画像 /
             角色 / 关系）、事务的三个状态（承诺 / 待处理 / 催办）、回顾两件
             （周回顾 / 已结束）摊成一张清单 —— 那不是「找一件事」，是「逛所有
             页」。按「一件事一个入口」合成三个组页（进去页内分段，见
             js_nav_groups.py），下拉只留真正各自独立的页。视图名一个不删：
             旧的 data-view 仍能直接 load，深链与脚本不受影响。 -->
        <div class="menu-group">我的</div>
        <button data-view="know">它了解我</button>
        <button data-view="review">回顾</button>
        <button data-view="owing">等着的<span class="badge" id="b-owing" hidden></span></button>
        <div class="menu-group">运行</div>
        <button data-view="services">后台服务</button>
        <button data-view="feishu">飞书通道</button>
        <div class="menu-group">系统</div>
        <button data-view="settings">设置</button>
      </div>
    </div>
    <span class="spacer"></span>
    <!-- 对话工具「···」的槽位（V1.178）：页头是稳定的工具位 —— 原先它绝对
        定位在 .chat 右上角，多选工具条一到顶部就把它挤到边缘，看着像工具条
        的最后一个按钮。放这里它只占页头一格，不跟正文任何区块争位置；
        槽位本身不含内容，由 chatToolsMount 挂入，非对话视图由 load() 隐藏。 -->
    <span id="chat-tools-slot"></span>
    <!-- 刷新是动作按钮，不是视图：不挂 data-view，样式弱化（.btn.ghost）。 -->
    <button id="refresh" title="重新读取" class="btn ghost">刷新</button>
  </nav>
  <!-- 组页的分段条（V1.193）：只在组页（它了解我 / 回顾 / 等着的）显示。
     放在 #root 之外是必须的 —— 组内每一段仍由原来的 render 函数写 #root
     （它们进场就先清空容器），条子若在 root 里会被第一段冲掉。 -->
  <div id="groupbar" hidden></div>
  <div id="root"></div>
  <p class="disclaimer" id="foot">启发式提示，不是评分 —— 助手不替你决定先做哪个。</p>
</div>
<div class="toast" id="toast"></div>
</body>
</html>"""
