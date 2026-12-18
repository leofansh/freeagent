"""配置加载。

**秘密与非秘密分开处理**（安全上的硬要求）：

* **API Key 只从环境变量 ``DEEPSEEK_API_KEY`` 读，永不落盘、永不进配置文件、
  永不进日志与错误信息。**
* model / base_url / timeout / 精力档位这类非秘密项可以写进
  ``~/.steward/config.json``，环境变量优先。

配置来源优先级（后者覆盖前者）：

1. 内置默认值
2. ``~/.steward/config.json``（``STEWARD_HOME`` 可改目录，旧名仍认）
3. 环境变量
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import time
from pathlib import Path
from typing import Any, Mapping

from .domain import ValidationError
from .paths import state_file
from .secrets import SecretStr
from .services.llm.deepseek_vision import DEFAULT_VISION_MODEL
from .services.reminders import QuietHours
from .services.sorting import EnergyWindows

__all__ = [
    "Config",
    "load_config",
    "save_config",
    "config_from_settings",
    "overridden_by_env",
    "config_path",
    "API_KEY_ENV",
    "MODEL_ENV",
    "BASE_URL_ENV",
    "TIMEOUT_ENV",
    "ENERGY_ENV",
    "DISCLAIM_PROVIDER",
    "PROVIDER_ENV",
    "DEFAULT_PROVIDER",
    "resolve_provider",
    "TRANSCRIBE_MODEL_ENV",
    "TRANSCRIBE_BASE_URL_ENV",
]

API_KEY_ENV = "DEEPSEEK_API_KEY"
MODEL_ENV = "DEEPSEEK_MODEL"
BASE_URL_ENV = "DEEPSEEK_BASE_URL"
TIMEOUT_ENV = "DEEPSEEK_TIMEOUT"
#: 视觉模型**独立**于文本模型：文本可能配 deepseek-pro，但视觉只有
#: deepseek-flash 能用（2026-09 起该模型原生多模态）。
VISION_MODEL_ENV = "DEEPSEEK_VISION_MODEL"

#: 语音转写**独立于**文本与视觉（V1.511）：主模型多半没有
#: ``/audio/transcriptions``，硬挂在它下面会变成「配了 Key 却说没有能力」。
#: 模型名为空 = **没配转写**（那不是错误，是没开这项能力）。
TRANSCRIBE_MODEL_ENV = "FREEAGENT_TRANSCRIBE_MODEL"
TRANSCRIBE_BASE_URL_ENV = "FREEAGENT_TRANSCRIBE_BASE_URL"

#: 开启后，即使有 key 也不用真实模型（用于演示与离线排查）。
DISCLAIM_PROVIDER = "FREEAGENT_RULES_ONLY"

#: 有 key 也没有网络时，是否自动降级到规则层。
_ALLOW_FALLBACK_ENV = "FREEAGENT_ALLOW_FALLBACK"

ENV_FILE_NAME = "config.json"

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_TIMEOUT = 20.0

#: 没写 ``llm.provider`` 的旧配置落到这里。
#:
#: 刻意写成**字面量**而不是从 ``services.llm.providers`` 导入：
#: ``config`` 在模块级不依赖 ``services``（见 :meth:`Config.delegate_policy`
#: 的说明），而这个值**本来就不该跟着注册表变** —— 它表示「这份配置产生于
#: 多 provider 之前」，语义上永远是 DeepSeek。哪天把 ``deepseek`` 从注册表
#: 删掉，正确做法是**迁移旧配置**，而不是让旧配置指到别家去。
DEFAULT_PROVIDER = "deepseek"

#: provider 的环境变量覆盖名。与 MODEL_ENV / BASE_URL_ENV 同一套优先级语义。
PROVIDER_ENV = "FREEAGENT_LLM_PROVIDER"

#: 委派实例「要不要加载用户 opencode 插件」的全部合法取值。
#:
#: 为什么用**枚举**而不是布尔：``true`` / ``"yes"`` / ``""`` 都能被读成布尔，
#: 而「以为关了插件其实开着」是**最难发现**的那种失效 —— 界面上看不出任何异常，
#: 委派照跑，只是多了一群没人审的工具。写错就直接报错。
PLUGIN_MODES = ("inherit", "off")

#: 默认**继承**插件（保持现状、保留用户原生的 MCP 与技能）。
#:
#: 刻意不默认 ``off``：那会**静默削掉用户正在用的工具**（本机就有 codegraph /
#: context7 / grep_app / lsp / websearch），是功能回退，不该由实现替用户决定。
#: 安全性不靠这个开关 —— 执行期闸门已经失败关闭（设计文档 11.8.1 的 ``*: ask``）。
DEFAULT_PLUGIN_MODE = "inherit"


def config_path(home: str | Path | None = None) -> Path:
    """配置文件路径。目录不存在则返回预期路径（不创建）。

    解析逻辑**不在这里** —— 下沉到 :mod:`freeagent.paths`，因为 ``llm.env``
    要落同一个目录，而本模块又要读 ``llm.env``。解析放在这里的话
    ``llm_env`` 就得反向 import 本模块，形成环。
    """
    return state_file(home, ENV_FILE_NAME)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"配置文件不是合法 JSON：{path}（{exc.msg}）") from exc
    except OSError as exc:
        raise ValidationError(f"读不了配置文件：{path}（{exc.strerror}）") from exc
    if not isinstance(raw, dict):
        raise ValidationError(f"配置文件顶层必须是对象：{path}")
    return raw


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValidationError(f"环境变量 {name} 必须是数字，收到 {raw!r}") from exc
    if value <= 0:
        raise ValidationError(f"环境变量 {name} 必须大于 0，收到 {value}")
    return value


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _provider_profile(provider: str):
    """按 id 取 provider 档案。**``config`` 在模块级不依赖 ``services``**，
    所以这层惰性导入是刻意的（理由同 :meth:`Config.delegate_policy`）。"""
    from .services.llm.providers import get_profile

    return get_profile(provider)


def resolve_provider(raw: Any) -> str:
    """把配置里的 ``llm.provider`` 收敛成一个**认识的** id。

    没写（老配置）→ :data:`DEFAULT_PROVIDER`。写了但不认识 → **报错**，
    不静默回落。理由：静默回落的表现是「我明明选了 Kimi，跑起来还是
    DeepSeek」，而界面上 provider 下拉显示着 Kimi、请求却打到了别家 ——
    这类「界面说一套、实际做另一套」的问题排查成本极高。

    公开而不是私有：web 层落 Key 时也要用它决定「写进哪个变量名」，
    两处各自校验一遍必然漂。
    """
    from .services.llm.providers import PROVIDERS, get_profile

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_PROVIDER
    text = str(raw).strip()
    if get_profile(text) is not None:
        return text
    known = "、".join(p.id for p in PROVIDERS)
    raise ValidationError(
        f"不认识的服务商 {text!r}。可选：{known}。"
        "（这一版只支持 OpenAI 兼容的那几家；Claude / Gemini 还不行，"
        "原因见 services/llm/providers.py 的模块说明。）"
    )


def _energy_from(payload: Mapping[str, Any]) -> EnergyWindows | None:
    raw = payload.get("energy_windows")
    if raw is None or raw is False:
        return None
    if raw is True:
        return EnergyWindows()
    if not isinstance(raw, dict):
        raise ValidationError("config.energy_windows 必须是 true/false 或对象")
    fields = {}
    for band in ("morning", "afternoon", "evening"):
        value = raw.get(band)
        if value is None:
            continue
        if not (isinstance(value, list) and len(value) == 2):
            raise ValidationError(f"config.energy_windows.{band} 必须是 [起始小时, 结束小时]")
        try:
            fields[band] = (int(value[0]), int(value[1]))
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                f"config.energy_windows.{band} 的小时必须是整数"
            ) from exc
    return EnergyWindows(**fields) if fields else EnergyWindows()


def _quiet_from(payload: Mapping[str, Any]) -> QuietHours | None:
    """解析安静窗口（9.8）。

    ``null`` / 缺省 / ``[]`` / ``["", ""]`` 一律 = **不启用**（不报错）——
    与 ``energy_windows`` 的空档约定一致：清空一个可选窗口是合理动作，
    不该逼用户去删键。**但写了半个（只有一个时间、或时间格式错）要报错**：
    那只可能是配错了，静默忽略等于「我设了安静窗口却没生效」。
    """
    raw = payload.get("quiet_hours")
    if raw is None or raw is False or raw == []:
        return None
    if raw is True or not isinstance(raw, list) or len(raw) != 2:
        raise ValidationError(
            "config.quiet_hours 必须是 [起始时间, 结束时间]（如 [\"22:00\", \"08:00\"]）"
        )
    start_text, end_text = raw[0], raw[1]
    # 两个都空 = 「清空」；只有一个空 = 配错了。
    if not str(start_text).strip() and not str(end_text).strip():
        return None
    if not str(start_text).strip() or not str(end_text).strip():
        raise ValidationError("config.quiet_hours 的起止时间要么都填、要么都不填")
    return QuietHours(
        start=_parse_hhmm(start_text, "开始"),
        end=_parse_hhmm(end_text, "结束"),
    )


def _parse_hhmm(value: Any, which: str) -> time:
    """``"22:00"`` → :class:`datetime.time`。**只认 24 小时制 HH:MM**。

    刻意不接受 ``"8"`` / ``"8am"`` 这类宽松写法：安静窗口是**边界**，
    边界上的猜错（把 8 点猜成 20 点 = 白天全网静音）代价不对称，
    所以要的是「明确写清」而不是「尽力猜」。
    """
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValidationError(
            f"config.quiet_hours 的{which}时间必须是 24 小时制 HH:MM（如 22:00），收到：{text!r}"
        )
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValidationError(
            f"config.quiet_hours 的{which}时间必须是 24 小时制 HH:MM（如 22:00），收到：{text!r}"
        ) from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValidationError(
            f"config.quiet_hours 的{which}时间超出范围（00:00–23:59）：{text!r}"
        )
    return time(hour, minute)


@dataclass(frozen=True, slots=True)
class Config:
    """非秘密配置。``api_key`` 单独持有，且**不会被序列化**。"""

    model: str = DEFAULT_MODEL
    vision_model: str = DEFAULT_VISION_MODEL
    #: 语音转写的模型名（V1.511）。**空 = 没配转写** —— 飞书语音照旧收下，
    #: 只是读不出说了什么。这一格的失败方向是「明说没配」，不是「假装听过」。
    transcribe_model: str = ""
    #: 转写服务的地址。空 = 借用主 provider 的 ``base_url``（同一家时省一格）。
    transcribe_base_url: str = ""
    base_url: str = DEFAULT_BASE_URL
    timeout: float = DEFAULT_TIMEOUT
    #: 用哪家的模型。见 :mod:`freeagent.services.llm.providers`。
    provider: str = DEFAULT_PROVIDER
    energy_windows: EnergyWindows | None = None
    #: 安静窗口（9.8）：本地墙钟起止、可跨天。``None`` = 不启用（默认朝关）。
    #:
    #: **不是 `energy_windows` 的一部分**（重写版 ③ 的旧建议错了）：
    #: 后者是**排序分类桶**（回答「现在适合做什么」），这里是**通知开关**
    #: （回答「能不能打扰」）。合并会让 18 点起全网静音 —— 理由见 9.8。
    quiet_hours: QuietHours | None = None
    llm_enabled: bool = True
    allow_fallback: bool = True
    #: 让**模型**挑只读视图（``LLMProvider.select_view``）。**默认关。**
    #:
    #: 默认关不是因为这条路没实现 —— 它有协议、有实现、有 13 条接缝测试。
    #: 是因为**实测没赢**（2026-09-29，黄金语料 15 条，真 DeepSeek）：
    #:
    #:   关键词表  路由 14/15 = 93%   自报 13/15 = 87%
    #:   真模型    路由 13/15 = 87%   自报 11/15 = 73%
    #:
    #: 输在更重的那一项上：模型**一次都没返回「不匹配」**。提示里明确要求
    #: 挑不出就返回 null，它仍每次都自信地挑一个 —— 于是「自报猜的」这条
    #: 防线被悄悄拆掉，而那正是为了「宁可承认不知道」才建的。
    #:
    #: 也就是说：照现状打开它，系统会**更自信也更不诚实**。等 null 行为
    #: 做对、语料再大一些（现在一条样本就是 7%，n=15 不足以下结论），
    #: 再把它默认打开。**量出来的结论就照着量，别凭「架构上更该这样」。**
    llm_view_routing: bool = False
    #: 让**模型**做开放说法的意图粗分类（``LLMProvider.classify_intent``）。
    #: **V1.332 起默认开。** 与 :attr:`llm_view_routing` 同一条纪律：默认
    #: 取值必须有探针数字支撑 —— 翻默认的依据是 2026-12-14 的 99 条复测：
    #: 规则 79%、模型原始 95%、对账后 85%（**主线口径不含委派 94% vs 79%**），
    #: 两套误记均为 0，模型 unknown 14%。规则意图基线（招呼闸 / read_intent）
    #: 始终在前，离线 / 降级 / 关掉时行为逐字一致。
    #:
    #: 代价写明：每句自由文本多一次模型往返（超时 20s，失败回落规则），
    #: 且 unknown 变多意味着**多问一句**而不是多记一条 —— 这是刻意的方向。
    llm_intent_routing: bool = True
    #: 允许委派到的项目目录（绝对路径）。**空 = 禁用委派**。
    #:
    #: 这是整个委派链路最硬的安全约束：链路的终点是「在你的机器上执行代码」，
    #: 所以能去哪些目录必须是**你预先批准的清单**，不能由消息内容决定。
    delegate_projects: tuple[str, ...] = ()
    #: 委派用哪个 opencode 模型。**空 = 用 opencode 自己的默认**。
    #:
    #: 刻意不给收费的默认值：账户余额不足时收费模型会直接 402 失败。
    #: 要指定就用实测不需要余额的那批（名字带 ``-free``）。
    delegate_model: str = ""
    #: 委派实例要不要加载用户的 opencode 插件。**只认两个值**（见
    #: :data:`PLUGIN_MODES` 与 :meth:`delegate_policy` 的字段注释）。
    delegate_plugins: str = DEFAULT_PLUGIN_MODE
    #: 「可授权根」—— 浏览选目录的范围（绝对路径数组）。**空 = 关闭浏览**。
    #:
    #: 默认朝关不是因为这条路没实现，而是**开浏览 = 打开新口子**（能在
    #: 磁盘上翻目录），这种事默认必须是关的，由用户显式圈范围（12.7.1.1）。
    #: 与 :data:`delegate_projects` 的分工：这里只决定**能翻到哪**；翻出来
    #: 的目录仍要用户按「允许」写进 delegate_projects 才算授权 —— 浏览
    #: 本身不产生任何准入。
    delegate_browse_roots: tuple[str, ...] = ()
    home: str | None = None

    @property
    def provider_profile(self):
        """当前 provider 的档案。**方法式的惰性导入**：见 :meth:`delegate_policy`。"""
        return _provider_profile(self.provider)

    @property
    def key_env_var(self) -> str:
        """当前 provider 的 Key 变量名。

        认不出的 provider 退回 :data:`API_KEY_ENV` —— 因为这个值要拿去**查凭据**，
        猜错的后果是「读了个不相干的变量」，而那会显示成「已配置」却发不出请求。
        """
        profile = self.provider_profile
        return profile.key_env_var if profile is not None else API_KEY_ENV

    @property
    def api_key(self) -> SecretStr | None:
        """拿 Key：**环境变量优先、``llm.env`` 兜底**。未配置返回 ``None``。

        刻意用 :class:`~freeagent.secrets.SecretStr` 而不是裸 ``str``：
        这样 ``log.info("%s", config.api_key)`` 之类的手写法在**类型层面**
        就漏不出去，而 ``describe()`` 仍然能判空。参见 12.3 分层纪律。

        每次都**现读文件**，不做缓存 —— 缓存会在界面上改完 Key 之后继续返回
        旧值，而那个 bug 的表现是「保存成功但没生效」，极难查。
        """
        from .llm_env import resolve_key

        key, _source = resolve_key(self.key_env_var, home=self.home)
        return key

    @property
    def key_source(self) -> str:
        """Key 当前从哪来（人话）。界面上要显示，否则用户改错地方。"""
        from .llm_env import resolve_key

        _key, source = resolve_key(self.key_env_var, home=self.home)
        return source.label

    @property
    def has_credentials(self) -> bool:
        """能不能用真实模型。

        本机服务（``ollama``）**不需要 Key** 也算「有凭据」—— 否则界面里选
        了本地模型却永远退回规则层，而且日志上完全看不出原因。
        """
        if not self.llm_enabled:
            return False
        profile = self.provider_profile
        if profile is not None and not profile.needs_key:
            return True
        return self.api_key is not None

    def describe(self) -> dict[str, object]:
        """给 ``/llm`` 看的状态。**刻意不含 key**。"""
        profile = self.provider_profile
        return {
            "服务商": profile.label if profile is not None else f"（未知 {self.provider}）",
            "模型": self.model if self.llm_enabled else "（已停用）",
            "接口": self.base_url,
            "超时": f"{self.timeout:g}s",
            "Key": "已配置" if self.api_key else "未配置",
            "Key 来源": self.key_source,
            "允许降级": "是" if self.allow_fallback else "否",
            "精力档位": (
                "未启用"
                if self.energy_windows is None
                else "已启用（早晨/下午/晚上）"
            ),
            "配置文件": str(config_path(self.home)),
        }

    def with_energy(self, windows: EnergyWindows | None) -> Config:
        return replace(self, energy_windows=windows)

    def delegate_policy(self):
        """委派策略。**方法而不是字段**：避免 ``config`` 依赖 ``services``。

        ``services.delegate`` 才是那个策略类型的定义处。
        """
        from .services.delegate import DelegationPolicy
        from .services.oc_selection import load_selection

        # 飞书四段选择（项目/工作模式/模型/推理档）的结果。
        #
        # 刻意**只取模型与档位，不取项目** —— 项目仍走 ``projects`` 白名单
        # 那一道闸门。把选择的项目直接当准入依据等于开第二个口子：
        # 那个值来自飞书载荷（可伪造），而白名单是配置里写死的。
        # 项目已经在 :func:`services.delegate.check_project_allowed` 里被
        # 白名单校验过一遍，这里再放一次没有意义，只有风险。
        selection = load_selection(self.home)
        return DelegationPolicy(
            projects=self.delegate_projects,
            model=self.delegate_model or selection.model,
            agent=selection.agent,
            variant=selection.variant,
            plugins=self.delegate_plugins,
        )


def _abs_path_list(raw: Any, key: str) -> list[str]:
    """读「绝对路径数组」型配置项（``delegate.projects`` / ``delegate.browse_roots``）。

    相对路径在这里就拒掉 —— 不给「以后再补全」留口子：这两个清单的语义
    都是「磁盘上的固定范围」，相对路径会随进程工作目录漂移，等于把安全
    边界交给 cwd。两个清单共用这一段校验，是因为它们被拒的理由**相同**，
    分开写只会让文案在下一次改动里分叉。
    """
    if not isinstance(raw, list):
        raise ValidationError(f"config.delegate.{key} 必须是数组")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"config.delegate.{key} 只能是非空字符串")
        text = item.strip()
        if not Path(text).expanduser().is_absolute():
            raise ValidationError(
                f"config.delegate.{key} 里必须是绝对路径：{text}"
            )
        out.append(str(Path(text).expanduser()))
    return out


def load_config(home: str | Path | None = None) -> Config:
    """按「默认 → 文件 → 环境变量」的顺序合并配置。

    ``home`` 为空时用 ``STEWARD_HOME``（旧名 ``FREEAGENT_HOME`` 仍认）或
    ``~/.steward``（旧目录里有库时沿用旧目录，见 :func:`freeagent.paths.state_dir`）。
    显式传入时（例如 ``build_app`` 用数据库所在目录）以它为准 ——
    库和配置放在一起，避免「改了 --db 就找不到配置」。
    """
    resolved_home = str(home) if home is not None else None
    payload = _read_json(config_path(resolved_home))

    llm = payload.get("llm", {})
    if not isinstance(llm, dict):
        raise ValidationError("config.llm 必须是对象")

    energy_raw: Any = payload.get("energy_windows")
    energy_windows = _energy_from({"energy_windows": energy_raw})

    quiet_hours = _quiet_from(payload)

    delegate_raw = payload.get("delegate") or {}
    if not isinstance(delegate_raw, dict):
        raise ValidationError("config.delegate 必须是对象")
    # projects 与 browse_roots 同走 _abs_path_list：绝对路径数组的校验
    # 理由相同（见该函数 docstring），文案格式也因此保持一致。
    delegate_projects = _abs_path_list(delegate_raw.get("projects") or [], "projects")
    delegate_browse_roots = _abs_path_list(
        delegate_raw.get("browse_roots") or [], "browse_roots"
    )

    delegate_model = str(delegate_raw.get("model") or "").strip()

    # 插件模式。**「没写」与「写了但是错的」必须分开**：
    #
    # - 键**不存在** ⇒ 用默认（这是可选项，没配就该正常跑）。
    # - 键**存在** ⇒ 必须落在枚举里，哪怕值是 ``""`` / ``null``。
    #
    # 之前写成 ``get("plugins") or DEFAULT``，于是 ``"plugins": ""`` 被当成
    # 「没配」而静默继承插件 —— 失败方向错了：用户以为自己关了插件，实际全在，
    # 而且界面上看不出任何异常（自己的测试当场抓到了这个）。
    if "plugins" in delegate_raw:
        delegate_plugins = str(delegate_raw["plugins"] or "").strip()
        if delegate_plugins not in PLUGIN_MODES:
            raise ValidationError(
                f"config.delegate.plugins 只能是 {' 或 '.join(PLUGIN_MODES)}"
                f"，收到：{delegate_plugins!r}"
            )
    else:
        delegate_plugins = DEFAULT_PLUGIN_MODE

    model = os.environ.get(MODEL_ENV) or llm.get("model") or DEFAULT_MODEL
    vision_model = (
        os.environ.get(VISION_MODEL_ENV)
        or llm.get("vision_model")
        or DEFAULT_VISION_MODEL
    )
    base_url = os.environ.get(BASE_URL_ENV) or llm.get("base_url") or DEFAULT_BASE_URL
    timeout = _env_float(TIMEOUT_ENV, float(llm.get("timeout", DEFAULT_TIMEOUT)))

    # 转写（V1.511）：与视觉同一种「可选能力」形状 —— 模型名空就是不配。
    transcribe_raw = llm.get("transcribe") or {}
    if not isinstance(transcribe_raw, dict):
        raise ValidationError("config.llm.transcribe 必须是对象")
    transcribe_model = str(
        os.environ.get(TRANSCRIBE_MODEL_ENV)
        or transcribe_raw.get("model")
        or ""
    ).strip()
    transcribe_base_url = str(
        os.environ.get(TRANSCRIBE_BASE_URL_ENV)
        or transcribe_raw.get("base_url")
        or ""
    ).strip().rstrip("/")

    provider = resolve_provider(
        os.environ.get(PROVIDER_ENV) or llm.get("provider")
    )

    llm_enabled = not _truthy(DISCLAIM_PROVIDER)

    # 降级开关：环境变量优先于配置文件
    if os.environ.get(_ALLOW_FALLBACK_ENV) is not None:
        allow_fallback = _truthy(_ALLOW_FALLBACK_ENV)
    else:
        allow_fallback = bool(llm.get("allow_fallback", True))

    return Config(
        model=str(model),
        vision_model=str(vision_model),
        transcribe_model=transcribe_model,
        transcribe_base_url=transcribe_base_url,
        base_url=str(base_url).rstrip("/"),
        timeout=timeout,
        provider=provider,
        energy_windows=energy_windows,
        quiet_hours=quiet_hours,
        llm_enabled=llm_enabled,
        allow_fallback=allow_fallback,
        # 缺省 False：这条路上实测没赢（见字段注释），所以「没配」= 不开。
        llm_view_routing=bool(llm.get("view_routing", False)),
        # 缺省 True（V1.332 翻默认）；显式写 false 仍尊重 —— 那是用户自己的选择。
        llm_intent_routing=bool(llm.get("intent_routing", True)),
        delegate_projects=tuple(delegate_projects),
        delegate_browse_roots=tuple(delegate_browse_roots),
        delegate_model=delegate_model,
        delegate_plugins=delegate_plugins,
        home=resolved_home,
    )


# --- 运行期改配置（设置页用） ------------------------------------------------


def overridden_by_env(config: Config) -> list[str]:
    """当前被**环境变量压住**的字段名。

    必须如实告诉用户：环境变量优先级高于配置文件，界面上改了这些字段
    不会生效。不说的话，用户会以为设置坏了。
    """
    out: list[str] = []
    if os.environ.get(MODEL_ENV):
        out.append("model")
    if os.environ.get(BASE_URL_ENV):
        out.append("base_url")
    if os.environ.get(TIMEOUT_ENV):
        out.append("timeout")
    if os.environ.get(PROVIDER_ENV):
        out.append("provider")
    if os.environ.get(TRANSCRIBE_MODEL_ENV):
        out.append("transcribe_model")
    if os.environ.get(TRANSCRIBE_BASE_URL_ENV):
        out.append("transcribe_base_url")
    if _truthy(DISCLAIM_PROVIDER):
        out.append("llm_enabled")
    if os.environ.get(_ALLOW_FALLBACK_ENV) is not None:
        out.append("allow_fallback")
    return out


def _settings_energy(raw: Any) -> EnergyWindows | None:
    """从设置页输入解析精力档位。

    ``None``/``False`` = 不启用；``True`` = 用默认三档；对象 = 指定区间。
    """
    if raw is None or raw is False:
        return None
    if raw is True:
        return EnergyWindows()
    if not isinstance(raw, dict):
        raise ValidationError("精力档位必须是 false（不启用）、true（默认三档）或对象")
    out: dict[str, tuple[int, int]] = {}
    for band in ("morning", "afternoon", "evening"):
        value = raw.get(band)
        if value is None:
            continue
        if not (isinstance(value, list) and len(value) == 2):
            raise ValidationError(f"精力档位「{band}」必须是 [起始小时, 结束小时]")
        try:
            low, high = int(value[0]), int(value[1])
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"精力档位「{band}」的小时必须是整数") from exc
        if not 0 <= low < high <= 24:
            raise ValidationError(f"精力档位「{band}」必须满足 0 ≤ 起始 < 结束 ≤ 24")
        out[band] = (low, high)
    return EnergyWindows(**out) if out else None


def config_from_settings(
    settings: Mapping[str, Any], *, base: Config
) -> Config:
    """从**不可信的界面输入**构造 ``Config``。

    逐字段解析、给人话错误，而不是「拿到什么都往里塞」。

    传入 ``api_key`` 仍然**报错**，但这已经不再是「不能填 Key」，而是
    **安全网**：真正写 ``llm.env`` 的是 web 端点，它会**先把 api_key 摘走**
    再调这里。所以走到这个分支意味着「端点漏摘了」，此时必须炸 ——
    静默忽略的后果是用户以为 Key 存好了、实际没存，下次启动才发现。
    报错文案要说清是哪个环节出错，而不是继续说「不能填」。
    """
    unknown = set(settings) - {
        "model", "vision_model", "base_url", "timeout", "llm_enabled",
        "allow_fallback", "energy_windows", "quiet_hours", "provider",
    }
    if unknown:
        if "api_key" in unknown:
            raise ValidationError(
                "API Key 应该在落 llm.env 之前就被摘走，"
                "到这里说明写入流程漏了一步。请报告这个问题（Key 本身不会被记录）。"
            )
        raise ValidationError(f"不认识的设置项：{', '.join(sorted(unknown))}")

    provider = resolve_provider(settings.get("provider", base.provider))

    model = str(settings.get("model", base.model)).strip()
    if not model:
        raise ValidationError("模型名不能为空")

    vision_model = str(settings.get("vision_model", base.vision_model)).strip()
    if not vision_model:
        raise ValidationError("视觉模型名不能为空")

    base_url = str(settings.get("base_url", base.base_url)).strip().rstrip("/")
    if base_url and not base_url.startswith(("http://", "https://")):
        raise ValidationError("接口地址必须以 http:// 或 https:// 开头")

    # 「其它兼容服务」没有默认可用地址，漏填会让请求打到 "" 上，
    # 报错发生在**调用时**（几百毫秒后、且是网络错误），而不是保存时。
    profile = _provider_profile(provider)
    if profile is not None and profile.requires_base_url and not base_url:
        raise ValidationError(
            f"「{profile.label}」必须自己填接口地址（比如 http://127.0.0.1:8000/v1）。"
        )

    try:
        timeout = float(settings.get("timeout", base.timeout))
    except (TypeError, ValueError) as exc:
        raise ValidationError("超时必须是数字（秒）") from exc
    if not 0 < timeout <= 600:
        raise ValidationError("超时必须大于 0 且不超过 600 秒")

    energy_raw = settings.get("energy_windows", _ENERGY_TO_RAW(base.energy_windows))
    # 安静窗口：设置页**可以改**（与 delegate 字段相反 —— 它不是安全边界，
    # 只是个通知偏好）。没给就沿用 base，漏掉它的后果是「存一次设置就把
    # 安静窗口清了」，同 _abs_path_list 那类字段的失败模式。
    quiet_raw = settings.get("quiet_hours", _QUIET_TO_RAW(base.quiet_hours))

    return Config(
        model=model,
        vision_model=vision_model,
        # 转写两格**从 base 原样带上**（与委派字段同一把尺）：设置页不管它，
        # 漏掉的后果是「在设置页存一次，转写就被静默关掉」。
        transcribe_model=base.transcribe_model,
        transcribe_base_url=base.transcribe_base_url,
        base_url=base_url,
        timeout=timeout,
        provider=provider,
        energy_windows=_settings_energy(energy_raw),
        quiet_hours=_quiet_from({"quiet_hours": quiet_raw}),
        llm_enabled=bool(settings.get("llm_enabled", base.llm_enabled)),
        allow_fallback=bool(settings.get("allow_fallback", base.allow_fallback)),
        # 实验开关，**刻意不进设置页**：实测它不如关键词表（见字段注释），
        # 把一个「量出来更差」的开关放到界面上，只会诱使人随手打开。
        # 和委派字段一样从 base 原样带走 —— 要试请直接改 config.json。
        llm_view_routing=base.llm_view_routing,
        llm_intent_routing=base.llm_intent_routing,
        # 委派字段**从 base 原样带上**。漏掉的后果不是「丢个偏好」：空
        # projects = 委派关闭，所以界面上存一次设置就会把用户那份
        # 「允许改哪些目录」的白名单**清空**，而它被文档称作整条委派链路
        # 最硬的安全约束。设置页本来就不该碰它，所以照搬、不接受输入。
        delegate_projects=base.delegate_projects,
        # 同样照搬：可授权根是「能翻到哪」的范围圈定，设置页不接受输入，
        # 漏掉的后果是存一次设置就把圈好的范围清空（= 浏览被静默关掉）。
        delegate_browse_roots=base.delegate_browse_roots,
        delegate_model=base.delegate_model,
        # 同样照搬：插件模式决定委派实例加载什么，属于执行期行为，
        # 不该被「在设置页存一次设置」顺手改掉。
        delegate_plugins=base.delegate_plugins,
        home=base.home,
    )


def _ENERGY_TO_RAW(windows: EnergyWindows | None) -> Any:
    """``EnergyWindows`` → 可 JSON 序列化的形式（用于默认值回填）。"""
    if windows is None:
        return None
    return {
        band: list(getattr(windows, band))
        for band in ("morning", "afternoon", "evening")
    }


def _QUIET_TO_RAW(hours: QuietHours | None) -> Any:
    """``QuietHours`` → ``["22:00", "08:00"]``（或 ``null``）。"""
    if hours is None:
        return None
    return [f"{hours.start:%H:%M}", f"{hours.end:%H:%M}"]


def save_config(config: Config, home: str | Path | None = None) -> Path:
    """把**非秘密**配置写回 ``config.json``，返回写入的路径。

    这里**结构上不可能**写入 API Key：``Config`` 压根没有 ``api_key`` 字段，
    它只是个现读环境变量/``llm.env`` 的 property。所以「Key 被存进文件」不是
    靠约定防住的，是靠类型防住的 —— 少一层依赖少一个错。

    同样不写 ``llm_enabled``：它由 ``FREEAGENT_RULES_ONLY`` 单方面决定，
    写进文件只会造成「界面关了、文件里还开着」的错觉。
    """
    path = config_path(home if home is not None else config.home)
    payload: dict[str, Any] = {
        "llm": {
            "provider": config.provider,
            "model": config.model,
            "vision_model": config.vision_model,
            "base_url": config.base_url,
            "timeout": config.timeout,
            "allow_fallback": config.allow_fallback,
            "view_routing": config.llm_view_routing,
            "intent_routing": config.llm_intent_routing,
            # 转写（V1.511）：两格都在这里写回，否则存一次设置就把它们
            # 从文件里抹掉，而环境变量压不住「本来就没设」这件事。
            "transcribe": {
                "model": config.transcribe_model,
                "base_url": config.transcribe_base_url,
            },
        },
        "energy_windows": _ENERGY_TO_RAW(config.energy_windows),
        "quiet_hours": _QUIET_TO_RAW(config.quiet_hours),
        "delegate": {
            "projects": list(config.delegate_projects),
            "browse_roots": list(config.delegate_browse_roots),
            "model": config.delegate_model,
            "plugins": config.delegate_plugins,
        },
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path
