# 静默吞错：一处不留，新增即红（V1.394）

## 现象

不是某一句答错，是**一整类错误的形状**：出错之后系统给出一份看起来正常的
结果，没有人知道出过事。本仓最贵的一条就是这么来的 ——

    » 明天上午有什么     (route=today)
    今天没有排进来的事务。

`parse_plan` 里原文是 `if scope not in SCOPES: scope = "today"`。模型想说的
那一格不在闭集里，它就落到最接近的今天。回执读起来完全正常、全量测试全绿、
日志一行没有 —— 只有用户会记住「我问了明天，它答没有」。

同类还有一处：`_record_facts` 里第二半句记失败是 `except Exception: continue`，
回执照旧写「记下了 2 件」。用户第二天才会发现少一条，而那时已经查不出原因。

## 机制

两条腿，缺一不可。

**尺子**：`tools/audit_silent.py`，用 `ast` 判（不看注释、不看正则）。
一个 `except` 块算「把话说出来了」当且仅当满足其一：

- `raise`（交给上层）；
- `log.debug/info/warning/error/exception(...)`；
- **返回了一个造出来的答复**（`return ChatReply(...)` / `return "…"`）。

`return None`、`continue`、`pass`、把默认值赋给变量然后一切照旧 —— 都算静默。

**门槛**：`baseline.json` 记着每个文件当前的处数，**只许降不许升**。
`tests/test_no_silent_errors.py` 三条：语义层必须为 0；任何文件不许超过基线；
基线余量不许超 40 处（清完一批就手改基线，把战果固定下来）。

语义层指 `chat` / `dialogue` / `mutate` / `capture` / `receipt` —— 那一层决定
用户读到的那句话，**任何新增都是红**。

## 怎么跑

    python tools/audit_silent.py                    # 体检表（默认整个 src）
    python tools/audit_silent.py src/freeagent/services

    python -m pytest -q tests/test_no_silent_errors.py

## 数字

- 体检前：**354** 处（判据宽、`return ChatReply(...)` 也算静默）。
- 判据收紧到「说出来了就算」之后：**206** 处。
- 这一轮清掉语义层（`chat` 8、`mutate` 3、`dialogue` 1）并修 `parse_plan`
  的今日兜底之后：**195** 处 / 58 个文件，语义层 **0**。
- 守卫测试 3 条绿；全量 `-n 6` 绿。

## 覆盖

`audit_silent` 走的是真实源码目录（`src/freeagent/**/*.py`），守卫测试跑的是
同一把尺子，所以「改了断言却绕过尺度」不成立 —— 想让它变绿，只能真的加
`raise` / `log` / 把话说出去，或者**改基线**（那是一次显式的、要写进变更块
的决定）。

`parse_plan` 那处有行为测试钉住：不认识的 scope / 没有 scope 都返回 `None`
（`tests/test_dialogue_plan.py::TestTheClosedSetIsVerbsNotNouns`），
`tests/test_tomorrow_view.py` 钉住「模型判出 tomorrow 时渲染的真是明天」。

## 不建立什么结论

- **不证明剩下的 195 处都该留着**。它们多半是传输层与子进程（发卡失败、端口
  探活、解析外部输出），不影响任何人读到的那句话 —— 但「不影响那句话」是我
  的判决，不是测量结果。这份基线只是一条不许变坏的下限。
- **不证明「有 log 就等于处理好了」**。加了日志只保证错误有痕迹，不保证它会
  被看见：没人盯着日志时，一条 `warning` 与 `pass` 对用户是一样的。
- **不覆盖 `tests/` 与 `tools/`**。那里的 `except` 允许随便吞（测试辅助代码的
  失败本来就该走 pytest 的断言），所以尺子只扫 `src/`。
- **没有做「失败即上报」**。真正的下一步是把 `warning` 级以上的日志接进一渠道
  （每天一条「今天出过这几件事」），那需要一条推送通道与一个汇总口径，本轮
  没做。