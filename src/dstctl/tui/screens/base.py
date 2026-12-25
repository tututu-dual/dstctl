"""Screen base class and shared layout helpers.

Layout contract (every screen follows it):
* row 0                    — colored header bar (title + subtitle)
* rows 1 .. height-5      — content sub-window, boxed panel with title
* rows height-2/-1        — message line + key help line
"""

import curses

from ..widgets import display_width, panel, safe_add, safe_hline


class Screen:
    """One TUI screen.

    ``draw`` renders the full screen; ``on_key`` receives a key and may
    return None (stay), "pop" (back), "exit" (quit) or another Screen to
    push on the stack.
    """

    title = "dstctl"

    def __init__(self, app):
        self.app = app

    def draw(self, stdscr):
        raise NotImplementedError

    def on_key(self, key):
        return None


def enter_key(key):
    return key in (10, 13, curses.KEY_ENTER)


def ensure_visible(selected, page_size, offset):
    """Scroll *offset* so row *selected* falls inside a window of *page_size*."""
    if page_size <= 0:
        return 0
    if selected < offset:
        return selected
    if selected >= offset + page_size:
        return selected - page_size + 1
    return offset


def layout_profile(width):
    """Adaptive layout tier for the given terminal width.

    * "narrow" (< 100 columns): compact labels, secondary columns hidden
    * "wide"  (>= 100 columns): full detail
    """
    return "narrow" if width < 100 else "wide"


def content_window(stdscr, theme, title):
    """Boxed content area below the header bar; returns a sub-window.

    The returned window's row 0 is its own top border; content starts at
    row 1 of the sub-window (row 2 of the screen).
    """
    height, width = stdscr.getmaxyx()
    content = stdscr.derwin(max(1, height - 4), width, 1, 0)
    panel(content, title, theme)
    return content


def header(app, stdscr, subtitle=""):
    """Draw the top header bar (row 0)."""
    height, width = stdscr.getmaxyx()
    title = " dstctl {} ".format(app.version)
    try:
        stdscr.addnstr(0, 0, title[: width], app.theme.attr(app.theme.HEADER, bold=True))
        stdscr.addnstr(0, len(title), " " * max(0, width - len(title)),
                       app.theme.attr(app.theme.HEADER))
    except curses.error:
        pass
    if subtitle:
        # position by DISPLAY width: CJK subtitles take 2 columns per char
        safe_add(stdscr, 0, max(0, width - display_width(subtitle) - 2), subtitle,
                 app.theme.attr(app.theme.HEADER, bold=True))


def footer_help(app, stdscr, text, narrow_text=None):
    """Message line + this screen's full key help at the bottom two rows.

    Every screen lists its own operations here; *narrow_text* (if given)
    replaces the help on terminals below 100 columns.
    """
    height, width = stdscr.getmaxyx()
    if narrow_text and layout_profile(width) == "narrow":
        text = narrow_text
    safe_hline(stdscr, height - 2, 0, " ", width, app.theme.attr(app.theme.FOOTER))
    safe_add(stdscr, height - 2, 1, app.message[: max(0, width - 2)],
             app.theme.attr(app.theme.FOOTER))
    safe_hline(stdscr, height - 1, 0, " ", width, app.theme.attr(app.theme.FOOTER))
    safe_add(stdscr, height - 1, 1, text[: max(0, width - 2)],
             app.theme.attr(app.theme.FOOTER))
