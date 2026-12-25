# fish completion for dstctl
complete -c dstctl -f

complete -c dstctl -n '__fish_use_subcommand' -a ui -d '启动终端交互界面（TUI）'
complete -c dstctl -n '__fish_use_subcommand' -a list -d '列出所有 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a running -d '列出正在运行的 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a status -d '查看 Cluster 运行状态'
complete -c dstctl -n '__fish_use_subcommand' -a start -d '启动 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a stop -d '停止 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a restart -d '重启 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a attach -d '进入 Cluster 的 tmux 会话'
complete -c dstctl -n '__fish_use_subcommand' -a console -d '进入或操作指定世界层控制台'
complete -c dstctl -n '__fish_use_subcommand' -a logs -d '查看日志（缺省为工具日志；指定 Cluster/世界层看游戏日志）'
complete -c dstctl -n '__fish_use_subcommand' -a worlds -d '列出 Cluster 内的世界层'
complete -c dstctl -n '__fish_use_subcommand' -a world-settings -d '查看世界层设置'
complete -c dstctl -n '__fish_use_subcommand' -a world-set -d '修改世界层设置'
complete -c dstctl -n '__fish_use_subcommand' -a world-history -d '查看/回滚世界配置历史'
complete -c dstctl -n '__fish_use_subcommand' -a backup -d '创建、列出、查看或删除备份'
complete -c dstctl -n '__fish_use_subcommand' -a restore -d '从备份恢复 Cluster'
complete -c dstctl -n '__fish_use_subcommand' -a update -d '执行 SteamCMD 服务器更新'
complete -c dstctl -n '__fish_use_subcommand' -a check-update -d '检查服务器更新'
complete -c dstctl -n '__fish_use_subcommand' -a doctor -d '环境诊断'
complete -c dstctl -n '__fish_use_subcommand' -a monitor -d '异常检测与告警查看'
complete -c dstctl -n '__fish_use_subcommand' -a config -d '管理配置文件'
complete -c dstctl -n '__fish_use_subcommand' -a uninstall -d '卸载 dstctl'
complete -c dstctl -n '__fish_use_subcommand' -a init -d '生成默认配置'
complete -c dstctl -n '__fish_use_subcommand' -a cluster-config -d '查看/修改服务器设置（重启生效）'
complete -c dstctl -n '__fish_use_subcommand' -a whitelist -d '管理白名单'
complete -c dstctl -n '__fish_use_subcommand' -a blocklist -d '管理黑名单'
complete -c dstctl -n '__fish_use_subcommand' -a adminlist -d '管理管理员名单'
complete -c dstctl -n '__fish_use_subcommand' -a mod-settings -d '查看/修改模组设置'
complete -c dstctl -n '__fish_use_subcommand' -a mod-download -d '写入模组清单 dedicated_server_mods_setup.lua（启动时游戏下载/更新）'
complete -c dstctl -n '__fish_use_subcommand' -a cluster-token -d '查看/设置服务器令牌'
complete -c dstctl -n '__fish_use_subcommand' -a upgrade -d '通知玩家→停服→更新→自动重启'
complete -c dstctl -n '__fish_use_subcommand' -a announce -d '向世界层广播游戏内公告'
complete -c dstctl -n '__fish_use_subcommand' -a save -d '立即保存所有世界层（c_save）'
complete -c dstctl -n '__fish_use_subcommand' -a rollback -d '回滚服务器存档（c_rollback）'
complete -c dstctl -n '__fish_use_subcommand' -a hook -d '启动前钩子（每世界层窗口 exec 前执行）'

# hook subcommands
complete -c dstctl -n '__fish_seen_subcommand_from hook; and not __fish_seen_subcommand_from list add remove' \
    -a list -d '列出启动前钩子命令'
complete -c dstctl -n '__fish_seen_subcommand_from hook; and not __fish_seen_subcommand_from list add remove' \
    -a add -d '添加一条钩子命令'
complete -c dstctl -n '__fish_seen_subcommand_from hook; and not __fish_seen_subcommand_from list add remove' \
    -a remove -d '按序号移除一条钩子命令'

# Cluster names for commands taking a cluster argument
complete -c dstctl -n '__fish_seen_subcommand_from start stop restart attach status worlds backup restore cluster-config whitelist blocklist adminlist mod-download cluster-token save rollback' \
    -a '(dstctl --_complete-clusters 2>/dev/null)'

# World layer names
complete -c dstctl -n '__fish_seen_subcommand_from logs world-settings world-set world-history mod-settings console' \
    -a '(dstctl --_complete-worlds (commandline -opc)[2] 2>/dev/null)'

# cluster subcommands
complete -c dstctl -n '__fish_seen_subcommand_from cluster; and not __fish_seen_subcommand_from delete trash restore purge' \
    -a delete -d '将 Cluster 移入回收站'
complete -c dstctl -n '__fish_seen_subcommand_from cluster; and not __fish_seen_subcommand_from delete trash restore purge' \
    -a trash -d '查看回收站'
complete -c dstctl -n '__fish_seen_subcommand_from cluster; and not __fish_seen_subcommand_from delete trash restore purge' \
    -a restore -d '从回收站恢复 Cluster'
complete -c dstctl -n '__fish_seen_subcommand_from cluster; and not __fish_seen_subcommand_from delete trash restore purge' \
    -a purge -d '永久删除回收站中的 Cluster'
complete -c dstctl -n '__fish_seen_subcommand_from cluster delete' \
    -a '(dstctl --_complete-clusters 2>/dev/null)'
complete -c dstctl -n '__fish_seen_subcommand_from cluster restore purge' \
    -a '(dstctl --_complete-trash 2>/dev/null)'

# global options
complete -c dstctl -l config -r -d '配置文件路径'
complete -c dstctl -s v -l verbose -d '输出调试日志'
complete -c dstctl -l version -d '显示版本号'
complete -c dstctl -s h -l help -d '显示帮助'
