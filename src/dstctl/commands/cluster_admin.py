"""Dangerous cluster administration: delete / trash / restore / purge."""

from .base import confirm_exact, confirm_yes_no, handler


@handler("cluster", "delete")
def cluster_delete(ctx):
    name = ctx.args.name
    if not ctx.args.yes:
        confirm_exact("确认移入回收站？请完整输入 Cluster 名称（{}）：".format(name), name)
    trash_id = ctx.manager.delete_cluster(name)
    print("{} 已移入回收站（{}）。".format(name, trash_id))
    print("可运行 `dstctl cluster restore {}` 恢复。".format(trash_id))
    return 0


@handler("cluster", "trash")
def cluster_trash(ctx):
    entries = ctx.manager.trashed_clusters()
    if not entries:
        print("（回收站为空）")
        return 0
    print("回收站内容：")
    for entry in entries:
        if entry.valid:
            print("  {:<45} {:<15} {}".format(
                entry.trash_id, entry.cluster_name, entry.trashed_at
            ))
        else:
            print("  {:<45} [损坏条目，无法恢复/删除]".format(entry.trash_id))
    return 0


@handler("cluster", "restore")
def cluster_restore(ctx):
    if not ctx.args.yes:
        confirm_yes_no("确认从回收站恢复 Cluster？")
    path = ctx.manager.restore_cluster(ctx.args.trash_id)
    print("已恢复到：{}".format(path))
    return 0


@handler("cluster", "purge")
def cluster_purge(ctx):
    if not ctx.args.yes:
        confirm_exact(
            "永久删除不可恢复！请完整输入回收站 ID 确认：", ctx.args.trash_id
        )
    ctx.manager.purge_cluster(ctx.args.trash_id)
    print("已永久删除 {}（独立备份文件和日志保留）。".format(ctx.args.trash_id))
    return 0
