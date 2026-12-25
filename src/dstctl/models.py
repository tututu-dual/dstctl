"""Shared data models.

Plain dataclasses shared by core, services, CLI and TUI.  They carry no
behaviour: all logic lives in ``core`` / ``services`` so that CLI and TUI
render the exact same data.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class PaneInfo:
    """One tmux pane belonging to a shard window."""

    window: str
    dead: bool
    pid: Optional[int]
    command: str
    exit_code: Optional[str]


@dataclass
class ShardStatus:
    """Observed status of one world layer (shard)."""

    name: str
    state: str
    window: Optional[str] = None
    pid: Optional[int] = None
    exit_code: Optional[str] = None


@dataclass
class ClusterStatus:
    """Observed status of one cluster."""

    name: str
    state: str
    session_exists: bool = False
    shards: List[ShardStatus] = field(default_factory=list)
    external_pids: List[int] = field(default_factory=list)


@dataclass
class WorldLayer:
    """A dynamically discovered world layer directory inside a cluster."""

    name: str
    path: Path
    has_server_ini: bool = False
    has_leveldataoverride: bool = False
    has_modoverrides: bool = False


@dataclass
class TrashEntry:
    """One entry in the cluster recycle bin."""

    trash_id: str
    cluster_name: str
    trashed_at: str
    original_path: str
    valid: bool = True


@dataclass
class Alert:
    """An anomaly detected by the monitor (FR-025)."""

    cluster: str
    shard: Optional[str]
    kind: str
    detail: str
    detected_at: str
