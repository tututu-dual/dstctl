"""World layer (shard) dynamic discovery (FR-005/006/007).

World layers are never hardcoded: any one-level-deep, non-symlink
subdirectory of a cluster containing at least one of the marker files
(``server.ini`` / ``leveldataoverride.lua`` / ``modoverrides.lua``) is a
world layer — mods may add any number of extra layers.  Ordinary folders
are ignored, and layers that cannot be confidently identified still show
up (with whatever markers they have) rather than being hidden.
"""

from pathlib import Path

from ..errors import NotFoundError
from ..models import WorldLayer

# Any of these files makes a directory a world layer.  Deliberately NOT a
# fixed Master/Caves list: modded shards may only ship a leveldataoverride.
WORLD_MARKERS = ("server.ini", "leveldataoverride.lua", "modoverrides.lua")


def discover_shards(cluster_dir):
    """Discover world layers inside a cluster directory."""
    path = Path(cluster_dir)
    if not path.is_dir():
        return []
    layers = []
    for child in sorted(path.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.is_symlink():
            continue
        markers = {marker: (child / marker).is_file() for marker in WORLD_MARKERS}
        if not any(markers.values()):
            continue
        layers.append(
            WorldLayer(
                name=child.name,
                path=child,
                has_server_ini=markers["server.ini"],
                has_leveldataoverride=markers["leveldataoverride.lua"],
                has_modoverrides=markers["modoverrides.lua"],
            )
        )
    return layers


def validate_layer_name(name):
    """Reject world layer names that could escape the cluster directory."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise NotFoundError("非法世界层名称：{!r}".format(name))
    return name
