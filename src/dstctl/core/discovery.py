"""Cluster discovery (FR-001/002).

Discovery is deliberately shallow: it only looks at directory layout,
never parses Lua.  World layer discovery lives in
:mod:`dstctl.world.discovery` and is re-exported here for convenience.
"""

import re
from pathlib import Path

from ..errors import NotFoundError
from ..world import discovery as _world_discovery

# World layer discovery canonically lives in dstctl.world.discovery;
# re-exported here alongside cluster discovery.
discover_shards = _world_discovery.discover_shards
validate_layer_name = _world_discovery.validate_layer_name

CLUSTER_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def validate_cluster_name(name):
    """Validate a cluster name; used before any path construction."""
    if not name or not CLUSTER_NAME_RE.fullmatch(name):
        raise NotFoundError(
            "非法 Cluster 名称：{!r}（仅允许字母、数字、下划线、点、连字符）".format(name)
        )
    return name


def discover_clusters(cluster_root):
    """Scan *cluster_root* for valid clusters (FR-001).

    A cluster is a direct, non-symlink subdirectory that contains a
    ``Master/`` world layer.  Names are returned sorted, case-insensitive.
    """
    root = Path(cluster_root)
    if not root.is_dir():
        return []
    names = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.is_symlink():
            continue
        if not (child / "Master").is_dir():
            continue
        if not CLUSTER_NAME_RE.fullmatch(child.name):
            continue
        names.append(child.name)
    return names


def cluster_path(cluster_root, name):
    """Resolve and safety-check the path of cluster *name*.

    Rejects symlinked clusters and any path escaping cluster_root.
    """
    validate_cluster_name(name)
    root = Path(cluster_root).resolve()
    raw = root / name
    if raw.is_symlink():
        raise NotFoundError("Cluster 是符号链接，已拒绝访问：{}".format(name))
    path = raw.resolve()
    if path.parent != root or not path.is_dir():
        raise NotFoundError("Cluster 不存在：{}".format(name))
    return path
