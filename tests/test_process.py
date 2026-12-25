"""Process inspection: fake /proc trees + real subprocesses (T10)."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from dstctl.core.process import (
    ProcessScanner,
    matches_server,
    proc_cmdline,
    proc_exe,
    server_binary_path,
    server_exe_name,
)

from .helpers import TempEnv

SERVER_BIN = "dontstarve_dedicated_server_nullrenderer_x64"


def make_fake_proc(root, pid, exe_path, argv):
    """Create /proc/<pid> entries for one process."""
    proc_dir = Path(root) / str(pid)
    proc_dir.mkdir(parents=True)
    (proc_dir / "exe").symlink_to(exe_path)
    (proc_dir / "cmdline").write_bytes(
        b"\x00".join(arg.encode() for arg in argv) + b"\x00"
    )
    return proc_dir


class ProcFunctionsTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.proc = self.env.root / "proc"

    def tearDown(self):
        self.env.cleanup()

    def test_proc_exe_strips_deleted_suffix(self):
        exe = "/opt/dst/bin64/" + SERVER_BIN
        make_fake_proc(self.proc, 42, exe + " (deleted)", [SERVER_BIN])
        self.assertEqual(proc_exe(42, self.proc), exe)

    def test_proc_cmdline_parses_argv(self):
        make_fake_proc(self.proc, 42, "/bin/x", ["-cluster", "MyCluster", "-shard", "Master"])
        self.assertEqual(
            proc_cmdline(42, self.proc), ["-cluster", "MyCluster", "-shard", "Master"]
        )

    def test_missing_proc_entries_return_none(self):
        self.assertIsNone(proc_exe(999999, self.proc))
        self.assertEqual(proc_cmdline(999999, self.proc), [])

    def test_matches_server_true_and_false_with_real_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        # /proc/pid/exe resolves symlinks: use the real binary name
        real_name = Path(os.path.realpath(sys.executable)).name
        try:
            self.assertIs(matches_server(proc.pid, real_name), True)
            self.assertIs(matches_server(proc.pid, SERVER_BIN), False)
        finally:
            proc.kill()
            proc.wait()
        self.assertIs(matches_server(proc.pid, SERVER_BIN), False)  # dead

    def test_server_binary_path_per_arch(self):
        self.assertEqual(
            server_binary_path("/opt/dst", "x64"),
            Path("/opt/dst/bin64/") / SERVER_BIN,
        )
        self.assertEqual(
            server_binary_path("/opt/dst", "x86"),
            Path("/opt/dst/bin/dontstarve_dedicated_server_nullrenderer"),
        )
        self.assertEqual(server_exe_name("x86"), "dontstarve_dedicated_server_nullrenderer")


class ProcessScannerTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.proc = self.env.root / "proc"

    def tearDown(self):
        self.env.cleanup()

    def test_scanner_finds_server_processes_only(self):
        make_fake_proc(self.proc, 100, "/opt/dst/bin64/" + SERVER_BIN,
                       ["-cluster", "Cluster_A", "-shard", "Master"])
        make_fake_proc(self.proc, 200, "/usr/bin/vim", ["vim"])
        make_fake_proc(self.proc, 300, "/bin/other", [SERVER_BIN, "-cluster", "Cluster_B"])
        (self.proc / "not_a_pid").mkdir()
        scanner = ProcessScanner(SERVER_BIN, proc_root=self.proc)
        pids = sorted(pid for pid, _exe, _cmd in scanner.rows)
        self.assertEqual(pids, [100, 300])

    def test_external_pids_filters_by_cluster(self):
        make_fake_proc(self.proc, 100, "/opt/dst/bin64/" + SERVER_BIN,
                       ["-cluster", "Cluster_A", "-shard", "Master"])
        make_fake_proc(self.proc, 101, "/opt/dst/bin64/" + SERVER_BIN,
                       ["-cluster", "Cluster_B", "-shard", "Master"])
        scanner = ProcessScanner(SERVER_BIN, proc_root=self.proc)
        self.assertEqual(scanner.external_pids("Cluster_A"), [100])
        self.assertEqual(scanner.external_pids("Cluster_B"), [101])
        self.assertEqual(scanner.external_pids("Cluster_C"), [])

    def test_dead_pid_directory_is_skipped(self):
        # a directory without exe/cmdline entries simulates an unreadable pid
        self.proc.mkdir()
        (self.proc / "55").mkdir()
        scanner = ProcessScanner(SERVER_BIN, proc_root=self.proc)
        self.assertEqual(scanner.rows, [])
