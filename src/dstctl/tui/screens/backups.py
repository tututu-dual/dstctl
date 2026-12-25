"""Backup management screen: list, create, restore with plan preview."""

import curses
from datetime import datetime

from ..widgets import confirm_dialog, exact_dialog, info_dialog, menu_dialog, safe_add
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header, layout_profile

BACKUP_HELP = "j/k 选择  Enter 恢复  b 创建  v 校验  i 详情  d 删除  ? 更多操作  q 返回"


def _fmt_size(size):
    if size >= 1024 ** 3:
        return "{:.1f}G".format(size / 1024 ** 3)
    if size >= 1024 ** 2:
        return "{:.1f}M".format(size / 1024 ** 2)
    return "{}B".format(size)


class BackupScreen(Screen):
    title = "备份管理"
    help_keys = [
        ("j / k", "选择备份"),
        ("Enter", "恢复选中备份（自动备份当前）"),
        ("b", "创建新备份"),
        ("v", "校验选中备份（SHA256）"),
        ("i", "查看选中备份详情（清单 + 校验）"),
        ("d", "删除选中备份（需输入完整文件名）"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster=None):
        super().__init__(app)
        self.cluster = cluster
        self.selected = 0
        self.offset = 0

    def _backups(self):
        return self.app.manager.backups(self.cluster)

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle=self.cluster or "全部 Cluster")
        content = content_window(
            stdscr, theme, "{} — {}".format(self.title, self.cluster or "全部 Cluster")
        )
        height, width = content.getmaxyx()
        narrow = layout_profile(width) == "narrow"
        backups = self._backups()
        if self.selected >= max(1, len(backups)):
            self.selected = max(0, len(backups) - 1)
        page_size = max(1, height - 4)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not backups:
            safe_add(content, 1, 2, "（没有备份）", theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(backups))):
            if slot >= page_size:
                break
            path = backups[index]
            row = 1 + slot
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            if narrow:
                # name only: size/mtime columns need room, dropped when narrow
                safe_add(content, row, 2, "{}{}".format(mark, path.name)[: width - 4], attr)
                continue
            try:
                stat = path.stat()
                size = _fmt_size(stat.st_size)
                mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%m-%d %H:%M")
            except OSError:
                size, mtime = "?", "?"
            line = "{}{:<46} {:>8}  {}".format(mark, path.name, size, mtime)
            safe_add(content, row, 2, line[: width - 4], attr)
        if len(backups) > page_size:
            safe_add(content, height - 1, 2,
                     "▲▼ 更多备份（{}/{}）".format(self.selected + 1, len(backups))[: width - 4],
                     theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, BACKUP_HELP)

    def on_key(self, key):
        backups = self._backups()
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(backups) - 1), self.selected + 1)
        elif enter_key(key):
            if backups:
                self._restore(backups[self.selected])
        elif key in (ord("b"), ord("B")):
            self._create()
        elif key in (ord("v"), ord("V")):
            if backups:
                self._verify(backups[self.selected])
        elif key in (ord("i"), ord("I")):
            if backups:
                self._info(backups[self.selected])
        elif key in (ord("d"), ord("D")):
            if backups:
                self._delete(backups[self.selected])
        return None

    def _restore(self, archive):
        from ...services.restore import inspect_backup

        try:
            plan = inspect_backup(archive, self.app.manager.cluster_root,
                                  replace=True, logger=self.app.logger)
        except Exception as exc:
            self.app.message = "无法恢复：{}".format(exc)
            return
        message = ("恢复 {}？\n\n文件数：{}，总大小：{}\n\n"
                   "现有 Cluster 将被替换（执行前自动备份当前数据）。".format(
                       plan.cluster_name, plan.file_count, _fmt_size(plan.total_bytes)))
        if not confirm_dialog(self.app.stdscr, self.app.theme, "恢复备份", message):
            self.app.message = "已取消。"
            return
        self.app.run_background(
            "恢复 {}".format(plan.cluster_name),
            lambda: self.app.manager.restore_from_backup(str(archive), replace=True),
        )

    def _verify(self, archive):
        from ...services.backup import verify_backup_archive

        result = verify_backup_archive(archive)
        if result["ok"]:
            self.app.message = "校验通过：SHA256 {}".format(result["sha256"][:16])
        else:
            self.app.message = "校验失败：{}".format(result["error"])

    def _info(self, archive):
        """对齐 CLI `backup --info`：清单、校验、大小。"""
        from ...services.backup import (
            parse_backup_name, read_backup_manifest, verify_backup_archive)

        try:
            parsed = parse_backup_name(archive.name)
            manifest = read_backup_manifest(archive)
            check = verify_backup_archive(archive)
        except Exception as exc:
            self.app.message = "无法读取备份：{}".format(exc)
            return
        lines = [
            "备份：{}".format(archive.name),
            "Cluster：{}".format(parsed[0] if parsed else "未知"),
            "SHA256：{}（{}）".format(
                check["sha256"] or "?",
                "一致" if check["ok"] else "校验失败：{}".format(check["error"])),
        ]
        if manifest:
            lines += [
                "备份时间：{}".format(manifest.get("created_at", "未知")),
                "文件数：{}，总大小：{}".format(
                    manifest.get("file_count"),
                    _fmt_size(manifest.get("total_bytes", 0))),
            ]
        else:
            lines.append("（该备份没有清单文件，为旧版本创建）")
        info_dialog(self.app.stdscr, self.app.theme, "备份详情", "\n".join(lines))

    def _delete(self, archive):
        """对齐 CLI `backup --delete`：输入完整文件名确认。"""
        if not exact_dialog(self.app.stdscr, self.app.theme, "删除备份",
                            "输入完整文件名以确认删除：{}".format(archive.name),
                            archive.name):
            self.app.message = "已取消。"
            return
        try:
            removed = self.app.manager.delete_backup(str(archive))
        except Exception as exc:
            self.app.message = "删除失败：{}".format(exc)
            return
        self.app.message = "已删除备份：{}".format(removed)

    def _create(self):
        clusters = self.app.manager.cluster_names()
        if not clusters:
            self.app.message = "没有 Cluster 可备份。"
            return
        index = menu_dialog(self.app.stdscr, self.app.theme, "备份哪个 Cluster？", clusters)
        if index is None:
            return
        cluster = clusters[index]
        if not confirm_dialog(self.app.stdscr, self.app.theme, "创建备份",
                              "备份 {}？".format(cluster)):
            return
        self.app.run_background(
            "备份 {}".format(cluster),
            lambda: self.app.manager.backup(cluster),
        )
