"""Environment diagnostics (FR-029)."""

import subprocess
import unittest

from dstctl.config import load_config
from dstctl.services.doctor import ERROR, OK, WARN, collect

from .helpers import TempEnv

FAKE_SERVER_C = "int main(void){ for(;;) ; }"


class FakeLogger:
    def debug(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.install = self.env.root / "dstserver"
        (self.install / "bin64").mkdir(parents=True)
        self.env.write_config(overrides={"server": {"install_dir": str(self.install)}})
        self.config = load_config(self.env.config_path())

    def tearDown(self):
        self.env.cleanup()

    def _checks(self):
        return {label: (status, detail) for label, status, detail in collect(self.config, FakeLogger(), "test")}

    def test_all_checks_have_valid_status(self):
        for label, status, detail in collect(self.config, FakeLogger(), "test"):
            self.assertIn(status, (OK, WARN, ERROR), label)
            self.assertIsInstance(detail, str)

    def test_python_and_tmux_ok(self):
        checks = self._checks()
        self.assertEqual(checks["Python 版本"][0], OK)
        self.assertEqual(checks["tmux"][0], OK)

    def test_missing_binary_is_error_with_hint(self):
        checks = self._checks()
        self.assertEqual(checks["DST 服务器二进制"][0], ERROR)
        self.assertIn("dstctl update", checks["DST 服务器二进制"][1])

    def test_binary_present_is_ok(self):
        binary = self.install / "bin64" / "dontstarve_dedicated_server_nullrenderer_x64"
        subprocess.run(
            ["gcc", "-O0", "-x", "c", "-o", str(binary), "-"],
            input=FAKE_SERVER_C, text=True, check=True,
        )
        checks = self._checks()
        self.assertEqual(checks["DST 服务器二进制"][0], OK)

    def test_cluster_check_lists_discovered_clusters(self):
        checks = self._checks()
        self.assertEqual(checks["Cluster 目录"][0], OK)
        self.assertIn("Cluster_A", checks["Cluster 目录"][1])

    def test_state_dir_check_ok(self):
        self.assertEqual(self._checks()["状态目录"][0], OK)
