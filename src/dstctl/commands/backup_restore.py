"""Backup and restore commands."""

from datetime import datetime
from pathlib import Path

from .base import confirm_yes_no, handler
from ..errors import DSTCtlError


def _format_bytes(size):
    if size >= 1024 ** 3:
        return "{:.1f} GB".format(size / 1024 ** 3)
    if size >= 1024 ** 2:
        return "{:.1f} MB".format(size / 1024 ** 2)
    return "{} B".format(size)


def _print_backups(manager, cluster=None):
    paths = manager.backups(cluster)
    if not paths:
        print("（没有备份{}）".format("：{}".format(cluster) if cluster else ""))
        return
    print("备份列表{}：".format("（{}）".format(cluster) if cluster else ""))
    for path in paths:
        try:
            size = _format_bytes(path.stat().st_size)
            mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            size, mtime = "?", "?"
        print("  {:<42} {:>10}  {}".format(path.name, size, mtime))


@handler("backup")
def backup_cmd(ctx):
    manager = ctx.manager

    if ctx.args.info:
        _print_backup_info(ctx.args.info)
        return 0
    if ctx.args.verify:
        _verify_backup(ctx.args.verify)
        return 0
    if ctx.args.delete:
        _delete_backup(ctx, ctx.args.delete)
        return 0
    if ctx.args.list or not ctx.args.cluster:
        _print_backups(manager, ctx.args.cluster)
        return 0
    print("正在备份 {} …".format(ctx.args.cluster))
    path = manager.backup(ctx.args.cluster, allow_running=ctx.args.allow_running)
    print("备份完成：{}".format(path))
    return 0


def _print_backup_info(filename):
    from ..services.backup import parse_backup_name, read_backup_manifest, verify_backup_archive

    path = Path(filename).expanduser()
    parsed = parse_backup_name(path.name)
    manifest = read_backup_manifest(path)
    check = verify_backup_archive(path)
    print("备份：{}".format(path.name))
    print("  Cluster：{}".format(parsed[0] if parsed else "未知"))
    print("  SHA256：{}（{}）".format(
        check["sha256"] or "?", "一致" if check["ok"] else "校验失败：{}".format(check["error"])
    ))
    if manifest:
        print("  备份时间：{}".format(manifest.get("created_at", "未知")))
        print("  文件数：{}，总大小：{}".format(
            manifest.get("file_count"), _format_bytes(manifest.get("total_bytes", 0))
        ))
        print("  清单（前 20 项）：")
        for entry in manifest.get("files", [])[:20]:
            print("    {}  {}".format(entry["path"], _format_bytes(entry["size"])))
    else:
        print("  （该备份没有清单文件，为旧版本创建）")


def _verify_backup(filename):
    from ..services.backup import verify_backup_archive

    path = Path(filename).expanduser()
    print("正在校验 {} …".format(path.name))
    result = verify_backup_archive(path)
    if result["ok"]:
        print("校验通过：SHA256 {}，{} 个成员。".format(result["sha256"], result["members"]))
    else:
        print("校验失败：{}".format(result["error"]))
        raise DSTCtlError("备份校验失败。")


def _delete_backup(ctx, filename):
    from ..services.backup import _sidecar_path

    path = Path(filename).expanduser()
    if not path.is_file():
        raise DSTCtlError("备份文件不存在：{}".format(path))
    backup_root = ctx.manager.backup_root.resolve()
    if backup_root not in path.resolve().parents:
        raise DSTCtlError("只能删除备份目录内的文件：{}".format(backup_root))
    from .base import confirm_exact

    if not getattr(ctx.args, "yes", False):
        confirm_exact("确认删除备份？请输入完整文件名：", path.name)
    path.unlink()
    try:
        _sidecar_path(path).unlink()
    except OSError:
        pass
    print("已删除：{}".format(path.name))


@handler("restore")
def restore_cmd(ctx):
    manager = ctx.manager
    cluster = ctx.args.cluster

    if ctx.args.backup:
        archive = Path(ctx.args.backup).expanduser()
    else:
        candidates = manager.backups(cluster)
        if not candidates:
            raise DSTCtlError("Cluster {} 没有可恢复的备份。".format(cluster))
        print("选择要恢复的备份：")
        for index, path in enumerate(candidates, 1):
            print("  [{}] {}".format(index, path.name))
        choice = input("编号（默认 1，最新）: ").strip() or "1"
        try:
            archive = candidates[int(choice) - 1]
        except (ValueError, IndexError):
            raise DSTCtlError("无效的选择：{}".format(choice))

    from ..services.restore import inspect_backup

    plan = inspect_backup(
        archive, manager.cluster_root, replace=ctx.args.replace,
        verify_checksum=ctx.config["backup"].get("verify_checksum", True),
        logger=ctx.logger,
    )
    print()
    print("将恢复 Cluster：{}".format(plan.cluster_name))
    print("  来源备份：{}".format(plan.archive))
    print("  文件数：{}，总大小：{}".format(plan.file_count, _format_bytes(plan.total_bytes)))
    if plan.replace:
        print("  模式：--replace 替换现有 Cluster（执行前自动备份当前数据）")
    if plan.manifest:
        print("  备份时间：{}".format(plan.manifest.get("created_at", "未知")))
    print()
    if not ctx.args.yes:
        confirm_yes_no("确认恢复？")

    path = manager.restore_from_backup(str(archive), replace=ctx.args.replace)
    print("恢复完成：{}".format(path))
    print("建议运行 `dstctl status {}` 检查状态，然后 `dstctl start {}` 启动。".format(
        plan.cluster_name, plan.cluster_name
    ))
    return 0
