# Changelog

## 2.0.0 (2026-12-24)

首个正式版本：全新模块化代码库，保持与 1.x 及 2.0 预发布版的磁盘数据兼容。

### Cluster 管理

- 多 Cluster 自动发现与管理（不限制数量与名称）
- 7 态状态机：STOPPED / STARTING / RUNNING / STOPPING / DEGRADED / CRASHED / UNKNOWN，
  暂态通过原子操作标记跨进程可见
- 真实状态检测：tmux 窗口 + `/proc` 进程双重验证，死窗口不会误报为运行中；
  全 `/proc` 扫描发现 dstctl 之外的服务器进程
- 启动/停止/重启/attach/控制台/日志；启动自动等待所有世界层 RUNNING
- **非阻塞停止**：`stop` 发指令即返回，分离后台进程完成「公告 → 宽限期 →
  Ctrl-C → 收尾」（干净停止正确落为 STOPPED；TUI `x` 同样真正等待宽限期）；
  `--wait` 等待完成、`--immediate`/TUI `X` 跳过宽限期立即 Ctrl-C
- 重复启动保护：运行中的世界层拒绝再次启动

### 世界层与世界设置

- 世界层动态发现（server.ini / leveldataoverride.lua / modoverrides.lua 任一标记），
  不写死 Master/Caves，支持模组新增任意世界层
- 安全 Lua 解析器：绝不执行 Lua，仅接受 `return { ... }` 字面量表；
  修改只替换目标值源码范围（span），注释/格式/CRLF/未知字段逐字节保留
- **设置定义库**：236 条内置定义直接提取自游戏本体
  （`map/customize.lua` + 官方简体中文翻译），名称/分类/可选值与游戏
  自定义世界界面一致；支持用户与模组 JSON 覆盖
- 生效范围标注：「世界生成」参数修改时强制提醒不会改变已生成地图
- 配置修改自动备份（`backup_root/config/`），`world-history` 查看与回滚

### 服务器设置 / 名单 / 模组

- `cluster-config`：cluster.ini 行保留式编辑（人数/模式/密码/白名单保留位等
  22 个键，官方中文名，重启生效），自动 `.bak` 备份
- `whitelist` / `blocklist` / `adminlist`：存档目录名单增删查（服务器实时读取）
- `mod-settings`（**当前版本暂未开放**：CLI 与 TUI 入口显示提示、代码保留）：modoverrides.lua 启用/禁用/参数编辑，从 modinfo.lua 读取
  模组名与参数定义（真实格式：裸赋值、函数代码、双语条件表达式
  `name = isCh and "中文" or "English"` 均能提取；**绝不执行** modinfo
  里的任何代码，只扫描字面量）；未下载模组明确标注；
  **程序生成格式的 modinfo（configuration_options 是函数调用）解析不出
  参数时，用游戏落盘在 modoverrides.lua 里的 configuration_options
  快照合成参数定义**——已下载的模组永远可配置；
  **对齐游戏原版：启用模组只需填 workshop ID**（数字 ID 自动补
  workshop- 前缀，与原版 TryLoadMod 行为一致；TUI 模组设置按 `a`
  输入 ID 启用新模组）
- **模组下载/更新（游戏服务器版）**：启动/重启 Cluster 前读取该 Cluster
  各世界层 modoverrides.lua 启用的 Workshop 模组，覆盖共享的
  `<install_dir>/mods/dedicated_server_mods_setup.lua`（`ServerModSetup("<id>")`
  行，按数字升序）；游戏服务器启动时据此自动下载/更新模组（落到
  `ugc_mods/<cluster>/<shard>/content/322330/`，modinfo/配置读取同样
  识别 ugc_mods）；`mods.auto_download` 可关闭自动写入；
  `dstctl mod-download <Cluster>` / TUI 详情页 `D` 手动写入当前 Cluster 的清单；
  读取/写入失败只告警不阻断启动

### 备份与安全

- 完整备份：tar.gz + SHA256 sidecar + 内置 manifest（时间/大小/文件清单）；
  旧版秒级备份名兼容；`--info` / `--verify` / `--delete` 管理
- 完整恢复：校验 → 内容预览 → 自动备份当前 → 原子提交 → 验证 → 失败自动回滚；
  解压全程防路径穿越/符号链接越界/硬链接/特殊文件
- 安全回收站：同文件系统原子移入；恢复拒绝覆盖同名目录；
  永久删除需输入完整 ID 并检查嵌套挂载点；manifest v2（记录原始路径，兼容 v1）

### 更新与运维

- SteamCMD 更新 + 全局更新锁（运行中的世界层拒绝更新）
- `upgrade` 一条龙升级：游戏内通知玩家 → 优雅停止 → 更新 → 自动重启
- 运行中定时版本检查（CLI 预检 + TUI 刷新，按 check_interval_hours 节流、
  跨进程持久化），发现新版本只提示不自动更新
- 更新输出流式透传（进度弹窗/回调），SteamCMD 全程不碰终端；
  读取循环带墙钟超时，输出静默卡死也会被上限终止
- `save` 一键保存所有世界层、`rollback` 回滚存档（Master 执行、确认保护）、
  `logs --grep` 错误检索、`announce` 游戏内广播公告
- `doctor` 环境诊断（Python/tmux/SteamCMD/二进制/动态库/磁盘/数据目录/Cluster 结构）
- `monitor` 异常检测：跨进程持久化快照，崩溃/会话丢失/窗口缺失/外部进程告警；
  CLI 预检 + TUI 轮询 + cron 友好命令；默认不自动重启
- 1.x 配置自动迁移（`config migrate`，迁移前备份）
- `config init` 交互式询问关键路径（非交互环境用默认值）
- **存档位置迁移**：`config set-storage-root <路径>` 把整个集群根目录
  （配置 + 世界存档 + 名单 + 令牌 + 回收站）搬到新位置——专用服务器的
  配置与存档在同一目录，游戏机制上不可分离；拒绝覆盖、要求停服、
  配置原子更新并留 `.bak`
- **集群目录一体化启动**：按 Klei 官方文档的目录模型
  （`<persistent_storage_root>/<conf_dir>/<cluster>/<shard>/`，storage
  根是绝对路径、conf_dir 是目录名不含 `/`），启动参数拆为集群根的
  父级 + 目录名，配置编辑、名单、令牌全部真正生效
- **启动前钩子**：`hooks.before_start` 的 shell 命令在每个世界层窗口
  exec 服务器二进制之前逐条执行（环境变量随 exec 继承，如代理设置）；
  `dstctl hook add/list/remove` 管理，写入配置前自动备份；
  空白条目自动过滤；TUI 主界面按 `H` 打开钩子界面（a 添加、d 移除）
- 世界层日志**不再捕获**：tmux 屏幕输出不落盘，世界层日志直接读
  存档里游戏自己写的 server_log.txt（完整历史，不会无限增长）；
  **`dstctl logs` 缺省显示工具日志 dstctl.log**（钩子执行、SteamCMD
  输出、动作记录），指定 Cluster/世界层才看游戏日志（-f/--grep 通用）；
  启动前钩子的**命令行与执行输出**都记入 dstctl.log（追加重定向、
  不经过子 shell，export 类环境变量语义不变）；
  SteamCMD 更新的**输出流旁路进 dstctl.log**（DEBUG 级，
  5MB×5 轮转兜底）
- **模组下载与模组设置解耦**：模组设置暂未开放（CLI/TUI 入口显示
  提示），模组下载/更新保留——CLI `mod-download`、启动/重启时自动写入
  `dedicated_server_mods_setup.lua`、TUI 详情页（存档界面）`D` 写入模组清单
- **工具日志入口**：主界面 `g` 打开工具日志视图（dstctl.log：
  钩子执行、SteamCMD 输出、动作记录），详情页 `g` 仍是世界层
  游戏日志；与 CLI `dstctl logs` 的缺省行为一致
- **钩子卡死保护**：停止流程发现窗口进程不是服务器（shell 还卡在
  启动前钩子上）时直接关窗，不再傻等超时；启动超时且窗口进程
  不是服务器时，报错点名「可能卡在启动前钩子」
- **停止信号改为 Ctrl-C（SIGINT）**：实测游戏对 SIGINT 走与
  c_shutdown() 相同的存档+优雅退出流程；tty 驱动即时处理信号
  （ISIG），输入队列里的转义垃圾污染不了它，也不依赖游戏控制台
  就绪；未退出的按 15 秒间隔补发最多 2 次，公告（c_announce）保留
- **x / X 等待语义修正**：非阻塞的普通停止（x）把「公告 → 宽限期 →
  Ctrl-C」全部交给分离收尾进程（`stop --wait`），玩家真正获得
  `shutdown_grace_seconds` 宽限期；立即停止（X）不发公告、跳过宽限期、
  立即 Ctrl-C，超时强制关窗
- 三种 shell 补全（bash/zsh/fish，动态值经隐藏标志回调）

### TUI

- 纯 curses 彩色界面：状态徽标/面板/对话框/忙碌指示；vim 风格键位
- 屏幕：主界面、Cluster 详情、世界设置编辑器（分类/搜索/恢复默认/修改预览）、
  服务器设置、权限名单、模组设置、备份管理、回收站、日志跟随
- 后台线程刷新（3 秒快照 + 250ms 按键超时），输入永不阻塞；
  底栏只显示少数必要操作，`?` 打开当前页面的完整键位（按页定制）
- **自适应布局**：终端缩放实时切换紧凑/完整档位（窄屏自动收紧列宽、
  隐藏次要信息），CJK 按显示列宽裁剪不换行溢出
- **更新/升级实时进度弹窗**：SteamCMD 输出流式显示（下载百分比
  原地刷新、宽限期倒计时），弹窗可随时关闭、任务后台继续；升级前的
  版本检查同样在后台线程完成，网络请求不冻结界面；后台操作未完成时
  拒绝退出；模组设置页按 `d` 写入模组清单（启动时自动写入）；
  每个页面的 `?` 完整键位与实现逐页核对
- 危险操作全部有确认对话框（停止/立即停止/删除/永久删除/恢复等）
- keypad 模式开启：方向键/F 键正常解码，Esc 不向下一屏泄漏残留按键；
  令牌与密码输入回显 `*`；文本输入框 Esc 真正取消（`get_wch` 行编辑，
  支持退格与中文输入；旧 `getstr` 会把 ESC 当字面字符）；
  备份详情用信息对话框（按任意键关闭），不再误用 y/N 确认框
- **键位去重**：主界面专注集群生命周期（s/x/X/r/b/u/U/d 移入回收站）+ 全局工具
  （g/t/B/H/m），详情界面专注世界层内部管理（e/w/m/a/v/R/D/g/c）——
  两页不再有重复操作；F 键别名移除（保留纯 vim 键位）
- **备份管理对齐 CLI**：备份界面补齐 `backup --info`（i 查看详情：
  清单/校验/大小）与 `backup --delete`（d 删除，需输入完整文件名，
  只允许删除备份目录内的文件）；**详情页 `a` 发送游戏内公告**（对齐
  CLI `announce`，公告内容弹窗输入，广播给所有运行中世界层）

### 其他

- 零第三方依赖（Python 3.9+ 标准库 + tmux）
- 安装脚本 `install.sh`（用户级安装，补全自动配置）、`dstctl uninstall`
  （保留全部服务器数据）
- 348 个 unittest：真实文件测试、真实 tmux + 编译假服务器的端到端生命周期、
  恶意 tar 归档负例、CJK 渲染边界、补全回调回归、真实格式 modinfo
  （裸赋值/函数混排/双语表达式/恶意代码不执行）、掩码输入按键状态机、
  模组清单（按 Cluster 读写/覆盖 dedicated_server_mods_setup.lua）、存档位置迁移
  （两遍预检/配置先于移动/目标冲突不动任何数据）

## 2.0.0-alpha.4 及更早

预发布版本记录（已并入 2.0.0）。
