"""Curses drawing primitives.

Every write is wrapped so a too-small terminal or a resize race can never
crash the UI (4.1/4.3: adapt to any terminal size, SSH included).
"""

import curses
import unicodedata


def display_width(text):
    """Terminal columns occupied by *text* (CJK chars take 2 columns)."""
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text
    )


def zh_join(prefix, name):
    """Join *prefix* and *name* for a dialog title.

    Chinese never spaces verb phrases ("修改服务器类型"); Latin names do
    ("修改 MyMod").
    """
    if name and unicodedata.east_asian_width(name[0]) in ("W", "F"):
        return prefix + name
    return prefix + " " + name


def _char_width(ch):
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def clip_display(text, max_columns):
    """Truncate *text* so its DISPLAY width fits *max_columns* columns.

    Character-count slicing corrupts CJK lines: a wide char at the margin
    makes curses wrap to the next row.  This cuts on column boundaries and
    appends an ellipsis so truncation reads as intentional, not broken.
    """
    width = 0
    out = []
    truncated = False
    for ch in text:
        char_width = _char_width(ch)
        if width + char_width > max_columns:
            truncated = True
            break
        out.append(ch)
        width += char_width
    result = "".join(out)
    if truncated:
        # drop chars until a wide ellipsis (2 columns) fits
        while result and width + 2 > max_columns:
            width -= _char_width(result[-1])
            result = result[:-1]
        if result:
            result = result + "…"
    return result


def safe_add(win, y, x, text, attr=0):
    """Write *text* clipped to the window; never raises or wraps."""
    if y < 0 or x < 0 or y >= win.getmaxyx()[0]:
        return
    budget = win.getmaxyx()[1] - x - 1
    if budget <= 0:
        return
    text = clip_display(text, budget)
    try:
        win.addnstr(y, x, text, len(text), attr)
    except curses.error:
        pass


def safe_hline(win, y, x, char, length, attr=0):
    try:
        win.hline(y, x, char, max(0, length), attr)
    except curses.error:
        pass


def panel(win, title, theme, border_attr=None):
    """Draw a bordered panel with a centered title.

    Every panel window also gets keypad mode: without it ncurses delivers
    arrow keys as raw escape sequences (Esc + stray keystrokes), which
    both breaks navigation and leaks spurious keys to the next screen.
    """
    height, width = win.getmaxyx()
    if height < 2 or width < 2:
        return
    attr = theme.attr(theme.BORDER) if border_attr is None else border_attr
    try:
        win.keypad(True)
        win.box()
        win.bkgd(" ", theme.attr(theme.PLAIN))
    except curses.error:
        pass
    if title and width >= len(title) + 4:
        safe_add(win, 0, 2, " {} ".format(title[: max(0, width - 6)]), attr | curses.A_BOLD)


def progress_bar(win, y, x, width, fraction, theme):
    """A small 'busy' bar: [####----]."""
    filled = int(width * max(0.0, min(1.0, fraction)))
    bar = "[" + "#" * filled + "-" * (width - filled) + "]"
    safe_add(win, y, x, bar, theme.attr(theme.ACCENT))


def _mask_key(buffer, ch, max_len):
    """Apply one key to a line-input buffer (pure logic, testable).

    Returns ``(buffer, action)``; action is "accept" (Enter), "cancel"
    (Esc) or None (keep typing).
    """
    if isinstance(ch, str):
        if ch in ("\n", "\r"):
            return buffer, "accept"
        if ch == "\x1b":
            return buffer, "cancel"
        if ch in ("\x7f", "\x08"):  # DEL / Ctrl-H: backspace
            return buffer[:-1], None
        if len(buffer) < max_len and ch.isprintable():
            return buffer + [ch], None
        return buffer, None
    # special key (int)
    if ch == 27:
        return buffer, "cancel"
    if ch in (curses.KEY_ENTER, 10, 13):  # 小键盘 Enter 等终端以 KEY_ENTER 到达
        return buffer, "accept"
    if ch == curses.KEY_BACKSPACE:
        return buffer[:-1], None
    return buffer, None


def _fit_columns(text, max_columns):
    """Longest prefix of *text* fitting in *max_columns* display columns."""
    width = 0
    out = []
    for ch in text:
        char_width = _char_width(ch)
        if width + char_width > max_columns:
            break
        out.append(ch)
        width += char_width
    return "".join(out), width


def _read_line(dialog, y, x, max_len, mask="*"):
    """Read a line in-dialog: Enter accepts, Esc cancels, Backspace deletes.

    ``mask`` echoes one mask character per typed character (password
    style); ``mask=None`` echoes the typed text itself.  Using get_wch
    instead of getstr lets Esc really cancel (getstr would insert it as
    a literal character) and supports CJK input.
    """
    buffer = []
    _height, width = dialog.getmaxyx()
    field_width = max(1, min(max_len, width - x - 2))
    while True:
        shown = "".join(buffer) if mask is None else mask * len(buffer)
        visible, visible_width = _fit_columns(shown, field_width)
        try:
            dialog.move(y, x)
            dialog.clrtoeol()
            if visible:
                dialog.addstr(y, x, visible)
            dialog.move(y, x + min(visible_width, field_width))
        except curses.error:
            pass
        dialog.refresh()
        try:
            ch = dialog.get_wch()
        except (curses.error, KeyboardInterrupt):
            return None
        buffer, action = _mask_key(buffer, ch, max_len)
        if action == "accept":
            return "".join(buffer)
        if action == "cancel":
            return None


def prompt_dialog(stdscr, theme, title, message, default="", input_len=None, secret=False):
    """Modal text input; returns the entered string or None on cancel.

    *input_len* widens the dialog for long values (tokens, paths) so the
    typed text never wraps over the border; *secret* echoes one ``*`` per
    character instead of the typed text.
    """
    height, width = stdscr.getmaxyx()
    message_lines = message.count("\n") + 1
    # rows: 0 border / 1 spacer / 2..1+lines message / input / spacer / footer
    dialog_height = 7 + (message_lines - 1)
    input_row = 2 + message_lines
    input_len = input_len or len(default) + 40
    dialog_width = min(
        width - 4,
        max(_dialog_width(width, message=message), input_len + 8),
    )
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    panel(dialog, title, theme)
    _add_message_lines(dialog, message, theme.attr(theme.PLAIN))
    safe_add(dialog, dialog_height - 2, 2, "（Esc 取消）", theme.attr(theme.PLAIN))
    dialog.refresh()

    curses.curs_set(1)
    text = _read_line(dialog, input_row, 2, input_len,
                      mask="*" if secret else None)
    curses.curs_set(0)
    return text


def _add_message_lines(dialog, message, attr, top=2, left=2):
    """Draw a (possibly multi-line) message; embedded newlines must not
    wrap to column 0 and overwrite the dialog border."""
    for offset, line in enumerate(message.split("\n")):
        safe_add(dialog, top + offset, left, line, attr)


def _dialog_size(message, min_height=6):
    lines = message.count("\n") + 1
    return lines + 4 if lines + 4 > min_height else min_height


def _dialog_width(total_width, message=None, options=None, minimum=40):
    """Dialog width accounting for CJK characters occupying 2 columns."""
    longest = 0
    if message:
        longest = max((display_width(line) for line in message.split("\n")), default=0)
    if options:
        longest = max(longest, max((display_width(o) for o in options), default=0))
    return min(total_width - 4, max(minimum, longest + 8))


def confirm_dialog(stdscr, theme, title, message, default_yes=False):
    """Modal y/N; returns True/False."""
    height, width = stdscr.getmaxyx()
    dialog_height = _dialog_size(message)
    dialog_width = _dialog_width(width, message=message)
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    panel(dialog, title, theme)
    hint = "（y/N）" if not default_yes else "（Y/n）"
    _add_message_lines(dialog, message, theme.attr(theme.PLAIN))
    safe_add(dialog, dialog_height - 2, 2, hint, theme.attr(theme.ACCENT, bold=True))
    dialog.refresh()
    while True:
        try:
            key = dialog.getch()
        except KeyboardInterrupt:
            return False
        if key in (ord("y"), ord("Y")):
            return True
        if key in (ord("n"), ord("N")):
            return False
        if key in (10, 13):  # Enter
            return default_yes
        if key in (27,):  # Esc
            return False


def exact_dialog(stdscr, theme, title, message, expected):
    """Modal confirmation requiring the exact string (for deletes)."""
    height, width = stdscr.getmaxyx()
    dialog_height = _dialog_size(message, min_height=8)
    dialog_width = _dialog_width(width, message=message, minimum=50)
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    panel(dialog, title, theme)
    _add_message_lines(dialog, message, theme.attr(theme.ERROR, bold=True))
    safe_add(dialog, dialog_height - 2, 2, "（Esc 取消）", theme.attr(theme.PLAIN))
    dialog.refresh()
    curses.curs_set(1)
    text = _read_line(dialog, 3, 2, len(expected) + 8, mask=None)
    curses.curs_set(0)
    return text == expected


def info_dialog(stdscr, theme, title, message):
    """Modal informational dialog; closes on any key."""
    height, width = stdscr.getmaxyx()
    dialog_height = _dialog_size(message)
    dialog_width = _dialog_width(width, message=message)
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    panel(dialog, title, theme)
    _add_message_lines(dialog, message, theme.attr(theme.PLAIN))
    safe_add(dialog, dialog_height - 2, 2, "（按任意键关闭）",
             theme.attr(theme.ACCENT, bold=True))
    dialog.refresh()
    try:
        dialog.getch()
    except (curses.error, KeyboardInterrupt):
        pass


def progress_dialog(stdscr, theme, title, task):
    """Modal live-progress popup over a BackgroundTask.

    The task keeps running in its own worker thread — the popup only
    displays it, so the UI never blocks on the operation.  q / Esc /
    Enter closes the popup and leaves the task running; when the task
    finishes the popup shows the result and closes on any key.
    """
    import time

    height, width = stdscr.getmaxyx()
    dialog_height = min(max(8, height - 4), 16)
    dialog_width = min(width - 4, max(56, width - 24))
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    try:
        dialog.timeout(250)
    except curses.error:
        pass
    started = time.monotonic()
    while True:
        # erase the whole window every frame: a shorter line drawn over a
        # longer one must not leave its tail visible
        try:
            dialog.erase()
        except curses.error:
            pass
        panel(dialog, title, theme)
        lines, current, finished, _result, error = task.snapshot(
            max(1, dialog_height - 7)
        )
        if lines or current:
            for offset, line in enumerate(lines):
                safe_add(dialog, 2 + offset, 2, line, theme.attr(theme.PLAIN))
            if current:
                safe_add(dialog, 2 + len(lines), 2, current,
                         theme.attr(theme.ACCENT, bold=True))
        else:
            # nothing reported yet: show an animated busy bar
            safe_add(dialog, 2, 2, "正在执行：{}".format(task.description),
                     theme.attr(theme.PLAIN))
            fraction = ((time.monotonic() - started) % 2.0) / 2.0
            progress_bar(dialog, 3, 2, min(30, dialog_width - 6), fraction, theme)
        if finished:
            if error:
                message = "✖ 失败：{}".format((str(error) or "未知错误").splitlines()[0])
                attr = theme.attr(theme.ERROR, bold=True)
            else:
                message = "✓ 完成（按任意键关闭）"
                attr = theme.attr(theme.RUNNING, bold=True)
            safe_add(dialog, dialog_height - 2, 2, message, attr)
        else:
            safe_add(dialog, dialog_height - 2, 2,
                     "后台运行中… q / Esc 关闭弹窗，任务继续",
                     theme.attr(theme.PLAIN))
        dialog.refresh()
        key = dialog.getch()
        if key == -1:
            continue
        if finished:
            return  # any key closes the result
        if key in (ord("q"), ord("Q"), 27, 10, 13):
            return  # close the popup; the task keeps running in background


def menu_dialog(stdscr, theme, title, options, selected=0):
    """Modal list picker; returns the chosen index or None on Esc."""
    height, width = stdscr.getmaxyx()
    dialog_height = max(1, min(height - 4, len(options) + 4))
    dialog_width = _dialog_width(width, options=options, minimum=30)
    top = max(1, (height - dialog_height) // 2)
    left = max(1, (width - dialog_width) // 2)
    dialog = curses.newwin(dialog_height, dialog_width, top, left)
    offset = 0
    while True:
        panel(dialog, title, theme)
        visible = max(0, dialog_height - 4)
        if selected < offset:
            offset = selected
        if selected >= offset + visible:
            offset = selected - visible + 1
        if visible > 0:
            for index, option in enumerate(options[offset:offset + visible], start=offset):
                attr = theme.attr(theme.SELECTED, bold=True) if index == selected else theme.attr(theme.PLAIN)
                mark = "▸ " if index == selected else "  "
                safe_add(dialog, 2 + index - offset, 2, mark + option, attr)
        dialog.refresh()
        try:
            key = dialog.getch()
        except KeyboardInterrupt:
            return None
        # vim-style and arrow navigation
        if key in (curses.KEY_UP, ord("k")):
            selected = max(0, selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            selected = min(len(options) - 1, selected + 1)
        elif key in (10, 13):
            return selected
        elif key in (27, ord("q")):
            return None
