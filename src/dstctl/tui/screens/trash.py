"""Recycle bin screen (FR-035)."""

import curses

from ..widgets import confirm_dialog, exact_dialog, safe_add
from .base import Screen, content_window, ensure_visible, footer_help, header

TRASH_HELP = "j/k 选择  r 恢复  p 永久删除  ? 更多操作  q 返回"


class TrashScreen(Screen):
    title = "回收站"
    help_keys = [
        ("j / k", "选择条目"),
        ("r", "恢复选中 Cluster"),
        ("p", "永久删除（需输入完整 ID）"),
        ("q", "返回"),
    ]

    def __init__(self, app):
        super().__init__(app)
        self.selected = 0
        self.offset = 0

    def _entries(self):
        return self.app.manager.trashed_clusters()

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr)
        content = content_window(stdscr, theme, self.title)
        height, width = content.getmaxyx()
        entries = self._entries()
        if self.selected >= max(1, len(entries)):
            self.selected = max(0, len(entries) - 1)
        page_size = max(1, height - 4)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not entries:
            safe_add(content, 1, 2, "（回收站为空）", theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(entries))):
            if slot >= page_size:
                break
            entry = entries[index]
            row = 1 + slot
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            if entry.valid:
                line = "{}{:<22} {}".format(mark, entry.cluster_name, entry.trash_id)
            else:
                line = "{}{:<22} {} [损坏条目]".format(mark, entry.cluster_name, entry.trash_id)
            safe_add(content, row, 2, line[: width - 4], attr)
        if len(entries) > page_size:
            safe_add(content, height - 1, 2,
                     "▲▼ 更多条目（{}/{}）".format(self.selected + 1, len(entries))[: width - 4],
                     theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, TRASH_HELP)

    def on_key(self, key):
        entries = self._entries()
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(entries) - 1), self.selected + 1)
        elif key in (ord("r"), ord("R")):
            if entries:
                self._restore(entries[self.selected])
        elif key in (ord("p"), ord("P")):
            if entries:
                self._purge(entries[self.selected])
        return None

    def _restore(self, entry):
        if not entry.valid:
            self.app.message = "条目已损坏，无法恢复。"
            return
        if not confirm_dialog(self.app.stdscr, self.app.theme, "恢复 Cluster",
                              "将 {} 恢复到 {}？".format(entry.cluster_name, entry.original_path)):
            return
        self.app.run_background(
            "恢复 {}".format(entry.cluster_name),
            lambda: self.app.manager.restore_cluster(entry.trash_id),
        )

    def _purge(self, entry):
        if not entry.valid:
            self.app.message = "条目已损坏（数据可能已缺失），无法操作。"
            return
        if exact_dialog(self.app.stdscr, self.app.theme, "永久删除",
                        "永久删除不可恢复！输入完整回收站 ID：\n{}".format(entry.trash_id),
                        entry.trash_id):
            self.app.run_background(
                "永久删除 {}".format(entry.cluster_name),
                lambda: self.app.manager.purge_cluster(entry.trash_id),
            )
        else:
            self.app.message = "已取消。"
