"""End-to-end lifecycle with a REAL tmux socket and a compiled fake server.

This is the T04/T05 test: a dead window must never be reported as running,
and a killed shard must surface as CRASHED.  The fake server is a small C
program named exactly like the real DST binary (so /proc/<pid>/exe checks
behave identically) that exits on the console line ``c_shutdown()``.
"""

import os
import shutil
import signal
import subprocess
import time
import unittest

from dstctl.config import load_config
from dstctl.core.manager import DSTManager
from dstctl.errors import DSTCtlError

from .helpers import TempEnv

NEEDS_TMUX = shutil.which("tmux") is not None and shutil.which("gcc") is not None

FAKE_SERVER_C = r"""
#include <stdio.h>
#include <string.h>
#include <signal.h>
static void on_sigint(int sig) { _exit(0); }  /* 真游戏会先存档再退出 */
int main(int argc, char **argv) {
    signal(SIGINT, on_sigint);
    printf("fake dst server started\n");
    fflush(stdout);
    /* 像真实游戏一样把日志写进存档目录的 server_log.txt
       （dstctl 不再捕获 pane 输出，logs 读的就是这个文件）：
       路径 = <persistent_storage_root>/<conf_dir>/<cluster>/<shard>/ */
    char conf_dir[4096] = "", storage_root[4096] = "",
         cluster[256] = "", shard[256] = "";
    for (int i = 1; i + 1 < argc; i++) {
        if (strcmp(argv[i], "-conf_dir") == 0)
            snprintf(conf_dir, sizeof conf_dir, "%s", argv[i + 1]);
        else if (strcmp(argv[i], "-persistent_storage_root") == 0)
            snprintf(storage_root, sizeof storage_root, "%s", argv[i + 1]);
        else if (strcmp(argv[i], "-cluster") == 0)
            snprintf(cluster, sizeof cluster, "%s", argv[i + 1]);
        else if (strcmp(argv[i], "-shard") == 0)
            snprintf(shard, sizeof shard, "%s", argv[i + 1]);
    }
    char path[8192];
    snprintf(path, sizeof path, "%s/%s/%s/%s/server_log.txt",
             storage_root, conf_dir, cluster, shard);
    FILE *log = fopen(path, "w");
    if (log) {
        fprintf(log, "fake dst server started\n");
        fclose(log);
    }
    char line[4096];
    while (fgets(line, sizeof line, stdin)) {
        if (strstr(line, "c_shutdown")) return 0;
    }
    return 0;
}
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


def wait_for(predicate, timeout=30.0, interval=0.2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@unittest.skipUnless(NEEDS_TMUX, "需要 tmux 和 gcc 才能运行集成测试")
class LifecycleIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.socket = "dstctl-it-{}".format(os.getpid())
        install = self.env.root / "dstserver"
        self.bin64 = install / "bin64"
        self.bin64.mkdir(parents=True)
        server_bin = self.bin64 / "dontstarve_dedicated_server_nullrenderer_x64"
        subprocess.run(
            ["gcc", "-O0", "-x", "c", "-o", str(server_bin), "-"],
            input=FAKE_SERVER_C, text=True, check=True,
        )
        self.env.make_cluster("TestCluster", shards=("Master", "Caves"))
        self.env.write_config(overrides={
            "server": {"install_dir": str(install)},
            "runtime": {
                "tmux_socket": self.socket,
                "shutdown_grace_seconds": 1,
                "shutdown_timeout_seconds": 15,
                "startup_timeout_seconds": 20,
            },
        })
        config = load_config(self.env.config_path())
        self.manager = DSTManager(config, FakeLogger(), "test",
                                  config_path=self.env.config_path())

    def tearDown(self):
        try:
            self.manager.stop("TestCluster", force=True)
        except Exception:
            pass
        subprocess.run(
            ["tmux", "-L", self.socket, "kill-server"],
            capture_output=True, timeout=10,
        )
        self.env.cleanup()

    def test_start_status_stop_cycle(self):
        self.manager.start("TestCluster")
        status = self.manager.cluster_status("TestCluster")
        self.assertEqual(status.state, "RUNNING", status)
        self.assertTrue(status.session_exists)
        self.assertEqual([shard.name for shard in status.shards], ["Caves", "Master"])
        for shard in status.shards:
            self.assertEqual(shard.state, "RUNNING")
            self.assertIsNotNone(shard.pid)

        # 游戏自己的日志（存档目录），dstctl logs 读的就是它
        log_file = self.env.cluster_root / "TestCluster" / "Master" / "server_log.txt"
        self.assertTrue(wait_for(lambda: log_file.is_file()))
        self.assertTrue(
            wait_for(lambda: "fake dst server started" in log_file.read_text(errors="replace"))
        )

        # the shard window must run with cwd = bin64, not the cluster dir
        # (else the real game fails with "Error loading main.lua")
        result = subprocess.run(
            ["tmux", "-L", self.socket, "display-message", "-p",
             "-t", "dstctl-TestCluster:shard-Master", "#{pane_current_path}"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.stdout.strip(), str(self.bin64))

        self.manager.stop("TestCluster")
        status = self.manager.cluster_status("TestCluster")
        self.assertEqual(status.state, "STOPPED")
        self.assertFalse(status.session_exists)

    def test_nonblocking_stop_honors_grace_period(self):
        """x（wait=False, 非立即）：分离收尾进程先公告、等完宽限期（1 秒）
        才发 Ctrl-C——宽限期内游戏仍然活着，之后才收尾为 STOPPED。"""
        self.manager.start("TestCluster")
        self.manager.stop("TestCluster", wait=False)
        time.sleep(0.2)  # 宽限期内：还没发 Ctrl-C
        status = self.manager.cluster_status("TestCluster")
        self.assertEqual(status.state, "STOPPING", status)
        self.assertTrue(status.session_exists)
        self.assertTrue(wait_for(
            lambda: self.manager.cluster_status("TestCluster").state == "STOPPED",
            timeout=20.0,
        ), "宽限期 + SIGINT 后应自动收尾为 STOPPED")

    def test_killed_shard_is_crashed_not_running(self):
        self.manager.start("TestCluster")
        status = self.manager.cluster_status("TestCluster")
        master = next(shard for shard in status.shards if shard.name == "Master")
        os.kill(master.pid, signal.SIGKILL)

        def crashed():
            current = self.manager.cluster_status("TestCluster")
            master_now = next(s for s in current.shards if s.name == "Master")
            return master_now.state == "CRASHED"

        self.assertTrue(wait_for(crashed), "Master 崩溃后应被识别为 CRASHED")
        status = self.manager.cluster_status("TestCluster")
        self.assertIn(status.state, ("CRASHED", "DEGRADED"))
        self.assertNotEqual(status.state, "RUNNING")  # dead window never RUNNING

        # 存活的世界层会响应停止信号（SIGINT）：stop 无需 force
        self.manager.stop("TestCluster")
        self.assertEqual(self.manager.cluster_status("TestCluster").state, "STOPPED")

    def test_restart_cycle(self):
        self.manager.start("TestCluster")
        self.manager.stop("TestCluster")
        self.manager.start("TestCluster")
        status = self.manager.cluster_status("TestCluster")
        self.assertEqual(status.state, "RUNNING")

    def test_console_command_reaches_server(self):
        self.manager.start("TestCluster")
        self.manager.send_console("TestCluster", "Caves", "c_shutdown()")

        def caves_dead():
            status = self.manager.cluster_status("TestCluster")
            caves = next(s for s in status.shards if s.name == "Caves")
            return caves.state == "CRASHED"

        self.assertTrue(wait_for(caves_dead), "c_shutdown() 应让 Caves 退出")
        self.manager.stop("TestCluster", force=True)

    def test_start_missing_binary_is_clear_error(self):
        bad = self.env.root / "dstserver" / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64"
        bad.unlink()
        with self.assertRaises(DSTCtlError) as caught:
            self.manager.start("TestCluster")
        self.assertIn("服务器二进制不存在", str(caught.exception))
