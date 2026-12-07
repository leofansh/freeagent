"""对话页的「简约」覆盖层（V1.192）。

## 为什么是覆盖层，而不是改原文件

原样式分散在 ``style.py``（气泡 / 输入框骨架）、``style_chat.py``（欢迎区 /
状态条 / 三栏）、``style_chat_bar.py``（输入栏那一行）。它们各自贴着 250 行上限，
且里面每一条都带着自己的理由（例如 ``.chatbar`` 的边框是为了「输入区要有边界」）。
本版要换的是**同一批元素的观感**，不是它们的功能，所以在本层统一覆盖，
原文件一行不动 —— 将来要回退只需删掉这个模块的一次拼接。

## 减法的依据（走查实测：1920 宽窗口下这一屏有 13 条可见描边）

一条描边就是一个「边界」信号。人在对话页只关心两件事：我说了什么、它回了我什么。
其余元素（下拉、欢迎卡、状态条、右栏卡片）都不该用描边抢这个层级，所以：

1. **层级改由底色承担**，描边只在「需要被看见的状态」出现（焦点、悬停、强调）；
2. **实心动作只留一个**（派活）；↑ 退成浅底，靠位置而不是颜色被人找到；
3. **留白承担分隔**（消息间距 12 → 16px），不再用线把两块切开。

不做的：不改任何控件的位置、尺寸语义、可点击面积（那是操作路径，属 V1.187 的
成果），也不动焦点环 —— 简约不等于把「键盘用户看得见焦点」一起省掉。
"""

from __future__ import annotations

__all__ = ["STYLE_CHAT_PLAIN_CSS"]

STYLE_CHAT_PLAIN_CSS = r"""
  /* 消息之间的分隔交给留白：12 → 16px。 */
  .chatlog { gap: 16px; }

  /* 我的话留一块，它的话不套壳。
     豆包 / WorkBuddy 的正文都是「铺在页面上的字」，不是一张卡：答复一旦被
     一圈边框或一整块白底包住，长答复就变成「一个滚动阅读的文件」，而对话
     读起来该像一段连续的话。所以 bot 气泡去底、去描边、去左侧绿条，只留
     780px 的行宽 —— 1920 窗口上行长到 1500px 时，眼睛回行要重新找起点。 */
  .msg.bot { max-width: 780px; }
  .msg .bubble {
    padding: 10px 14px; border-radius: 14px; border-color: transparent;
    background: var(--card); box-shadow: 0 1px 2px rgba(20, 24, 30, .05);
  }
  .msg.bot .bubble, .msg.kind-answer .bubble {
    padding: 0; border: 0; border-radius: 0; box-shadow: none; background: transparent;
  }
  .msg.me .bubble { background: var(--accent); color: #fff; box-shadow: none; }
  .msg.kind-cannot .bubble, .msg.kind-help .bubble {
    background: var(--card-2); box-shadow: none; padding: 10px 14px; border-radius: 12px;
  }

  /* 输入区：默认是一块白，不描边。焦点落在里面时才让边界「亮一下」——
     这是唯一需要边界的地方，因为人在打字时要知道光标属于哪一块。 */
  .chatbar {
    border-color: transparent; background: var(--card);
    box-shadow: 0 1px 2px rgba(20, 24, 30, .05);
    border-radius: 16px;
  }
  .chatbar:focus-within {
    border-color: transparent;
    box-shadow: 0 0 0 2px var(--accent-soft), 0 1px 2px rgba(20, 24, 30, .06);
  }

  /* 下拉：平时只是几个字，指针移上去才承认自己是控件。
     宽度上限放宽到 190px —— 150px 会把「Nemotron 3.5 Lightning Free」这类
     长模型名截成最难认的前半截（原注释里就写过这件事）。 */
  .chat-ctrl {
    max-width: 190px; padding: 4px 8px; border-color: transparent;
    background: transparent; color: var(--ink-2); border-radius: 8px;
  }
  .chat-ctrl:hover { background: var(--card-2); color: var(--ink); }
  /* 项目按钮是数据不是控件：它在左侧，长高了会把工具行顶歪，所以语气再轻一档。 */
  .chat-proj-btn { color: var(--ink-2); font-size: 12px; }

  /* 派活：全页唯一的实心主色动作。 */
  #chat-ctrl-dispatch {
    border-radius: 999px; padding: 5px 14px; height: 32px;
  }
  /* ↑：浅底、低对比 —— 位置固定在最右，人不需要靠颜色找它；
     悬停才升到主色。修前它与派活同为绿色描边，两个绿点让人分不清主次。
     尺寸对齐派活那枚（32px）：同一行里两个动作一高一矮，看着像没对齐的排版。 */
  .chatbar .send-arrow {
    width: 32px; height: 32px; border-radius: 999px;
    border-color: transparent; background: var(--card-2); color: var(--ink-2);
  }
  .chatbar .send-arrow:hover { color: var(--accent); background: var(--accent-soft); }

  /* 欢迎区的例子卡：白块 + 悬停浅绿，不再一圈描边。 */
  .cw-card {
    border-color: transparent; background: var(--card);
    box-shadow: 0 1px 2px rgba(20, 24, 30, .04);
  }
  .cw-card:hover { border-color: transparent; background: var(--accent-soft); }

  /* 规则层状态条：它是「说明」，不是一块需要边界的卡。
     里面那枚「去配置模型」原来是白底描边药丸 —— 灰块里再套一个块，两层容器
     只为了放一个跳转，这里退成文字链（主色），点起来才知道点什么。
     进了消息流（欢迎区之外）它要跟正文一起 780px 收窄，否则一条灰底横贯
     整个 1920 窗口，比正文还抢眼 —— 说明性内容不该比答复更宽。 */
  .chat-status { border-color: transparent; background: var(--card-2); }
  .chatlog:not(.is-empty) .chat-status { max-width: 780px; }
  .chat-status .btn {
    border-color: transparent; background: transparent; color: var(--accent);
    padding: 2px 4px;
  }
  .chat-status .btn:hover { background: var(--accent-soft); }

  /* 首屏读数据那几秒的占位（renderChatShell(null) 时摆的「正在读取…」）。 */
  .chat-loading {
    color: var(--ink-3); font-size: 13px; text-align: center; margin-top: 22vh;
  }

  /* 建议行（chips）：胶囊形态保留，去掉描边。 */
  .chip { border-color: transparent; background: var(--card); color: var(--ink-2); }
  .chip:hover { border-color: transparent; background: var(--accent-soft); color: var(--accent); }

  /* 左右两栏：与正文同处一屏，用底色分块，别用框把三栏切成三个盒子。 */
  .chat-rail, .chat-side {
    border-color: transparent; background: var(--card);
    box-shadow: 0 1px 2px rgba(20, 24, 30, .04);
  }
  .chat-rail-item, .chat-side-file { border-color: transparent; background: var(--card-2); }
"""
