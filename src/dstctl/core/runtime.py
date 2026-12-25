"""tmux runtime backend (FR-023).

Conventions
-----------
* one socket per dstctl installation: ``tmux -L <tmux_socket>``
* one session per cluster:  ``dstctl-<cluster>``
* windows: ``control`` (idle shell) plus one ``shard-<Name>`` per world layer
  (characters outside ``[A-Za-z0-9_.-]`` become ``_``)

Shard startup order matters and is kept deliberately:
``new-window`` first (a plain shell), then ``remain-on-exit on``, then
the ``exec`` of the server binary.  The pane output is not captured —
the game writes its own full log into the save directory
(server_log.txt), which is what ``dstctl logs`` reads.

Window state is read via ``list-panes`` with ``#{pane_dead}``/``#{pane_pid}``
so status checks see the real process behind each pane.
"""

import os
import re
import subprocess

from ..errors import BackendError
from ..models import PaneInfo

PANES_FORMAT = "#{window_name}\t#{pane_dead}\t#{pane_pid}\t#{pane_current_command}\t#{pane_dead_status}"


def session_name(cluster):
    return "dstctl-" + cluster


def window_name(shard):
    return "shard-" + re.sub(r"[^A-Za-z0-9_.-]", "_", shard)


class TmuxBackend:
    """All tmux interaction; ``tmux_bin`` injectable for tests."""

    def __init__(self, socket, logger, remain_on_exit=True, tmux_bin="tmux"):
        self.socket = socket
        self.logger = logger
        self.remain_on_exit = remain_on_exit
        self.tmux_bin = tmux_bin

    # ------------------------------------------------------------- low level

    def _run(self, *args, check=False):
        command = [self.tmux_bin, "-L", self.socket] + list(args)
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=30
            )
        except FileNotFoundError:
            raise BackendError("未找到 tmux，请先安装 tmux。")
        except subprocess.TimeoutExpired:
            raise BackendError("tmux 命令超时：{}".format(" ".join(command)))
        if check and result.returncode != 0:
            raise BackendError(
                "tmux 命令失败（{}）：{}".format(
                    " ".join(command), result.stderr.strip() or result.stdout.strip()
                )
            )
        return result

    # ------------------------------------------------------------- sessions

    def has_session(self, cluster):
        result = self._run(
            "list-sessions", "-F", "#{session_name}"
        )
        name = session_name(cluster)
        return result.returncode == 0 and name in result.stdout.splitlines()

    def list_sessions(self):
        """Names of sessions in this socket (e.g. ['dstctl-Cluster_A'])."""
        result = self._run("list-sessions", "-F", "#{session_name}")
        if result.returncode != 0:
            return []
        return [line for line in result.stdout.splitlines() if line]

    def create_session(self, cluster, cwd):
        self._run(
            "new-session", "-d", "-s", session_name(cluster),
            "-n", "control", "-c", str(cwd),
            check=True,
        )

    def kill_session(self, cluster):
        self._run("kill-session", "-t", session_name(cluster))

    # --------------------------------------------------------------- windows

    def create_shard(self, cluster, shard, cwd, command, pre_commands=None):
        """Create the shard's window and exec the server.

        The pane output is deliberately NOT captured: the game writes its
        own full log into the save directory (server_log.txt), which is
        what ``dstctl logs`` reads.  *pre_commands* (user-configured start
        hooks) are typed into the window's shell BEFORE the exec line —
        e.g. proxy exports the game then inherits.  Each hook goes through
        send_keys, so it also gets the junk-flush protection.
        """
        target = "{}:{}".format(session_name(cluster), window_name(shard))
        self._run(
            "new-window", "-d", "-t", session_name(cluster),
            "-n", window_name(shard), "-c", str(cwd),
            check=True,
        )
        self._run(
            "set-window-option", "-t", target,
            "remain-on-exit", "on" if self.remain_on_exit else "off",
        )
        for line in (pre_commands or []):
            self.send_keys(cluster, window_name(shard), line)
        self._run("send-keys", "-t", target, command, "Enter")

    def send_keys(self, cluster, window, text):
        """Send a console command into a shard pane.

        A bare Enter is typed first: the pane tty runs in canonical mode
        and terminal capability replies (DA/OSC queries the game issues
        at boot or on attach/resize) can sit unread in its input queue —
        without a newline they never complete a line, so the next command
        would arrive glued to the garbage and get discarded as an
        unparseable RemoteCommandInput.  The leading Enter closes that
        garbage line first (the game logs and ignores it); the command
        then lands clean.
        """
        target = "{}:{}".format(session_name(cluster), window)
        self._run("send-keys", "-t", target, "Enter")
        self._run("send-keys", "-t", target, text, "Enter")

    def send_ctrl_c(self, cluster, window):
        """Send Ctrl-C (SIGINT) into a pane.

        The dedicated server handles SIGINT with the same graceful
        save-and-exit as c_shutdown() (empirically verified), and the tty
        driver processes ^C immediately (ISIG) — terminal-reply junk
        sitting in the input queue cannot corrupt it.
        """
        self._run(
            "send-keys", "-t", "{}:{}".format(session_name(cluster), window),
            "C-c",
        )

    def kill_window(self, cluster, window):
        self._run(
            "kill-window", "-t", "{}:{}".format(session_name(cluster), window)
        )

    # ---------------------------------------------------------------- panes

    def list_panes(self, cluster):
        """Pane observations for a cluster session ([] when no session)."""
        result = self._run("list-panes", "-a", "-t", session_name(cluster), "-F", PANES_FORMAT)
        if result.returncode != 0:
            return []
        panes = []
        for line in result.stdout.splitlines():
            parts = line.split("\t", 4)
            if len(parts) != 5:
                continue
            window, dead, pid, command, exit_code = parts
            panes.append(
                PaneInfo(
                    window=window,
                    dead=(dead == "1"),
                    pid=int(pid) if pid.strip() else None,
                    command=command,
                    exit_code=exit_code.strip() or None,
                )
            )
        return panes

    # ---------------------------------------------------------------- attach

    def attach(self, cluster, window=None):
        """Replace this process with an interactive tmux attach (FR-023)."""
        target = session_name(cluster)
        if window:
            target = "{}:{}".format(target, window)
        os.execvp(
            self.tmux_bin,
            [self.tmux_bin, "-L", self.socket, "attach-session", "-t", target],
        )
