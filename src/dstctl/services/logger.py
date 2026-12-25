"""Shard log reading: bounded tail and follow (FR-024).

Log files can grow to hundreds of MB; reading them whole would stall the
TUI, so both helpers only touch the tail (at most ~256 KiB per read).
"""

import time
from pathlib import Path

TAIL_WINDOW = 256 * 1024  # bytes read from the end at most


def tail_lines(path, count=100):
    """Last *count* lines of *path* as a list of strings.

    Returns a placeholder line when the file does not exist.
    """
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return ["（日志文件不存在：{}）".format(path)]
    try:
        with open(path, "rb") as handle:
            if size <= TAIL_WINDOW:
                data = handle.read()
            else:
                handle.seek(size - TAIL_WINDOW)
                data = handle.read()
                newline = data.find(b"\n")
                if newline != -1:
                    data = data[newline + 1:]  # drop the first partial line
        lines = data.decode("utf-8", "replace").splitlines()
    except OSError as exc:
        return ["（无法读取日志：{}）".format(exc)]
    return lines[-count:]


def follow(path, output=print, filter_fn=None):
    """Print new lines appended to *path* until KeyboardInterrupt.

    *filter_fn* (if given) keeps only lines for which it returns True.
    """
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            handle.seek(0, 2)  # start at the current end
            while True:
                line = handle.readline()
                if line:
                    if filter_fn is None or filter_fn(line):
                        output(line.rstrip("\n"))
                else:
                    time.sleep(0.2)
    except FileNotFoundError:
        output("（日志文件不存在：{}）".format(path))
    except OSError as exc:
        output("（无法读取日志：{}）".format(exc))


def grep_filter(pattern):
    """Line filter keeping lines containing *pattern* (substring match)."""
    return lambda line: pattern in line
