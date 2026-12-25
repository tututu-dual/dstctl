"""Real process inspection via /proc (FR-003).

tmux window state alone is never trusted: a dead server leaves a dead pane,
so dstctl always cross-checks the *actual* process behind each pane, and
sweeps /proc for DST server processes that tmux knows nothing about (e.g.
servers started outside dstctl) before destructive operations.

``proc_root`` is injectable so tests can build fake /proc trees.
"""

import os
from pathlib import Path
PROC_ROOT = Path("/proc")


def pid_alive(pid):
    """True when a process with *pid* exists (or permission hides it)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_exe(pid, proc_root=PROC_ROOT):
    """Readlink /proc/<pid>/exe; strip the `` (deleted)`` suffix."""
    try:
        target = os.readlink(proc_root / str(pid) / "exe")
    except OSError:
        return None
    if target.endswith(" (deleted)"):
        target = target[: -len(" (deleted)")]
    return target


def proc_cmdline(pid, proc_root=PROC_ROOT):
    """Full argv of process *pid*, decoded lossily."""
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [arg.decode("utf-8", "replace") for arg in raw.split(b"\x00") if arg]


def server_exe_name(architecture):
    """DST dedicated server binary name for an architecture."""
    if architecture == "x64":
        return "dontstarve_dedicated_server_nullrenderer_x64"
    return "dontstarve_dedicated_server_nullrenderer"


def server_binary_path(install_dir, architecture):
    """Absolute path of the DST server binary inside an installation."""
    subdir = "bin64" if architecture == "x64" else "bin"
    return Path(install_dir) / subdir / server_exe_name(architecture)


def matches_server(pid, expected_exe_name, proc_root=PROC_ROOT):
    """Does *pid* belong to the DST server binary?

    Returns True / False / None (cannot tell: unreadable exe and no cmdline).
    """
    if not pid_alive(pid):
        return False
    exe = proc_exe(pid, proc_root)
    if exe is not None:
        return Path(exe).name == expected_exe_name
    cmdline = proc_cmdline(pid, proc_root)
    if not cmdline:
        return None
    return any(expected_exe_name in arg for arg in cmdline)


class ProcessScanner:
    """One /proc sweep, reused across all clusters in a status run.

    Only records processes that look like DST server processes (exe name or
    argv contains the server binary name).
    """

    def __init__(self, expected_exe_name, proc_root=PROC_ROOT):
        self.expected_exe_name = expected_exe_name
        self.proc_root = Path(proc_root)
        self.rows = self._scan()

    def _pid_is_alive(self, pid, entry):
        """In a fake proc root, existence of the directory means alive."""
        if self.proc_root != PROC_ROOT:
            return entry.is_dir()
        return pid_alive(pid)

    def _scan(self):
        rows = []
        try:
            entries = list(self.proc_root.iterdir())
        except OSError:
            return rows
        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if not self._pid_is_alive(pid, entry):
                continue
            exe = proc_exe(pid, self.proc_root)
            cmdline = proc_cmdline(pid, self.proc_root)
            looks_like_server = False
            if exe is not None:
                looks_like_server = Path(exe).name == self.expected_exe_name
            if not looks_like_server:
                looks_like_server = any(self.expected_exe_name in arg for arg in cmdline)
            if looks_like_server:
                rows.append((pid, exe, cmdline))
        return rows

    def external_pids(self, cluster_name):
        """PIDs of DST server processes serving *cluster_name*.

        Used by every destructive operation: even servers that were never
        started through dstctl are detected and refuse the operation.
        """
        pids = []
        for pid, _exe, cmdline in self.rows:
            try:
                index = cmdline.index("-cluster")
            except ValueError:
                continue
            if index + 1 < len(cmdline) and cmdline[index + 1] == cluster_name:
                pids.append(pid)
        return pids
