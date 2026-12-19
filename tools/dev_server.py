# -*- coding: utf-8 -*-
"""FreeAgent 开发服务器：``src/freeagent/**/*.py`` 一改，自动重启 Web。

为什么父进程一行 ``freeagent`` 都不 import
------------------------------------------------
OpenMOS 的 ``dev_server`` 在 docstring 里踩过一次：父进程也 import 应用代码，
于是 ``create_app()`` 里的 APScheduler 在父、子两个进程各起一份（定时任务双跑）。
这边同一个坑更大 —— ``build_app()`` 会起引擎监督与到点提醒，双份不是刷屏，
是**同一条提醒推两次**。所以父进程只认路径与进程号，应用代码只在唯一子进程里跑。

子进程用 ``python -m freeagent.web`` 起（``--no-browser``）：那是仓库里既有的
入口（``tools/run_web.bat`` 用的就是它），不另造一条启动路径。

为什么终止不能直接 ``terminate()``
--------------------------------------
Windows 的 ``terminate()`` 是 ``TerminateProcess`` —— **Python 不执行 finally**。
``serve()`` 的 finally 里是 ``app.close()``，它管着 opencode 引擎子进程；
硬杀一次留一个孤儿，重启十次积十个还都占着资源。
所以先发 ``CTRL_BREAK_EVENT``：它触发 ``KeyboardInterrupt``，``serve()`` 会走
``except KeyboardInterrupt`` → finally → ``app.close()``，引擎子进程被正常收掉；
10 秒还不退，才 ``taskkill /F /T``（``/T`` 连整棵进程树一起杀）兜底。

照实说（代价）
------------------
* **两个子进程都管**（V1.232）：Web（``freeagent.web``）与飞书桥接
  （``freeagent.feishu.bridge``）。分流规则见 :func:`_route_changes`——
  改 ``feishu/`` 或共享代码两个都重启（Web 的配置页 import 了 feishu，
  桥接懒加载 services）；只改 ``web/`` 只重启 Web。想只管 Web 用
  ``--no-bridge``。
* **正在跑的会话会断。** 重启 = 进程没了，引擎那一轮跟着没了。这是开发的代价，不是 bug。
* 每次重启都会走一遍 ``serve()``，其中 ``daily_backup`` 会跑一次（当日幂等，不重复备份）。
* 桥接没法做 HTTP 心跳——它的单实例锁是只 bind 不 listen 的端口（连接会
  被拒），改用 bind 探测：进程活着但锁丢了 = 僵死，强杀重启。

用法
--------
    python tools/dev_server.py                 # 默认 8770，带心跳，管两个子进程
    python tools/dev_server.py --port 8770 --no-bridge   # 只管 Web，桥接自己跑
    python tools/dev_server.py --no-heartbeat  # 只用文件变更判活，不探 HTTP
    Ctrl+C 退出（同时停子进程）

Windows 上 ``taskkill /F`` 硬杀**本脚本**会遗留孤儿子进程；子进程 PID 记在
``.dev_server.pid``（Web）与 ``.dev_bridge.pid``（桥接），清理：
``taskkill /F /T /PID (Get-Content .dev_server.pid)`` 等。
"""
from __future__ import annotations

import argparse
import http.client
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WATCH_DIR = ROOT / "src" / "freeagent"
PID_FILE = ROOT / ".dev_server.pid"
BRIDGE_PID_FILE = ROOT / ".dev_bridge.pid"
#: 桥接子进程日志。与手工 ``_svc_bridge.cmd`` 的 ``data\bridge.log`` 分开，
#: 避免两份来源混在一个文件里对不上号。
BRIDGE_LOG = ROOT / "data" / "bridge_dev.log"

SCAN_INTERVAL = 0.4        # 文件扫描轮询间隔（秒）
DEBOUNCE_SECONDS = 0.6     # 连续写事件合并窗口（保存一次会触发多次 mtime 变化）
RESPAWN_DEBOUNCE = 3.0     # 子进程意外退出后的最小重启间隔（防语法错误导致的崩溃风暴）
PORT_RELEASE_TIMEOUT = 15.0
GRACEFUL_TIMEOUT = 10.0    # 发 CTRL_BREAK 后等它自己退的时长

HEARTBEAT_INTERVAL = 10.0  # 多久探一次（秒）
HEARTBEAT_TIMEOUT = 3.0    # 单次探针超时
HEARTBEAT_THRESHOLD = 5    # 连续失败 N 次判僵死
STARTUP_GRACE = 30.0       # 启动宽限期：build_app + 引擎监听要时间，期间不判心跳
HB_BACKOFF_MAX = 5         # 连续因心跳重启时的宽限倍数上限
HB_STABLE_SECONDS = 180.0  # 稳定这么久后退出退避状态

EXCLUDE_DIRS = {"__pycache__", ".pytest_cache"}
WATCH_SUFFIXES = {".py"}

#: ``feishu/`` 下的代码跑在桥接进程里，重启 Web 对它**无效**。
#: 不提醒的话，人会以为「已经生效了」，然后对着旧行为排查半天。
BRIDGE_PACKAGE = f"feishu{os.sep}"

#: 桥接单实例锁的端口来源。``freeagent.feishu.bridge`` 的 ``ENV_LOCK_PORT``
#: 允许用环境变量改端口；父进程刻意一行应用代码都不 import（见 docstring），
#: 拉不到那个常量，只能在这里**镜像** —— 桥接侧改名/改默认值时必须同步。
BRIDGE_ENV_LOCK_PORT = "FEISHU_LOCK_PORT"
BRIDGE_LOCK_PORT_DEFAULT = 8771

#: 停止看护信号（与 ``svcs`` / ``tools/_svc_bridge_loop.cmd`` 同一个文件）：
#: 存在即表示「不要再自动拉起桥接」。Web 点停止时写它；这里读到就停托管。
#: 文件名与 cmd 旁的 ``stop.flag`` 必须一致，换了两边同步。
STOP_FLAG = ROOT / "tools" / "stop.flag"

#: 桥接这些退出码**不是崩溃**，再拉起只会循环失败（防抖救不了必然）：
#: 2=配置错（ConfigError）3=缺 ``[feishu]`` extra 4=单实例锁被占。
#: 与 ``bridge.main`` 的各 ``return`` 一一对应；那边改值这边也要同步。
BRIDGE_FATAL_EXITS = {2, 3, 4}

#: 只在 Windows 有意义：让子进程自成一个进程组，才收得到 CTRL_BREAK。
_CREATE_NEW_PROCESS_GROUP = 0x00000200


def _scan_watch_tree(root: Path) -> dict[str, int]:
    """收集 root 下被监视文件的 mtime_ns。纯函数，便于测试。"""
    result: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fname in filenames:
            if Path(fname).suffix not in WATCH_SUFFIXES:
                continue
            fpath = Path(dirpath) / fname
            try:
                result[str(fpath)] = fpath.stat().st_mtime_ns
            except OSError:
                continue
    return result


def _diff(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """两次快照的差异（新增 / 修改 / 删除都算）。纯函数。"""
    return sorted(
        p for p in set(before) | set(after) if before.get(p) != after.get(p)
    )


def _pkg_of(path: str) -> str:
    """变更文件在 ``src/freeagent`` 下的顶层包名；顶层单文件取模块名。

    纯函数，测试钉住：``feishu/bridge.py`` → ``feishu``，
    ``web/serve.py`` → ``web``，``app.py`` → ``app``，不在监视树 → ``""``。
    """
    prefix = str(WATCH_DIR) + os.sep
    if not path.startswith(prefix):
        return ""
    rel = path[len(prefix):]
    if os.sep in rel:
        return rel.split(os.sep, 1)[0]
    return rel[:-3] if rel.endswith(".py") else rel


def _route_changes(changed: list[str]) -> tuple[bool, bool]:
    """把变更清单分流成 ``(重启 Web?, 重启桥接?)``。纯函数，测试钉住。

    依赖事实（2026-12-09 核对，改动这些包时若依赖变了必须同步本函数）：

    * Web 的飞书配置/状态页 import ``feishu.*``（``endpoints_feishu*.py``）
      —— 改 ``feishu/`` 对已运行的 Web **不是**无效，是旧代码继续跑，
      所以两边都要重启。
    * 桥接懒加载 ``services.*``（approval / vision / doc_text /
      delegate_intake / pairing / principal / pending）并 import 顶层
      ``help_text`` —— 共享代码改动两边都中。
    * 只改 ``web/`` 与桥接无关（它不 import web 包）。
    """
    pkgs = {_pkg_of(p) for p in changed if _pkg_of(p)}
    if not pkgs:
        return False, False  # 没有可归属的变更就不动手，防抖清空后尤其重要
    if "feishu" in pkgs:
        return True, True
    if pkgs <= {"web"}:
        return True, False
    return True, True


def _bridge_child_command() -> list[str]:
    """桥接子进程命令。与 ``tools/_svc_bridge.cmd`` 同一入口，不另造路径。"""
    return [sys.executable, "-u", "-m", "freeagent.feishu.bridge", "--verbose"]


def _bridge_lock_port(env: dict[str, str] | None = None) -> int:
    """桥接单实例锁端口。镜像 ``bridge.ENV_LOCK_PORT``（见常量处注释）。"""
    raw = (os.environ if env is None else env).get(BRIDGE_ENV_LOCK_PORT, "").strip()
    try:
        return int(raw) if raw else BRIDGE_LOCK_PORT_DEFAULT
    except ValueError:
        return BRIDGE_LOCK_PORT_DEFAULT


def _port_status(port: int) -> tuple[bool, str]:
    """能否 bind 该端口，以及**失败的原因**。

    用 bind 而不是 connect：Windows 上 connect 到 LISTEN 端口可能因
    accept 队列满而收到 RST，把「有服务」误判成「没服务」；而且绑在
    ``0.0.0.0`` 上的进程用 connect 127.0.0.1 是**连不通**的 —— 实测踩过：
    8771 的 bind 报 10048、connect 却说空闲，两个判据不一致时要以 bind 为准
    （子进程真正要做的是 bind）。

    **Windows 上不能设 ``SO_REUSEADDR``**（实测）：它的语义与 Linux 不同 ——
    在 Windows 上它允许 bind 一个**已被监听**的端口，于是「有服务」被误判成
    「空闲」。而失败方向恰是最坏的那侧：误判为空闲 → 旧进程没死就 spawn 新的
    → 新的绑不上、立刻退出 → 主循环当成崩溃又拉起 → 死循环刷屏。
    Linux 上仍要设，否则 TIME_WAIT 会被当成「占用」，每次重启白等 15 秒。

    失败原因必须分开报：**占用**与**权限 / 保留端口**要人做的事完全不同
    （前者关掉旧进程、后者换端口），一句「是不是开着 UI」会把后者的人
    带去反复杀掉根本不存在的进程。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
        return True, ""
    except OSError as exc:
        in_use = {10048, 98, 48}  # Win WSAEADDRINUSE / Linux EADDRINUSE / macOS
        if getattr(exc, "winerror", None) in in_use or exc.errno in in_use:
            return False, (
                f"端口 {port} 已被另一个进程占用。\n"
                f"      最常见的原因：已经开着一个 Web UI（run_web.bat），"
                f"或上一个 dev_server 没退干净。\n"
                f"      处理：关掉它，或换个 --port。"
            )
        return False, (
            f"端口 {port} 不可用，但不能确定是被谁占着："
            f"{type(exc).__name__}: {exc}\n"
            f"      这类错误常见于系统保留端口 / 权限限制 —— 杀进程没用，"
            f"换个 --port 再试。"
        )
    finally:
        s.close()


def _port_is_free(port: int) -> bool:
    return _port_status(port)[0]


def _wait_port_free(port: int, timeout: float = PORT_RELEASE_TIMEOUT) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_is_free(port):
            return True
        time.sleep(0.3)
    return False


def _probe_health(port: int, timeout: float) -> bool:
    """GET /api/health 探活。任何 HTTP 响应都算活（含 500）。

    只回答「这个进程还完成得了一次请求-响应」。500 说明是它自己的 bug，
    重启治不了 bug，反而把「哪次崩溃」这条线索冲掉。

    ``/api/health`` 在 ``server.PUBLIC_API_PATHS`` 里（GET 免令牌）——
    正因为如此这里才不需要伪造会话令牌。**POST 不免**，那条门是刻意留的。
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/health", headers={"Connection": "close"})
        resp = conn.getresponse()
        resp.read()
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _child_command(port: int) -> list[str]:
    """子进程命令。纯函数，便于测试对账。"""
    return [
        sys.executable,
        "-m",
        "freeagent.web",
        "--port",
        str(port),
        "--no-browser",  # 每重启一次就弹一个浏览器窗口，没法干活
    ]


def _child_env() -> dict[str, str]:
    """子进程环境：``src`` 进 PYTHONPATH，UTF-8 进 IO 编码。"""
    env = dict(os.environ)
    src = str(ROOT / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src + (os.pathsep + existing if existing else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _kill_tree(pid: int) -> None:
    """连整棵进程树一起杀 —— opencode 引擎是子进程的子进程。"""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            timeout=30,
        )
        return
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except OSError:
        pass


class DevServer:
    def __init__(
        self, port: int, *, heartbeat: bool = True, bridge: bool = True
    ) -> None:
        self.port = port
        self.proc: subprocess.Popen | None = None
        self.hb_enabled = heartbeat
        self._baseline: dict[str, int] = {}
        self._stop = False
        self._restarting = False
        self._last_spawn = 0.0
        self._last_probe = 0.0
        self._hb_fail_streak = 0
        self._hb_restarts = 0

        # ---- 桥接子进程 ---- #
        self.bridge_enabled = bridge
        #: 出现致命退出码 / 端口被手工桥接占用后转 False：停止托管，不再拉起。
        self._bridge_managed = bridge
        self.bridge_proc: subprocess.Popen | None = None
        self._bridge_log_fh = None
        self._bridge_restarting = False
        self._bridge_last_spawn = 0.0
        self._bridge_last_probe = 0.0
        self.lock_port = _bridge_lock_port()

    # ---------- 子进程 ---------- #

    def spawn(self) -> subprocess.Popen:
        flags = _CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            _child_command(self.port),
            cwd=str(ROOT),
            env=_child_env(),
            creationflags=flags,
        )
        self._last_spawn = time.time()
        if self.proc.pid:
            PID_FILE.write_text(str(self.proc.pid), encoding="utf-8")
        print(f"[dev] 子进程启动 PID={self.proc.pid}  http://127.0.0.1:{self.port}/")
        return self.proc

    def spawn_bridge(self) -> subprocess.Popen | None:
        """拉起桥接子进程。输出进 ``data/bridge_dev.log``（追加），控制台只留 Web。"""
        if not self._bridge_managed:
            return None
        if STOP_FLAG.exists():
            self._bridge_managed = False
            print("[dev] 停止信号 stop.flag 存在 —— 不拉起桥接")
            return None
        flags = _CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        # 关掉上一轮的句柄再开新的：Popen 只继承不管理父进程这侧的 fd。
        if self._bridge_log_fh is not None:
            try:
                self._bridge_log_fh.close()
            except OSError:
                pass
        BRIDGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        self._bridge_log_fh = open(BRIDGE_LOG, "ab")
        self.bridge_proc = subprocess.Popen(
            _bridge_child_command(),
            cwd=str(ROOT),
            env=_child_env(),
            creationflags=flags,
            stdout=self._bridge_log_fh,
            stderr=subprocess.STDOUT,
        )
        self._bridge_last_spawn = time.time()
        if self.bridge_proc.pid:
            BRIDGE_PID_FILE.write_text(str(self.bridge_proc.pid), encoding="utf-8")
        print(f"[dev] 桥接子进程启动 PID={self.bridge_proc.pid}  日志 {BRIDGE_LOG.name}")
        return self.bridge_proc

    def stop_child(self) -> None:
        p = self.proc
        if p is None or p.poll() is not None:
            return
        print(f"[dev] 停止子进程 PID={p.pid} ...")
        # 先请它自己退：CTRL_BREAK → KeyboardInterrupt → serve() 的 finally
        # → app.close() 收掉引擎子进程。见 docstring「为什么终止不能直接 terminate()」。
        try:
            p.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError, AttributeError):
            pass  # 非 Windows / 无控制台：直接落到下面的强杀
        try:
            p.wait(timeout=GRACEFUL_TIMEOUT)
            print("[dev] 子进程已优雅退出")
        except subprocess.TimeoutExpired:
            print(f"[dev] {GRACEFUL_TIMEOUT:.0f}s 未退出，强杀进程树")
            _kill_tree(p.pid)
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                print("[dev] 警告：强杀后仍未确认退出，继续")

    def stop_bridge(self) -> None:
        """停桥接子进程。CTRL_BREAK → KeyboardInterrupt 的优雅路径要求桥接
        进程装了 SIGBREAK handler（bridge.main 里，V1.232 补的）—— 没有的话
        CTRL_BREAK 就是 TerminateProcess，``app.close()`` 不跑，所以兜底
        ``taskkill /F /T`` 必须留着。"""
        p = self.bridge_proc
        if p is None or p.poll() is not None:
            return
        print(f"[dev] 停止桥接子进程 PID={p.pid} ...")
        try:
            p.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError, AttributeError):
            pass
        try:
            p.wait(timeout=GRACEFUL_TIMEOUT)
            print("[dev] 桥接子进程已优雅退出")
        except subprocess.TimeoutExpired:
            print(f"[dev] 桥接 {GRACEFUL_TIMEOUT:.0f}s 未退出，强杀进程树")
            _kill_tree(p.pid)
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                print("[dev] 警告：强杀后仍未确认退出，继续")

    def restart(self, changed: list[str]) -> None:
        restart_web, restart_bridge = _route_changes(changed)
        print(f"[dev] 检测到 {len(changed)} 个文件变更，"
              + "、".join(
                  name for name, yes in
                  (("Web", restart_web), ("桥接", restart_bridge)) if yes
              ) + "：")
        for path in changed[:5]:
            print(f"    - {Path(path).relative_to(ROOT)}")
        if len(changed) > 5:
            print(f"    ... 等 {len(changed) - 5} 个")
        self._restarting = True
        self._bridge_restarting = True
        try:
            if restart_bridge:
                self.stop_bridge()
            if restart_web:
                self.stop_child()
                if not _wait_port_free(self.port):
                    print(f"[dev] 警告：端口 {self.port} {PORT_RELEASE_TIMEOUT:.0f}s 未释放，仍尝试启动")
            time.sleep(0.5)
            if restart_bridge:
                self.spawn_bridge()
            if restart_web:
                self.spawn()
            # **故意不重扫基线**。停止 + 等待端口 + 起新进程大约要 10 秒，
            # 这期间人很可能又保存了一次；如果在这里把快照收成新基线，
            # 那次保存就永远进不了 ``changed_since`` —— 不重启、不报错，
            # 人以为改了，跑的还是旧的。留给主循环下一轮 diff 去发现。
        finally:
            self._restarting = False
            self._bridge_restarting = False

    def _needs_respawn(self) -> bool:
        """子进程自己退了（不是重启流程杀的）且已过防抖窗口。"""
        return (
            not self._restarting
            and self.proc is not None
            and self.proc.poll() is not None
            and time.time() - self._last_spawn >= RESPAWN_DEBOUNCE
        )

    # ---------- 桥接：崩溃/僵死看护 ---------- #

    #: 桥接退出码 → 给人看的原因。与 ``bridge.main`` 的 return 语义对齐。
    _BRIDGE_EXIT_REASONS = {
        2: "配置有问题（ConfigError）—— 修好 feishu.env / config.json 前不再拉起",
        3: "缺飞书依赖 —— pip install \".[feishu]\" 之前不再拉起",
        4: "单实例锁被占 —— 已有别的桥接在跑（可能手工启动的），不再拉起",
    }

    def _handle_bridge_exit(self) -> None:
        """桥接子进程退出后的处置：致命码停托管，崩溃码防抖重启。"""
        if STOP_FLAG.exists():
            # Web 明确停了桥接：解除看护、消费信号，不再走崩溃重拉。
            self._bridge_managed = False
            try:
                STOP_FLAG.unlink()
            except OSError as exc:
                print(f"[dev] 清除停止信号失败：{exc}")
            print("[dev] 检测到停止信号 stop.flag —— 不再自动拉起桥接")
            return
        p = self.bridge_proc
        code = p.returncode
        if code in BRIDGE_FATAL_EXITS:
            self._bridge_managed = False
            reason = self._BRIDGE_EXIT_REASONS.get(code, "")
            print(f"[dev] 桥接以退出码 {code} 退出：{reason}")
            print("[dev] （桥接托管已关闭；Web 照常。修好后重启 dev_server 即恢复）")
            return
        if time.time() - self._bridge_last_spawn >= RESPAWN_DEBOUNCE:
            print(f"[dev] 桥接子进程意外退出（code={code}），自动重启")
            self.spawn_bridge()

    def _check_bridge_lock(self) -> None:
        """桥接「僵死」探测：进程活着、但单实例锁丢了。

        锁是只 bind 不 listen 的端口，没法 HTTP 心跳，退而求其次：bind 探测
        锁端口。bind **失败** = 锁被持有 = 健康（正常态）；bind **成功** = 子
        进程活着却没了锁 —— 只能是卡死或锁逻辑坏了，强杀重启。复用
        :func:`_port_is_free` 的 bind 语义（含 Windows 不设 SO_REUSEADDR 的坑）。
        """
        if not self._bridge_managed or self.bridge_proc is None:
            return
        if self.bridge_proc.poll() is not None or self._bridge_restarting:
            return
        if time.time() - self._bridge_last_spawn < STARTUP_GRACE:
            return  # 启动中还没走到 acquire，端口空着是正常的
        if time.time() - self._bridge_last_probe < HEARTBEAT_INTERVAL:
            return
        self._bridge_last_probe = time.time()
        if _port_is_free(self.lock_port):
            print("[dev] 桥接进程活着但单实例锁丢了（8771 可 bind）—— 判定僵死，重启")
            self._bridge_restarting = True
            try:
                self.stop_bridge()
                self.spawn_bridge()
            finally:
                self._bridge_restarting = False

    # ---------- 心跳 ---------- #

    def _hb_grace(self) -> float:
        return STARTUP_GRACE * min(self._hb_restarts + 1, HB_BACKOFF_MAX)

    def _should_probe(self) -> bool:
        if not self.hb_enabled or self.proc is None or self.proc.poll() is not None:
            return False
        if time.time() - self._last_spawn < self._hb_grace():
            return False
        return time.time() - self._last_probe >= HEARTBEAT_INTERVAL

    def check_heartbeat(self) -> None:
        self._last_probe = time.time()
        if _probe_health(self.port, HEARTBEAT_TIMEOUT):
            if self._hb_fail_streak:
                print("[dev] 心跳恢复")
            self._hb_fail_streak = 0
            if self._hb_restarts and time.time() - self._last_spawn >= HB_STABLE_SECONDS:
                self._hb_restarts = 0
            return

        self._hb_fail_streak += 1
        print(
            f"[dev] 心跳失败 ({self._hb_fail_streak}/{HEARTBEAT_THRESHOLD})："
            f"127.0.0.1:{self.port}/api/health 无响应"
        )
        if self._hb_fail_streak >= HEARTBEAT_THRESHOLD:
            print("[dev] 判定僵死（进程在、但不回应），强杀重启")
            self._restarting = True
            try:
                self.stop_child()
                _wait_port_free(self.port)
                self.spawn()
                # 同 restart：不重扫基线，重启窗口里的改动留给下一轮 diff
            finally:
                self._restarting = False
            self._hb_fail_streak = 0
            self._hb_restarts += 1

    # ---------- 主循环 ---------- #

    def _consume_stale_stop_flag(self) -> None:
        """启动时消费上一轮残留的停止信号：本进程是新一轮托管，重新拉桥接。

        否则异常退出后 flag 残留，重启也起不来桥接，只能手工删文件。
        """
        if self.bridge_enabled and STOP_FLAG.exists():
            try:
                STOP_FLAG.unlink()
                print("[dev] 清掉上一轮残留的桥接停止信号 stop.flag")
            except OSError as exc:
                print(f"[dev] 清除停止信号失败：{exc}")

    def run(self) -> None:
        self._consume_stale_stop_flag()
        self._baseline = _scan_watch_tree(WATCH_DIR)
        print(f"[dev] 监视 {WATCH_DIR}")
        print(f"[dev] 排除：{sorted(EXCLUDE_DIRS)}；后缀：{sorted(WATCH_SUFFIXES)}")
        print(
            "[dev] 心跳："
            + (
                f"每 {HEARTBEAT_INTERVAL:.0f}s 探 /api/health，"
                f"连失 {HEARTBEAT_THRESHOLD} 次强杀重启（--no-heartbeat 关闭）"
                if self.hb_enabled
                else "已关闭（--no-heartbeat）"
            )
        )
        if self.bridge_enabled:
            # 手工桥接已经占着锁端口时**不接管**：我们拉起的第二个会立刻以
            # 退出码 4 死掉，还可能把人手工那个搅乱。让用户自己选归谁管。
            if not _port_is_free(self.lock_port):
                self._bridge_managed = False
                print(
                    f"[dev] 锁端口 {self.lock_port} 已被占用 —— 检测到已有桥接在跑"
                    "（可能手工启动的），**不接管桥接**，只管 Web。"
                    "要托管请先停掉那个桥接再重启 dev_server。"
                )
            else:
                print(f"[dev] 桥接：托管（锁端口 {self.lock_port}，日志 {BRIDGE_LOG.name}）")
        else:
            self._bridge_managed = False
            print("[dev] 桥接：不托管（--no-bridge）")
        self.spawn()
        if self._bridge_managed:
            self.spawn_bridge()

        changed_since: list[str] = []
        last_change = 0.0
        while not self._stop:
            time.sleep(SCAN_INTERVAL)
            current = _scan_watch_tree(WATCH_DIR)
            changed = _diff(self._baseline, current)
            if changed:
                changed_since.extend(changed)
                last_change = time.time()
                self._baseline = current
            elif changed_since and (time.time() - last_change) >= DEBOUNCE_SECONDS:
                self.restart(changed_since)
                changed_since = []
                last_change = 0.0
                continue  # 刚重启完，先给子进程一轮时间，再做存活/僵死判断
            # ---- 桥接看护：退出处置优先于僵死探测 ---- #
            if (
                self._bridge_managed
                and not self._bridge_restarting
                and self.bridge_proc is not None
                and self.bridge_proc.poll() is not None
            ):
                self._handle_bridge_exit()
            elif self._bridge_managed and not changed_since:
                self._check_bridge_lock()
            if not changed_since and self._needs_respawn():
                # 存活检查让位于文件变更：否则「先拉起、随后防抖到期又杀掉重拉」
                print(f"[dev] 子进程意外退出（code={self.proc.returncode}），自动重启")
                _wait_port_free(self.port)
                try:
                    self.spawn()
                except OSError as exc:
                    print(f"[dev] 自动重启失败：{exc}")
                # 不重扫基线：崩溃窗口里的改动同样要留给下一轮 diff
            elif not changed_since and self._should_probe():
                self.check_heartbeat()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dev_server.py",
        description="FreeAgent 开发服务器：改 .py 自动重启 Web 与飞书桥接",
    )
    parser.add_argument("--port", type=int, default=8770, help="Web 端口（默认 8770）")
    parser.add_argument(
        "--no-heartbeat", action="store_true", help="关闭 HTTP 心跳，只按文件变更重启"
    )
    parser.add_argument(
        "--no-bridge", action="store_true",
        help="不托管飞书桥接（桥接自己跑，dev_server 只管 Web）",
    )
    args = parser.parse_args(argv)

    # 端口被别人占着时**当场说清原因**，不要绑失败三次才让人猜。
    free, reason = _port_status(args.port)
    if not free:
        print(f"[dev] 没法启动：{reason}")
        return 2

    server = DevServer(
        args.port, heartbeat=not args.no_heartbeat, bridge=not args.no_bridge
    )

    def _request_stop(*_args) -> None:
        server._stop = True

    signal.signal(signal.SIGINT, _request_stop)
    # Windows 上 Ctrl+Break 走 **SIGBREAK**，而 CPython 默认不给它装 handler ——
    # 直接 TerminateProcess：``finally`` 不跑、子进程成孤儿、pid 文件留着。
    # 实测踩过（外部发 CTRL_BREAK 时退出码 0xC000013A、日志里没有「已退出」），
    # 所以这一行不是可选的：它决定「停止时收不收得干净」。
    for _sig in (signal.SIGTERM, getattr(signal, "SIGBREAK", None)):
        if _sig is None:
            continue
        try:
            signal.signal(_sig, _request_stop)
        except (ValueError, OSError):
            pass  # 非主线程 / 平台不支持：至少 SIGINT 还在

    try:
        server.run()
    except KeyboardInterrupt:
        server._stop = True
    finally:
        server.stop_child()
        server.stop_bridge()
        if server._bridge_log_fh is not None:
            try:
                server._bridge_log_fh.close()
            except OSError:
                pass
        PID_FILE.unlink(missing_ok=True)
        BRIDGE_PID_FILE.unlink(missing_ok=True)
        print("[dev] 已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
