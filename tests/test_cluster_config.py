"""cluster.ini line-preserving edits and permission lists."""

import unittest

from dstctl.errors import DSTCtlError
from dstctl.services.cluster_config import (
    add_perm,
    read_cluster_ini,
    read_cluster_token,
    read_perm_list,
    remove_perm,
    save_cluster_dir,
    set_cluster_ini,
    write_cluster_token,
)

from .helpers import TempEnv

SAMPLE_INI = """# 服务器配置
[GAMEPLAY]
game_mode = survival
max_players = 6
pvp = false

[NETWORK]
cluster_name = 测试服务器
cluster_password = secret  ; 密码注释
# 结尾注释
"""


class ClusterIniTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.cluster = self.env.make_cluster("Cluster_A")
        self.ini = self.cluster / "cluster.ini"
        self.ini.write_text(SAMPLE_INI, encoding="utf-8")

    def tearDown(self):
        self.env.cleanup()

    def test_read_parses_sections_and_types(self):
        data = read_cluster_ini(self.ini)
        self.assertEqual(data["GAMEPLAY"]["game_mode"], "survival")
        self.assertEqual(data["GAMEPLAY"]["max_players"], 6)
        self.assertIs(data["GAMEPLAY"]["pvp"], False)
        self.assertEqual(data["NETWORK"]["cluster_name"], "测试服务器")

    def test_set_preserves_comments_and_format(self):
        backup = set_cluster_ini(self.ini, "GAMEPLAY", "max_players", 12)
        self.assertIsNotNone(backup)
        updated = self.ini.read_text(encoding="utf-8")
        self.assertIn("max_players = 12", updated)
        self.assertIn("# 服务器配置", updated)          # comments kept
        self.assertIn("cluster_password = secret  ; 密码注释", updated)  # inline comment kept
        self.assertIn("# 结尾注释", updated)
        self.assertEqual(read_cluster_ini(self.ini)["GAMEPLAY"]["max_players"], 12)

    def test_set_unchanged_returns_none(self):
        self.assertIsNone(set_cluster_ini(self.ini, "GAMEPLAY", "max_players", 6))

    def test_set_missing_key_inserts_into_section(self):
        set_cluster_ini(self.ini, "GAMEPLAY", "vote_enabled", True)
        updated = self.ini.read_text(encoding="utf-8")
        self.assertIn("vote_enabled = true", updated)
        self.assertIn("[GAMEPLAY]", updated)
        self.assertEqual(read_cluster_ini(self.ini)["GAMEPLAY"]["vote_enabled"], True)

    def test_set_missing_section_appends(self):
        set_cluster_ini(self.ini, "MISC", "console_enabled", False)
        data = read_cluster_ini(self.ini)
        self.assertIs(data["MISC"]["console_enabled"], False)
        # existing sections untouched
        self.assertEqual(data["GAMEPLAY"]["game_mode"], "survival")

    def test_set_creates_backup_file(self):
        backup = set_cluster_ini(self.ini, "NETWORK", "cluster_password", "newpass")
        self.assertTrue(backup.is_file())
        self.assertIn("secret", backup.read_text(encoding="utf-8"))


class PermListTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.config = {
            "paths": {"cluster_root": str(self.env.cluster_root)},
        }
        self.save_dir = self.env.cluster_root / "Cluster_A"

    def tearDown(self):
        self.env.cleanup()

    def test_save_cluster_dir_is_the_cluster_folder_itself(self):
        """专用服务器：名单/令牌与配置、存档同在集群目录。"""
        path = save_cluster_dir(self.config, "Cluster_A")
        self.assertEqual(path, self.env.cluster_root / "Cluster_A")
        self.assertFalse("DoNotStarveTogether" in str(path))

    def test_conf_dir_override_changes_save_location(self):
        """storage 段按官方语义拆分：绝对根 + 目录名。"""
        custom = dict(self.config)
        custom["storage"] = {
            "persistent_storage_root": str(self.env.root / "elsewhere"),
            "conf_dir": "saves",
        }
        path = save_cluster_dir(custom, "Cluster_A")
        self.assertEqual(path, self.env.root / "elsewhere" / "saves" / "Cluster_A")

    def test_conf_dir_must_be_a_bare_name(self):
        """conf_dir 按官方语义只能是目录名，含 / 必须拒绝。"""
        custom = dict(self.config)
        custom["storage"] = {"conf_dir": "a/b"}
        with self.assertRaises(DSTCtlError):
            save_cluster_dir(custom, "Cluster_A")

    def test_add_and_list(self):
        self.assertTrue(add_perm(self.config, "Cluster_A", "whitelist", "KU_abc123"))
        self.assertFalse(add_perm(self.config, "Cluster_A", "whitelist", "KU_abc123"))  # dup
        self.assertEqual(read_perm_list(self.config, "Cluster_A", "whitelist"), ["KU_abc123"])
        self.assertTrue((self.save_dir / "whitelist.txt").is_file())

    def test_remove(self):
        add_perm(self.config, "Cluster_A", "adminlist", "KU_one")
        add_perm(self.config, "Cluster_A", "adminlist", "KU_two")
        self.assertTrue(remove_perm(self.config, "Cluster_A", "adminlist", "KU_one"))
        self.assertFalse(remove_perm(self.config, "Cluster_A", "adminlist", "KU_nope"))
        self.assertEqual(read_perm_list(self.config, "Cluster_A", "adminlist"), ["KU_two"])

    def test_lists_are_independent(self):
        add_perm(self.config, "Cluster_A", "whitelist", "KU_x")
        add_perm(self.config, "Cluster_A", "blocklist", "KU_y")
        self.assertEqual(read_perm_list(self.config, "Cluster_A", "whitelist"), ["KU_x"])
        self.assertEqual(read_perm_list(self.config, "Cluster_A", "blocklist"), ["KU_y"])

    def test_missing_list_reads_empty(self):
        self.assertEqual(read_perm_list(self.config, "Cluster_A", "adminlist"), [])


class ClusterTokenTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.config = {
            "paths": {"cluster_root": str(self.env.cluster_root)},
        }
        self.save_dir = self.env.cluster_root / "Cluster_A"

    def tearDown(self):
        self.env.cleanup()

    def test_read_missing_token_returns_none(self):
        self.assertIsNone(read_cluster_token(self.config, "Cluster_A"))

    def test_write_and_read_token(self):
        path = write_cluster_token(self.config, "Cluster_A", "pds-g^Ku_ABCDEFGH12345678=")
        self.assertEqual(path, self.save_dir / "cluster_token.txt")
        self.assertEqual(
            read_cluster_token(self.config, "Cluster_A"),
            "pds-g^Ku_ABCDEFGH12345678=",
        )

    def test_invalid_token_rejected(self):
        for bad in ("", "short", "has space inside"):
            with self.assertRaises(DSTCtlError):
                write_cluster_token(self.config, "Cluster_A", bad)
