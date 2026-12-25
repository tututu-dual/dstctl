"""World settings service: real-file edits, backups, rollback (T07)."""

import unittest
from pathlib import Path

from dstctl.errors import DSTCtlError, LuaConfigError
from dstctl.world.settings import WorldSettingsService

from .helpers import TempEnv

LEVELDATA = """-- 世界配置
return {
    overrides = {
        winter = "longseason",  -- 冬季
        spiders = "more",
        mod_unknown = "keep-me",
    },
}
"""


class FakeLogger:
    def debug(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass


class WorldSettingsTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.cluster = self.env.make_cluster("Cluster_A")
        self.leveldata = self.cluster / "Master" / "leveldataoverride.lua"
        self.leveldata.write_text(LEVELDATA, encoding="utf-8")
        self.stopped = True

        def ensure_stopped(cluster):
            if not self.stopped:
                raise DSTCtlError("Cluster {} 仍在运行，已拒绝修改配置。".format(cluster))

        self.service = WorldSettingsService(
            self.env.cluster_root, self.env.backup_root,
            ensure_cluster_stopped=ensure_stopped,
            retention=10, logger=FakeLogger(),
        )

    def tearDown(self):
        self.env.cleanup()

    def test_settings_read_enriched(self):
        items = self.service.settings("Cluster_A", "Master")
        by_key = {item["key"]: item for item in items}
        self.assertEqual(by_key["winter"]["value"], "longseason")
        self.assertEqual(by_key["winter"]["name"], "冬")
        self.assertTrue(by_key["winter"]["known"])
        self.assertEqual(by_key["winter"]["apply_scope"], "unknown")  # 世界设置 tab
        self.assertEqual(by_key["spiders"]["name"], "蜘蛛巢")
        self.assertEqual(by_key["spiders"]["apply_scope"], "worldgen_only")
        self.assertFalse(by_key["mod_unknown"]["known"])
        self.assertEqual(by_key["mod_unknown"]["name"], "mod_unknown")

    def test_set_setting_backs_up_and_preserves_rest(self):
        backup = self.service.set_setting("Cluster_A", "Master", "winter", "verylongseason")
        self.assertIsNotNone(backup)
        self.assertTrue(Path(backup).is_file())
        updated = self.leveldata.read_text(encoding="utf-8")
        self.assertIn('winter = "verylongseason"', updated)
        self.assertIn("-- 冬季", updated)            # comments kept
        self.assertIn('mod_unknown = "keep-me"', updated)  # unknown field kept
        # backup contains the original
        self.assertIn('winter = "longseason"', Path(backup).read_text(encoding="utf-8"))

    def test_set_setting_noop_returns_none(self):
        backup = self.service.set_setting("Cluster_A", "Master", "winter", "longseason")
        self.assertIsNone(backup)

    def test_running_cluster_refused(self):
        self.stopped = False
        with self.assertRaises(DSTCtlError):
            self.service.set_setting("Cluster_A", "Master", "winter", "verylongseason")
        self.assertIn('winter = "longseason"', self.leveldata.read_text(encoding="utf-8"))

    def test_unknown_key_refused(self):
        with self.assertRaises(LuaConfigError):
            self.service.set_setting("Cluster_A", "Master", "no_such_key", "x")

    def test_invalid_option_refused(self):
        with self.assertRaises(LuaConfigError):
            self.service.set_setting("Cluster_A", "Master", "winter", "bogus-value")
        self.assertIn('winter = "longseason"', self.leveldata.read_text(encoding="utf-8"))

    def test_restore_default(self):
        backup = self.service.restore_default("Cluster_A", "Master", "winter")
        self.assertIsNotNone(backup)
        self.assertIn('winter = "default"', self.leveldata.read_text(encoding="utf-8"))

    def test_config_backups_and_rollback(self):
        self.service.set_setting("Cluster_A", "Master", "winter", "verylongseason")
        self.service.set_setting("Cluster_A", "Master", "spiders", "mostly")
        backups = self.service.config_backups("Cluster_A", "Master")
        self.assertEqual(len(backups), 2)
        # newest first: the spiders edit
        latest = backups[0]
        self.assertIn('winter = "verylongseason"', latest.read_text(encoding="utf-8"))

        self.service.rollback_config("Cluster_A", "Master", latest)
        current = self.leveldata.read_text(encoding="utf-8")
        self.assertIn('winter = "verylongseason"', current)   # rolled back to that state
        self.assertIn('spiders = "more"', current)
        # rollback itself made a safety backup
        self.assertEqual(len(self.service.config_backups("Cluster_A", "Master")), 3)

    def test_rollback_rejects_foreign_path(self):
        foreign = self.env.root / "elsewhere.lua"
        foreign.write_text("return {}", encoding="utf-8")
        with self.assertRaises(DSTCtlError):
            self.service.rollback_config("Cluster_A", "Master", foreign)

    def test_symlinked_config_refused(self):
        self.leveldata.unlink()
        self.leveldata.symlink_to(self.env.root / "target.lua")
        with self.assertRaises(DSTCtlError):
            self.service.settings("Cluster_A", "Master")

    def test_retention_prunes_config_backups(self):
        service = WorldSettingsService(
            self.env.cluster_root, self.env.backup_root,
            ensure_cluster_stopped=lambda c: None, retention=2, logger=FakeLogger(),
        )
        service.set_setting("Cluster_A", "Master", "winter", "verylongseason")
        service.set_setting("Cluster_A", "Master", "winter", "default")
        service.set_setting("Cluster_A", "Master", "winter", "shortseason")
        self.assertEqual(len(service.config_backups("Cluster_A", "Master")), 2)
