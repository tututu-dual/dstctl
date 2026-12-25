"""argparse command tree for dstctl (FRS 3.10).

Handlers live in the ``commands`` package and are registered in
``commands.base.HANDLERS``; this module only defines the CLI surface.
"""

import argparse

from . import __version__


def build_parser():
    parser = argparse.ArgumentParser(
        prog="dstctl",
        description="Don't Starve Together 专用服务器管理工具",
        epilog="危险操作均需确认；所有命令可用 `dstctl <命令> --help` 查看参数。",
    )
    parser.add_argument(
        "--config",
        default=None,
        metavar="路径",
        help="配置文件路径（默认 $DSTCTL_CONFIG 或 ~/.config/dstctl/config.json）",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    parser.add_argument(
        "--version", action="store_true", help="显示版本号（{}）".format(__version__)
    )
    # Shell-completion callbacks: hidden from help, never combined with a command.
    parser.add_argument("--_complete-clusters", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_complete-worlds", metavar="CLUSTER", help=argparse.SUPPRESS)
    parser.add_argument("--_complete-trash", action="store_true", help=argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command", metavar="命令")

    # ---- TUI ----
    sub.add_parser("ui", help="启动终端交互界面（TUI）")

    # ---- 状态查看 ----
    sub.add_parser("list", help="列出所有 Cluster")
    sub.add_parser("running", help="列出正在运行的 Cluster")
    p = sub.add_parser("status", help="查看 Cluster 运行状态")
    p.add_argument("cluster", nargs="?", help="Cluster 名称（缺省显示全部）")

    # ---- 生命周期 ----
    p = sub.add_parser("start", help="启动 Cluster")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--check-update", action="store_true", help="启动前检查更新（不自动更新）")

    p = sub.add_parser("stop", help="停止 Cluster（默认不阻塞终端）")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--force", action="store_true", help="超时后强制关闭 tmux 窗口")
    p.add_argument("--immediate", action="store_true", help="立即停止（跳过通知玩家的宽限期）")
    p.add_argument("--wait", action="store_true", help="等待完全停止后再返回")

    p = sub.add_parser("restart", help="重启 Cluster")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--force", action="store_true", help="停止超时后强制关闭 tmux 窗口")
    p.add_argument("--check-update", action="store_true", help="重启前检查更新（不自动更新）")

    # ---- 会话 ----
    p = sub.add_parser("attach", help="进入 Cluster 的 tmux 会话")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("shard", nargs="?", help="世界层名称（缺省自动选择 Master）")

    p = sub.add_parser("console", help="进入或操作指定世界层控制台")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("shard", help="世界层名称")
    p.add_argument("--cmd", metavar="文本", help="向控制台发送命令后退出（不进入会话）")

    p = sub.add_parser("logs", help="查看日志（缺省为工具日志；指定 Cluster/世界层查看该世界层的游戏日志）")
    p.add_argument("cluster", nargs="?", help="Cluster 名称（缺省显示工具日志 dstctl.log）")
    p.add_argument("shard", nargs="?", help="世界层名称")
    p.add_argument("-n", "--lines", type=int, default=100, help="显示行数（默认 100）")
    p.add_argument("-f", "--follow", action="store_true", help="实时跟踪日志")
    p.add_argument("--grep", metavar="文本", help="只显示包含该文本的日志行")

    p = sub.add_parser("save", help="立即保存所有世界层（c_save）")
    p.add_argument("cluster", help="Cluster 名称")

    p = sub.add_parser("rollback", help="回滚服务器存档（c_rollback，经 Master 执行）")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("days", nargs="?", type=int, default=1,
                   help="回滚天数（默认 1；0 = 最近保存点）")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    # ---- 世界层 ----
    p = sub.add_parser("worlds", help="列出 Cluster 内的世界层")
    p.add_argument("cluster", help="Cluster 名称")

    p = sub.add_parser("world-settings", help="查看世界层设置")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("world", help="世界层名称")
    p.add_argument("--category", metavar="分类", help="只显示指定分类")
    p.add_argument("--known-only", action="store_true", help="只显示定义库中的已知设置")

    p = sub.add_parser("world-set", help="修改世界层设置")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("world", help="世界层名称")
    p.add_argument("key", help="设置键名")
    p.add_argument("value", nargs="?", help="新值（字符串/布尔/数字）")
    p.add_argument("--default", action="store_true", help="恢复为定义库中的默认值")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    p = sub.add_parser("world-history", help="查看/回滚世界配置历史")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("world", help="世界层名称")
    p.add_argument("--rollback", metavar="备份文件", help="回滚到指定配置备份")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    p = sub.add_parser("cluster-config", help="查看/修改服务器设置（cluster.ini，重启生效）")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--set", nargs=2, metavar=("KEY", "VALUE"), help="修改一项设置")

    for command, hint in (("whitelist", "白名单"), ("blocklist", "黑名单"), ("adminlist", "管理员名单")):
        p = sub.add_parser(command, help="管理{}".format(hint))
        p.add_argument("cluster", help="Cluster 名称")
        p.add_argument("--add", metavar="KU_ID", help="添加 Klei ID")
        p.add_argument("--remove", metavar="KU_ID", help="移除 Klei ID")

    p = sub.add_parser("cluster-token", help="查看/设置服务器令牌（cluster_token.txt，重启生效）")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--set", metavar="TOKEN", help="写入 Klei 服务器令牌")

    p = sub.add_parser("mod-settings", help="查看/修改模组设置（modoverrides.lua）")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("world", help="世界层名称")
    p.add_argument("--enable", metavar="MOD_ID", help="启用模组")
    p.add_argument("--disable", metavar="MOD_ID", help="禁用模组")
    p.add_argument("--set", nargs=3, metavar=("MOD_ID", "KEY", "VALUE"), help="修改模组参数")

    p = sub.add_parser("mod-download", help="把该 Cluster 启用的模组写入 dedicated_server_mods_setup.lua（启动时游戏下载/更新）")
    p.add_argument("cluster", help="Cluster 名称")

    # ---- 备份与恢复 ----
    p = sub.add_parser("backup", help="创建、列出、查看或删除 Cluster 备份")
    p.add_argument("cluster", nargs="?", help="Cluster 名称（缺省仅列出所有备份）")
    p.add_argument("--list", action="store_true", help="列出备份")
    p.add_argument("--allow-running", action="store_true", help="允许在运行时备份")
    p.add_argument("--info", metavar="文件", help="查看备份详情（清单）")
    p.add_argument("--verify", metavar="文件", help="校验备份完整性（SHA256 + 压缩包）")
    p.add_argument("--delete", metavar="文件", help="删除指定备份（需确认）")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    p = sub.add_parser("restore", help="从备份恢复 Cluster")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("--backup", metavar="文件", help="备份文件路径（缺省交互选择）")
    p.add_argument("--replace", action="store_true", help="允许覆盖同名现有 Cluster")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    # ---- Cluster 管理 ----
    cp = sub.add_parser("cluster", help="Cluster 管理（删除/回收站）")
    cluster_sub = cp.add_subparsers(dest="action", metavar="操作")

    p = cluster_sub.add_parser("delete", help="将 Cluster 移入回收站")
    p.add_argument("name", help="Cluster 名称")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    cluster_sub.add_parser("trash", help="查看回收站")

    p = cluster_sub.add_parser("restore", help="从回收站恢复 Cluster")
    p.add_argument("trash_id", help="回收站条目 ID")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    p = cluster_sub.add_parser("purge", help="永久删除回收站中的 Cluster")
    p.add_argument("trash_id", help="回收站条目 ID")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    # ---- 更新 ----
    sub.add_parser("update", help="执行 SteamCMD 服务器更新")
    sub.add_parser("check-update", help="检查服务器更新")

    p = sub.add_parser("upgrade", help="发现更新时：通知玩家 → 停止 → 更新 → 自动重启")
    p.add_argument("--grace", type=int, metavar="秒", help="通知后的宽限秒数（默认用配置值）")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认（会停服并重启）")

    p = sub.add_parser("announce", help="向运行中的世界层广播游戏内公告")
    p.add_argument("cluster", help="Cluster 名称")
    p.add_argument("text", help="公告内容")

    # ---- 运维 ----
    sub.add_parser("doctor", help="环境诊断")
    p = sub.add_parser("monitor", help="异常检测与告警查看")
    p.add_argument("--alerts", action="store_true", help="列出历史告警")
    p.add_argument("--clear", action="store_true", help="清空告警记录")

    # ---- 启动前钩子 ----
    hp = sub.add_parser("hook", help="启动前钩子：每个世界层窗口在启动服务器前先执行这些命令")
    hook_sub = hp.add_subparsers(dest="action", metavar="操作", required=True)
    hook_sub.add_parser("list", help="列出启动前钩子命令")
    p = hook_sub.add_parser("add", help="添加一条钩子命令")
    p.add_argument("hook_command", help="shell 命令（例：export https_proxy=http://127.0.0.1:7890）")
    p = hook_sub.add_parser("remove", help="按序号移除一条钩子命令")
    p.add_argument("index", type=int, help="序号（hook list 查看，从 1 开始）")

    # ---- 工具自身 ----
    cp = sub.add_parser("config", help="管理 dstctl 配置文件")
    config_sub = cp.add_subparsers(dest="action", metavar="操作")

    config_sub.add_parser("show", help="显示当前配置")

    p = config_sub.add_parser("init", help="生成默认配置")
    p.add_argument("--force", action="store_true", help="覆盖已有配置")

    config_sub.add_parser("migrate", help="迁移 1.x 配置到 2.0")

    p = config_sub.add_parser("set-storage-root", help="迁移存档到新位置（世界数据/名单/令牌全部跟随）")
    p.add_argument("path", help="新的集群根目录（整个 ~/klei/clusters 迁移过去，配置+存档一体）")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")

    p = sub.add_parser("init", help="生成默认配置（config init 的别名）")
    p.add_argument("--force", action="store_true", help="覆盖已有配置")

    p = sub.add_parser("uninstall", help="卸载 dstctl（保留服务器数据）")
    p.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")
    p.add_argument("--purge-config", action="store_true", help="同时删除 dstctl 配置")
    p.add_argument("--purge-logs", action="store_true", help="同时删除 dstctl 状态与日志")
    p.add_argument("--skip-session-check", action="store_true", help="跳过运行中会话检查")

    return parser
