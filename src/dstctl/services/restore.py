"""Backup restore with path-traversal protection and rollback (FR-017).

Safety model
------------
* The archive is fully pre-scanned before anything is written: member
  names, types (only dir/file/symlink), symlink targets and duplicate paths
  are validated; hardlinks and special files are rejected.
* Extraction goes into a staging directory on the same filesystem, in two
  passes: real files first, symlinks second — so no file is ever written
  *through* a symlink, and every parent is re-checked at write time.
* The commit is a pair of atomic renames; on failure the old cluster is
  renamed back (R1/R2).  dstctl never deletes the old data unless a fresh
  auto-backup of it exists.
"""

import os
import posixpath
import shutil
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional
from uuid import uuid4

from ..errors import DSTCtlError, NotFoundError, SafetyError
from .backup import MANIFEST_NAME, parse_backup_name, read_backup_manifest, sha256_file

CHUNK = 1024 * 1024


@dataclass
class RestorePlan:
    archive: Path
    cluster_name: str
    target: Path
    staging: Path
    cluster_dir: Path
    file_count: int
    total_bytes: int
    manifest: Optional[dict]
    replace: bool
    listing: List = field(default_factory=list)  # (relpath, size) of regular files


def _member_relpath(member_name, cluster_name):
    """Path of the member relative to the extracted cluster dir."""
    if member_name == cluster_name:
        return ""  # the top-level directory itself
    prefix = cluster_name + "/"
    if not member_name.startswith(prefix):
        raise SafetyError("归档成员不在 Cluster 顶层目录内：{}".format(member_name))
    return member_name[len(prefix):]


def _validate_member(member, cluster_name, symlink_members, seen):
    """Reject any member that could escape the extraction root."""
    name = member.name
    if not name or "\x00" in name or name.startswith("/"):
        raise SafetyError("归档包含非法路径：{!r}".format(name))
    normalized = posixpath.normpath(name)
    if normalized != name or normalized.split("/")[0] in ("..", "."):
        raise SafetyError("归档包含路径穿越：{!r}".format(name))
    relpath = _member_relpath(name, cluster_name)
    if relpath in seen:
        raise SafetyError("归档包含重复路径：{}".format(name))
    if relpath == "" and not member.isdir():
        raise SafetyError("归档顶层成员不是目录：{}".format(name))
    seen.add(relpath)

    # a member may not sit below another member that is a symlink
    parts = relpath.split("/")
    for depth in range(1, len(parts)):
        if "/".join(parts[:depth]) in symlink_members:
            raise SafetyError("归档成员位于符号链接之下：{}".format(name))

    kind = None
    if member.isfile():
        kind = "file"
    elif member.isdir():
        kind = "dir"
    elif member.issym():
        kind = "symlink"
        linkname = member.linkname
        if not linkname or linkname.startswith("/"):
            raise SafetyError("归档包含绝对符号链接：{} -> {}".format(name, linkname))
        if posixpath.normpath(linkname).split("/")[0] == "..":
            raise SafetyError("归档包含越界符号链接：{} -> {}".format(name, linkname))
        symlink_members.add(relpath)
    elif member.islnk():
        raise SafetyError("归档包含硬链接（已拒绝）：{}".format(name))
    else:
        raise SafetyError("归档包含不支持的成员类型：{}（{}）".format(name, member.type))
    return kind, relpath


def inspect_backup(archive, cluster_root, replace=False, verify_checksum=True, logger=None):
    """Validate an archive end to end and build the restore plan.

    Read-only: nothing is created or modified.  The cluster name comes from
    the backup filename.
    """
    archive = Path(archive)
    if not archive.is_file():
        raise NotFoundError("备份文件不存在：{}".format(archive))
    parsed = parse_backup_name(archive.name)
    if not parsed:
        raise NotFoundError(
            "不是有效的备份文件名：{}（应为 <Cluster>-YYYYMMDD-HHMMSS.tar.gz）".format(archive.name)
        )
    cluster_name, _stamp = parsed

    # integrity: sidecar checksum when present
    sidecar = Path(str(archive) + ".sha256")
    if sidecar.is_file():
        expected = sidecar.read_text(encoding="ascii").strip().split()[0]
        actual = sha256_file(archive)
        if verify_checksum and expected != actual:
            raise SafetyError("备份校验失败：SHA256 不匹配（文件已损坏或被修改）")
    elif logger:
        logger.warning("备份缺少 .sha256 校验文件，跳过校验：%s", archive)

    # full member pre-scan
    file_count = total_bytes = 0
    listing = []
    symlink_members = set()
    seen = set()
    try:
        with tarfile.open(archive, "r:gz") as handle:
            for member in handle.getmembers():
                if member.name == MANIFEST_NAME:
                    continue
                kind, relpath = _validate_member(member, cluster_name, symlink_members, seen)
                if kind == "file":
                    file_count += 1
                    total_bytes += member.size
                    listing.append((relpath, member.size))
    except tarfile.TarError as exc:
        raise SafetyError("备份压缩包损坏：{}".format(exc))

    manifest = read_backup_manifest(archive)
    if manifest and manifest.get("cluster_name") != cluster_name:
        raise SafetyError("备份清单与文件名不符（{} != {}）".format(
            manifest.get("cluster_name"), cluster_name
        ))

    target = Path(cluster_root) / cluster_name
    if target.is_symlink():
        raise SafetyError("目标路径是符号链接，已拒绝恢复：{}".format(target))
    if target.exists() and not replace:
        raise SafetyError(
            "Cluster {} 已存在。如需覆盖，请使用 --replace（恢复前会自动备份当前数据）。".format(cluster_name)
        )

    staging = (
        Path(cluster_root) / ".dstctl-trash" /
        ".restore-{}-{}".format(time.strftime("%Y%m%d-%H%M%S"), uuid4().hex[:8])
    )
    return RestorePlan(
        archive=archive,
        cluster_name=cluster_name,
        target=target,
        staging=staging,
        cluster_dir=staging / cluster_name,
        file_count=file_count,
        total_bytes=total_bytes,
        manifest=manifest,
        replace=replace,
        listing=listing,
    )


def _extract(plan):
    """Two-pass guarded extraction into the staging dir."""
    try:
        plan.staging.mkdir(mode=0o700, parents=True, exist_ok=True)
        plan.cluster_dir.mkdir(mode=0o700)
    except OSError as exc:
        raise DSTCtlError("无法创建暂存目录：{}".format(exc))

    with tarfile.open(plan.archive, "r:gz") as handle:
        members = [m for m in handle.getmembers() if m.name != MANIFEST_NAME]
        root = str(plan.cluster_dir)

        # pass A: directories and regular files
        for member in members:
            relpath = _member_relpath(member.name, plan.cluster_name)
            dest = plan.cluster_dir / relpath
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            parent = dest.parent
            if parent.is_symlink() or not parent.is_dir():
                raise SafetyError("父目录异常，已拒绝写入：{}".format(member.name))
            source = handle.extractfile(member)
            if source is None:
                raise SafetyError("归档成员不可读：{}".format(member.name))
            try:
                with open(dest, "xb") as out:  # x: never overwrite
                    shutil.copyfileobj(source, out, CHUNK)
            except OSError as exc:
                raise DSTCtlError("解压失败 {}：{}".format(member.name, exc))
            try:
                os.chmod(dest, member.mode & 0o777)
                os.utime(dest, (member.mtime, member.mtime))
            except OSError:
                pass

        # pass B: symlinks (re-validate targets against the real layout)
        for member in members:
            if not member.issym():
                continue
            relpath = _member_relpath(member.name, plan.cluster_name)
            dest = plan.cluster_dir / relpath
            resolved = os.path.realpath(dest.parent / member.linkname)
            if not resolved.startswith(root + os.sep):
                raise SafetyError(
                    "符号链接越界，已拒绝：{} -> {}".format(member.name, member.linkname)
                )
            try:
                os.symlink(member.linkname, dest)
            except OSError as exc:
                raise DSTCtlError("创建符号链接失败 {}：{}".format(member.name, exc))


def _verify(plan):
    """Post-restore verification: structure and file count (FR-017 step 8)."""
    target = plan.target
    master = target / "Master"
    if master.is_symlink() or not master.is_dir():
        raise SafetyError("恢复结果缺少 Master 目录（或为符号链接），已拒绝接受：{}".format(target))
    count = 0
    for path in target.rglob("*"):
        if path.is_file() and not path.is_symlink():
            count += 1
    if count != plan.file_count:
        raise SafetyError(
            "恢复结果文件数不符：应有 {} 个，实际 {} 个".format(plan.file_count, count)
        )


def _cleanup_staging(staging, keep=()):
    keep = set(keep)
    if not staging.is_dir():
        return
    for child in staging.iterdir():
        if child.name in keep:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass
    try:
        staging.rmdir()
    except OSError:
        pass


def execute_restore(plan, logger, auto_backup_path=None):
    """Extract, atomically swap, verify; roll back on any failure.

    Returns the restored cluster path.
    """
    old_dir = plan.staging / "old-cluster"
    swapped = False
    try:
        _extract(plan)

        # commit: two atomic renames on the same filesystem
        if plan.target.exists():
            try:
                os.rename(plan.target, old_dir)
            except OSError as exc:
                raise DSTCtlError("无法移开现有 Cluster：{}".format(exc))
            try:
                os.rename(plan.cluster_dir, plan.target)
            except OSError:
                try:
                    os.rename(old_dir, plan.target)  # R1: put the old back
                except OSError:
                    raise DSTCtlError(
                        "恢复提交失败，且无法回滚；旧数据位于 {}，请勿手动删除".format(old_dir)
                    )
                raise
        else:
            os.rename(plan.cluster_dir, plan.target)
        swapped = True

        _verify(plan)
    except Exception as exc:
        if swapped and old_dir.exists():
            # R2: swap the fresh (failed) content out and restore the old
            failed_new = plan.staging / "failed-new"
            try:
                os.rename(plan.target, failed_new)
                os.rename(old_dir, plan.target)
                raise DSTCtlError(
                    "恢复后验证失败（{}），已回滚到原数据；解压内容保留在 {}".format(exc, failed_new)
                )
            except DSTCtlError:
                raise
            except OSError as rollback_exc:
                raise DSTCtlError(
                    "恢复失败且自动回滚失败（{}）。\n旧数据：{}\n新数据：{}".format(
                        rollback_exc, old_dir, plan.target
                    )
                )
        raise

    # success: old data is disposable only when a fresh backup exists
    keep = ()
    if old_dir.exists():
        if auto_backup_path:
            shutil.rmtree(old_dir, ignore_errors=True)
        else:
            keep = ("old-cluster",)
            logger.warning(
                "恢复成功；原 Cluster 目录保留在 %s（未做自动备份，确认无误后可手动删除）",
                old_dir,
            )
    _cleanup_staging(plan.staging, keep)
    logger.info("Cluster %s 恢复完成", plan.cluster_name)
    return plan.target
