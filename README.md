# dstctl — Don't Starve Together 服务器管理工具

dstctl 2.0 是一个面向 Linux 的 DST（饥荒联机版）专用服务器管理工具：
多 Cluster 管理、世界层动态发现、世界配置可视化编辑、备份恢复、安全回收站、
tmux 进程管理，全部通过统一的 CLI 与 TUI 操作。

> 📖 **完整操作手册（以 TUI 界面为主）：[docs/USER_GUIDE.md](docs/USER_GUIDE.md)**
> —— 安装配置、全部界面与按键详解、典型操作流程、安全约定、CLI 速查与 FAQ。

**核心原则：让用户安全、方便地管理已经存在的 DST 服务器和世界，
而不是替代 DST 游戏本身的世界创建和运行机制。** dstctl 不会自动创建世界、
不会重置地图、不会擅自结束游戏进程。

## 特性

- **多 Cluster 管理**：一台机器管理任意数量的 Cluster（不限制名称与数量）
- **世界层动态发现**：不写死 Master/Caves，模组新增的任意世界层都能识别
- **真实状态检测**：结合 tmux 窗口与 `/proc` 实际进程判断，死窗口不会被误报为运行中
- **世界设置编辑**：安全的 Lua 解析器（绝不执行 Lua），修改只替换目标值的字节范围，
  注释、格式、未知模组参数逐字节保留；修改前自动备份、可回滚
- **设置定义库**：236 个内置定义直接提取自游戏本体
  （`map/customize.lua` + 官方简体中文翻译），名称、分类、可选值与游戏内
  自定义世界界面完全一致；支持用户与模组 JSON 定义覆盖；
  按游戏自身的两个选项卡区分「世界生成」（仅生成时生效）与「世界设置」（生效范围未知）
- **完整备份**：tar.gz + SHA256 + 内置清单（manifest），旧版秒级备份名兼容；
  恢复全程防路径穿越/符号链接越界，失败自动回滚
- **安全回收站**：删除 = 同文件系统原子移入回收站；恢复不覆盖同名目录；
  永久删除需输入完整 ID 并检查嵌套挂载点
- **服务器设置**：cluster.ini 行保留式编辑（人数/模式/密码/白名单保留位等，
  官方中文名，重启生效），自动 `.bak` 备份
- **权限名单**：白名单/黑名单/管理员名单增删查（存档目录 txt，服务器实时读取）
- **模组设置（暂未开放）**：modoverrides.lua 启用/禁用/参数编辑（基于同一安全 Lua 解析器），
  从 modinfo.lua 读取模组名与参数定义；未下载的模组明确标注；
  与游戏原版一致：**在存档里启用模组只需填 workshop ID**
  （TUI 按 `a` 输入 ID、前缀可省略，CLI `mod-settings --enable <ID>` 同样）
- **启动前钩子**：`hooks.before_start` 配置的 shell 命令会在每个世界层窗口
  exec 服务器二进制之前逐条执行（如设置代理环境变量，随 exec 继承）；
  `dstctl hook add/list/remove` 管理，写入配置前自动备份；
  命令行与执行输出都记入 dstctl.log；
  **钩子命令不要挂起**（curl 类请自带超时）——卡住的钩子会被停止
  流程直接关窗，启动会在超时错误里点名钩子；代理类钩子注意游戏
  关闭阶段也会用网络，坏代理可能让进程退出挂起（需 `stop --force`）
- **模组下载/更新**：启动/重启 Cluster 前读取各世界层 modoverrides.lua
  里启用的 Workshop 模组，覆盖 `<install_dir>/mods/dedicated_server_mods_setup.lua`
  （`ServerModSetup("<id>")` 列表）——游戏服务器启动时据此自动下载/更新
  模组（存入 `ugc_mods/<cluster>/<shard>/`）；`mods.auto_download` 可关闭
  自动写入；`dstctl mod-download <Cluster>` 或 TUI 详情页 `D` 可手动写入
  当前 Cluster 的清单；读取/写入失败只告警不阻断启动
- **存档位置迁移**：`dstctl config set-storage-root <路径>` 把整个集群
  根目录（配置 + 世界存档 + 名单 + 令牌 + 回收站）搬到新位置——专用服务器
  的配置与存档在同一目录，游戏机制上不可分离；拒绝覆盖、要求停服、
  配置原子更新并留 `.bak`
- **全局更新锁**：SteamCMD 更新与所有生命周期操作互斥，运行中的世界层拒绝更新
- **非阻塞停止**：CLI `stop` / TUI `x` 发指令即返回，分离的后台进程完成
  「公告 → 宽限期 → Ctrl-C → 收尾」（干净停止正确落为 STOPPED）；
  `--immediate` / TUI `X` 跳过公告与宽限期立即 Ctrl-C；`--wait` 阻塞等待
- **存档运维**：`save` 一键保存所有世界层、`rollback` 回滚存档（Master 执行、
  确认保护、0-15 天校验）；日志支持 `--grep` 错误检索
- **异常检测**：跨进程持久化状态快照，崩溃/会话丢失/外部进程都能被发现并提示；
  默认**不自动重启**（2.0 范围外）
- **TUI**：纯 curses 彩色界面（面板/状态徽标/对话框），后台刷新不阻塞输入，
  终端缩放时布局自适应（窄屏自动紧凑、宽屏完整信息）；
  更新/升级带实时进度弹窗（SteamCMD 输出流式显示，弹窗可关闭、任务后台继续）
- **零第三方依赖**：仅 Python 3.9+ 标准库 + tmux

## 安装

```bash
# 依赖：python3 >= 3.9、tmux、SteamCMD（可选，更新服务器时需要）
tar xzf dstctl-2.0.0.tar.gz
cd dstctl-2.0.0
./install.sh                # 安装到 ~/.local（--prefix 可改）
dstctl config init          # 交互式询问关键路径（回车用默认值），生成配置
dstctl doctor               # 验证环境
```

卸载（保留全部服务器数据）：

```bash
dstctl uninstall
# 或 ./uninstall.sh
```

## 快速开始

```bash
dstctl list                          # 列出 Cluster
dstctl status                        # 查看全部状态（含世界层与 PID）
dstctl start MyCluster               # 启动（自动等待所有世界层 RUNNING）
dstctl attach MyCluster              # 进入 tmux 会话（Ctrl-b d 离开）
dstctl logs                          # 工具日志（dstctl.log：钩子/SteamCMD/动作记录）
dstctl logs MyCluster Master          # 世界层日志（游戏写在存档里的 server_log.txt）
dstctl logs MyCluster Master -f       # 实时跟踪世界层日志
dstctl logs --grep 启动前钩子         # 工具日志过滤
dstctl save MyCluster                # 立即保存所有世界层（c_save）
dstctl rollback MyCluster 1          # 回滚 1 天存档（0 = 最近保存点）
dstctl stop MyCluster                # 优雅停止（不阻塞终端，status 查进度）
dstctl stop MyCluster --wait         # 等待完全停止
dstctl stop MyCluster --immediate    # 立即停止（跳过通知玩家的宽限期）

dstctl worlds MyCluster              # 世界层列表
dstctl world-settings MyCluster Master   # 查看世界设置
dstctl world-set MyCluster Master winter verylongseason   # 修改（自动备份）

dstctl cluster-config MyCluster                 # 服务器设置（人数/模式/密码等）
dstctl cluster-config MyCluster --set max_players 8   # 修改（重启生效）
dstctl whitelist MyCluster --add KU_xxxxxxxx    # 白名单（黑名单/adminlist 同理）
dstctl cluster-token MyCluster --set pds-g^...   # 服务器令牌（公开列表必需，重启生效）
dstctl mod-settings MyCluster Master            # 模组设置（modoverrides.lua）
dstctl mod-settings MyCluster Master --disable workshop-123
dstctl mod-settings MyCluster Master --set workshop-123 key value
dstctl mod-download MyCluster                   # 写入模组清单 dedicated_server_mods_setup.lua（启动时游戏下载/更新）

dstctl backup MyCluster              # 完整备份
dstctl backup --list                 # 备份列表
dstctl restore MyCluster --backup MyCluster-20261224-120000-123456.tar.gz --replace

dstctl cluster delete MyCluster      # 移入回收站（需输入名称确认）
dstctl cluster trash                 # 查看回收站
dstctl cluster restore <回收站ID>     # 恢复
dstctl cluster purge <回收站ID>       # 永久删除（需输入完整 ID）

dstctl check-update                  # 检查服务器更新
dstctl update                        # SteamCMD 更新（运行中的世界层会被拒绝）
dstctl upgrade                      # 一条龙：通知玩家→停服→更新→自动重启
dstctl announce MyCluster 十分钟后重启   # 向运行中的世界层广播公告

dstctl config set-storage-root /data/dst/clusters  # 迁移整个集群根目录（配置+存档一体）

dstctl hook add 'export https_proxy=http://127.0.0.1:7890'   # 启动前钩子（如代理）
dstctl hook list                                             # 查看钩子（每个世界层窗口启动前执行）

dstctl ui                            # 启动 TUI
```

### TUI 快捷键（vim 风格）

| 按键 | 功能 |
|---|---|
| j / k（或 ↑ / ↓） | 移动选择 |
| h / l（或 ← / →） | 切换分类（设置界面） |
| Enter | 确认 / 进入 |
| Esc | 返回 |
| s | 启动 Cluster（写入模组清单，进度弹窗） |
| x | 停止 Cluster（先通知玩家，后台收尾） |
| X | 立即停止 Cluster（跳过宽限期，超时强制关窗） |
| r | 重启 Cluster |
| b | 备份 Cluster |
| u | 更新服务器（SteamCMD，运行中的世界层自动拒绝；实时进度弹窗） |
| U | 升级：检查 → 通知玩家 → 停服 → 更新 → 自动重启（全程进度弹窗，检查也在后台） |
| a | 发送游戏内公告（详情界面，运行中的世界层会收到） |
| v | 立即保存所有世界层（详情界面，c_save） |
| R | 回滚存档（详情界面，选择天数 + 确认） |
| D | 写入模组清单（详情界面，dedicated_server_mods_setup.lua；启动时游戏下载/更新） |
| g | 工具日志（主界面，dstctl.log）；世界层日志（详情界面，用选中的世界层） |
| c | 进入世界层控制台（详情界面） |
| t | 回收站 |
| B | 备份管理（Enter 恢复、b 创建、v 校验、i 详情、d 删除） |
| H | 启动前钩子（启动服务器前执行的命令，j/k 选择、a 添加、d 移除） |
| e | 服务器设置（详情界面：cluster.ini，重启生效） |
| w | 权限名单（详情界面：白/黑/管理员名单 + 服务器令牌） |
| m | 模组设置（详情界面，暂未开放）；主界面为清除告警提示 |
| d | 设置界面：恢复默认值；主界面：移入回收站；模组设置界面：写模组清单 |
| / | 搜索设置（设置界面） |
| ? | 查看当前页面的完整操作 |
| q | 返回（主界面为退出） |

职责划分：**主界面 = 集群生命周期（s/x/X/r/b/u/U/d）+ 全局工具（g/t/B/H/m）；
详情界面 = 世界层内部管理（e/w/m/a/v/R/D/g/c）**，操作不重复。
底部只显示少数必要操作；按 `?` 查看**当前页面**的完整键位。

更新/升级弹窗中的实时进度来自 SteamCMD 实际输出（下载百分比等原地刷新）；
按 `q`/Esc 关闭弹窗后任务继续在后台运行，顶部保留进行中进度条。
后台操作未完成时主界面拒绝退出（避免锁文件与 SteamCMD 子进程被遗留）。
令牌与服务器密码输入回显为 `*`，不支持方向键编辑。

## 配置

配置文件：`$DSTCTL_CONFIG` 或 `~/.config/dstctl/config.json`（schema v2）。
1.x 扁平配置自动迁移（`dstctl config migrate` 落盘并备份原文件）。

```json
{
  "schema_version": 2,
  "server": {
    "steamcmd": "~/.local/opt/steamcmd/steamcmd.sh",
    "install_dir": "~/.local/opt/dstserver",
    "architecture": "x64"
  },
  "storage": {
    "conf_dir": null                   // 集群目录的父级（null = paths.cluster_root；
  },                                   //   专用服务器配置与存档一体，改位置请用
                                       //   dstctl config set-storage-root 迁移）
  "paths": {
    "cluster_root": "~/klei/clusters",
    "backup_root": "~/klei/backups",
    "state_root": "~/.local/state/dstctl",
    "log_root": "~/.local/state/dstctl/logs"
  },
  "runtime": {
    "backend": "tmux",
    "tmux_socket": "dstctl",
    "shutdown_grace_seconds": 60,
    "shutdown_timeout_seconds": 300,
    "startup_timeout_seconds": 8
  },
  "update": {"policy": "manual", "request_timeout_seconds": 15},
  "mods": {"auto_download": true},      // 启动前写 dedicated_server_mods_setup.lua
  "hooks": {"before_start": []},        // 启动前钩子（每世界层窗口 exec 前执行）
  "backup": {"retention": 10, "verify_checksum": true},
  "restore": {"auto_backup_current": true},
  "monitor": {"enabled": true, "notify": true, "auto_restart": false},
  "clusters": {}
}
```

默认策略：手动更新、异常通知开启、自动备份/自动重启关闭、删除保护开启。

**运行中的定时版本检查**：CLI 每次调用前与 TUI 刷新时按 `update.check_interval_hours`
（默认 4 小时，0 = 关闭）节流检查服务器版本，发现新版本只提示不自动更新；
上次检查时间持久化在状态目录，跨进程共享。

## 安全模型

- **绝不执行 Lua**：世界配置解析器只接受 `return { ... }` 字面量表，任何代码
  （函数调用、变量、运算）都会报错并保持文件只读
- **修改保格式**：设置修改只替换目标值的源码字节范围（span），注释、空白、
  CRLF、未知字段、模组配置逐字节保留；写盘前重新解析验证，失败原文件不动
- **配置修改强制停服**：运行中的 Cluster 拒绝修改配置（避免"改了没生效"的困惑）
- **删除/恢复前检查真实进程**：全 `/proc` 扫描，即使服务器不是 dstctl 启动的，
  有进程就拒绝危险操作；dstctl 从不 kill 游戏进程
- **恢复防穿越**：备份恢复先全量预检（成员名/类型/符号链接/重复路径），
  两遍解压（先真实文件后符号链接），提交用原子 rename，验证失败自动回滚
- **路径校验**：Cluster、世界层、配置文件三层拒绝符号链接；所有文件操作限制在管理目录内
- **删除保护**：移入回收站需输入 Cluster 名称；永久删除需输入完整回收站 ID
- **仅生成时生效的参数明确提醒**：修改不会改变已生成的地图，dstctl 不会自动重置世界

## 目录布局（运行时）

专用服务器把配置与存档放在同一个集群目录（游戏机制如此，二者不可分）。
按 Klei 官方文档的目录模型，游戏把路径拼成
`<persistent_storage_root>/<conf_dir>/<cluster>/<shard>/`：
storage 根是绝对路径，conf_dir 是目录名（不含 `/`）。dstctl 启动时
把集群根目录拆成这两个参数（`storage` 配置段留空时自动取集群根的
父级 + 目录名），名单/令牌也写进集群目录，与游戏读取位置完全一致。

```text
~/klei/clusters/                     # Cluster 根目录（cluster_root）
├── MyCluster/                       # 集群目录 = 配置 + 存档 + 名单 + 令牌
│   ├── cluster.ini                  # 服务器设置（人数/模式/密码等）
│   ├── cluster_token.txt            # 服务器令牌（启动时读）
│   ├── whitelist.txt / blocklist.txt / adminlist.txt   # 权限名单（实时读）
│   └── {Master,Caves,...}/          # 世界层（动态发现）
│       ├── server.ini               # 世界层网络/分片配置
│       ├── leveldataoverride.lua    # 世界设置
│       ├── modoverrides.lua         # 模组设置
│       └── save/  server_log.txt…   # 会话数据（游戏写入）
└── .dstctl-trash/                   # 回收站（<名>--<时间>-<id>/）

~/klei/backups/                      # 备份根目录
├── MyCluster-20261224-120000-123456.tar.gz
├── ...（.sha256 校验 sidecar）
└── config/<Cluster>/<世界层>/        # 配置修改历史（独立于完整备份）

~/.local/state/dstctl/               # 状态
├── logs/dstctl.log                 # 工具日志（5MB×5 轮转；钩子执行记录在这里）
├── （世界层日志不单独存放：dstctl logs 直接读存档里的
│     <集群>/<世界层>/server_log.txt——游戏自己写的完整历史）
├── locks/                           # flock 锁文件
└── monitor.json / alerts.json       # 异常检测状态与告警
```

## 开发与测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t .
```

定义库随游戏更新刷新：

```bash
unzip -o databundles/scripts.zip \
    scripts/map/customize.lua scripts/languages/chinese_s.po \
    scripts/map/startlocations.lua "scripts/map/tasksets/*" -d /tmp/dst
python3 tools/extract_definitions.py \
    --customize /tmp/dst/scripts/map/customize.lua \
    --po /tmp/dst/scripts/languages/chinese_s.po \
    --startlocations /tmp/dst/scripts/map/startlocations.lua \
    --tasksets /tmp/dst/scripts/map/tasksets/*.lua \
    --out src/dstctl/definitions/vanilla/settings.json
```

测试全部使用真实文件（临时目录构造的真实 Cluster），包含真实 tmux +
编译假服务器二进制的端到端生命周期测试（无 tmux/gcc 时自动跳过），
以及恶意 tar 归档的路径穿越/符号链接越界负例。

## 1.x → 2.0 迁移

```bash
dstctl config migrate    # 自动备份为 config.json.v1-<时间戳>.bak
dstctl doctor            # 验证
```

存档、Cluster 目录、备份文件布局完全兼容，无需任何手动调整。
