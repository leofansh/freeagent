"""说完再核一遍 —— 一回合里的有限步（V1.396）。

## 为什么要有这个文件

用户问过「我们是 Agent Loop 还是主从多 Agent」，答案写在
``docs/AGENT_RUNTIME_SPEC.md`` 第十节：本仓是**一问一答的服务**，要补的是
「一个回合内的有限步」——算事实 → 自查 → 说出去，说完再核一遍。前三步早就
有了（``capture`` / ``tasks`` / ``dialogue``），缺的是**最后那一步被叫出名字**。

此前这段自检是 ``chat._maybe_voice`` 里一条 13 个谓词的 ``or`` 链：

```python
if (_invents_numbers(...) or _promises_a_reminder(...) or ... ):
    log.debug("voice 说了事实里没有/漏了的事，退回模板：%r", spoken)
    return reply
```

三个毛病，都是「看起来在工作」的那种：

1. **不知道是哪条没通过**。一句 ``or`` 链短路，日志里只有「说了不该说的」，
   没有「说的是哪一类」。想评估「模型最常犯哪个错」，答不出来。
2. **只 ``log.debug``**。默认级别下什么都没有 —— 模型连着三天把日子说错，
   用户看到的是三天模板腔，而日志里一个字也没有（违反九之一）。
3. **一处分歧整句退回模板**。判据里有几条很窄（比如「把做过的事说成问句」），
   为了这一条把整段话废掉，代价比错本身还大：模板腔正是「不像秘书」的来源。

现在拆成：**具名判据 + 不过就重说一次（上限一次）+ 还不过才退回模板**，
每一步都留痕。这就是「有限步」的兑现：步数有上限（最多两次措辞调用），
每步有据（哪个判据没过），不对外编造（都不过就用模板，模板是真话）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

__all__ = ["MAX_SPEAKINGS", "Check", "Verdict", "run_checks"]

#: 一次回答最多让模型说几遍。1 = 只说一遍（老行为），2 = 第一次 + 重说一次。
#: **不许再往上调**：第三遍的意义只能是「把判据也绕过去」，那不是改对，是刷分。
MAX_SPEAKINGS = 2


@dataclass(frozen=True)
class Check:
    """一条具名判据。``ok=False`` 就是「这条没过」。

    名字要写成**用户能听懂的那件事**（「日子不在事实里」），不要写成函数名
    （``_invents_a_day``）—— 这个名字会进日志、也会变成给模型的第二遍提示。
    """

    name: str
    ok: bool


@dataclass(frozen=True)
class Verdict:
    failed: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.failed

    def retry_note(self) -> str:
        """给第二遍的白话提示。

        只说「哪里不行」，不说判据怎么算 —— 说了就变成应试：模型会学着绕开
        那几个词，而事实上的错还在（比如把「明天」换成「次日」）。
        """
        return "；".join(self.failed)


def run_checks(checks: "list[Check] | tuple[Check, ...]") -> Verdict:
    """跑完所有判据（**不短路**：一次要把所有问题都收集起来）。

    短路是这里最容易犯的错：``any(...)`` 写起来顺手，但那样第二遍只能看到
    第一个问题，改完这个又撞下一个，白烧一次模型调用。
    """
    failed = tuple(check.name for check in checks if not check.ok)
    if failed:
        log.info("自检没过：%s", "；".join(failed))
    return Verdict(failed=failed)