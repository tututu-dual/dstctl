"""Per-page key help (opened with ``?``).

The footer shows only the few essential keys; ``?`` lists the CURRENT
page's complete operations.  Each screen declares its own key map via
``help_keys``, so this view is always page-specific and short enough to
need no scrolling.
"""

from ..widgets import clip_display, safe_add
from .base import Screen, content_window, footer_help, header


class KeyHelpScreen(Screen):
    title = "按键帮助"

    def __init__(self, app, source):
        super().__init__(app)
        self.source = source

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle=self.source.title)
        content = content_window(
            stdscr, theme, "{} — {}".format(self.title, self.source.title)
        )
        height, width = content.getmaxyx()
        rows = self.source.help_keys
        # two columns: row = index // 2, column = index % 2
        col_width = max(24, (width - 6) // 2)
        for index, (key, description) in enumerate(rows):
            row = 1 + index // 2
            column = 2 + (index % 2) * col_width
            if row >= height - 2:
                break
            safe_add(content, row, column,
                     clip_display("{:<10} {}".format(key, description), col_width - 2),
                     theme.attr(theme.PLAIN))
        if len(rows) > (height - 3) * 2:
            safe_add(content, height - 1, 2, "（条目过多，仅显示前部分）", theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, "q 返回")

    def on_key(self, key):
        return None
