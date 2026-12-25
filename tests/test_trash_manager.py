"""Manager-level delete/restore/purge with a fake backend (T15)."""

import unittest
import json
from unittest import mock

from dstctl.config import load_config
from dstctl.core.manager import DSTManager
from dstctl.errors import SafetyError

from .helpers import TempEnv


class FakeBackend:
    """No tmux sessions, no panes."""

    def has_session(self, cluster):
        return False

    def list_panes(self, cluster):
        return []

    def list_sessions(self):
        return []


class FakeScanner:
    def __init__(self, exe_name, proc_root=None):
        pass

    def external_pids(self, cluster_name):
        return self.pids

    pids = []


class FakeLogger:
    def debug(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


class TrashManagerTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        config = load_config(self.env.config_path())
        self.manager = DSTManager(config, FakeLogger(), "test", backend=FakeBackend())

    def tearDown(self):
        self.env.cleanup()

    def test_delete_refused_when_external_process_found(self):
        with mock.patch.object(FakeScanner, "pids", [12345], create=True):
            with mock.patch("dstctl.core.manager.ProcessScanner", FakeScanner):
                with self.assertRaises(SafetyError) as caught:
                    self.manager.delete_cluster("Cluster_A")
        self.assertIn("外部服务器进程", str(caught.exception))
        self.assertTrue((self.env.cluster_root / "Cluster_A").is_dir())  # untouched

    def test_delete_trash_restore_purge_cycle(self):
        trash_id = self.manager.delete_cluster("Cluster_A")
        self.assertFalse((self.env.cluster_root / "Cluster_A").exists())
        entries = self.manager.trashed_clusters()
        self.assertEqual([entry.trash_id for entry in entries], [trash_id])

        target = self.manager.restore_cluster(trash_id)
        self.assertTrue(target.is_dir())
        self.assertEqual(self.manager.trashed_clusters(), [])

        trash_id = self.manager.delete_cluster("Cluster_A")
        self.manager.purge_cluster(trash_id)
        self.assertEqual(self.manager.trashed_clusters(), [])

    def test_restore_refused_when_session_exists(self):
        trash_id = self.manager.delete_cluster("Cluster_A")

        class SessionBackend(FakeBackend):
            def has_session(self, cluster):
                return True

        self.manager.backend = SessionBackend()
        with self.assertRaises(SafetyError):
            self.manager.restore_cluster(trash_id)


class UpgradeFlowTest(unittest.TestCase):
    """升级一条龙：发现更新 → 通知 → 停服 → 更新 → 重启（顺序断言）。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config(overrides={
            "runtime": {"shutdown_grace_seconds": 1},
        })
        config = load_config(self.env.config_path())
        self.manager = DSTManager(config, FakeLogger(), "test", backend=FakeBackend())

    def tearDown(self):
        self.env.cleanup()

    def test_upgrade_flow_order_and_restart(self):
        calls = []

        def record(name):
            def _record(*args, **kwargs):
                calls.append(name)
            return _record

        with mock.patch.object(self.manager, "check_update",
                               return_value=("UPDATE_AVAILABLE", "111", "222")), \
                mock.patch.object(self.manager, "running_clusters",
                                  return_value=["Cluster_A"]), \
                mock.patch.object(self.manager, "stop",
                                  side_effect=record("stop")), \
                mock.patch.object(self.manager, "update",
                                  side_effect=record("update")), \
                mock.patch.object(self.manager, "start",
                                  side_effect=record("start")):
            state, installed, latest, restarted = self.manager.upgrade(grace_seconds=0)
        self.assertEqual((state, installed, latest, restarted),
                         ("UPDATE_AVAILABLE", "111", "222", ["Cluster_A"]))
        self.assertEqual(calls, ["stop", "update", "start"])  # 顺序：停→更新→重启

    def test_upgrade_no_update_does_nothing(self):
        with mock.patch.object(self.manager, "check_update",
                               return_value=("UP_TO_DATE", "111", "111")), \
                mock.patch.object(self.manager, "stop") as stop, \
                mock.patch.object(self.manager, "update") as update, \
                mock.patch.object(self.manager, "start") as start:
            state, _installed, _latest, restarted = self.manager.upgrade()
        self.assertEqual(state, "UP_TO_DATE")
        self.assertEqual(restarted, [])
        stop.assert_not_called()
        update.assert_not_called()
        start.assert_not_called()


class SaveRollbackTest(unittest.TestCase):
    """c_save / c_rollback 控制台命令的 manager 层行为。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        config = load_config(self.env.config_path())
        self.manager = DSTManager(config, FakeLogger(), "test", backend=FakeBackend())

    def tearDown(self):
        self.env.cleanup()

    def test_save_refused_when_nothing_running(self):
        with self.assertRaises(SafetyError):
            self.manager.save("Cluster_A")

    def test_save_broadcasts_to_active_shards(self):
        from dstctl.models import PaneInfo

        class RunningBackend(FakeBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [
                    PaneInfo(window="shard-Master", dead=False, pid=1,
                             command="dontstarve", exit_code=None),
                    PaneInfo(window="shard-Caves", dead=False, pid=2,
                             command="dontstarve", exit_code=None),
                ]

        sent = []

        class Backend(RunningBackend):
            def send_keys(self, cluster, window, text):
                sent.append((cluster, window, text))

        self.manager.backend = Backend()
        self.manager.lifecycle.backend = Backend()  # lifecycle 持有自己的引用
        self.assertEqual(self.manager.save("Cluster_A"), 2)
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(text == "c_save()" for _c, _w, text in sent))

    def test_rollback_sends_to_master(self):
        from dstctl.models import PaneInfo

        sent = []

        class Backend(FakeBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [PaneInfo(window="shard-Master", dead=False, pid=1,
                                 command="dontstarve", exit_code=None)]

            def send_keys(self, cluster, window, text):
                sent.append((cluster, window, text))

        self.manager.backend = Backend()
        self.manager.lifecycle.backend = Backend()  # lifecycle 持有自己的引用
        self.manager.rollback("Cluster_A", 3)
        self.assertEqual(sent, [("Cluster_A", "shard-Master", "c_rollback(3)")])

    def test_rollback_days_out_of_range_rejected(self):
        for bad in (-1, 16):
            with self.assertRaises(SafetyError):
                self.manager.rollback("Cluster_A", bad)


class PeriodicUpdateCheckTest(unittest.TestCase):
    """运行中的定时版本检查：按 check_interval_hours 节流，跨进程持久化。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        config = load_config(self.env.config_path())
        self.manager = DSTManager(config, FakeLogger(), "test", backend=FakeBackend())

    def tearDown(self):
        self.env.cleanup()

    def test_first_check_runs_then_throttled(self):
        with mock.patch.object(self.manager, "check_update",
                               return_value=("UP_TO_DATE", "111", "111")) as check:
            first = self.manager.periodic_update_check()
            second = self.manager.periodic_update_check()
        self.assertEqual(first[0], "UP_TO_DATE")
        self.assertIsNone(second)  # 间隔未到，不再打网络
        self.assertEqual(check.call_count, 1)
        state_file = self.env.state_root / "update-state.json"
        self.assertTrue(state_file.is_file())
        record = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(record["state"], "UP_TO_DATE")
        self.assertEqual(record["installed"], "111")

    def test_force_bypasses_throttle(self):
        with mock.patch.object(self.manager, "check_update",
                               return_value=("UP_TO_DATE", "1", "1")) as check:
            self.manager.periodic_update_check()
            result = self.manager.periodic_update_check(force=True)
        self.assertIsNotNone(result)
        self.assertEqual(check.call_count, 2)

    def test_interval_zero_disables_check(self):
        self.env.write_config(overrides={"update": {"check_interval_hours": 0}})
        config = load_config(self.env.config_path())
        manager = DSTManager(config, FakeLogger(), "test", backend=FakeBackend())
        with mock.patch.object(manager, "check_update") as check:
            self.assertIsNone(manager.periodic_update_check())
        check.assert_not_called()
