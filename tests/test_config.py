"""Config loading, validation, 1.x migration and atomic writes (T01)."""

import json
import unittest
from pathlib import Path

from dstctl.config import (
    DEFAULT_CONFIG,
    SCHEMA_VERSION,
    initialize_config,
    legacy_to_v2,
    load_config,
    migrate_config,
    validate_config,
    write_config,
)
from dstctl.errors import ConfigError

from .helpers import TempEnv, deep_update


class ConfigLoadTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()

    def tearDown(self):
        self.env.cleanup()

    def test_defaults_are_complete(self):
        self.env.write_config()
        loaded = load_config(self.env.config_path())
        self.assertEqual(loaded["schema_version"], SCHEMA_VERSION)
        for key in DEFAULT_CONFIG:
            self.assertIn(key, loaded)

    def test_missing_keys_filled_by_deep_merge(self):
        self.env.write_config()
        load_config(self.env.config_path())
        # paths.state_root survives but a partial file would still get defaults
        partial = {"schema_version": 2, "paths": {"cluster_root": "/tmp/x"}}
        self.env.config_path().write_text(json.dumps(partial), encoding="utf-8")
        merged = load_config(self.env.config_path())
        self.assertEqual(merged["paths"]["cluster_root"], "/tmp/x")
        self.assertEqual(merged["paths"]["backup_root"], DEFAULT_CONFIG["paths"]["backup_root"])
        self.assertEqual(merged["runtime"]["backend"], "tmux")

    def test_backend_must_be_tmux(self):
        config = deep_update(DEFAULT_CONFIG, {"runtime": {"backend": "systemd"}})
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_bad_architecture_rejected(self):
        config = deep_update(DEFAULT_CONFIG, {"server": {"architecture": "arm64"}})
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_bad_update_policy_rejected(self):
        config = deep_update(DEFAULT_CONFIG, {"update": {"policy": "auto"}})
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_missing_file_is_friendly_error(self):
        with self.assertRaises(ConfigError) as caught:
            load_config(self.env.root / "nope.json")
        self.assertIn("config init", str(caught.exception))

    def test_bad_json_rejected(self):
        self.env.config_path().write_text("{not json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.env.config_path())


class ConfigMigrationTest(unittest.TestCase):
    LEGACY = {
        "cluster_dir": "/srv/klei/clusters",
        "backup_dir": "/srv/klei/backups",
        "log_dir": "/srv/state/logs",
        "state_dir": "/srv/state",
        "tmux_socket": "dstctl",
        "install_dir": "/opt/dstserver",
        "architecture": "x64",
        "backup_retention": 5,
        "auto_update": True,
        "auto_watch": True,
    }

    def setUp(self):
        self.env = TempEnv()

    def tearDown(self):
        self.env.cleanup()

    def test_legacy_to_v2_maps_keys(self):
        migrated = legacy_to_v2(self.LEGACY)
        self.assertEqual(migrated["paths"]["cluster_root"], "/srv/klei/clusters")
        self.assertEqual(migrated["paths"]["backup_root"], "/srv/klei/backups")
        self.assertEqual(migrated["paths"]["state_root"], "/srv/state")
        self.assertEqual(migrated["paths"]["log_root"], "/srv/state/logs")
        self.assertEqual(migrated["runtime"]["tmux_socket"], "dstctl")
        self.assertEqual(migrated["server"]["install_dir"], "/opt/dstserver")
        self.assertEqual(migrated["backup"]["retention"], 5)
        self.assertEqual(migrated["schema_version"], SCHEMA_VERSION)

    def test_legacy_file_migrates_with_backup(self):
        path = self.env.config_path()
        path.write_text(json.dumps(self.LEGACY), encoding="utf-8")
        backup = migrate_config(path)
        self.assertIsNotNone(backup)
        self.assertTrue(backup.exists())
        self.assertIn(".v1-", backup.name)
        loaded = load_config(path)
        self.assertEqual(loaded["paths"]["cluster_root"], "/srv/klei/clusters")

    def test_v2_file_needs_no_migration(self):
        self.env.write_config()
        self.assertIsNone(migrate_config(self.env.config_path()))

    def test_legacy_auto_flags_are_dropped(self):
        migrated = legacy_to_v2(self.LEGACY)
        self.assertNotIn("auto_update", migrated)
        self.assertNotIn("auto_watch", migrated)
        # defaults for new policy apply
        self.assertEqual(migrated["update"]["policy"], "manual")
        self.assertEqual(migrated["monitor"]["auto_restart"], False)


class ConfigWriteTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()

    def tearDown(self):
        self.env.cleanup()

    def test_write_is_readable_and_roundtrips(self):
        path = self.env.config_path()
        write_config(path, DEFAULT_CONFIG)
        loaded = load_config(path)
        self.assertEqual(loaded["runtime"]["tmux_socket"], "dstctl")

    def test_initialize_config_requires_force_when_exists(self):
        path = self.env.config_path()
        initialize_config(path)
        with self.assertRaises(ConfigError):
            initialize_config(path)
        initialize_config(path, force=True)  # no error

    def test_initialize_prompts_for_paths_and_expands_tilde(self):
        from unittest import mock

        path = self.env.config_path()
        with mock.patch("dstctl.config.sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=[
                    "~/opt/steamcmd/steamcmd.sh",   # steamcmd
                    "~/opt/dstserver",              # install_dir
                    "",                              # cluster_root: keep default
                    "/srv/backups",                  # backup_root
                ]):
            _path, config = initialize_config(path)
        self.assertEqual(config["server"]["steamcmd"],
                         str(Path("~/opt/steamcmd/steamcmd.sh").expanduser()))
        self.assertEqual(config["server"]["install_dir"],
                         str(Path("~/opt/dstserver").expanduser()))
        # all paths (defaults included) are written expanded
        self.assertEqual(
            config["paths"]["cluster_root"],
            str(Path(DEFAULT_CONFIG["paths"]["cluster_root"]).expanduser()),
        )
        self.assertEqual(config["paths"]["backup_root"], "/srv/backups")
        loaded = load_config(path)
        self.assertEqual(loaded["paths"]["backup_root"], "/srv/backups")

    def test_initialize_non_interactive_uses_defaults(self):
        from unittest import mock

        path = self.env.config_path()
        with mock.patch("dstctl.config.sys.stdin.isatty", return_value=False), \
                mock.patch("builtins.input") as fake_input:
            initialize_config(path)
            fake_input.assert_not_called()
        loaded = load_config(path)
        self.assertEqual(
            loaded["server"]["install_dir"],
            str(Path(DEFAULT_CONFIG["server"]["install_dir"]).expanduser()),
        )

    def test_force_check_happens_before_prompting(self):
        from unittest import mock

        path = self.env.config_path()
        initialize_config(path)
        with mock.patch("dstctl.config.sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input") as fake_input:
            with self.assertRaises(ConfigError):
                initialize_config(path)
            fake_input.assert_not_called()  # refused before asking anything

    def test_atomic_write_leaves_no_temp_files(self):
        path = self.env.config_path()
        write_config(path, DEFAULT_CONFIG)
        leftovers = [p for p in path.parent.iterdir() if ".tmp-" in p.name]
        self.assertEqual(leftovers, [])
