"""Before-start hooks screen: list / add / remove."""

import curses

from ..widgets import confirm_dialog, prompt_dialog, safe_add
from .base import Screen, content_window, ensure_visible, footer_help, header

HOOKS_HELP = "j/k 选择  a 添加  d 移除  ? 更多操作  q 返回"


class HooksScreen(Screen):
    """启动前钩子：每个世界层窗口在 exec 服务器之前逐条执行。"""

    title = "启动前钩子"
    help_keys = [
        ("j / k", "选择钩子"),
        ("a", "添加一条钩子命令（如 export 代理设置）"),
        ("d", "移除选中钩子"),
        ("q", "返回"),
    ]

    def __init__(self, app):
        super().__init__(app)
        self.selected = 0
        self.offset = 0
        self.load()

    def load(self):
        self.hooks = list(self.app.manager.before_start_hooks())

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr)
        content = content_window(stdscr, theme, self.title)
        height, width = content.getmaxyx()
        if self.selected >= max(1, len(self.hooks)):
            self.selected = max(0, len(self.hooks) - 1)
        page_size = max(1, height - 4)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not self.hooks:
            safe_add(content, 1, 2, "（没有启动前钩子，按 a 添加）",
                     theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(self.hooks))):
            if slot >= page_size:
                break
            attr = theme.attr(theme.SELECTED, bold=True) \
                if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            safe_add(content, 1 + slot, 2,
                     "{}{:>3}. {}".format(mark, index + 1, self.hooks[index])[: width - 4],
                     attr)
        safe_add(content, height - 2, 2,
                 "每个世界层窗口在 exec 服务器之前逐条执行（环境变量随 exec 继承）。"[: width - 4],
                 theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, HOOKS_HELP)

    def on_key(self, key):
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(self.hooks) - 1), self.selected + 1)
        elif key in (ord("a"), ord("A")):
            self._add()
        elif key in (ord("d"), ord("D")):
            self._remove()
        return None

    def _add(self):
        line = prompt_dialog(
            self.app.stdscr, self.app.theme, "添加钩子命令",
            "输入 shell 命令（例：export https_proxy=http://127.0.0.1:7890）",
            input_len=60,
        )
        if line is None or not line.strip():
            self.app.message = "已取消。"
            return
        try:
            self.hooks = self.app.manager.set_before_start_hooks(
                self.hooks + [line.strip()])
        except Exception as exc:
            self.app.message = "添加失败：{}".format(exc)
            return
        self.selected = len(self.hooks) - 1
        self.offset = 0
        self.app.message = "已添加钩子（下次启动生效）。"

    def _remove(self):
        if not self.hooks:
            self.app.message = "没有钩子可移除。"
            return
        index = self.selected
        line = self.hooks[index]
        if not confirm_dialog(self.app.stdscr, self.app.theme, "移除钩子",
                              "移除第 {} 条钩子？\n\n{}".format(index + 1, line)):
            self.app.message = "已取消。"
            return
        remaining = list(self.hooks)
        remaining.pop(index)
        try:
            self.hooks = self.app.manager.set_before_start_hooks(remaining)
        except Exception as exc:
            self.app.message = "移除失败：{}".format(exc)
            return
        self.selected = min(self.selected, max(0, len(self.hooks) - 1))
        self.app.message = "已移除钩子（下次启动生效）。"
