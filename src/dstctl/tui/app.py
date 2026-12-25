"""TUI application shell: screen stack, background refresh, busy indicator.

Input never blocks on slow work (4.1):
* a daemon refresh thread polls statuses + monitor every 3s into a snapshot;
* the main loop draws the snapshot and waits with a 250ms key timeout;
* slow operations (start/stop/backup/restore) run in worker threads while
  the UI shows a busy bar; worker threads never touch curses.
"""

import curses
import threading
import time

from .screens.main import MainScreen
from .theme import Theme
from .widgets import progress_bar, safe_add


class TuiApp:
    def __init__(self, manager, logger, version):
        self.manager = manager
        self.logger = logger
        self.version = version
        self.snapshot_lock = threading.Lock()
        self.snapshot = {"statuses": [], "alerts": [], "loaded": False}
        self.visible_alerts = []  # accumulated until the user clears them
        self.busy_lock = threading.Lock()
        self.busy = None
        self.message = ""
        self.stack = []
        self.stdscr = None
        self.theme = None
        self._stop_refresh = threading.Event()

    # ------------------------------------------------------------ refresh

    def start_refresh(self):
        thread = threading.Thread(target=self._refresh_loop, daemon=True)
        thread.start()

    def _refresh_loop(self):
        while not self._stop_refresh.is_set():
            try:
                statuses = self.manager.all_statuses()
                alerts = self.manager.monitor_check()
                update = self.manager.periodic_update_check()
            except Exception:
                self.logger.debug("TUI 状态刷新失败", exc_info=True)
            else:
                with self.snapshot_lock:
                    self.snapshot = {"statuses": statuses, "alerts": alerts, "loaded": True}
                    self._accumulate_alerts(alerts)
                    if update and update[0] == "UPDATE_AVAILABLE":
                        from ..models import Alert

                        self._accumulate_alerts([Alert(
                            cluster="", shard=None, kind="update",
                            detail="发现新版本：{} -> {}（按 U 升级）".format(update[1], update[2]),
                            detected_at="",
                        )])
            self._stop_refresh.wait(3.0)

    def _accumulate_alerts(self, new_alerts):
        known = {(a.cluster, a.shard, a.kind) for a in self.visible_alerts}
        for alert in new_alerts:
            if (alert.cluster, alert.shard, alert.kind) not in known:
                self.visible_alerts.append(alert)
                known.add((alert.cluster, alert.shard, alert.kind))
        self.visible_alerts = self.visible_alerts[-5:]

    def clear_visible_alerts(self):
        with self.snapshot_lock:
            self.visible_alerts = []

    def is_loaded(self):
        with self.snapshot_lock:
            return self.snapshot.get("loaded", False)

    def statuses(self):
        with self.snapshot_lock:
            return list(self.snapshot["statuses"])

    def status_of(self, cluster):
        for status in self.statuses():
            if status.name == cluster:
                return status
        return None

    def alerts(self):
        with self.snapshot_lock:
            return list(self.visible_alerts)

    # ---------------------------------------------------------- background

    def run_background(self, description, func, on_done=None, task=None):
        """Run *func* in a worker thread; show a busy bar meanwhile.

        Returns the BackgroundTask tracking the operation (None when
        another operation is already running).  A caller that wants a live
        progress popup passes its own task and feeds ``task.progress`` to
        the operation.
        """
        from .tasks import BackgroundTask

        task = task or BackgroundTask(description)

        def runner():
            try:
                result = error = None
                try:
                    result = func()
                except Exception as exc:
                    error = exc
                task.finish(result, error)
                self.message = "完成：{}".format(description) if error is None \
                    else "失败：{}".format(error)
                if on_done:
                    try:
                        on_done(result, error)  # exactly once, never re-raised
                    except Exception:
                        self.logger.debug("后台回调失败", exc_info=True)
            finally:
                # cleared even if func/on_done raise (incl. SystemExit)
                with self.busy_lock:
                    self.busy = None

        with self.busy_lock:
            if self.busy is not None:
                self.message = "已有操作进行中（{}）".format(self.busy)
                return None
            self.busy = description
        threading.Thread(target=runner, daemon=True).start()
        return task

    @property
    def is_busy(self):
        with self.busy_lock:
            return self.busy

    # --------------------------------------------------------------- loop

    def run(self, stdscr):
        self.stdscr = stdscr
        self.theme = Theme(stdscr)
        self.start_refresh()
        self.stack = [MainScreen(self)]
        try:
            stdscr.keypad(True)  # arrow keys arrive as KEY_* constants
            curses.set_escdelay(25)  # no ~1s wait for a lone Esc
        except (curses.error, AttributeError):
            pass
        try:
            stdscr.timeout(250)
        except curses.error:
            pass

        while True:
            if not self.stack:
                break
            screen = self.stack[-1]
            try:
                stdscr.erase()
                screen.draw(stdscr)
                self._draw_busy(stdscr)
                stdscr.refresh()
            except curses.error:
                pass

            try:
                key = stdscr.getch()
            except KeyboardInterrupt:
                break
            if key == -1:
                continue

            if key == 27:  # Esc: back
                if len(self.stack) > 1:
                    self.stack.pop()
                continue
            if key in (ord("q"), ord("Q")):
                # q returns from any sub-screen; only the top level quits
                if len(self.stack) > 1:
                    self.stack.pop()
                else:
                    if self.is_busy:
                        # leaving now would orphan the worker and its
                        # SteamCMD child while the lock file disappears
                        self.message = "后台操作进行中（{}），完成后才能退出。".format(self.is_busy)
                        continue
                    break
                continue
            if key == ord("?"):
                # page-specific help: lists the CURRENT screen's operations
                from .screens.keyhelp import KeyHelpScreen

                source = self.stack[-1]
                if getattr(source, "help_keys", None):
                    self.stack.append(KeyHelpScreen(self, source))
                continue

            try:
                result = screen.on_key(key)
            except Exception as exc:  # every screen error lands in the message bar
                self.logger.debug("TUI 操作失败", exc_info=True)
                self.message = "错误：{}".format(exc)
                result = None

            if result == "pop" and len(self.stack) > 1:
                self.stack.pop()
            elif result == "exit":
                break
            elif result is not None:
                self.stack.append(result)

        self._stop_refresh.set()
        return 0

    def _draw_busy(self, stdscr):
        if not self.is_busy:
            return
        height, width = stdscr.getmaxyx()
        bar_width = min(30, max(8, width // 3))
        fraction = (time.monotonic() % 2.0) / 2.0
        safe_add(stdscr, 0, max(1, width - bar_width - 3), "进行中", self.theme.attr(self.theme.TRANSIENT, bold=True))
        progress_bar(stdscr, 1, max(1, width - bar_width - 3), bar_width, fraction, self.theme)


def run_tui(manager, logger, version):
    """Entry point for the `ui` command.

    Console logging is silenced for the duration of the curses session:
    background threads write log records that would otherwise spray
    stderr and corrupt the screen (file logging continues normally).
    """
    import logging

    silenced = []
    for handler in list(getattr(logger, "handlers", [])):
        if isinstance(handler, logging.StreamHandler) and not isinstance(
            handler, logging.FileHandler
        ):
            silenced.append((handler, handler.level))
            handler.setLevel(logging.CRITICAL + 1)
    try:
        app = TuiApp(manager, logger, version)
        return curses.wrapper(app.run)
    finally:
        for handler, level in silenced:
            handler.setLevel(level)
