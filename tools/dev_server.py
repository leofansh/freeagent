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
* **只重启 Web。** 飞书桥接是**另一个进程**，改 ``feishu/`` 下的代码本脚本管不到 ——
  检测到这类变更会打一行提醒，但不会替你重启它（那是 ``tools/restart_bridge.py`` 的事）。
* **正在跑的会话会断。** 重启 = 进程没了，引擎那一轮跟着没了。这是开发的代价，不是 bug。
* 每次重启都会走一遍 ``serve()``，其中 ``daily_backup`` 会跑一次（当日幂等，不重复备份）。

用法
--------
    python tools/dev_server.py                 # 默认 8770，带心跳
    python tools/dev_server.py --port 8771
    python tools/dev_server.py --no-heartbeat  # 只用文件变更判活，不探 HTTP
    Ctrl+C 退出（同时停子进程）

Windows 上 ``taskkill /F`` 硬杀**本脚本**会遗留孤儿子进程；子进程 PID 记在
``.dev_server.pid``，清理：``taskkill /F /T /PID (Get-Content .dev_server.pid)``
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
    def __init__(self, port: int, *, heartbeat: bool = True) -> None:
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

    def restart(self, changed: list[str]) -> None:
        print(f"[dev] 检测到 {len(changed)} 个文件变更，重启：")
        for path in changed[:5]:
            print(f"    - {Path(path).relative_to(ROOT)}")
        if len(changed) > 5:
            print(f"    ... 等 {len(changed) - 5} 个")
        if any(BRIDGE_PACKAGE in path for path in changed):
            print(
                "[dev] 注意：以上含 feishu/ 下的代码 —— 那是**桥接进程**在跑，"
                "重启 Web 对它无效（要重启走 tools/restart_bridge.py）"
            )
        self._restarting = True
        try:
            self.stop_child()
            if not _wait_port_free(self.port):
                print(f"[dev] 警告：端口 {self.port} {PORT_RELEASE_TIMEOUT:.0f}s 未释放，仍尝试启动")
            time.sleep(0.5)
            self.spawn()
            # **故意不重扫基线**。停止 + 等待端口 + 起新进程大约要 10 秒，
            # 这期间人很可能又保存了一次；如果在这里把快照收成新基线，
            # 那次保存就永远进不了 ``changed_since`` —— 不重启、不报错，
            # 人以为改了，跑的还是旧的。留给主循环下一轮 diff 去发现。
        finally:
            self._restarting = False

    def _needs_respawn(self) -> bool:
        """子进程自己退了（不是重启流程杀的）且已过防抖窗口。"""
        return (
            not self._restarting
            and self.proc is not None
            and self.proc.poll() is not None
            and time.time() - self._last_spawn >= RESPAWN_DEBOUNCE
        )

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

    def run(self) -> None:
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
        self.spawn()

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
            elif not changed_since and self._needs_respawn():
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
        prog="dev_server.py", description="FreeAgent 开发服务器：改 .py 自动重启 Web"
    )
    parser.add_argument("--port", type=int, default=8770, help="端口（默认 8770）")
    parser.add_argument(
        "--no-heartbeat", action="store_true", help="关闭 HTTP 心跳，只按文件变更重启"
    )
    args = parser.parse_args(argv)

    # 端口被别人占着时**当场说清原因**，不要绑失败三次才让人猜。
    free, reason = _port_status(args.port)
    if not free:
        print(f"[dev] 没法启动：{reason}")
        return 2

    server = DevServer(args.port, heartbeat=not args.no_heartbeat)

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
        PID_FILE.unlink(missing_ok=True)
        print("[dev] 已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
