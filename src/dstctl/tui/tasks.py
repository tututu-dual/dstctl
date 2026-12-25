"""Background task tracking for the TUI.

A worker thread feeds progress text (SteamCMD chunks, phase messages) into
a BackgroundTask; the progress popup only reads it.  Thread-safe: the popup
polls ``snapshot()`` from the UI thread while the worker appends.
"""

import threading


def _visible(fragment):
    """Terminal-visible content of a line fragment.

    ``\\r`` rewrites to the start of the line, so only the text after the
    last *content-bearing* ``\\r`` survives ("abc\\r" still shows "abc").
    """
    for segment in reversed(fragment.split("\r")):
        stripped = segment.strip()
        if stripped:
            return stripped
    return ""


class BackgroundTask:
    def __init__(self, description):
        self.description = description
        self.lock = threading.Lock()
        self.lines = []  # completed lines (scrollback, newest last)
        self._buffer = ""  # partial current line
        self.finished = False
        self.result = None
        self.error = None

    def progress(self, text):
        """Append raw output.

        ``\\n`` terminates a line; ``\\r`` means "overwrite the current
        line" (SteamCMD progress ticks use it), so only the text after the
        last ``\\r`` survives in the partial buffer.
        """
        if not text:
            return
        with self.lock:
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                line = _visible(line)
                if line:
                    self.lines.append(line)
            if len(self.lines) > 200:
                del self.lines[:-200]

    def finish(self, result, error):
        with self.lock:
            self.finished = True
            self.result = result
            self.error = error

    def snapshot(self, limit):
        """(last *limit* lines, current partial line, finished, result, error)."""
        with self.lock:
            return (
                list(self.lines[-limit:]),
                _visible(self._buffer),
                self.finished,
                self.result,
                self.error,
            )
