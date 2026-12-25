"""State machine: classification, aggregation matrix, op markers (T09)."""

import os
import unittest
from unittest import mock

from dstctl.core.state import (
    ClusterState,
    OpMarker,
    ShardState,
    aggregate,
    classify_pane,
    clear_marker,
    marker_path,
    read_marker,
    write_marker,
)
from dstctl.models import PaneInfo

from .helpers import TempEnv


def pane(dead=False, pid=12345, exit_code=None):
    return PaneInfo(window="shard-Master", dead=dead, pid=pid,
                    command="dontstarve", exit_code=exit_code)


class ClassifyTest(unittest.TestCase):
    def test_dead_pane_is_crashed(self):
        self.assertEqual(classify_pane(pane(dead=True, exit_code="1"), "x"), ShardState.CRASHED)

    def test_no_pid_is_unknown(self):
        self.assertEqual(classify_pane(pane(pid=None), "x"), ShardState.UNKNOWN)

    @mock.patch("dstctl.core.state.matches_server")
    def test_exe_match_states(self, matches):
        matches.return_value = True
        self.assertEqual(classify_pane(pane(), "x"), ShardState.RUNNING)
        matches.return_value = False
        self.assertEqual(classify_pane(pane(), "x"), ShardState.CRASHED)
        matches.return_value = None
        self.assertEqual(classify_pane(pane(), "x"), ShardState.UNKNOWN)


class AggregateTest(unittest.TestCase):
    S = ShardState

    def test_start_marker_wins(self):
        marker = OpMarker(op="start", pid=os.getpid(), since=0.0)
        self.assertEqual(aggregate([self.S.RUNNING], True, marker, []), ClusterState.STARTING)
        self.assertEqual(aggregate([self.S.CRASHED], True, marker, []), ClusterState.STARTING)

    def test_stop_marker_wins(self):
        marker = OpMarker(op="stop", pid=os.getpid(), since=0.0)
        self.assertEqual(aggregate([self.S.RUNNING], True, marker, []), ClusterState.STOPPING)

    def test_no_session(self):
        self.assertEqual(aggregate([self.S.STOPPED], False, None, []), ClusterState.STOPPED)
        self.assertEqual(aggregate([], False, None, [999]), ClusterState.UNKNOWN)

    def test_session_aggregation(self):
        self.assertEqual(
            aggregate([self.S.RUNNING, self.S.RUNNING], True, None, []), ClusterState.RUNNING
        )
        self.assertEqual(
            aggregate([self.S.RUNNING, self.S.CRASHED], True, None, []), ClusterState.DEGRADED
        )
        self.assertEqual(
            aggregate([self.S.CRASHED, self.S.CRASHED], True, None, []), ClusterState.CRASHED
        )
        self.assertEqual(
            aggregate([self.S.UNKNOWN], True, None, []), ClusterState.UNKNOWN
        )
        self.assertEqual(
            aggregate([self.S.MISSING, self.S.MISSING], True, None, []), ClusterState.DEGRADED
        )
        self.assertEqual(aggregate([], True, None, []), ClusterState.UNKNOWN)
        # STOPPED-with-session is impossible via classify; falls through to UNKNOWN
        self.assertEqual(
            aggregate([self.S.STOPPED], True, None, []), ClusterState.UNKNOWN
        )

    def test_session_with_external_pids_keeps_state(self):
        # external processes are noted separately; aggregation itself is unchanged
        self.assertEqual(
            aggregate([self.S.RUNNING], True, None, [777]), ClusterState.RUNNING
        )


class MarkerTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.state_root = self.env.state_root

    def tearDown(self):
        self.env.cleanup()

    def test_write_read_clear_roundtrip(self):
        write_marker(self.state_root, "Cluster_A", "start")
        marker = read_marker(self.state_root, "Cluster_A")
        self.assertIsNotNone(marker)
        self.assertEqual(marker.op, "start")
        self.assertEqual(marker.pid, os.getpid())
        clear_marker(self.state_root, "Cluster_A")
        self.assertIsNone(read_marker(self.state_root, "Cluster_A"))

    def test_stale_marker_from_dead_process_is_ignored_and_cleaned(self):
        write_marker(self.state_root, "Cluster_A", "start")
        path = marker_path(self.state_root, "Cluster_A")
        import json

        stale = {"op": "stop", "pid": 999999999, "since": 0.0}
        path.write_text(json.dumps(stale), encoding="utf-8")
        self.assertIsNone(read_marker(self.state_root, "Cluster_A"))
        self.assertFalse(path.exists())  # cleaned up

    def test_missing_marker_is_none(self):
        self.assertIsNone(read_marker(self.state_root, "Cluster_B"))
