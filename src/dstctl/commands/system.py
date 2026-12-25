"""Tool-level commands: config show/init/migrate, hooks, uninstall."""

import json
import sys

from .base import confirm_yes_no, handler
from ..config import migrate_config


@handler("config", "show")
def config_show(ctx):
    print(json.dumps(ctx.config, ensure_ascii=False, indent=2))
    return 0


@handler("hook")
def hook_cmd(ctx):
    """Manage before-start hooks: shell lines typed into every shard window
    before the server binary is exec'd (proxy exports etc.)."""
    hooks = ctx.config.get("hooks", {}).get("before_start", [])
    if ctx.args.action == "list":
        if not hooks:
            print("（没有启动前钩子）")
        for index, line in enumerate(hooks, 1):
            print("{:>3}. {}".format(index, line))
        print("提示：每个世界层窗口在 exec 服务器之前会逐条执行（如设置代理）。")
        return 0
    if ctx.args.action == "add":
        hooks = ctx.manager.set_before_start_hooks(hooks + [ctx.args.hook_command])
        print("已添加：{}（共 {} 条）".format(ctx.args.hook_command, len(hooks)))
        print("提示：重启服务器后生效（每个世界层窗口启动前执行）。")
        return 0
    if ctx.args.action == "remove":
        index = ctx.args.index
        if not 1 <= index <= len(hooks):
            print("错误：序号 {} 超出范围（共 {} 条，`dstctl hook list` 查看）。".format(
                index, len(hooks)), file=sys.stderr)
            return 2
        removed = hooks.pop(index - 1)
        ctx.manager.set_before_start_hooks(hooks)
        print("已移除：{}".format(removed))
        return 0
    print("未知操作：{}（可选 list/add/remove）".format(ctx.args.action),
          file=sys.stderr)
    return 2


@handler("config", "migrate")
def config_migrate(ctx):
    path = ctx.args.config or None
    if path is None:
        from ..config import default_config_path

        path = default_config_path()
    from pathlib import Path

    backup = migrate_config(Path(path))
    if backup is None:
        print("配置已是 2.0 格式，无需迁移。")
    else:
        print("迁移完成，原配置已备份为：{}".format(backup))
        print("请运行 `dstctl doctor` 验证迁移结果。")
    return 0


@handler("config", "set-storage-root")
def config_set_storage_root(ctx):
    manager = ctx.manager
    target = ctx.args.path
    old_root = ctx.config["paths"]["cluster_root"]
    print("当前集群根目录：{}".format(old_root))
    print("新位置：          {}".format(target))
    print("将把整个集群根目录（配置 + 世界存档 + 名单 + 令牌 + 回收站）移动过去；")
    print("专用服务器的配置与存档在同一目录，二者不可分离。")
    if not ctx.args.yes:
        confirm_yes_no("确认迁移存档位置？（需要所有 Cluster 已停止）")
    new_root = manager.set_storage_root(target)
    print("已移动：{} -> {}".format(old_root, new_root))
    print("配置已更新：paths.cluster_root = {}".format(new_root))
    print("以后启动服务器、写入名单/令牌都会使用新位置。")
    return 0


@handler("uninstall")
def uninstall_cmd(ctx):
    if not ctx.args.yes:
        confirm_yes_no("确认卸载 dstctl？服务器数据、存档和备份不会被删除")
    from ..uninstall import uninstall

    removed = uninstall(
        ctx.config,
        ctx.logger,
        purge_config=ctx.args.purge_config,
        purge_logs=ctx.args.purge_logs,
        skip_session_check=ctx.args.skip_session_check,
    )
    if not removed:
        print("未找到 dstctl 的安装文件，无需清理。")
    else:
        print("已移除：")
        for path in removed:
            print("  {}".format(path))
    print("DST 服务器、Cluster 存档和备份均已保留。")
    return 0
