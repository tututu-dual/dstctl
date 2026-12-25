"""Cluster detail screen: world layers, PIDs, per-shard actions (FR-033)."""

import curses

from ...services.mod_config import MOD_SETTINGS_ENABLED, MOD_SETTINGS_NOTICE
from ..widgets import display_width, prompt_dialog, safe_add
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header, layout_profile

DETAIL_HELP = "j/k 选择  Enter 世界设置  e 服务器  w 名单  m 模组  ? 更多操作  q 返回"


class DetailScreen(Screen):
    title = "Cluster 详情"
    help_keys = [
        ("j / k", "选择世界层"),
        ("Enter", "选中世界层的世界设置"),
        ("e", "服务器设置（重启生效）"),
        ("w", "权限名单（白/黑/管理员 + 令牌）"),
        ("m", "模组设置（暂未开放）"),
        ("a", "发送游戏内公告（运行中的世界层会收到）"),
        ("v", "立即保存所有世界层（c_save）"),
        ("R", "回滚存档（c_rollback，选择天数+确认）"),
        ("D", "写入模组清单（dedicated_server_mods_setup.lua，启动时游戏下载/更新）"),
        ("g", "查看世界层日志"),
        ("c", "进入世界层控制台"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster):
        super().__init__(app)
        self.cluster = cluster
        self.selected = 0
        self.offset = 0

    def draw(self, stdscr):
        theme = self.app.theme
        status = self.app.status_of(self.cluster)
        header(self.app, stdscr, subtitle=self.cluster)
        content = content_window(stdscr, theme, "{} — {}".format(self.title, self.cluster))
        height, width = content.getmaxyx()

        if status is None:
            safe_add(content, 1, 2, "（状态未知）", theme.attr(theme.PLAIN))
            footer_help(self.app, stdscr, DETAIL_HELP)
            return
        plain = theme.attr(theme.PLAIN)
        summary_head = "状态："
        state_text = theme.state_text(status.state)
        summary_tail = "   会话：{}".format(
            "存在" if status.session_exists else "不存在"
        )
        if status.external_pids:
            summary_tail += "   外部进程 PID：{}".format(", ".join(map(str, status.external_pids)))
        x = 2
        safe_add(content, 1, x, summary_head, plain)
        x += display_width(summary_head)
        safe_add(content, 1, x, state_text, theme.state_attr(status.state))
        x += display_width(state_text)
        safe_add(content, 1, x, summary_tail, plain)

        shards = status.shards
        if self.selected >= max(1, len(shards)):
            self.selected = max(0, len(shards) - 1)
        narrow = layout_profile(width) == "narrow"
        list_top = 2
        page_size = max(1, height - list_top - 2)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        for slot, index in enumerate(range(self.offset, len(shards))):
            if slot >= page_size:
                break
            shard = shards[index]
            row = list_top + slot
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            prefix = "{}{:<14} ".format(mark, shard.name)
            state_text = theme.state_text(shard.state)
            state_attr = attr if index == self.selected else theme.state_attr(shard.state)
            tail = ""
            if shard.pid and not narrow:
                tail += "   pid={}".format(shard.pid)
            if shard.state == "CRASHED" and shard.exit_code and not narrow:
                tail += "   exit={}".format(shard.exit_code)
            x = 2
            safe_add(content, row, x, prefix, attr)
            x += display_width(prefix)
            safe_add(content, row, x, state_text, state_attr)
            x += display_width(state_text)
            if tail:
                safe_add(content, row, x, tail, attr)

        if len(shards) > page_size:
            safe_add(content, height - 1, 2,
                     "▲▼ 更多世界层（{}/{}）".format(self.selected + 1, len(shards))[: width - 4],
                     theme.attr(theme.PLAIN))

        # fixed info line for the selected shard (wide terminals only)
        if not narrow:
            info_row = height - 3
            selected_shard = shards[self.selected] if shards else None
            if selected_shard:
                log_path = self.app.manager.lifecycle.shard_log_path(self.cluster, selected_shard.name)
                safe_add(content, info_row, 2,
                         "日志：{}".format(log_path)[: width - 4], theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, DETAIL_HELP)

    def _selected_shard(self):
        status = self.app.status_of(self.cluster)
        if status is None or not status.shards:
            return None
        if self.selected >= len(status.shards):
            self.selected = 0
        return status.shards[self.selected].name

    def on_key(self, key):
        from .settings import SettingsScreen

        shard = self._selected_shard()
        # vim-style movement
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            status = self.app.status_of(self.cluster)
            if status:
                self.selected = min(len(status.shards) - 1, self.selected + 1)
        elif enter_key(key):
            if shard:
                return SettingsScreen(self.app, self.cluster, shard)
        elif key == ord("e"):
            from .cluster_settings import ClusterSettingsScreen

            return ClusterSettingsScreen(self.app, self.cluster)
        elif key == ord("w"):
            from .permissions import PermScreen

            return PermScreen(self.app, self.cluster)
        elif key == ord("m"):
            if shard:
                if not MOD_SETTINGS_ENABLED:
                    self.app.message = MOD_SETTINGS_NOTICE
                    return None
                from .mod_settings import ModSettingsScreen

                return ModSettingsScreen(self.app, self.cluster, shard)
        # 生命周期操作在主界面；本页只管世界层内部
        elif key == ord("g"):
            if shard:
                from .logs import LogScreen

                return LogScreen(self.app, self.cluster, shard)
        elif key == ord("c"):
            if shard:
                curses.endwin()
                self.app.manager.attach(self.cluster, shard)
        elif key == ord("v"):
            self._save()
        elif key == ord("R"):
            self._rollback()
        elif key == ord("D"):
            self._sync_mod_setup()
        elif key == ord("a"):
            self._announce()
        return None

    def _save(self):
        """v: broadcast c_save() to every running shard."""
        try:
            count = self.app.manager.save(self.cluster)
        except Exception as exc:
            self.app.message = "保存失败：{}".format(exc)
            return
        self.app.message = "已向 {} 个世界层发送 c_save()。".format(count)

    def _rollback(self):
        """R: c_rollback(N) via the Master shard, with day picker + confirm."""
        from ..widgets import confirm_dialog, menu_dialog

        days_values = [0, 1, 2, 3, 5, 10, 15]
        options = ["最近保存点（0 天）"] + ["{} 天".format(n) for n in days_values[1:]]
        index = menu_dialog(self.app.stdscr, self.app.theme, "回滚存档", options)
        if index is None:
            return
        days = days_values[index]
        label = "最近保存点" if days == 0 else "{} 天".format(days)
        if not confirm_dialog(self.app.stdscr, self.app.theme, "确认回滚",
                              "回滚将丢失 {} 之后的进度，确认？".format(label)):
            self.app.message = "已取消。"
            return
        try:
            self.app.manager.rollback(self.cluster, days)
        except Exception as exc:
            self.app.message = "回滚失败：{}".format(exc)
            return
        self.app.message = "已发送 c_rollback({})。".format(days)

    def _announce(self):
        """a: 向该集群的运行中世界层广播游戏内公告。"""
        text = prompt_dialog(
            self.app.stdscr, self.app.theme, "发送公告",
            "公告内容（{} 的运行中世界层会收到）：".format(self.cluster),
            input_len=60,
        )
        if text is None or not text.strip():
            self.app.message = "已取消。"
            return
        try:
            sent = self.app.manager.announce(self.cluster, text.strip())
        except Exception as exc:
            self.app.message = "公告失败：{}".format(exc)
            return
        self.app.message = ("已发送公告。" if sent
                            else "{} 没有运行中的世界层。".format(self.cluster))

    def _sync_mod_setup(self):
        """D: 把该 Cluster 启用的模组写入 dedicated_server_mods_setup.lua。"""
        try:
            path, written = self.app.manager.sync_mod_setup(self.cluster)
        except Exception as exc:
            self.app.message = "写入模组清单失败：{}".format(exc)
            return
        if written:
            self.app.message = "已写入 {} 个启用模组到 {}（启动时游戏自动下载/更新）。".format(
                len(written), path.name)
        else:
            self.app.message = "已写入空清单 {}（{} 没有启用的 Workshop 模组）。".format(
                path.name, self.cluster)
