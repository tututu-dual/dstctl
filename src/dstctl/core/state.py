"""Cluster/shard state machine (FR-003).

Cluster states:  STOPPED / STARTING / RUNNING / STOPPING /
                 DEGRADED / CRASHED / UNKNOWN

Shard states additionally include MISSING (the shard directory exists but
its tmux window does not, while the session is alive).

STARTING / STOPPING are transient: the process performing start/stop writes
a small JSON marker file under ``<state_root>/clusters/<name>.op.json`` and
clears it when the operation settles.  Readers check the marker without
taking any lock (atomic replace guarantees they never see a torn write) and
ignore markers whose owner process is gone.
"""

import json
import os
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from ..errors import BackendError
from .process import matches_server, pid_alive


class ClusterState(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    DEGRADED = "DEGRADED"
    CRASHED = "CRASHED"
    UNKNOWN = "UNKNOWN"


class ShardState(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    CRASHED = "CRASHED"
    UNKNOWN = "UNKNOWN"
    MISSING = "MISSING"


@dataclass
class OpMarker:
    op: str  # "start" | "stop"
    pid: int
    since: float


# ---------------------------------------------------------------- markers

def marker_path(state_root, cluster):
    return Path(state_root) / "clusters" / "{}.op.json".format(cluster)


def write_marker(state_root, cluster, op):
    """Atomically publish an operation marker."""
    path = marker_path(state_root, cluster)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp-{}".format(os.getpid()))
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"op": op, "pid": os.getpid(), "since": time.time()}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        raise BackendError("无法写入操作标记 {}：{}".format(path, exc))


def read_marker(state_root, cluster):
    """Read the marker; None when absent or left by a dead process."""
    path = marker_path(state_root, cluster)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        marker = OpMarker(op=data["op"], pid=int(data["pid"]), since=float(data["since"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if marker.op not in ("start", "stop") or not pid_alive(marker.pid):
        clear_marker(state_root, cluster)
        return None
    return marker


def clear_marker(state_root, cluster):
    try:
        marker_path(state_root, cluster).unlink()
    except OSError:
        pass


# -------------------------------------------------------------- classification

def classify_pane(pane, expected_exe_name):
    """Map one tmux pane observation to a shard state."""
    if pane.dead:
        return ShardState.CRASHED
    if pane.pid is None:
        return ShardState.UNKNOWN
    match = matches_server(pane.pid, expected_exe_name)
    if match is True:
        return ShardState.RUNNING
    if match is False:
        return ShardState.CRASHED
    return ShardState.UNKNOWN


def aggregate(shard_states, session_exists, marker, external_pids):
    """Aggregate shard states into a cluster state (pure function).

    :param shard_states: list of ShardState per discovered world layer.
    :param session_exists: whether the cluster's tmux session exists.
    :param marker: OpMarker or None (transient start/stop in progress).
    :param external_pids: server PIDs for this cluster not owned by any pane.
    """
    if marker is not None:
        if marker.op == "start":
            return ClusterState.STARTING
        if marker.op == "stop":
            return ClusterState.STOPPING

    if not session_exists:
        return ClusterState.UNKNOWN if external_pids else ClusterState.STOPPED

    states = list(shard_states)
    if not states:
        return ClusterState.UNKNOWN
    running = [s for s in states if s == ShardState.RUNNING]
    if running and len(running) == len(states):
        return ClusterState.RUNNING
    if running:
        return ClusterState.DEGRADED
    if any(s == ShardState.CRASHED for s in states):
        return ClusterState.CRASHED
    if any(s == ShardState.UNKNOWN for s in states):
        return ClusterState.UNKNOWN
    if any(s == ShardState.MISSING for s in states):
        return ClusterState.DEGRADED
    return ClusterState.UNKNOWN
