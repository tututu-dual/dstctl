"""存档位置迁移：专用服务器配置与存档一体，迁移 = 搬整个集群根目录。"""

import io
import json
import os
import unittest
from contextlib import contextmanager, redirect_stdout
from unittest import mock

from dstctl.config import load_config
from dstctl.core.manager import DSTManager
from dstctl.errors import SafetyError
from dstctl.main import main

from .helpers import TempEnv


class FakeBackend:
    def has_session(self, cluster):
        return False

    def list_panes(self, cluster):
        return []

    def list_sessions(self):
        return []


class FakeLogger:
    def info(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def debug(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


class StorageMigrationTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        cluster = self.env.make_cluster("Cluster_A")
        # 集群目录里有配置 + 存档 + 令牌 + 名单（一体化）
        (cluster / "Master" / "save").mkdir(parents=True)
        (cluster / "Master" / "save" / "session").write_text(
            "0000000001", encoding="utf-8")
        (cluster / "cluster_token.txt").write_text(
            "pds-g^TESTTOKEN123456\n", encoding="utf-8")
        (cluster / "whitelist.txt").write_text("KU_aaaaaaaa\n", encoding="utf-8")
        # 回收站也在集群根下，必须一起走
        (self.env.cluster_root / ".dstctl-trash" / "Old--20261224-120000-abcdef01"
         ).mkdir(parents=True)
        self.env.write_config()
        self.config_path = self.env.config_path()
        self.config = load_config(self.config_path)
        self.manager = DSTManager(self.config, FakeLogger(), "test",
                                  backend=FakeBackend(),
                                  config_path=self.config_path)
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.config_path)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def test_set_storage_root_moves_whole_cluster_root(self):
        new_root = self.env.root / "data-klei"
        moved = self.manager.set_storage_root(str(new_root))

        self.assertEqual(moved, new_root)
        # 配置、世界存档、令牌、名单、回收站全部在新位置
        self.assertTrue((new_root / "Cluster_A" / "cluster.ini").is_file())
        self.assertTrue((new_root / "Cluster_A" / "Master" / "save" / "session").is_file())
        self.assertTrue((new_root / "Cluster_A" / "cluster_token.txt").is_file())
        self.assertTrue((new_root / "Cluster_A" / "whitelist.txt").is_file())
        self.assertTrue((new_root / ".dstctl-trash").is_dir())
        # 旧位置已不存在
        self.assertFalse(self.env.cluster_root.exists())
        # 配置文件已更新且留有备份
        updated = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["paths"]["cluster_root"], str(new_root))
        self.assertTrue(any(
            name.startswith("config.json.pre-storage-")
            for name in os.listdir(self.env.root)
        ))
        # 内存中的 cluster_root 同步更新（后续名单/令牌写入新位置）
        self.assertEqual(self.manager.cluster_root, new_root)
        self.assertEqual(self.manager.config["paths"]["cluster_root"], str(new_root))

    def test_set_storage_root_refuses_when_target_exists(self):
        new_root = self.env.root / "data-klei"
        new_root.mkdir(parents=True)
        with self.assertRaises(SafetyError):
            self.manager.set_storage_root(str(new_root))
        self.assertTrue(self.env.cluster_root.exists())  # 原数据未动

    def test_set_storage_root_refuses_while_cluster_running(self):
        with mock.patch.object(self.manager, "_ensure_cluster_inactive",
                               side_effect=SafetyError("仍在运行")):
            with self.assertRaises(SafetyError):
                self.manager.set_storage_root(str(self.env.root / "data-klei"))
        self.assertTrue(self.env.cluster_root.exists())

    def test_same_root_is_a_noop_error(self):
        with self.assertRaises(SafetyError):
            self.manager.set_storage_root(str(self.env.cluster_root))

    def test_set_storage_root_config_unreadable_moves_nothing(self):
        """配置文件损坏：必须在移动数据之前拒绝。"""
        self.config_path.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(SafetyError):
            self.manager.set_storage_root(str(self.env.root / "data-klei"))
        self.assertTrue(self.env.cluster_root.exists())  # 数据未动
        self.assertEqual(
            self.config_path.read_text(encoding="utf-8"), "{broken json"
        )

    def test_cli_set_storage_root(self):
        new_root = self.env.root / "data-klei"
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["config", "set-storage-root", str(new_root), "-y"])
        self.assertEqual(code, 0, output.getvalue())
        self.assertIn("已移动", output.getvalue())
        self.assertIn(str(new_root), output.getvalue())
        self.assertTrue((new_root / "Cluster_A").is_dir())

    def test_set_storage_root_syncs_lifecycle_root(self):
        """进程内复用 manager 时，lifecycle 也必须指向新根。"""
        new_root = self.env.root / "data-klei"
        self.manager.set_storage_root(str(new_root))
        self.assertEqual(self.manager.lifecycle.cluster_root, new_root)
        self.assertIsNone(self.manager._world_settings)

    def test_inactive_check_runs_under_global_lock(self):
        """TOCTOU：停服检查必须发生在 global exclusive 锁内，
        否则并发 start 可以在检查与移动之间把服务器开起来。"""
        state = {"locked": False}
        original = self.manager._global_exclusive

        @contextmanager
        def tracking_lock():
            state["locked"] = True
            try:
                with original():
                    yield
            finally:
                state["locked"] = False

        self.manager._global_exclusive = tracking_lock

        def check_inactive(name):
            self.assertTrue(
                state["locked"],
                "停服检查在 global exclusive 锁之外执行了",
            )

        with mock.patch.object(self.manager, "_ensure_cluster_inactive",
                               side_effect=check_inactive):
            self.manager.set_storage_root(str(self.env.root / "data-klei"))

    def test_set_storage_root_commit_failure_rolls_back(self):
        """配置提交失败：数据移回原处并报 SafetyError，不留半迁移状态。"""
        new_root = self.env.root / "data-klei"
        real_replace = os.replace
        count = [0]

        def replace(src, dst):
            count[0] += 1
            if count[0] > 1:  # 第一次是 staged 配置写入，第二次才是提交
                raise OSError("disk full")
            return real_replace(src, dst)

        with mock.patch("dstctl.core.manager.os.replace", side_effect=replace):
            with self.assertRaises(SafetyError):
                self.manager.set_storage_root(str(new_root))
        # 数据已移回旧根
        self.assertTrue(
            (self.env.cluster_root / "Cluster_A" / "Master" / "save" / "session").is_file()
        )
        self.assertFalse(new_root.exists())
        # 配置仍指向旧根
        updated = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["paths"]["cluster_root"], str(self.env.cluster_root))
