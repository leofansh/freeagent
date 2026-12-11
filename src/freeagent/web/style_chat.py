"""对话首屏专属样式（V1.145）：居中欢迎区 + 规则层状态条。

为什么另立：``style.py`` 已贴 250 行上限，而这一层只服务对话首屏，
不该挤进跨视图的 ``style_usability.py``。所有规则只用已定义的 CSS 变量，
颜色不单通道传信息（12.7.2）—— 欢迎区靠位置与字号分层，不靠颜色。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_CSS"]

STYLE_CHAT_CSS = r"""
  /* 空对话时把欢迎区放到可视区中央；有消息后 addMsg 摘掉 .is-empty，
     恢复从上往下排。justify-content 只作用主轴（纵向）。 */
  .chatlog.is-empty { justify-content: center; align-items: center; }

  .chat-welcome {
    width: 100%; max-width: 620px; margin: 0 auto; padding: 8px 4px 4px;
    text-align: center;
  }
  .cw-hero { font-size: 22px; font-weight: 600; color: var(--ink); }
  .cw-sub {
    margin-top: 8px; font-size: 13px; line-height: 1.6; color: var(--ink-2);
  }
  .cw-label {
    margin: 22px 0 10px; font-size: 12px; letter-spacing: .04em;
    color: var(--ink-3);
  }
  /* 问句组排两列（V1.194）：原来 minmax(160px) 在 620 宽的欢迎区里出三列，
     四条问句就排成 3 + 1，第二行孤零零一条像掉了队。两列 2×2 才对称；
     容器窄到 520 以下自然折成一列。 */
  .cw-grid {
    display: grid; gap: 8px;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  }
  .cw-card {
    text-align: left; padding: 11px 13px; cursor: pointer;
    background: var(--card); color: var(--ink);
    border: 1px solid var(--line); border-radius: var(--radius);
    font: inherit; font-size: 13px; line-height: 1.45;
  }
  .cw-card:hover { border-color: var(--accent); background: var(--accent-soft); }
  /* 「让它做」那组任务稿卡的样式单开一份：style_chat_start.py（撞 250 行）。 */

  /* 规则层（离线）状态条：中性冷灰而不是警示色。它是「说明」不是
     「出错」，套 .note 的米黄会让人以为哪里坏了（V1.126 同一条）。 */
  .chat-status {
    display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
    padding: 8px 10px; margin-top: 18px;
    background: var(--card-2); color: var(--ink-2);
    border: 1px solid var(--line); border-radius: var(--radius);
    font-size: 13px; line-height: 1.5; text-align: left;
  }

  /* 输入框左侧的"+"附件入口（V1.149）：替代原先单摆的拍照胶囊。 */
  #visionbar { position: relative; display: flex; align-items: flex-end; }
  .btn.attach {
    width: 44px; height: 44px; padding: 0; font-size: 22px; line-height: 1;
    border-radius: 10px;
  }
  .attach-menu {
    position: absolute; bottom: calc(100% + 8px); left: 0; z-index: 30;
    min-width: 240px; padding: 6px;
    background: var(--card); border: 1px solid var(--line);
    border-radius: 12px; box-shadow: 0 8px 24px rgba(20, 24, 30, .14);
  }
  .attach-item {
    width: 100%; text-align: left; padding: 9px 10px;
    background: var(--card-2); color: var(--ink);
    border: 1px solid var(--line); border-radius: 8px;
    font: inherit; font-size: 13px; cursor: pointer;
  }
  .attach-item:hover:not(:disabled) {
    border-color: var(--accent); background: var(--accent-soft);
  }
  .attach-item:disabled { opacity: .55; cursor: not-allowed; }
  .attach-hint { float: right; color: var(--ink-3); font-size: 12px; }
  .attach-note { padding: 7px 4px 2px; font-size: 12px; line-height: 1.5; color: var(--ink-3); }

  /* 对话工具「···」（V1.149 引入，V1.178 改挂页头）：搜索 / 清空 / 多选
     同属「对这段对话做事」。原先它 absolute 压在 .chat 右上角，多选工具条
     一到顶部就把它挤到边缘，看着像工具条的最后一个按钮；现在挂进 nav 的
     #chat-tools-slot，和「刷新」同处页头动作区 —— 位置稳定，不与正文争地。
     浮层继承 .menu-pop 的 absolute，锚在本容器上向下弹（原为向上/右贴边）。 */
  .chat { position: relative; }
  /* V1.189：往上翻看历史时不再把人拽回底部，改挂一枚「↓ 回到最新」浮标。
     [hidden] 那条规则必须单独写：本组给了 display，作者样式会压过 hidden 属性
     （V1.119 在导航上踩过同一坑）。位置由 chat_scroll 现算，这里只兜个底。 */
  .chat-bell {
    position: absolute; right: 20px; bottom: 104px; z-index: 3;
    padding: 6px 12px; font: inherit; font-size: 12px;
    color: var(--ink); background: var(--card);
    border: 1px solid var(--line); border-radius: 999px;
    box-shadow: 0 4px 14px rgba(0, 0, 0, .10); cursor: pointer;
  }
  .chat-bell:hover { border-color: var(--accent); color: var(--accent); }
  .chat-bell[hidden] { display: none; }
  /* V1.190：消息时间戳贴在该行下方。11px、低对比 —— 它是「可观察事实」不是内容，
     抢了气泡的注意力就本末倒置；自己的话靠右，与气泡同侧。 */
  .msg-ts { margin-top: 3px; font-size: 11px; color: var(--ink-3); }
  .msg.me .msg-ts { text-align: right; }
  #chat-tools-slot { display: inline-flex; align-items: center; }
  .chat-tools { position: relative; display: inline-flex; align-items: center; }
  .chat-tool-menu { top: calc(100% + 8px); left: auto; right: 0; min-width: 220px; }
  .chat-tool-menu button { white-space: nowrap; }
  /* 输入栏那一行的样式（箭头 / 派活 / 工具行 / 选择器）已拆到 style_chat_bar.py
     （V1.187：本文件加两条规则后到 260 行，撞 250 上限）。 */


  /* 三栏外壳（V1.154）：左工作区 / 中对话 / 右产物，两侧可收。 */
  .chat-shell { display: flex; gap: 12px; height: calc(100vh - 150px); min-height: 420px; }
  /* min-width:0 是窄屏不横向溢出的根因修复：flex 子项默认 min-width:auto，
     会被欢迎区卡片和输入栏那排选择器撑住不收缩（V1.160）。 */
  .chat-shell > .chat { flex: 1; height: 100%; min-height: 0; min-width: 0; }
  .chat-rail, .chat-side {
    width: 210px; flex: none; overflow-y: auto; padding: 10px;
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
  }
  .chat-side { width: 260px; }
  .chat-rail-list { display: flex; flex-direction: column; gap: 4px; margin-top: 10px; }
  .chat-rail-item, .chat-side-file {
    text-align: left; padding: 7px 9px; font: inherit; font-size: 13px;
    background: var(--card-2); color: var(--ink-2);
    border: 1px solid var(--line); border-radius: 8px; cursor: pointer;
    overflow-wrap: anywhere;
  }
  /* 两级会话栏的分组 / 悬停操作样式拆到 style_chat_rail.py（V1.181）。 */
  .chat-side-files { display: flex; flex-direction: column; gap: 4px; margin-top: 8px; }
  .chat-side-file { cursor: default; }
  /* 派活后留对话页（V1.175）：右栏补的标签 / 授权路标 / 答复正文。 */
  .chat-side-lbl { color: var(--ink-3); font-size: 12px; margin-top: 10px; }
  .chat-side-ask { color: var(--warn); font-size: 12.5px; margin-top: 8px; line-height: 1.5; }
  /* 引擎的回答（V1.184）：原先与 .chat-side-file 同底同边，贴着账卡被读成同一条。 */
  .chat-side-answer {
    font: inherit; font-size: 12.5px; color: var(--ink); line-height: 1.55;
    background: var(--card); border: 1px solid var(--line); border-left: 3px solid var(--accent);
    border-radius: 8px; padding: 8px 9px; margin-top: 6px; overflow-wrap: anywhere; }
  /* 可定位的文件行（V1.179）：路径 + 次数 + 「定位」按钮同一行。
     样式只挂对话右栏自己的类名，不用工作台的 .wb-locate（那里规则限 .wb-view，
     挂过来不会生效）；按钮仍复用全局 .chip 的观感。 */
  .chat-side-row {
    display: flex; align-items: center; gap: 6px; margin-top: 6px;
  }
  .chat-side-row .chat-side-file { flex: 1; min-width: 0; padding: 5px 7px; font-size: 12px; }
  .chat-side-count { color: var(--ink-3); font-size: 11.5px; white-space: nowrap; }
  .chat-locate { flex: none; padding: 3px 7px; font-size: 11.5px; }

  /* 对话页撑满（V1.159）：.wrap 的 940px 是给列表类视图的阅读宽度，
     三栏外壳要占整屏。:has 不支持时静默保持旧宽度（fail-open 到现状，
     不破坏功能），所以这里不加任何 JS 视图切换逻辑。 */
  .wrap:has(.chat-shell) { max-width: none; padding: 16px 24px 24px; }
  /* 面板开合按钮做成栏内标题，不跟 .btn.ghost 那样虚线像占位符。 */
  .chat-panel-close {
    padding: 4px 8px; font: inherit; font-size: 12px;
    color: var(--ink-2); background: var(--card-2);
    border: 1px solid var(--line); border-radius: 8px; cursor: pointer;
  }
  .chat-panel-close:hover { color: var(--accent); border-color: var(--accent); }

  /* 项目面板（V1.165）：按钮外裹相对定位容器，面板向上弹，不撑开输入栏那排。 */
  .chat-proj-wrap { position: relative; display: inline-flex; }
  .chat-proj-btn { text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* 派活按钮（V1.171）：实心强调，和四个次级下拉拉开主次。 */
.chat-dispatch-btn { background: var(--accent); color: #fff; border-color: var(--accent); }
.chat-dispatch-btn:hover { filter: brightness(1.08); }
  .chat-proj-menu {
    position: absolute; bottom: calc(100% + 8px); left: 0; z-index: 32;
    width: 300px; max-height: 60vh; overflow-y: auto; padding: 10px;
    background: var(--card); border: 1px solid var(--line);
    border-radius: 12px; box-shadow: 0 8px 28px rgba(0, 0, 0, .14);
    display: flex; flex-direction: column; gap: 8px;
  }
  .chat-proj-menu input {
    /* 覆盖全局 input 的 flex：面板是 flex column，否则搜索框被撑高（V1.166）。 */
    flex: none;
    width: 100%; box-sizing: border-box; padding: 7px 9px; font: inherit; font-size: 12px;
    color: var(--ink); background: var(--card-2);
    border: 1px solid var(--line); border-radius: 8px;
  }
  .chat-proj-list { display: flex; flex-direction: column; gap: 4px; max-height: 220px; overflow-y: auto; }
  .chat-proj-item { text-align: left; padding: 7px 9px; font: inherit; background: var(--card-2); border: 1px solid var(--line); border-radius: 8px; cursor: pointer; }
  .chat-proj-item:hover { border-color: var(--accent); }
  .chat-proj-name { font-size: 13px; color: var(--ink); overflow-wrap: anywhere; }
  .chat-proj-dir { font-size: 11px; color: var(--ink-2); overflow-wrap: anywhere; }
  .chat-proj-group { text-align: left; font: inherit; font-size: 11px; color: var(--ink-2); padding: 4px 2px; cursor: pointer; }
  .chat-proj-denied { display: flex; flex-direction: column; gap: 4px; }
  .chat-proj-denied[hidden] { display: none; }
  .chat-proj-acts { display: flex; flex-direction: column; gap: 4px; border-top: 1px solid var(--line); padding-top: 8px; }
  .chat-proj-act {
    text-align: left; padding: 7px 9px; font: inherit; font-size: 12px;
    color: var(--ink-2); background: transparent; border: 1px solid transparent;
    border-radius: 8px; cursor: pointer;
  }
  .chat-proj-act:hover { color: var(--accent); background: var(--card-2); border-color: var(--line); }
  .chat-proj-area { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--ink-2); }
  .chat-proj-area[hidden] { display: none; }
  .chat-proj-dirline { padding: 5px 2px; overflow-wrap: anywhere; }
  .chat-proj-formrow { display: flex; gap: 6px; }
  .chat-proj-dircrumb { padding: 5px 2px; font-size: 11px; color: var(--ink-2); overflow-wrap: anywhere; }
  .chat-proj-dirlist { display: flex; flex-direction: column; gap: 2px; max-height: 200px; overflow-y: auto; }
  .chat-proj-dirrow {
    text-align: left; padding: 6px 8px; font: inherit; font-size: 12px;
    color: var(--ink-2); background: var(--card-2);
    border: 1px solid var(--line); border-radius: 6px; cursor: pointer;
    overflow-wrap: anywhere;
  }
  .chat-proj-dirrow:hover { border-color: var(--accent); }

  /* 消息级操作（V1.177）：豆包式 hover 出复制 / 编辑 / 删除。absolute 贴
     气泡右上角；opacity + pointer-events 一起切，否则透明按钮仍会吃掉点击。 */
  .msg { position: relative; }
  .msg-acts {
    position: absolute; right: 6px; top: 6px; z-index: 5;
    display: flex; gap: 2px; opacity: 0; pointer-events: none;
  }
  .msg:hover .msg-acts, .msg-acts:focus-within { opacity: 1; pointer-events: auto; }
  .msg-act {
    width: 24px; height: 24px; padding: 0; font: inherit; font-size: 13px;
    line-height: 1; color: var(--ink-2); background: var(--card);
    border: 1px solid var(--line); border-radius: 6px; cursor: pointer;
  }
  .msg-act:hover { color: var(--accent); border-color: var(--accent); }

  /* 派活确认卡（V1.183）：原生 confirm 放不下勾选框，自建一张居中卡。
     遮罩层盖住整页，Esc / 点空白 / 取消都走同一个 done(false)。 */
  .chat-mask {
    position: fixed; inset: 0; z-index: 40; display: flex;
    align-items: center; justify-content: center;
    background: rgba(15, 20, 26, 0.35);
  }
  .chat-mask-card {
    width: min(520px, calc(100vw - 32px)); max-height: calc(100vh - 64px);
    overflow-y: auto; padding: 16px 18px; background: var(--card);
    border: 1px solid var(--line); border-radius: 12px;
    box-shadow: 0 12px 40px rgba(15, 20, 26, 0.18);
  }
  .chat-mask-title { font-size: 15px; font-weight: 600; margin-bottom: 4px; }
  .chat-mask-hint { font-size: 12px; color: var(--ink-2); margin-bottom: 10px; }
  .chat-mask-row { display: flex; gap: 8px; font-size: 12px; padding: 3px 0; }
  .chat-mask-k { flex: 0 0 68px; color: var(--ink-2); }
  .chat-mask-v { flex: 1; overflow-wrap: anywhere; white-space: pre-wrap; }
  .chat-mask-check {
    display: flex; align-items: flex-start; gap: 6px; margin: 10px 0 4px;
    font-size: 12px; color: var(--ink-2); line-height: 1.5;
  }
  .chat-mask-acts { display: flex; justify-content: flex-end; gap: 8px; margin-top: 12px; }
"""
