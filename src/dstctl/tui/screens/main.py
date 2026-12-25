"""Main screen: cluster list with status badges (FR-032)."""

import curses

from ..widgets import display_width, exact_dialog, safe_add
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header

MAIN_HELP = "j/k 选择  Enter 详情  s 启动  x 停止  X 立即停止  ? 更多操作  q 退出"


class MainScreen(Screen):
    title = "Cluster 列表"
    help_keys = [
        ("j / k", "移动选择（↑↓ 亦可）"),
        ("Enter", "进入选中 Cluster 的详情"),
        ("s", "启动（写入模组清单，进度弹窗）"),
        ("x", "停止（先通知玩家，后台收尾）"),
        ("X", "立即停止（跳过宽限期，超时强制关窗）"),
        ("r", "重启"),
        ("b", "备份"),
        ("d", "移入回收站（需输入 Cluster 名称确认）"),
        ("g", "工具日志（dstctl.log：钩子/SteamCMD/动作记录）"),
        ("u", "更新服务器（运行中自动拒绝；实时进度弹窗）"),
        ("U", "升级：检查→通知→停服→更新→重启（全程进度弹窗）"),
        ("t", "回收站"),
        ("B", "备份管理"),
        ("H", "启动前钩子（启动服务器前执行的命令）"),
        ("m", "清除告警提示"),
        ("q", "退出"),
    ]

    def __init__(self, app):
        super().__init__(app)
        self.selected = 0
        self.offset = 0

    def _clusters(self):
        return self.app.statuses()

    def draw(self, stdscr):
        theme = self.app.theme
        statuses = self._clusters()
        header(self.app, stdscr, subtitle="饥荒联机版服务器管理")
        content = content_window(stdscr, theme, self.title)
        height, width = content.getmaxyx()

        if self.selected >= max(1, len(statuses)):
            self.selected = max(0, len(statuses) - 1)
        # two rows per cluster; the page follows the selection
        page_size = max(1, (height - 3) // 2)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not self.app.is_loaded():
            safe_add(content, 1, 2, "正在加载 Cluster 状态…", theme.attr(theme.PLAIN))
        elif not statuses:
            safe_add(content, 1, 2, "（未发现任何 Cluster，请检查配置 paths.cluster_root）",
                     theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(statuses))):
            if slot >= page_size:
                break
            status = statuses[index]
            row = 1 + slot * 2
            mark = "▸" if index == self.selected else " "
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            state_attr = attr if index == self.selected else theme.state_attr(status.state)
            prefix = "{}{:<20} ".format(mark, status.name)
            state_text = "{:<10}".format(theme.state_text(status.state))
            tail = " {} 个世界层".format(len(status.shards))
            x = 2
            safe_add(content, row, x, prefix, attr)
            x += display_width(prefix)
            safe_add(content, row, x, state_text, state_attr)
            x += display_width(state_text)
            safe_add(content, row, x, tail, attr)
            if index == self.selected:
                detail = "  ".join(
                    "{}:{}".format(shard.name, shard.state) for shard in status.shards
                ) or "（无世界层）"
                safe_add(content, row + 1, 4, detail[: width - 6], theme.attr(theme.PLAIN))
        if len(statuses) > page_size:
            safe_add(content, height - 1, 2,
                     "▲▼ 更多 Cluster（{}/{}）".format(self.selected + 1, len(statuses))[: width - 4],
                     theme.attr(theme.PLAIN))

        alerts = self.app.alerts()
        if alerts:
            alert = alerts[0]
            target = "{}{}".format(alert.cluster, "/" + alert.shard if alert.shard else "")
            line = "⚠ {} {}{}".format(
                target, alert.detail,
                "（共 {} 条，m 清除）".format(len(alerts)) if len(alerts) > 1 else "（m 清除）",
            )
            safe_add(content, height - 2, 1, line[: width - 3],
                     theme.attr(theme.ERROR, bold=True))
        footer_help(self.app, stdscr, MAIN_HELP)

    def on_key(self, key):
        from .backups import BackupScreen
        from .detail import DetailScreen
        from .trash import TrashScreen

        statuses = self._clusters()
        if not statuses:
            return None
        # vim-style movement
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(len(statuses) - 1, self.selected + 1)
        elif enter_key(key):
            return DetailScreen(self.app, statuses[self.selected].name)
        # vim-style lifecycle actions; 日志/控制台在详情页
        elif key == ord("s"):
            self._start(statuses[self.selected].name)
        elif key == ord("x"):
            self._stop(statuses[self.selected].name)
        elif key == ord("X"):
            self._stop_immediate(statuses[self.selected].name)
        elif key == ord("r"):
            self._restart(statuses[self.selected].name)
        elif key == ord("b"):
            self._backup(statuses[self.selected].name)
        elif key == ord("d"):
            self._delete(statuses[self.selected].name)
        elif key == ord("g"):
            # 工具日志（dstctl.log）；世界层日志在详情页
            from .logs import LogScreen

            return LogScreen.tool_log(self.app)
        elif key == ord("u"):
            self._update()
        elif key == ord("U"):
            self._upgrade()
        elif key == ord("t"):
            return TrashScreen(self.app)
        elif key == ord("B"):
            return BackupScreen(self.app)
        elif key == ord("H"):
            from .hooks import HooksScreen

            return HooksScreen(self.app)
        elif key == ord("m"):
            self.app.clear_visible_alerts()
        return None

    # ----------------------------------------------------------- actions

    def _start(self, cluster):
        """Start in a worker thread with a live progress popup (the mod
        setup file is rewritten for this cluster before the shards start)."""
        from ..tasks import BackgroundTask
        from ..widgets import progress_dialog

        task = BackgroundTask("启动 {}".format(cluster))
        if self.app.run_background(
            "启动 {}".format(cluster),
            lambda: self.app.manager.start(cluster, progress=task.progress),
            task=task,
        ) is None:
            return
        if self.app.stdscr is not None:
            progress_dialog(self.app.stdscr, self.app.theme, "启动 {}".format(cluster), task)

    def _stop(self, cluster):
        from ..widgets import confirm_dialog

        if confirm_dialog(self.app.stdscr, self.app.theme,
                          "停止 Cluster", "确认停止 {}？".format(cluster)):
            # non-blocking: a detached waiter finishes the shutdown
            self.app.run_background(
                "停止 {}".format(cluster),
                lambda: self.app.manager.stop(cluster, wait=False),
            )

    def _stop_immediate(self, cluster):
        """X: skip the player-notice grace period and force windows on timeout."""
        from ..widgets import confirm_dialog

        if confirm_dialog(self.app.stdscr, self.app.theme, "立即停止",
                          "立即停止 {}？将跳过通知玩家的宽限期，超时后强制关闭窗口。".format(cluster)):
            self.app.run_background(
                "立即停止 {}".format(cluster),
                lambda: self.app.manager.stop(cluster, force=True, immediate=True, wait=False),
            )

    def _restart(self, cluster):
        from ..widgets import confirm_dialog

        if confirm_dialog(self.app.stdscr, self.app.theme,
                          "重启 Cluster", "确认重启 {}？".format(cluster)):
            self.app.run_background(
                "重启 {}".format(cluster),
                lambda: self.app.manager.restart(cluster),
            )

    def _backup(self, cluster):
        from ..widgets import confirm_dialog

        if confirm_dialog(self.app.stdscr, self.app.theme,
                          "备份 Cluster", "确认备份 {}？".format(cluster)):
            self.app.run_background(
                "备份 {}".format(cluster),
                lambda: self.app.manager.backup(cluster),
            )

    def _delete(self, cluster):
        """d: 移入回收站（需输入 Cluster 名称确认）。"""
        if exact_dialog(self.app.stdscr, self.app.theme,
                        "移入回收站",
                        "输入 Cluster 名称以确认：{}".format(cluster),
                        cluster):
            started = self.app.run_background(
                "移入回收站 {}".format(cluster),
                lambda: self.app.manager.delete_cluster(cluster),
            )
            if started is None:
                self.app.message = "已有操作进行中，稍后再试。"
            return
        self.app.message = "已取消。"

    def _update(self):
        """SteamCMD update under the global lock (refuses running shards).

        The update runs in a worker thread with a live progress popup;
        SteamCMD itself never touches the terminal (output goes to a pipe).
        """
        from ..tasks import BackgroundTask
        from ..widgets import confirm_dialog, progress_dialog

        if not confirm_dialog(
            self.app.stdscr, self.app.theme, "更新服务器",
            "将通过 SteamCMD 更新共享安装目录。\n存在运行中的世界层时更新会被自动拒绝。继续？",
        ):
            return
        task = BackgroundTask("更新服务器")
        if self.app.run_background(
            "更新服务器",
            lambda: self.app.manager.update(progress=task.progress),
            task=task,
        ) is None:
            return
        if self.app.stdscr is not None:
            progress_dialog(self.app.stdscr, self.app.theme, "更新服务器", task)

    def _upgrade(self):
        """U: check → notify players → stop → update → restart (one shot).

        The version check hits the network, so it too runs in a worker
        thread behind a progress popup — the UI never blocks on it.
        """
        from ..tasks import BackgroundTask
        from ..widgets import confirm_dialog, progress_dialog

        check_task = BackgroundTask("检查服务器更新")
        if self.app.run_background(
            "检查服务器更新", self.app.manager.check_update, task=check_task
        ) is None:
            return
        if self.app.stdscr is not None:
            progress_dialog(self.app.stdscr, self.app.theme, "检查服务器更新", check_task)
        if not check_task.finished:
            # the popup was q-closed while the check was still in flight
            self.app.message = "版本检查仍在后台进行，稍后再试。"
            return
        if check_task.error is not None:
            self.app.message = "检查更新失败：{}".format(check_task.error)
            return
        state, installed, latest = check_task.result or ("UNKNOWN", None, None)
        if state != "UPDATE_AVAILABLE":
            self.app.message = {
                "UP_TO_DATE": "已是最新版本，无需升级。",
                "NOT_INSTALLED": "服务器尚未安装，请用 u 直接更新安装。",
                "UNKNOWN": "无法确定更新状态（网络问题？）。",
            }.get(state, state)
            return
        running = self.app.manager.running_clusters()
        message = "发现新版本：{} -> {}。\n\n将游戏内通知玩家、优雅停止 {}、更新并自动重启。".format(
            installed, latest, "、".join(running) if running else "（无运行中的 Cluster）"
        )
        if not confirm_dialog(self.app.stdscr, self.app.theme, "升级服务器", message):
            self.app.message = "已取消。"
            return
        task = BackgroundTask("升级服务器")
        if self.app.run_background(
            "升级服务器（通知→停服→更新→重启）",
            lambda: self.app.manager.upgrade(progress=task.progress),
            task=task,
        ) is None:
            return
        if self.app.stdscr is not None:
            progress_dialog(self.app.stdscr, self.app.theme, "升级服务器", task)
