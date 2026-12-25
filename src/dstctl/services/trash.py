"""Cluster recycle bin (FR-019/020/021/022).

Layout inside ``<cluster_root>/.dstctl-trash/``::

    <name>--YYYYMMDD-HHMMSS-<uuid8>/
      manifest.json     schema_version 2 (original_path recorded)
      cluster/          the moved cluster directory, structure untouched

Manifests written by older versions (schema_version 1, no original_path)
are still readable; original_path is derived from the cluster root then.

Safety rules:
* move is a same-filesystem atomic rename (verified via st_dev),
* restore refuses to overwrite an existing cluster,
* purge refuses nested mount points and never follows symlinks,
* deleting only ever touches the trash entry itself.
"""

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from ..errors import DSTCtlError, NotFoundError, SafetyError
from ..models import TrashEntry

TRASH_DIR_NAME = ".dstctl-trash"
TRASH_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+--\d{8}-\d{6}-[0-9a-f]{8}$")
MANIFEST_SCHEMA = 2


def trash_root(cluster_root):
    return Path(cluster_root) / TRASH_DIR_NAME


def _new_trash_id(cluster_name):
    return "{name}--{stamp}-{hex}".format(
        name=cluster_name,
        stamp=datetime.now().strftime("%Y%m%d-%H%M%S"),
        hex=uuid4().hex[:8],
    )


def _validate_trash_id(trash_id):
    if not trash_id or not TRASH_ID_RE.fullmatch(trash_id):
        raise NotFoundError("非法回收站 ID：{!r}".format(trash_id))
    return trash_id


def _write_manifest(path, cluster_name, original_path, tool_version):
    payload = {
        "schema_version": MANIFEST_SCHEMA,
        "cluster_name": cluster_name,
        "trashed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool_version": tool_version,
        "original_path": str(original_path),
    }
    tmp = path.with_name(path.name + ".tmp-{}".format(os.getpid()))
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _read_manifest(path, cluster_root):
    """Parse a manifest (v2 or legacy v1); raises DSTCtlError when broken."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise DSTCtlError("回收站 manifest 无法读取：{}".format(exc))
    version = data.get("schema_version")
    name = data.get("cluster_name")
    if not name or version not in (1, 2):
        raise DSTCtlError("回收站 manifest 无效：{}".format(path))
    original_path = data.get("original_path")
    if not original_path:
        original_path = str(Path(cluster_root) / name)  # v1 derivation
    return name, original_path


def trash_cluster(cluster_root, cluster_name, tool_version):
    """Move cluster *cluster_name* into the recycle bin (FR-019)."""
    cluster_root = Path(cluster_root)
    source = cluster_root / cluster_name
    if source.is_symlink() or not source.is_dir():
        raise NotFoundError("Cluster 不存在或为符号链接：{}".format(source))
    resolved = source.resolve()
    if resolved.parent != cluster_root.resolve():
        raise SafetyError("Cluster 路径越界，已拒绝：{}".format(source))

    root = trash_root(cluster_root)
    try:
        root.mkdir(mode=0o700, exist_ok=True)
        root.chmod(0o700)
    except OSError as exc:
        raise DSTCtlError("无法创建回收站目录：{}".format(exc))

    # atomic rename requires the same filesystem
    if source.stat().st_dev != root.stat().st_dev:
        raise SafetyError(
            "Cluster 与回收站不在同一文件系统，无法安全移动：{}".format(source)
        )

    entry = root / _new_trash_id(cluster_name)
    try:
        entry.mkdir(mode=0o700)
        cluster_slot = entry / "cluster"
        _write_manifest(entry / "manifest.json", cluster_name, source, tool_version)
        os.rename(source, cluster_slot)
    except OSError as exc:
        # never touch data that may already have moved; only our own metadata
        if not (entry / "cluster").exists():
            shutil.rmtree(entry, ignore_errors=True)
        raise DSTCtlError("移入回收站失败：{}".format(exc))
    return entry.name


def list_trashed(cluster_root):
    """All valid trash entries (staging/restore dirs skipped)."""
    root = trash_root(cluster_root)
    if not root.is_dir():
        return []
    entries = []
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.name.startswith(".restore-"):
            continue
        if not TRASH_ID_RE.fullmatch(path.name):
            continue
        manifest_path = path / "manifest.json"
        try:
            name, original_path = _read_manifest(manifest_path, cluster_root)
            entries.append(TrashEntry(
                trash_id=path.name,
                cluster_name=name,
                trashed_at=str(datetime.fromtimestamp(path.stat().st_mtime)),
                original_path=original_path,
                valid=(path / "cluster").is_dir(),
            ))
        except (OSError, DSTCtlError):
            entries.append(TrashEntry(
                trash_id=path.name, cluster_name="?",
                trashed_at="", original_path="", valid=False,
            ))
    return entries


def restore_trash(cluster_root, trash_id):
    """Move a trashed cluster back to its original location (FR-021)."""
    _validate_trash_id(trash_id)
    cluster_root = Path(cluster_root)
    entry = trash_root(cluster_root) / trash_id
    if not entry.is_dir():
        raise NotFoundError("回收站条目不存在：{}".format(trash_id))
    name, original_path = _read_manifest(entry / "manifest.json", cluster_root)

    target = Path(original_path)
    if target.is_symlink():
        raise SafetyError("原路径是符号链接，已拒绝恢复：{}".format(target))
    if target.exists():
        raise SafetyError("同名 Cluster 已存在，禁止覆盖：{}".format(target))
    cluster_slot = entry / "cluster"
    if not cluster_slot.is_dir():
        raise SafetyError("回收站条目数据缺失：{}".format(entry))

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(cluster_slot, target)
    except OSError as exc:
        raise DSTCtlError("恢复失败：{}".format(exc))
    try:
        (entry / "manifest.json").unlink()
        entry.rmdir()
    except OSError:
        pass
    return target


def _contains_nested_mountpoint(entry):
    """True when any directory inside the entry lives on another device."""
    entry_dev = entry.stat().st_dev
    for dirpath, dirnames, _filenames in os.walk(entry, followlinks=False):
        for dirname in dirnames:
            path = Path(dirpath) / dirname
            try:
                if path.stat().st_dev != entry_dev:
                    return True
            except OSError:
                continue
    return False


def purge_trash(cluster_root, trash_id):
    """Permanently delete a trash entry (FR-022).

    Only the entry itself is removed; symlinks are unlinked, never followed,
    and backups/logs/config live elsewhere untouched.
    """
    _validate_trash_id(trash_id)
    cluster_root = Path(cluster_root)
    entry = trash_root(cluster_root) / trash_id
    if not entry.is_dir():
        raise NotFoundError("回收站条目不存在：{}".format(trash_id))
    _read_manifest(entry / "manifest.json", cluster_root)  # validates entry

    if _contains_nested_mountpoint(entry):
        raise SafetyError("回收站条目内包含嵌套挂载点，已拒绝永久删除：{}".format(entry))

    try:
        shutil.rmtree(entry)  # rmtree unlinks symlinks without following them
    except OSError as exc:
        raise DSTCtlError("永久删除失败：{}".format(exc))
