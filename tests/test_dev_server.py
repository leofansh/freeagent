"""``tools/dev_server.py`` 的可测部分。

**不测「它能不能重启」** —— 那要真起进程，测出来的是这台机器的 ports 与
Windows 的 CTRL_BREAK 语义，跑到 CI 上就成随机红。这里只测判据：
监视哪些文件、怎么算变更、什么时候该重启、什么时候该探心跳。

四条性质值得单独钉住，因为它们每一条都能被一个善意的改动悄悄废掉：

* **只监视 ``.py`` 且排除 ``__pycache__``** —— 否则每写一次字节码就重启一次
  （``__pycache__`` 的 mtime 变化比源码还频繁）；
* **增 / 改 / 删都算变更** —— 只比 mtime 的话，删一个文件等于「没变化」；
* **子进程命令必须带 ``--no-browser``** —— 每重启一次弹一个浏览器窗口，
  开发时没法干活，而它不会报错，只会烦；
* **心跳失败要用连续计数，不是单次** —— 一次超时是负载毛刺，五次才是僵死。
"""

from __future__ import annotations

import importlib.util
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "dev_server.py"
_spec = importlib.util.spec_from_file_location("fa_dev_server", _MODULE_PATH)
dev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dev)  # type: ignore[union-attr]


# --- 监视范围 --------------------------------------------------------------- #


class TestScanTree:
    def test_only_py_files(self, tmp_path: Path) -> None:
        (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
        (tmp_path / "b.js").write_text("let x", encoding="utf-8")
        (tmp_path / "c.md").write_text("# t", encoding="utf-8")
        snap = dev._scan_watch_tree(tmp_path)
        assert [Path(p).name for p in snap] == ["a.py"]

    def test_skips_pycache(self, tmp_path: Path) -> None:
        (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
        cache = tmp_path / "__pycache__"
        cache.mkdir()
        (cache / "a.cpython-311.py").write_text("bytecode", encoding="utf-8")
        snap = dev._scan_watch_tree(tmp_path)
        assert len(snap) == 1
        assert "__pycache__" not in next(iter(snap))

    def test_recurses(self, tmp_path: Path) -> None:
        deep = tmp_path / "services" / "llm"
        deep.mkdir(parents=True)
        (deep / "providers.py").write_text("x = 1", encoding="utf-8")
        assert len(dev._scan_watch_tree(tmp_path)) == 1

    def test_mtime_is_nanoseconds(self, tmp_path: Path) -> None:
        """用 ``st_mtime_ns`` 而不是 ``st_mtime``：float 秒在 FAT / 快速保存下
        分辨率不够，同一秒内两次保存会得到相等的时间戳 → 漏重启。"""
        f = tmp_path / "a.py"
        f.write_text("x = 1", encoding="utf-8")
        snap = dev._scan_watch_tree(tmp_path)
        assert snap[str(f)] == f.stat().st_mtime_ns


# --- 变更判定 --------------------------------------------------------------- #


class TestDiff:
    def test_modified(self) -> None:
        assert dev._diff({"a": 1}, {"a": 2}) == ["a"]

    def test_added(self) -> None:
        assert dev._diff({}, {"a": 1}) == ["a"]

    def test_deleted(self) -> None:
        """删文件必须算变更 —— 只比「当前快照里有哪些」会漏掉这一整类。"""
        assert dev._diff({"a": 1}, {}) == ["a"]

    def test_no_change(self) -> None:
        assert dev._diff({"a": 1}, {"a": 1}) == []

    def test_sorted(self) -> None:
        got = dev._diff({}, {"b": 1, "a": 1, "c": 1})
        assert got == ["a", "b", "c"]


# --- 子进程命令 ------------------------------------------------------------- #


class TestChildCommand:
    def test_has_no_browser(self) -> None:
        """没有它，每重启一次都弹一个浏览器窗口。不报错，只是没法用。"""
        cmd = dev._child_command(8770)
        assert "--no-browser" in cmd

    def test_port_passed(self) -> None:
        cmd = dev._child_command(8771)
        assert cmd[cmd.index("--port") + 1] == "8771"

    def test_uses_package_entrypoint(self) -> None:
        """走既有的 ``python -m freeagent.web``，不另造启动路径。"""
        cmd = dev._child_command(8770)
        assert cmd[1:4] == ["-m", "freeagent.web", "--port"]

    def test_env_has_src_on_path(self) -> None:
        env = dev._child_env()
        assert str(dev.ROOT / "src") in env["PYTHONPATH"]
        assert env["PYTHONIOENCODING"] == "utf-8"


# --- 心跳 ------------------------------------------------------------------- #


class TestProbe:
    def test_any_http_response_is_alive(self) -> None:
        """500 也算活：那是它自己的 bug，重启治不了 bug，只会冲掉线索。"""

        class _Boom(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Boom)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            assert dev._probe_health(port, timeout=2.0) is True
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_nothing_listening_is_dead(self, unused_port: int) -> None:
        assert dev._probe_health(unused_port, timeout=0.5) is False


class TestHeartbeatState:
    def _server(self, port: int = 8770) -> "dev.DevServer":
        return dev.DevServer(port)

    def test_no_probe_during_grace(self) -> None:
        s = self._server()
        s.proc = _FakeProc()
        s._last_spawn = time.time()
        assert s._should_probe() is False

    def test_probe_after_grace(self) -> None:
        s = self._server()
        s.proc = _FakeProc()
        s._last_spawn = time.time() - dev.STARTUP_GRACE - 1
        s._last_probe = 0.0
        assert s._should_probe() is True

    def test_no_probe_when_disabled(self) -> None:
        s = dev.DevServer(8770, heartbeat=False)
        s.proc = _FakeProc()
        s._last_spawn = time.time() - dev.STARTUP_GRACE - 1
        assert s._should_probe() is False

    def test_no_probe_when_child_dead(self) -> None:
        """子进程已经退了 → 那是 _needs_respawn 的职责，别再探一次。"""
        s = self._server()
        s.proc = _FakeProc(returncode=1)
        s._last_spawn = time.time() - dev.STARTUP_GRACE - 1
        assert s._should_probe() is False

    def test_grace_backs_off_then_caps(self) -> None:
        """连续因心跳重启时宽限期逐次拉长 —— 防「起不来→杀→再起」风暴。"""
        s = self._server()
        s._hb_restarts = 0
        assert s._hb_grace() == dev.STARTUP_GRACE
        s._hb_restarts = 2
        assert s._hb_grace() == dev.STARTUP_GRACE * 3
        s._hb_restarts = 99
        assert s._hb_grace() == dev.STARTUP_GRACE * dev.HB_BACKOFF_MAX


class TestRespawnGuard:
    def test_needs_respawn_after_debounce(self) -> None:
        s = dev.DevServer(8770)
        s.proc = _FakeProc(returncode=1)
        s._last_spawn = time.time() - dev.RESPAWN_DEBOUNCE - 1
        assert s._needs_respawn() is True

    def test_not_respawn_inside_debounce(self) -> None:
        """语法错误会让子进程秒退 —— 不许立刻拉起，否则刷屏到看不清报错。"""
        s = dev.DevServer(8770)
        s.proc = _FakeProc(returncode=1)
        s._last_spawn = time.time()
        assert s._needs_respawn() is False

    def test_not_respawn_while_restarting(self) -> None:
        """重启流程自己杀的，别再拉一次。"""
        s = dev.DevServer(8770)
        s.proc = _FakeProc(returncode=1)
        s._last_spawn = time.time() - dev.RESPAWN_DEBOUNCE - 1
        s._restarting = True
        assert s._needs_respawn() is False

    def test_not_respawn_when_alive(self) -> None:
        s = dev.DevServer(8770)
        s.proc = _FakeProc()
        s._last_spawn = time.time() - dev.RESPAWN_DEBOUNCE - 1
        assert s._needs_respawn() is False


class TestPortCheck:
    def test_free_port_detected(self, unused_port: int) -> None:
        assert dev._port_is_free(unused_port) is True

    def test_busy_port_detected(self) -> None:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            assert dev._port_is_free(port) is False
        finally:
            httpd.shutdown()
            httpd.server_close()


class TestPortStatus:
    """失败原因要分开报 —— 两种错误要人做的事完全不同。"""

    def _patch(self, monkeypatch: pytest.MonkeyPatch, exc: OSError) -> None:
        class _Sock:
            def setsockopt(self, *a: object) -> None:
                pass

            def bind(self, addr: object) -> None:
                raise exc

            def close(self) -> None:
                pass

        monkeypatch.setattr(dev.socket, "socket", lambda *a, **k: _Sock())

    def test_in_use_says_close_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._patch(monkeypatch, OSError(10048, "in use"))
        free, reason = dev._port_status(8770)
        assert free is False
        assert "占用" in reason
        assert "--port" in reason

    def test_other_error_does_not_blame_a_process(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """保留端口 / 权限不足也是 bind 失败，但杀进程没用。
        这时说「是不是开着 Web UI」会把带去反复杀一个不存在的东西。"""
        self._patch(monkeypatch, OSError(10013, "permission"))
        free, reason = dev._port_status(8770)
        assert free is False
        assert "占用" not in reason
        assert "换" in reason


class TestServeSigbreak:
    """``serve()`` 必须把 SIGBREAK 变成 KeyboardInterrupt。

    这是本脚本「优雅重启」能成立的前提：``dev_server`` 发的就是 CTRL_BREAK，
    而 Windows 上 CPython **默认不给 SIGBREAK 装 handler** —— 没有它，
    ``serve()`` 的 ``finally`` 不跑，``app.close()`` 不执行，引擎子进程成孤儿。
    第二条用静态守卫而不是真跑：``serve()`` 会 ``build_app()`` + 绑端口，
    起一遍的副作用远大于它要证明的东西。
    """

    def test_interrupt_raises_keyboard_interrupt(self) -> None:
        from freeagent.web.serve import _interrupt

        with pytest.raises(KeyboardInterrupt):
            _interrupt(21, None)

    def test_serve_registers_sigbreak(self) -> None:
        import inspect

        from freeagent.web import serve as serve_mod

        assert "SIGBREAK" in inspect.getsource(serve_mod.serve)


class TestBridgeHint:
    def test_feishu_package_constant(self) -> None:
        """``feishu/`` 的分流靠 ``_pkg_of`` 认顶层包名 —— 它错了就永远重启错对象。"""
        assert dev.BRIDGE_PACKAGE.rstrip("\\/") == "feishu"


# --- 变更分流（V1.232：桥接也托管） ------------------------------------------ #


class TestChangeRouting:
    """``_pkg_of`` / ``_route_changes``：改哪个包要重启谁。

    依赖事实（2026-12-09 核对）：
    * Web 的飞书配置/状态页 import ``feishu.*`` → 改 feishu 两个都重启；
    * 桥接懒加载 ``services.*``、import 顶层 ``help_text`` → 共享代码两个都中；
    * 桥接不 import ``web`` 包 → 只改 web 只重启 Web。
    """

    def _p(self, rel: str) -> str:
        return str(dev.WATCH_DIR) + "\\" + rel.replace("/", "\\")

    def test_feishu_change_restarts_both(self) -> None:
        assert dev._route_changes([self._p("feishu/bridge.py")]) == (True, True)

    def test_web_only_change_restarts_web_alone(self) -> None:
        assert dev._route_changes([self._p("web/serve.py")]) == (True, False)

    def test_shared_change_restarts_both(self) -> None:
        for rel in ("services/approval.py", "app.py", "help_text.py"):
            assert dev._route_changes([self._p(rel)]) == (True, True), rel

    def test_mixed_web_and_shared_restarts_both(self) -> None:
        changed = [self._p("web/serve.py"), self._p("services/chat.py")]
        assert dev._route_changes(changed) == (True, True)

    def test_pkg_of_tops(self) -> None:
        assert dev._pkg_of(self._p("feishu/bridge.py")) == "feishu"
        assert dev._pkg_of(self._p("web/serve.py")) == "web"
        assert dev._pkg_of(self._p("app.py")) == "app"

    def test_pkg_of_outside_watch_tree_is_empty(self) -> None:
        assert dev._pkg_of("D:/somewhere/else.py") == ""

    def test_empty_change_list_restarts_nothing(self) -> None:
        """没有变更就不该动手 —— 防抖清空后误触发空重启会把两个子进程都打断。"""
        assert dev._route_changes([]) == (False, False)


class TestBridgeSupervision:
    """桥接托管的判据：命令、锁端口、退出码处置、优雅停的前提。"""

    def test_bridge_child_command(self) -> None:
        """与 ``_svc_bridge.cmd`` 同一入口 ``-m freeagent.feishu.bridge``，带 ``-u``。"""
        cmd = dev._bridge_child_command()
        assert cmd[1:4] == ["-u", "-m", "freeagent.feishu.bridge"]
        assert "--verbose" in cmd

    def test_bridge_lock_port_default_and_env(self) -> None:
        assert dev._bridge_lock_port({}) == 8771
        assert dev._bridge_lock_port({"FEISHU_LOCK_PORT": "8781"}) == 8781
        # 坏值回默认，不抛 —— 监督进程不该被一个环境变量拼写错误弄死。
        assert dev._bridge_lock_port({"FEISHU_LOCK_PORT": "abc"}) == 8771

    def test_fatal_exit_disables_management(self) -> None:
        """退出码 2/3/4（配置错/缺 extra/锁被占）再拉起只会循环失败。"""
        server = dev.DevServer(8770, heartbeat=False)
        server._bridge_last_spawn = time.time() - 60

        class _Dead:
            returncode = 4

            def poll(self):
                return 4

        server.bridge_proc = _Dead()
        spawned: list[object] = []
        server.spawn_bridge = lambda: spawned.append(1)  # type: ignore[method-assign]
        server._handle_bridge_exit()
        assert server._bridge_managed is False
        assert spawned == []

    def test_crash_exit_respawns_after_debounce(self) -> None:
        server = dev.DevServer(8770, heartbeat=False)
        server._bridge_last_spawn = time.time() - 60

        class _Dead:
            returncode = 1

            def poll(self):
                return 1

        server.bridge_proc = _Dead()
        spawned: list[object] = []
        server.spawn_bridge = lambda: spawned.append(1)  # type: ignore[method-assign]
        server._handle_bridge_exit()
        assert server._bridge_managed is True
        assert len(spawned) == 1

    def test_crash_inside_debounce_does_not_respawn(self) -> None:
        server = dev.DevServer(8770, heartbeat=False)
        server._bridge_last_spawn = time.time()  # 刚拉起

        class _Dead:
            returncode = 1

            def poll(self):
                return 1

        server.bridge_proc = _Dead()
        spawned: list[object] = []
        server.spawn_bridge = lambda: spawned.append(1)  # type: ignore[method-assign]
        server._handle_bridge_exit()
        assert spawned == []

    def test_bridge_sigbreak_registered(self) -> None:
        """优雅停的前提：``bridge.main`` 必须装 SIGBREAK handler。

        第二条用静态守卫而不是真跑 —— 桥接 ``main()`` 会连飞书长连接，
        起一遍的副作用远大于它要证明的东西。``web/serve.py`` 在 V1.221
        装了同一修法，桥接是 V1.232 补齐的同一缺口。
        """
        import inspect

        from freeagent.feishu import bridge as bridge_mod

        with pytest.raises(KeyboardInterrupt):
            bridge_mod._interrupt_on_break(21, None)
        assert "SIGBREAK" in inspect.getsource(bridge_mod.main)


class TestStopFlag:
    """Web 点停止写下的 stop.flag：看护器见到后停托管、消费信号，不重拉。"""

    def test_exit_respects_flag_and_consumes(self, monkeypatch, tmp_path) -> None:
        flag = tmp_path / "stop.flag"
        flag.touch()
        monkeypatch.setattr(dev, "STOP_FLAG", flag)
        server = dev.DevServer(8770, heartbeat=False)
        server._bridge_last_spawn = time.time() - 60

        class _Dead:
            returncode = 1

            def poll(self):
                return 1

        server.bridge_proc = _Dead()
        spawned: list[object] = []
        server.spawn_bridge = lambda: spawned.append(1)  # type: ignore[method-assign]
        server._handle_bridge_exit()
        assert server._bridge_managed is False
        assert spawned == []
        assert not flag.exists(), "信号被消费，不留到下一次启动"

    def test_spawn_bridge_respects_flag(self, monkeypatch, tmp_path) -> None:
        flag = tmp_path / "stop.flag"
        flag.touch()
        monkeypatch.setattr(dev, "STOP_FLAG", flag)
        server = dev.DevServer(8770, heartbeat=False)
        assert server.spawn_bridge() is None
        assert server._bridge_managed is False

    def test_consume_stale_flag_on_start(self, monkeypatch, tmp_path) -> None:
        flag = tmp_path / "stop.flag"
        flag.touch()
        monkeypatch.setattr(dev, "STOP_FLAG", flag)
        server = dev.DevServer(8770, heartbeat=False)
        server._consume_stale_stop_flag()
        assert not flag.exists(), "上一轮残留的停止信号在启动时被消费"


# --- 夹具 ------------------------------------------------------------------- #


@pytest.fixture
def unused_port() -> int:
    """一个**当时**没人用的端口。

    先 bind 0 让内核挑一个、再关掉 —— 中间有窗口可能被别的进程抢走，
    但只用于「连上去必然失败」这类断言，抢走也只会让它更成立。
    """
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


class _FakeProc:
    """够用的假进程：``poll()`` 回 returncode，``pid`` 存在。"""

    def __init__(self, returncode: int | None = None) -> None:
        self.pid = 4242
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


class _Quiet(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass
