"""TmuxBackend: command construction and output parsing via a fake tmux (T11)."""

import os
import unittest

from dstctl.core.runtime import TmuxBackend, session_name, window_name
from dstctl.errors import BackendError

from .helpers import TempEnv

FAKE_TMUX = """#!/bin/sh
shift 2   # drop -L <socket>, like real tmux would
echo "$@" >> "$FAKE_TMUX_LOG"
case "$1" in
  list-sessions)
    printf 'dstctl-Cluster_A\\ndstctl-Cluster_B\\n'
    ;;
  list-panes)
    printf 'shard-Master\\t0\\t12345\\tdontstarve\\t\\n'
    printf 'shard-Caves\\t1\\t\\tdontstarve\\t1\\n'
    printf 'control\\t0\\t99999\\tbash\\t\\n'
    ;;
  *)
    exit 0
    ;;
esac
exit 0
"""


class FakeLogger:
    def debug(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


class TmuxBackendTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.log_path = self.env.root / "tmux-args.log"
        os.environ["FAKE_TMUX_LOG"] = str(self.log_path)
        bin_dir = self.env.root / "bin"
        bin_dir.mkdir()
        self.fake = bin_dir / "tmux"
        self.fake.write_text(FAKE_TMUX, encoding="utf-8")
        self.fake.chmod(0o755)
        self.backend = TmuxBackend("dstctl", FakeLogger(), tmux_bin=str(self.fake))

    def tearDown(self):
        os.environ.pop("FAKE_TMUX_LOG", None)
        self.env.cleanup()

    def _calls(self):
        return self.log_path.read_text(encoding="utf-8").splitlines()

    def test_naming(self):
        self.assertEqual(session_name("MyCluster"), "dstctl-MyCluster")
        self.assertEqual(window_name("Master"), "shard-Master")
        self.assertEqual(window_name("Moon Island!"), "shard-Moon_Island_")
        self.assertEqual(window_name("洞穴"), "shard-__")

    def test_create_session_arguments(self):
        self.backend.create_session("MyCluster", cwd="/srv/clusters/MyCluster")
        self.assertIn(
            "new-session -d -s dstctl-MyCluster -n control -c /srv/clusters/MyCluster",
            self._calls(),
        )

    def test_create_shard_command_sequence(self):
        self.backend.create_shard(
            "MyCluster", "Master", cwd="/srv/clusters/MyCluster",
            command='exec /opt/dst/bin64/dontstarve_dedicated_server_nullrenderer_x64 -cluster MyCluster -shard Master',
        )
        calls = self._calls()
        self.assertEqual(calls[0], "new-window -d -t dstctl-MyCluster -n shard-Master -c /srv/clusters/MyCluster")
        self.assertEqual(calls[1], "set-window-option -t dstctl-MyCluster:shard-Master remain-on-exit on")
        # 不捕获 pane 输出（无 pipe-pane）：dstctl logs 读游戏自己的 server_log.txt
        self.assertTrue(calls[2].startswith("send-keys -t dstctl-MyCluster:shard-Master "))
        self.assertTrue(calls[2].endswith(" Enter"))
        # the exact server command is the last argument before "Enter"
        self.assertIn("-cluster MyCluster -shard Master", calls[2])

    def test_create_shard_runs_pre_commands_before_exec(self):
        """启动前钩子：先逐条输入 shell 命令，最后才是 exec 服务器。"""
        self.backend.create_shard(
            "MyCluster", "Master", cwd="/srv/clusters/MyCluster",
            command="exec dontstarve ...",
            pre_commands=["export https_proxy=http://127.0.0.1:7890",
                          "export no_proxy=localhost"],
        )
        calls = self._calls()
        # 钩子经 send_keys（带 Enter 冲洗 + 命令 + Enter），且位于 exec 之前
        self.assertIn("send-keys -t dstctl-MyCluster:shard-Master Enter", calls)
        hook1 = calls.index(
            "send-keys -t dstctl-MyCluster:shard-Master export https_proxy=http://127.0.0.1:7890 Enter")
        hook2 = calls.index(
            "send-keys -t dstctl-MyCluster:shard-Master export no_proxy=localhost Enter")
        exec_index = calls.index("send-keys -t dstctl-MyCluster:shard-Master exec dontstarve ... Enter")
        self.assertLess(hook1, hook2)
        self.assertLess(hook2, exec_index)

    def test_list_panes_parsing(self):
        panes = self.backend.list_panes("MyCluster")
        self.assertEqual(len(panes), 3)
        master = next(p for p in panes if p.window == "shard-Master")
        self.assertFalse(master.dead)
        self.assertEqual(master.pid, 12345)
        caves = next(p for p in panes if p.window == "shard-Caves")
        self.assertTrue(caves.dead)
        self.assertIsNone(caves.pid)
        self.assertEqual(caves.exit_code, "1")

    def test_has_session_true(self):
        self.assertTrue(self.backend.has_session("Cluster_A"))
        self.assertFalse(self.backend.has_session("Cluster_X"))

    def test_list_sessions(self):
        self.assertEqual(self.backend.list_sessions(), ["dstctl-Cluster_A", "dstctl-Cluster_B"])

    def test_send_keys(self):
        self.backend.send_keys("MyCluster", "shard-Master", 'c_shutdown()')
        calls = self._calls()
        # 先垫一个 Enter 冲掉输入队列里可能堵着的终端应答垃圾，再发命令
        flush = "send-keys -t dstctl-MyCluster:shard-Master Enter"
        command = "send-keys -t dstctl-MyCluster:shard-Master c_shutdown() Enter"
        self.assertIn(flush, calls)
        self.assertIn(command, calls)
        self.assertLess(calls.index(flush), calls.index(command))

    def test_check_failure_raises(self):
        self.fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.fake.chmod(0o755)
        with self.assertRaises(BackendError):
            self.backend._run("new-session", check=True)
