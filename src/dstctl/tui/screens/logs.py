"""Log viewer with follow mode (FR-024)."""

import curses
import time

from ..widgets import safe_add
from .base import Screen, content_window, footer_help, header

LOG_HELP = "j/k 滚动  f 跟随  ? 更多操作  q 返回"


class LogScreen(Screen):
    title = "日志"
    help_keys = [
        ("j / k", "滚动"),
        ("PgUp / PgDn", "翻页"),
        ("f", "跟随 / 停止跟随"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster, shard, lines=200):
        super().__init__(app)
        self.cluster = cluster
        self.shard = shard
        self.lines = lines
        self.tool = False
        self.offset = 0
        self.follow = True
        self.content = []
        self._last_read = 0.0

    @classmethod
    def tool_log(cls, app, lines=200):
        """dstctl 的工具日志视图（dstctl.log：钩子/SteamCMD/动作记录）。"""
        screen = cls(app, None, None, lines=lines)
        screen.tool = True
        return screen

    def _reload(self):
        try:
            if self.tool:
                self.content = self.app.manager.tail_tool_log(self.lines)
            else:
                self.content = self.app.manager.tail_log(self.cluster, self.shard, self.lines)
        except Exception as exc:
            self.content = ["（无法读取日志：{}）".format(exc)]

    def _heading(self):
        if self.tool:
            return ("工具日志 dstctl.log", "工具日志 — dstctl.log")
        return ("{}/{}".format(self.cluster, self.shard),
                "{} — {}/{}".format(self.title, self.cluster, self.shard))

    def draw(self, stdscr):
        theme = self.app.theme
        subtitle, panel_title = self._heading()
        header(self.app, stdscr, subtitle=subtitle)
        content = content_window(stdscr, theme, panel_title)
        height, width = content.getmaxyx()
        # reload at most once per second so scrolling stays smooth
        if time.monotonic() - self._last_read > 1.0:
            self._reload()
            self._last_read = time.monotonic()

        view_height = max(1, height - 2)
        if self.follow:
            self.offset = max(0, len(self.content) - view_height)
        self.offset = min(self.offset, max(0, len(self.content) - view_height))
        for index, line in enumerate(self.content[self.offset:self.offset + view_height]):
            safe_add(content, 1 + index, 1, line[: width - 3], theme.attr(theme.PLAIN))
        status = "第 {}-{} 行 / 共 {} 行{}".format(
            self.offset + 1 if self.content else 0,
            min(self.offset + view_height, len(self.content)),
            len(self.content),
            "  [跟随中]" if self.follow else "",
        )
        safe_add(stdscr, stdscr.getmaxyx()[0] - 2, 1, status[: width - 3],
                 theme.attr(theme.FOOTER))
        footer_help(self.app, stdscr, LOG_HELP)

    def on_key(self, key):
        if key in (curses.KEY_UP, ord("k")):
            self.follow = False
            self.offset = max(0, self.offset - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.offset = min(max(0, len(self.content) - 1), self.offset + 1)
        elif key == curses.KEY_PPAGE:
            self.follow = False
            self.offset = max(0, self.offset - 10)
        elif key == curses.KEY_NPAGE:
            self.offset = min(max(0, len(self.content) - 1), self.offset + 10)
        elif key in (ord("f"), ord("F")):
            self.follow = not self.follow
        return None
