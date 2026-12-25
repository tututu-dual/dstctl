"""Color theme for the TUI.

All drawing degrades gracefully to monochrome when the terminal has no
color support or fewer than 16 colors (curses.color_pair returns the
default attributes, so the layout never depends on color).
"""

import curses

# pair id -> (foreground, background)
_PAIRS = {
    1: (curses.COLOR_BLACK, curses.COLOR_CYAN),      # header
    2: (curses.COLOR_BLACK, curses.COLOR_WHITE),    # footer / status bar
    3: (curses.COLOR_CYAN, -1),                     # panel border + titles
    4: (curses.COLOR_GREEN, -1),                    # RUNNING
    5: (curses.COLOR_YELLOW, -1),                   # transient (STARTING/STOPPING)
    6: (curses.COLOR_RED, -1),                      # CRASHED / errors
    7: (curses.COLOR_MAGENTA, -1),                  # UNKNOWN
    8: (curses.COLOR_WHITE, -1),                    # STOPPED / plain
    9: (curses.COLOR_BLACK, curses.COLOR_GREEN),    # selected row
    10: (curses.COLOR_BLUE, -1),                    # accents / keys
}

HEADER = 1
FOOTER = 2
BORDER = 3
RUNNING = 4
TRANSIENT = 5
ERROR = 6
UNKNOWN = 7
PLAIN = 8
SELECTED = 9
ACCENT = 10

# cluster state -> color pair
STATE_COLORS = {
    "RUNNING": RUNNING,
    "STARTING": TRANSIENT,
    "STOPPING": TRANSIENT,
    "DEGRADED": TRANSIENT,
    "CRASHED": ERROR,
    "UNKNOWN": UNKNOWN,
    "STOPPED": PLAIN,
    "MISSING": ERROR,
}

STATE_MARKS = {
    "RUNNING": "●",
    "STARTING": "◐",
    "STOPPING": "◑",
    "DEGRADED": "◔",
    "CRASHED": "✖",
    "UNKNOWN": "？",
    "STOPPED": "○",
    "MISSING": "✖",
}


class Theme:
    # re-export the pair constants so callers use theme.<NAME>
    HEADER = HEADER
    FOOTER = FOOTER
    BORDER = BORDER
    RUNNING = RUNNING
    TRANSIENT = TRANSIENT
    ERROR = ERROR
    UNKNOWN = UNKNOWN
    PLAIN = PLAIN
    SELECTED = SELECTED
    ACCENT = ACCENT

    def __init__(self, stdscr):
        self.has_color = False
        try:
            if curses.has_colors():
                curses.start_color()
                curses.use_default_colors()
                for pair_id, (fg, bg) in _PAIRS.items():
                    curses.init_pair(pair_id, fg, bg)
                self.has_color = True
        except curses.error:
            pass
        try:
            curses.curs_set(0)  # hide the cursor except in input dialogs
        except curses.error:
            pass
        self.stdscr = stdscr

    def attr(self, pair, bold=False):
        value = curses.color_pair(pair) if self.has_color else 0
        if bold:
            value |= curses.A_BOLD
        return value

    def state_attr(self, state):
        return self.attr(STATE_COLORS.get(state, PLAIN), bold=True)

    def state_text(self, state):
        return "{} {}".format(STATE_MARKS.get(state, "·"), state)
