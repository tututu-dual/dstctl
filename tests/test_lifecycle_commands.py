"""Lifecycle command construction: tilde expansion and working directory."""

import os
import time
import unittest
from unittest import mock

from dstctl.core.lifecycle import ClusterLifecycle
from dstctl.errors import BackendError

from .helpers import TempEnv


class FakeBackend:
    pass


class RecordingBackend:
    """Records every call so start()'s tmux conversation can be asserted."""

    def __init__(self):
        self.calls = []
        self._windows = []

    def has_session(self, cluster):
        return False

    def create_session(self, cluster, cwd):
        self.calls.append(("create_session", cluster, cwd))

    def create_shard(self, cluster, shard, cwd, command, pre_commands=None):
        self._windows.append("shard-" + shard)
        self.calls.append(("create_shard", cluster, shard, cwd, command,
                           pre_commands))

    def list_panes(self, cluster):
        # every created shard is instantly RUNNING so the poll finishes
        from dstctl.models import PaneInfo

        return [
            PaneInfo(window=window, dead=False, pid=12345 + index,
                     command="dontstarve", exit_code=None)
            for index, window in enumerate(self._windows)
        ]

    def send_keys(self, cluster, window, text):
        self.calls.append(("send_keys", cluster, window, text))

    def send_ctrl_c(self, cluster, window):
        self.calls.append(("send_ctrl_c", cluster, window))

    def kill_session(self, cluster):
        self.calls.append(("kill_session", cluster))

    def kill_window(self, cluster, window):
        self.calls.append(("kill_window", cluster, window))


class FakeLogger:
    def debug(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass


class RecordingLogger(FakeLogger):
    def __init__(self):
        self.messages = []

    def info(self, *a, **k):
        self.messages.append(a)

    def warning(self, *a, **k):
        self.messages.append(a)


def make_lifecycle(config):
    return ClusterLifecycle(
        config, FakeBackend(), FakeLogger(),
        cluster_root=Path("/srv/clusters"),
        state_root=Path("/srv/state"),
        log_root=Path("/srv/state/logs"),
    )


from pathlib import Path


class ServerCommandTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.env.root)

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        self.env.cleanup()

    def test_tilde_install_dir_is_expanded(self):
        binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")

        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {},
            "storage": {},
        }
        lifecycle = make_lifecycle(config)
        command = lifecycle._server_command("MyCluster", "Master")
        self.assertNotIn("~", command)
        self.assertIn(str(binary), command)
        self.assertTrue(command.startswith("exec "))

    def test_missing_binary_raises_clear_error(self):
        config = {
            "server": {"install_dir": "~/.local/opt/missing", "architecture": "x64"},
            "runtime": {},
            "storage": {},
        }
        lifecycle = make_lifecycle(config)
        with self.assertRaises(BackendError) as caught:
            lifecycle._server_command("MyCluster", "Master")
        self.assertIn("服务器二进制不存在", str(caught.exception))
        self.assertIn("dstctl doctor", str(caught.exception))

    def test_dedicated_server_directory_model(self):
        """专用服务器：storage 根 = 集群根的父级，conf_dir = 集群根目录名。

        Klei 官方文档：路径拼成
        <persistent_storage_root>/<conf_dir>/<cluster>/<shard>/，
        storage 根是绝对路径，conf_dir 是目录名（不能含 /）。"""
        binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")

        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {},
            "storage": {},
        }
        lifecycle = make_lifecycle(config)  # cluster_root = /srv/clusters
        command = lifecycle._server_command("MyCluster", "Master")
        self.assertIn("-persistent_storage_root /srv ", command)
        self.assertIn("-conf_dir clusters", command)
        self.assertTrue(command.endswith("-cluster MyCluster -shard Master"))

    def test_storage_override_splits_root_and_name(self):
        binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")

        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {},
            "storage": {"persistent_storage_root": "/srv/klei", "conf_dir": "saves"},
        }
        lifecycle = make_lifecycle(config)
        command = lifecycle._server_command("MyCluster", "Master")
        self.assertIn("-persistent_storage_root /srv/klei ", command)
        self.assertIn("-conf_dir saves ", command)

    def test_conf_dir_with_slash_is_rejected(self):
        """conf_dir 按官方语义只能是目录名，含 / 必须拒绝。"""
        from dstctl.errors import DSTCtlError

        binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")

        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {},
            "storage": {"conf_dir": "relative/conf"},
        }
        lifecycle = make_lifecycle(config)
        with self.assertRaises(DSTCtlError):
            lifecycle._server_command("MyCluster", "Master")


class BroadcastTest(unittest.TestCase):
    def test_broadcast_sends_only_to_active_shards(self):
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [
                    PaneInfo(window="shard-Master", dead=False, pid=1,
                             command="dontstarve", exit_code=None),
                    PaneInfo(window="shard-Caves", dead=False, pid=2,
                             command="dontstarve", exit_code=None),
                    PaneInfo(window="shard-Moon", dead=True, pid=None,
                             command="dontstarve", exit_code="1"),
                ]

        backend = Backend()
        lifecycle = ClusterLifecycle(
            {"server": {"architecture": "x64"}, "runtime": {}, "storage": {}},
            backend, FakeLogger(),
            cluster_root=Path("/srv/clusters"),
            state_root=Path("/srv/state"),
            log_root=Path("/srv/state/logs"),
        )
        count = lifecycle.broadcast("MyCluster", "c_save()")
        self.assertEqual(count, 2)
        saves = [call for call in backend.calls
                 if call[0] == "send_keys" and call[3] == "c_save()"]
        self.assertEqual(len(saves), 2)

    def test_send_to_shard_targets_one_window(self):
        from dstctl.errors import BackendError
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=1,
                                 command="dontstarve", exit_code=None)]

        backend = Backend()
        lifecycle = ClusterLifecycle(
            {"server": {"architecture": "x64"}, "runtime": {}, "storage": {}},
            backend, FakeLogger(),
            cluster_root=Path("/srv/clusters"),
            state_root=Path("/srv/state"),
            log_root=Path("/srv/state/logs"),
        )
        lifecycle.send_to_shard("MyCluster", "Master", "c_rollback(1)")
        self.assertIn(("send_keys", "MyCluster", "shard-Master", "c_rollback(1)"),
                      backend.calls)
        with self.assertRaises(BackendError):
            lifecycle.send_to_shard("MyCluster", "Caves", "c_save()")  # 无此窗口


class AnnounceTest(unittest.TestCase):
    def test_announce_broadcasts_to_active_shards(self):
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [
                    PaneInfo(window="shard-Master", dead=False, pid=1,
                             command="dontstarve", exit_code=None),
                    PaneInfo(window="shard-Caves", dead=False, pid=2,
                             command="dontstarve", exit_code=None),
                    PaneInfo(window="shard-Caves", dead=True, pid=None,
                             command="dontstarve", exit_code="1"),
                ]

        backend = Backend()
        lifecycle = ClusterLifecycle(
            {"server": {"architecture": "x64"}, "runtime": {}, "storage": {}},
            backend, FakeLogger(),
            cluster_root=Path("/srv/clusters"),
            state_root=Path("/srv/state"),
            log_root=Path("/srv/state/logs"),
        )
        sent = lifecycle.announce("MyCluster", '更新啦 "马上" 重启')
        self.assertTrue(sent)
        announces = [call for call in backend.calls
                     if call[0] == "send_keys" and "c_announce" in call[3]]
        # 只发给两个活动 shard，死窗口不发
        self.assertEqual(len(announces), 2)
        for _kind, _c, window, text in announces:
            self.assertTrue(window.startswith("shard-"))
            self.assertIn("更新啦", text)
            self.assertIn('\\"马上\\"', text)  # 引号被转义


class StopModesTest(unittest.TestCase):
    """Non-blocking stop returns after sending the console commands."""

    def setUp(self):
        self.env = TempEnv()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.env.root)
        self.binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b"")
        self.env.make_cluster("Cluster_A")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        self.env.cleanup()

    def _lifecycle(self, backend):
        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {"startup_timeout_seconds": 5, "shutdown_grace_seconds": 60,
                        "shutdown_timeout_seconds": 5},
            "storage": {},
        }
        return ClusterLifecycle(
            config, backend, FakeLogger(),
            cluster_root=self.env.cluster_root,
            state_root=self.env.state_root,
            log_root=self.env.state_root / "logs",
        )

    def test_nonblocking_stop_defers_shutdown_to_waiter(self):
        """x（非阻塞、非立即）：只写 STOPPING 标记就返回；公告、宽限期、
        SIGINT 全部交给分离的收尾进程（dstctl stop --wait）。"""
        from dstctl.core.state import read_marker
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=123,
                                 command="dontstarve", exit_code=None)]

        backend = Backend()
        lifecycle = self._lifecycle(backend)
        start = time.monotonic()
        lifecycle.stop("Cluster_A", wait=False)
        self.assertLess(time.monotonic() - start, 2.0)  # 不等 60 秒宽限期
        marker = read_marker(lifecycle.state_root, "Cluster_A")
        self.assertIsNotNone(marker)
        self.assertEqual(marker.op, "stop")
        # 这里不能发公告/Ctrl-C：否则宽限期形同虚设
        self.assertFalse(any(call[0] == "send_ctrl_c" for call in backend.calls))
        sent = [call for call in backend.calls if call[0] == "send_keys"]
        self.assertFalse(any("c_announce" in call[3] for call in sent))

    def test_wait_stop_announces_waits_grace_then_ctrl_c(self):
        """wait=True（--wait / 收尾进程）：先公告 → 等宽限期 → 再发 Ctrl-C。"""
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def __init__(self):
                super().__init__()
                self.alive = True
                self.events = []

            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=not self.alive,
                                 pid=123, command="dontstarve", exit_code=None)]

            def send_keys(self, cluster, window, text):
                super().send_keys(cluster, window, text)
                if "c_announce" in text:
                    self.events.append("announce")

            def send_ctrl_c(self, cluster, window):
                super().send_ctrl_c(cluster, window)
                self.events.append("ctrl_c")
                self.alive = False

        backend = Backend()
        lifecycle = self._lifecycle(backend)  # shutdown_grace_seconds = 60
        with mock.patch("dstctl.core.lifecycle.matches_server", return_value=True), \
                mock.patch("dstctl.core.lifecycle._sleep_chunks",
                           side_effect=lambda seconds: backend.events.append(("grace", seconds))):
            lifecycle.stop("Cluster_A", wait=True)
        self.assertEqual(backend.events, ["announce", ("grace", 60), "ctrl_c"])

    def test_immediate_nonblocking_stop_skips_announce(self):
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=123,
                                 command="dontstarve", exit_code=None)]

        backend = Backend()
        lifecycle = self._lifecycle(backend)
        lifecycle.stop("Cluster_A", immediate=True, wait=False)
        self.assertTrue(any(call[0] == "send_ctrl_c" for call in backend.calls))
        sent = [call for call in backend.calls if call[0] == "send_keys"]
        self.assertFalse(any("c_announce" in call[3] for call in sent))

    def test_start_refuses_alive_shards(self):
        from dstctl.errors import SafetyError
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=123,
                                 command="dontstarve", exit_code=None)]

        lifecycle = self._lifecycle(Backend())
        with self.assertRaises(SafetyError):
            lifecycle.start("Cluster_A")

    def test_wait_stop_retries_ctrl_c_after_gap(self):
        """SIGINT 即时可靠，正常情况下一次就够；仍未退出的按间隔补发，
        最多 2 次（间隔可配，测试置 0）。"""
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def __init__(self):
                super().__init__()
                self.alive = True

            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Caves", dead=not self.alive,
                                 pid=123, command="dontstarve", exit_code=None)]

            def send_ctrl_c(self, cluster, window):
                super().send_ctrl_c(cluster, window)
                sends = sum(1 for call in self.calls if call[0] == "send_ctrl_c")
                if sends >= 2:  # 第一次没退出，补发后退出
                    self.alive = False

        backend = Backend()
        lifecycle = self._lifecycle(backend)
        with mock.patch("dstctl.core.lifecycle._CTRL_C_RETRY_SECONDS", 0):
            lifecycle.stop("Cluster_A", immediate=True, wait=True)
        ctrl_cs = [call for call in backend.calls if call[0] == "send_ctrl_c"]
        self.assertGreaterEqual(len(ctrl_cs), 2)
        self.assertIn(("kill_session", "Cluster_A"), backend.calls)

    def test_wait_stop_kills_hook_hung_windows(self):
        """钩子卡住：窗口进程不是服务器时，停止流程直接关窗不等超时。"""
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def __init__(self):
                super().__init__()
                self.killed = False

            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                if self.killed:
                    return []
                return [PaneInfo(window="shard-Caves", dead=False, pid=123,
                                 command="curl", exit_code=None)]

            def kill_window(self, cluster, window):
                super().kill_window(cluster, window)
                self.killed = True

        backend = Backend()
        lifecycle = self._lifecycle(backend)  # shutdown_timeout=5s
        start = time.monotonic()
        with mock.patch("dstctl.core.lifecycle.matches_server", return_value=False):
            lifecycle.stop("Cluster_A", immediate=True, wait=True)
        self.assertLess(time.monotonic() - start, 3.0)  # 不傻等 5 秒超时
        kill_windows = [call for call in backend.calls if call[0] == "kill_window"]
        self.assertEqual(kill_windows,
                         [("kill_window", "Cluster_A", "shard-Caves")])
        # 非游戏窗口不发 SIGINT（那会打死钩子后把游戏开起来），直接关窗
        ctrl_cs = [call for call in backend.calls if call[0] == "send_ctrl_c"]
        self.assertEqual(ctrl_cs, [])
        self.assertIn(("kill_session", "Cluster_A"), backend.calls)

    def test_start_timeout_hints_hung_hook(self):
        """启动超时且窗口进程不是服务器时，报错点名启动前钩子。"""
        from dstctl.errors import BackendError
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def __init__(self):
                super().__init__()
                self.pane_queries = 0

            def has_session(self, cluster):
                return False

            def list_panes(self, cluster):
                self.pane_queries += 1
                if self.pane_queries == 1:  # 双启动检查时还没有窗口
                    return []
                return [PaneInfo(window="shard-Master", dead=False, pid=123,
                                 command="curl", exit_code=None)]

        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {"startup_timeout_seconds": 1},
            "storage": {},
        }
        lifecycle = ClusterLifecycle(
            config, Backend(), FakeLogger(),
            cluster_root=self.env.cluster_root,
            state_root=self.env.state_root,
            log_root=self.env.state_root / "logs",
        )
        start = time.monotonic()
        with mock.patch("dstctl.core.lifecycle.matches_server", return_value=False):
            with self.assertRaises(BackendError) as caught:
                lifecycle.start("Cluster_A")
        self.assertIn("启动前钩子", str(caught.exception))
        self.assertLess(time.monotonic() - start, 3.0)

    def test_nonblocking_stop_writes_stop_marker_first(self):
        """fire-and-forget 停止必须先写标记：其他进程的状态检查（TUI 刷新、
        CLI 预检）才能看到 STOPPING 而不是把即将退出的世界层误报为崩溃。"""
        from dstctl.core.state import read_marker
        from dstctl.models import PaneInfo

        class Backend(RecordingBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=123,
                                 command="dontstarve", exit_code=None)]

        backend = Backend()
        lifecycle = self._lifecycle(backend)
        lifecycle.stop("Cluster_A", immediate=True, wait=False)
        marker = read_marker(lifecycle.state_root, "Cluster_A")
        self.assertIsNotNone(marker)
        self.assertEqual(marker.op, "stop")


class StopWaiterCommandTest(unittest.TestCase):
    """manager.stop(wait=False) 启动的分离收尾进程命令（x 与 X 的差别）。"""

    def setUp(self):
        from dstctl.config import load_config
        from dstctl.core.manager import DSTManager

        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        config = load_config(self.env.config_path())

        class Backend:
            def has_session(self, cluster):
                return False

            def list_panes(self, cluster):
                return []

            def list_sessions(self):
                return []

            def kill_session(self, cluster):
                pass

        self.manager = DSTManager(config, FakeLogger(), "test", backend=Backend())

    def tearDown(self):
        self.env.cleanup()

    def _waiter_command(self, **kwargs):
        import sys

        with mock.patch("dstctl.core.manager.subprocess.Popen") as popen:
            self.manager.stop("Cluster_A", wait=False, **kwargs)
        self.assertTrue(popen.called)
        self.assertEqual(popen.call_args[0][0][0], sys.executable)
        return popen.call_args[0][0]

    def test_x_waiter_runs_blocking_stop_with_grace(self):
        """x：收尾进程做完整的 公告→宽限期→Ctrl-C。"""
        self.assertEqual(
            self._waiter_command()[1:],
            ["-m", "dstctl", "stop", "Cluster_A", "--wait"],
        )

    def test_X_waiter_skips_grace_and_forces(self):
        """X：收尾进程带 --immediate --force（跳过宽限期，超时强关）。"""
        self.assertEqual(
            self._waiter_command(force=True, immediate=True)[1:],
            ["-m", "dstctl", "stop", "Cluster_A", "--wait", "--force", "--immediate"],
        )


class ShardWorkingDirTest(unittest.TestCase):
    """The game must run with cwd = bin64/ (else Error loading main.lua)."""

    def setUp(self):
        self.env = TempEnv()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.env.root)
        self.binary = self.env.root / ".local" / "opt" / "dstserver" / "bin64" / \
            "dontstarve_dedicated_server_nullrenderer_x64"
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b"")
        self.cluster = self.env.make_cluster("Cluster_A")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        self.env.cleanup()

    def test_working_dir_is_binary_dir(self):
        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {"startup_timeout_seconds": 5},
            "storage": {},
        }
        lifecycle = make_lifecycle(config)
        self.assertEqual(lifecycle._server_working_dir(), self.binary.parent)

    @mock.patch("dstctl.core.lifecycle.matches_server", return_value=True)
    def test_start_uses_binary_dir_as_shard_window_cwd(self, _matches):
        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {"startup_timeout_seconds": 5},
            "storage": {},
        }
        backend = RecordingBackend()
        lifecycle = ClusterLifecycle(
            config, backend, FakeLogger(),
            cluster_root=self.env.cluster_root,
            state_root=self.env.state_root,
            log_root=self.env.state_root / "logs",
        )
        lifecycle.start("Cluster_A")
        create_shard = next(call for call in backend.calls if call[0] == "create_shard")
        _kind, _cluster, _shard, cwd, _command, _pre = create_shard
        self.assertEqual(cwd, self.binary.parent)  # NOT the cluster dir
        create_session = next(call for call in backend.calls if call[0] == "create_session")
        self.assertEqual(create_session[2], self.env.cluster_root / "Cluster_A")

    @mock.patch("dstctl.core.lifecycle.matches_server", return_value=True)
    def test_start_passes_before_start_hooks_to_every_shard(self, _matches):
        config = {
            "server": {"install_dir": "~/.local/opt/dstserver", "architecture": "x64"},
            "runtime": {"startup_timeout_seconds": 5},
            "storage": {},
            "hooks": {"before_start": [
                "export https_proxy=http://127.0.0.1:7890",
                "export no_proxy=localhost",
                "   ",  # 空白行应被过滤
            ]},
        }
        backend = RecordingBackend()
        logger = RecordingLogger()
        lifecycle = ClusterLifecycle(
            config, backend, logger,
            cluster_root=self.env.cluster_root,
            state_root=self.env.state_root,
            log_root=self.env.state_root / "logs",
        )
        lifecycle.start("Cluster_A")
        creates = [call for call in backend.calls if call[0] == "create_shard"]
        self.assertGreaterEqual(len(creates), 2)  # Master + Caves
        # 钩子带输出重定向：命令原样执行（env 语义不变），输出进 dstctl.log
        import shlex

        hook_log = str(self.env.state_root / "logs" / "dstctl.log")
        expected = [
            "{} >> {} 2>&1".format("export https_proxy=http://127.0.0.1:7890",
                                   shlex.quote(hook_log)),
            "{} >> {} 2>&1".format("export no_proxy=localhost",
                                   shlex.quote(hook_log)),
        ]
        for call in creates:
            self.assertEqual(call[5], expected)
        # 钩子执行记录写入工具日志（dstctl.log），空白行不计入
        logged = [msg for msg in logger.messages
                  if msg and msg[0].startswith("启动前钩子")]
        self.assertEqual(logged, [
            ("启动前钩子（%s）：%s", "Cluster_A",
             "export https_proxy=http://127.0.0.1:7890"),
            ("启动前钩子（%s）：%s", "Cluster_A", "export no_proxy=localhost"),
        ])
