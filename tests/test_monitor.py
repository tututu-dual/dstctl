"""Monitor: transition detection, dedup, clean-stop baseline (T17)."""

import unittest

from dstctl.models import ClusterStatus, PaneInfo, ShardStatus
from dstctl.services.monitor import MonitorService, detect_anomalies

from .helpers import TempEnv


class FakeLogger:
    def warning(self, *a, **k):
        pass

    def debug(self, *a, **k):
        pass


class FakeBackend:
    def has_session(self, cluster):
        return False

    def list_panes(self, cluster):
        return []

    def list_sessions(self):
        return []


def cluster(name, shard_states, external=()):
    return ClusterStatus(
        name=name,
        state="RUNNING",
        session_exists=True,
        shards=[ShardStatus(name=shard, state=state) for shard, state in shard_states],
        external_pids=list(external),
    )


CONFIG = {"monitor": {"enabled": True, "notify": False, "auto_restart": False}}


class DetectAnomaliesTest(unittest.TestCase):
    def test_run_to_crash(self):
        previous = {"Cluster_A": {"shards": {"Master": "RUNNING", "Caves": "RUNNING"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "CRASHED"), ("Caves", "RUNNING")])]
        alerts = detect_anomalies(previous, statuses)
        self.assertEqual(len(alerts), 1)
        self.assertEqual((alerts[0].cluster, alerts[0].shard, alerts[0].kind),
                         ("Cluster_A", "Master", "crash"))

    def test_run_to_missing_window(self):
        previous = {"Cluster_A": {"shards": {"Master": "RUNNING"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "MISSING")])]
        alerts = detect_anomalies(previous, statuses)
        self.assertEqual(alerts[0].kind, "window_missing")

    def test_session_lost(self):
        previous = {"Cluster_A": {"shards": {"Master": "RUNNING"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "STOPPED")])]
        alerts = detect_anomalies(previous, statuses)
        self.assertEqual(alerts[0].kind, "session_lost")

    def test_new_external_process(self):
        previous = {"Cluster_A": {"shards": {"Master": "RUNNING"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "RUNNING")], external=[4242])]
        alerts = detect_anomalies(previous, statuses)
        self.assertEqual(alerts[0].kind, "external_process")

    def test_no_alerts_on_stable_state(self):
        previous = {"Cluster_A": {"shards": {"Master": "RUNNING"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "RUNNING")])]
        self.assertEqual(detect_anomalies(previous, statuses), [])

    def test_no_alert_on_stopped_to_running(self):
        previous = {"Cluster_A": {"shards": {"Master": "STOPPED"}, "external": []}}
        statuses = [cluster("Cluster_A", [("Master", "RUNNING")])]
        self.assertEqual(detect_anomalies(previous, statuses), [])


class MonitorServiceTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.service = MonitorService(CONFIG, FakeLogger(), self.env.state_root)

    def tearDown(self):
        self.env.cleanup()

    def test_first_check_snapshots_without_alert(self):
        statuses = [cluster("Cluster_A", [("Master", "RUNNING")])]
        self.assertEqual(self.service.check_once(statuses), [])

    def test_crash_alerts_once_until_recovery(self):
        running = [cluster("Cluster_A", [("Master", "RUNNING")])]
        crashed = [cluster("Cluster_A", [("Master", "CRASHED")])]
        self.service.check_once(running)
        new = self.service.check_once(crashed)
        self.assertEqual(len(new), 1)
        # still crashed: no duplicate
        self.assertEqual(self.service.check_once(crashed), [])
        # recovered: dedup key released, a second crash alerts again
        self.service.check_once(running)
        self.assertEqual(len(self.service.check_once(crashed)), 1)

    def test_baseline_suppresses_clean_stop(self):
        running = [cluster("Cluster_A", [("Master", "RUNNING")])]
        stopped = [cluster("Cluster_A", [("Master", "STOPPED")])]
        self.service.check_once(running)
        # a clean dstctl stop records the new state without alerting
        self.service.baseline(stopped[0])
        self.assertEqual(self.service.check_once(stopped), [])

    def test_alerts_persisted_and_listed(self):
        running = [cluster("Cluster_A", [("Master", "RUNNING")])]
        crashed = [cluster("Cluster_A", [("Master", "CRASHED")])]
        self.service.check_once(running)   # first run snapshots, no alert
        self.service.check_once(crashed)   # transition -> alert, persisted
        alerts = self.service.list_alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].kind, "crash")
        self.service.clear_alerts()
        self.assertEqual(self.service.list_alerts(), [])

    def test_notify_never_prints_to_terminal(self):
        """A print here would corrupt the curses screen in the TUI."""
        import io
        from contextlib import redirect_stdout, redirect_stderr

        notify_config = dict(CONFIG)
        notify_config["monitor"] = dict(CONFIG["monitor"], notify=True)
        service = MonitorService(notify_config, FakeLogger(), self.env.state_root)
        running = [cluster("Cluster_A", [("Master", "RUNNING")])]
        crashed = [cluster("Cluster_A", [("Master", "CRASHED")])]
        service.check_once(running)
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            service.check_once(crashed)
        self.assertEqual(stdout.getvalue(), "")


class StopMarkerStatusTest(unittest.TestCase):
    """停止标记期间，死掉的世界层报 STOPPING 而不是 CRASHED——
    TUI X / stop --immediate 不应触发「异常退出」误报。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        from dstctl.config import load_config
        from dstctl.core.manager import DSTManager

        self.config = load_config(self.env.config_path())
        self.manager = DSTManager(self.config, FakeLogger(), "test",
                                  backend=FakeBackend())

    def tearDown(self):
        self.env.cleanup()

    def test_stop_marker_reports_shards_as_stopping(self):
        from dstctl.core.state import write_marker

        class Backend(FakeBackend):
            def has_session(self, cluster):
                return True

            def list_panes(self, cluster):
                return [
                    PaneInfo(window="shard-Master", dead=True, pid=None,
                             command="dontstarve", exit_code="0"),
                    PaneInfo(window="shard-Caves", dead=True, pid=None,
                             command="dontstarve", exit_code="0"),
                ]

        self.manager.backend = Backend()
        write_marker(self.manager.state_root, "Cluster_A", "stop")
        status = self.manager.cluster_status("Cluster_A")
        self.assertEqual(status.state, "STOPPING")
        for shard in status.shards:
            self.assertEqual(shard.state, "STOPPING")  # 不是 CRASHED

        # 异常检测端到端：RUNNING -> 停止标记下的 STOPPING，不产生任何告警
        previous = {"Cluster_A": {
            "shards": {"Master": "RUNNING", "Caves": "RUNNING"},
            "external": [],
        }}
        alerts = detect_anomalies(previous, [status])
        self.assertEqual(alerts, [])
