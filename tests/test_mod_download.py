"""Mod setup file: per-cluster enabled workshop mods -> dedicated_server_mods_setup.lua.

On start/restart dstctl reads the enabled Workshop mods of that cluster
(all world layers' modoverrides.lua) and overwrites the shared install
file <install>/mods/dedicated_server_mods_setup.lua with ServerModSetup
lines.  The DST dedicated server reads it on startup and downloads /
updates the mods itself (game-server download, no SteamCMD).
"""

import io
import os
import re
import unittest
from contextlib import redirect_stdout
from unittest import mock

from dstctl.config import load_config
from dstctl.core.manager import DSTManager

from .helpers import TempEnv


class FakeBackend:
    def has_session(self, cluster):
        return False

    def list_panes(self, cluster):
        return []

    def list_sessions(self):
        return []


class FakeLogger:
    def __init__(self):
        self.messages = []

    def debug(self, *a, **k):
        pass

    def info(self, *a, **k):
        self.messages.append(a)

    def warning(self, *a, **k):
        self.messages.append(a)

    def error(self, *a, **k):
        self.messages.append(a)


class ModSetupTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        cluster = self.env.make_cluster("Cluster_A")
        (cluster / "Master" / "modoverrides.lua").write_text(
            'return {\n'
            '  ["workshop-111111111"] = { enabled = true },\n'
            '  ["workshop-222222222"] = { enabled = true },\n'
            '  ["workshop-999999999"] = { enabled = false },\n'
            '  ["mymod"] = { enabled = true },\n'  # 本地模组：无 workshop id
            '}\n', encoding="utf-8")
        (cluster / "Caves" / "modoverrides.lua").write_text(
            'return {\n'
            '  ["workshop-222222222"] = { enabled = true },\n'
            '  ["333333333"] = { enabled = true },\n'  # 裸数字键：归一化
            '}\n', encoding="utf-8")
        self.install = self.env.root / "dstserver"
        (self.install / "mods").mkdir(parents=True)
        self.setup_file = self.install / "mods" / "dedicated_server_mods_setup.lua"
        self.env.write_config(overrides={
            "server": {"install_dir": str(self.install)},
        })
        self.config = load_config(self.env.config_path())
        self.logger = FakeLogger()
        self.manager = DSTManager(self.config, self.logger, "test",
                                  backend=FakeBackend())
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.env.config_path())

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def written_ids(self):
        text = self.setup_file.read_text(encoding="utf-8")
        return re.findall(r'ServerModSetup\("(\d+)"\)', text)

    def test_sync_mod_setup_reads_enabled_mods_of_all_layers(self):
        path, written = self.manager.sync_mod_setup("Cluster_A")
        self.assertEqual(path, self.setup_file)
        # 去重、跳过禁用与本地模组、裸数字归一化、升序
        self.assertEqual(written, ["111111111", "222222222", "333333333"])
        self.assertEqual(self.written_ids(), ["111111111", "222222222", "333333333"])
        content = self.setup_file.read_text(encoding="utf-8")
        self.assertIn("Cluster_A", content)
        self.assertIn('ServerModSetup("111111111")', content)

    def test_sync_mod_setup_overwrites_previous_content(self):
        self.setup_file.write_text('ServerModSetup("999")\n', encoding="utf-8")
        self.manager.sync_mod_setup("Cluster_A")
        self.assertEqual(self.written_ids(), ["111111111", "222222222", "333333333"])

    def test_cluster_without_enabled_mods_clears_the_file(self):
        (self.env.cluster_root / "Cluster_A" / "Master" / "modoverrides.lua").write_text(
            'return { ["workshop-111111111"] = { enabled = false } }\n', encoding="utf-8")
        (self.env.cluster_root / "Cluster_A" / "Caves" / "modoverrides.lua").unlink()
        self.setup_file.write_text('ServerModSetup("999")\n', encoding="utf-8")
        _path, written = self.manager.sync_mod_setup("Cluster_A")
        self.assertEqual(written, [])
        self.assertEqual(self.written_ids(), [])

    def test_write_leaves_no_temp_file(self):
        self.manager.sync_mod_setup("Cluster_A")
        leftovers = [p.name for p in self.setup_file.parent.iterdir()
                     if ".tmp-" in p.name]
        self.assertEqual(leftovers, [])

    def test_start_writes_setup_before_lifecycle(self):
        with mock.patch.object(self.manager.lifecycle, "start") as lifecycle_start:
            self.manager.start("Cluster_A")
        lifecycle_start.assert_called_once_with("Cluster_A")
        self.assertEqual(self.written_ids(), ["111111111", "222222222", "333333333"])

    def test_restart_writes_setup_before_lifecycle(self):
        with mock.patch.object(self.manager.lifecycle, "restart") as lifecycle_restart:
            self.manager.restart("Cluster_A")
        lifecycle_restart.assert_called_once_with("Cluster_A", force=False)
        self.assertEqual(self.written_ids(), ["111111111", "222222222", "333333333"])

    def test_start_skips_setup_when_flag_off(self):
        self.manager.config["mods"]["auto_download"] = False
        with mock.patch.object(self.manager.lifecycle, "start"):
            self.manager.start("Cluster_A")
        self.assertFalse(self.setup_file.exists())

    def test_broken_modoverrides_never_blocks_start(self):
        """手改坏的 modoverrides.lua 不能让启动整体失败，也不覆盖旧清单。"""
        (self.env.cluster_root / "Cluster_A" / "Master" / "modoverrides.lua").write_text(
            'return { ["workshop-111111111"] = { enabled = tru } }\n',
            encoding="utf-8")
        with mock.patch.object(self.manager.lifecycle, "start") as lifecycle_start:
            self.manager.start("Cluster_A")
        lifecycle_start.assert_called_once_with("Cluster_A")
        self.assertFalse(self.setup_file.exists())
        self.assertTrue(any("跳过自动更新模组" in str(m[0])
                            for m in self.logger.messages))

    def test_write_error_never_blocks_start(self):
        with mock.patch.object(self.manager, "sync_mod_setup",
                               side_effect=OSError("disk full")):
            with mock.patch.object(self.manager.lifecycle, "start") as lifecycle_start:
                self.manager.start("Cluster_A")
        lifecycle_start.assert_called_once_with("Cluster_A")
        self.assertTrue(any("跳过自动更新模组" in str(m[0])
                            for m in self.logger.messages))

    def test_cli_mod_download_command(self):
        code, output = self._run_cli(["mod-download", "Cluster_A"])
        self.assertEqual(code, 0, output)
        self.assertIn("dedicated_server_mods_setup.lua", output)
        self.assertIn("3 个启用的 Workshop 模组", output)
        self.assertEqual(self.written_ids(), ["111111111", "222222222", "333333333"])

    def _run_cli(self, argv):
        from dstctl.main import main

        output = io.StringIO()
        with redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue()
