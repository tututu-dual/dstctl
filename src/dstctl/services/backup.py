"""Full cluster backups (FR-015/016).

Layout (flat, inside ``paths.backup_root``)::

    <cluster>-YYYYMMDD-HHMMSS-ffffff.tar.gz      the archive
    <cluster>-YYYYMMDD-HHMMSS-ffffff.tar.gz.sha256  one-line checksum

The archive itself is self-contained: its first member is
``dstctl-manifest.json`` recording time, cluster name, size and the full
file listing; the cluster directory follows under its own name at the top
level.  Second-precision timestamps from older versions (no ``-ffffff``)
are still recognized by listing and retention.

Every archive is written to a temp file, reopened for verification, and
only then atomically renamed into place.
"""

import hashlib
import io
import json
import os
import re
import tarfile
from datetime import datetime
from pathlib import Path

from ..errors import DSTCtlError, NotFoundError, SafetyError

MANIFEST_NAME = "dstctl-manifest.json"
MANIFEST_SCHEMA = 1

# <cluster>-YYYYMMDD-HHMMSS(-ffffff)?  (older backups lack microseconds)
BACKUP_NAME_RE = re.compile(
    r"^(?P<cluster>[A-Za-z0-9_.-]+)-(?P<stamp>\d{8}-\d{6}(?:-\d{6})?)\.tar\.gz$"
)

CHUNK = 1024 * 1024


def sha256_file(path):
    """Hex SHA256 of *path*, streamed in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _sidecar_path(archive):
    return Path(str(archive) + ".sha256")


def build_manifest(cluster_name, cluster_dir, tool_version):
    """Walk the cluster and produce the manifest dict (FR-015)."""
    files = []
    total = 0
    for path in sorted(cluster_dir.rglob("*")):
        if path.is_symlink():
            continue
        if path.is_file():
            size = path.stat().st_size
            total += size
            files.append({
                "path": str(path.relative_to(cluster_dir)),
                "size": size,
                "mtime": int(path.stat().st_mtime),
            })
    return {
        "schema_version": MANIFEST_SCHEMA,
        "tool_version": tool_version,
        "cluster_name": cluster_name,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "file_count": len(files),
        "total_bytes": total,
        "files": files,
    }


def create_backup(cluster_dir, backup_root, cluster_name, retention, tool_version):
    """Create ``<cluster>-<stamp>.tar.gz`` + .sha256; prune to *retention*.

    Returns the published archive path.  Raises before publishing anything
    if the freshly written archive does not pass a re-open verification.
    """
    cluster_dir = Path(cluster_dir)
    backup_root = Path(backup_root)
    if not cluster_dir.is_dir():
        raise NotFoundError("Cluster 目录不存在：{}".format(cluster_dir))
    if cluster_dir.is_symlink():
        raise SafetyError("Cluster 是符号链接，已拒绝备份：{}".format(cluster_dir))

    target = backup_root / "{}-{}.tar.gz".format(cluster_name, _stamp())
    tmp = backup_root / "{}.tmp-{}".format(target.name, os.getpid())
    backup_root.mkdir(parents=True, exist_ok=True)

    manifest = build_manifest(cluster_name, cluster_dir, tool_version)
    try:
        with tarfile.open(tmp, "w:gz") as archive:
            # manifest first: self-contained, readable without extraction
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            info = tarfile.TarInfo(MANIFEST_NAME)
            info.size = len(manifest_bytes)
            info.mtime = int(datetime.now().timestamp())
            archive.addfile(info, io.BytesIO(manifest_bytes))
            archive.add(cluster_dir, arcname=cluster_name, recursive=True)

        # verify before publishing: a corrupt archive never enters retention
        with tarfile.open(tmp, "r:gz") as archive:
            archive.getmembers()
        checksum = sha256_file(tmp)
        sidecar_tmp = backup_root / "{}.tmp-{}".format(_sidecar_path(tmp).name, os.getpid())
        sidecar_tmp.write_text("{}  {}\n".format(checksum, target.name), encoding="ascii")
        os.replace(sidecar_tmp, _sidecar_path(target))
        os.replace(tmp, target)
    except (tarfile.TarError, OSError) as exc:
        for leftover in (tmp, _sidecar_path(target)):
            try:
                leftover.unlink()
            except OSError:
                pass
        raise DSTCtlError("创建备份失败：{}".format(exc))

    if retention > 0:
        prune_backups(backup_root, cluster_name, retention)
    return target


def parse_backup_name(filename):
    """Return (cluster, stamp) when *filename* is a valid backup name."""
    match = BACKUP_NAME_RE.fullmatch(filename)
    if not match:
        return None
    return match.group("cluster"), match.group("stamp")


def list_cluster_backups(backup_root, cluster_name):
    """Backups for one cluster, newest first (mtime, then name)."""
    backup_root = Path(backup_root)
    if not backup_root.is_dir():
        return []
    records = []
    for path in sorted(backup_root.iterdir()):
        if path.is_symlink() or not path.is_file():
            continue
        parsed = parse_backup_name(path.name)
        if not parsed or parsed[0] != cluster_name:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        records.append((stat.st_mtime, path))
    records.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    return [item[1] for item in records]


def prune_backups(backup_root, cluster_name, retention):
    """Keep only the newest *retention* archives (+ sidecars) of a cluster."""
    archives = list_cluster_backups(backup_root, cluster_name)
    for archive in archives[retention:]:
        for path in (archive, _sidecar_path(archive)):
            try:
                path.unlink()
            except OSError:
                pass


def verify_backup_archive(archive, checksum=None):
    """Recompute SHA256 and check tar readability.

    Returns dict {ok, sha256, members, error}; never raises.
    """
    archive = Path(archive)
    result = {"ok": False, "sha256": None, "members": 0, "error": None}
    try:
        digest = sha256_file(archive)
        result["sha256"] = digest
        if checksum and checksum != digest:
            result["error"] = "SHA256 校验失败：{} != {}".format(digest, checksum)
            return result
        with tarfile.open(archive, "r:gz") as handle:
            members = handle.getmembers()
        result["members"] = len(members)
        result["ok"] = True
    except (tarfile.TarError, OSError) as exc:
        result["error"] = str(exc)
    return result


def read_backup_manifest(archive):
    """Manifest dict from inside the archive, or None (old backups)."""
    try:
        with tarfile.open(archive, "r:gz") as handle:
            member = handle.getmember(MANIFEST_NAME)
            data = handle.extractfile(member)
            if data is None:
                return None
            return json.loads(data.read().decode("utf-8"))
    except (tarfile.TarError, KeyError, OSError, ValueError):
        return None
