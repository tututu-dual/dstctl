"""SteamCMD runner (FR-026)."""

import os
import select
import shutil
import subprocess
import time
from collections import deque
from pathlib import Path

from ..errors import BackendError

APP_ID = "343050"          # Don't Starve Together dedicated server

MAX_CAPTURED_OUTPUT = 2 * 1024 * 1024  # keep the tail for error reports, not more


def resolve_steamcmd_path(config):
    """Configured path first, then PATH lookup."""
    configured = config["server"].get("steamcmd")
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return path
        if path.exists():
            raise BackendError("server.steamcmd 不是文件：{}".format(path))
    found = shutil.which("steamcmd")
    if found:
        return Path(found)
    raise BackendError(
        "未找到 SteamCMD。请在配置中设置 server.steamcmd，或把 steamcmd 加入 PATH。"
    )


def _run_streaming(command, timeout, timeout_message, logger, on_output):
    """Run *command* with output piped (never the terminal) and streamed.

    The read loop carries a wall-clock deadline, so a silent hang still
    trips the timeout; the captured output keeps its TAIL (dropping whole
    chunks from the left) for error reports.  Raises BackendError on
    timeout or non-zero exit.
    """
    if logger:
        logger.debug("运行 SteamCMD：%s", " ".join(command))
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise BackendError("SteamCMD 无法执行：{}".format(command[0]))
    chunks = deque()
    captured = 0
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                process.kill()
                process.wait()
                raise BackendError(timeout_message)
            # select bounds the wait: a silent hang (no output at all, or a
            # grandchild holding the pipe open) still trips the deadline
            ready, _, _ = select.select([process.stdout], [], [], min(remaining, 1.0))
            if not ready:
                continue
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace")
            chunks.append(text)
            captured += len(text)
            while captured > MAX_CAPTURED_OUTPUT and chunks:
                captured -= len(chunks.popleft())
            if logger:
                # 输出流旁路进工具日志（DEBUG 级；dstctl.log 5MB×5
                # 轮转兜底，进度 tick 刷屏不会挤爆正常日志）
                logger.debug("steamcmd: %s", text.rstrip())
            if on_output:
                try:
                    on_output(text)
                except Exception:  # a display callback must never kill the process
                    pass
        returncode = process.wait()
    except BaseException:
        # Ctrl-C / any exception: never orphan the child — it would block
        # forever once the pipe buffer fills and hold its steamapps state
        process.kill()
        process.wait()
        raise
    if returncode != 0:
        tail = "".join(chunks).strip().splitlines()[-5:]
        raise BackendError(
            "SteamCMD 失败（退出码 {}）。\n最后输出：\n{}".format(
                returncode, "\n".join(tail) or "（无）"
            )
        )
    return returncode


def run_steamcmd_update(steamcmd_path, install_dir, timeout=3600, logger=None,
                        on_output=None):
    """Run the standard anonymous app_update with validation.

    Output is streamed to *on_output* in raw chunks as it arrives so a
    live UI can show progress (SteamCMD progress ticks are \\r-terminated,
    so callers must handle partial lines).  The subprocess never touches
    the terminal: stdout/stderr go to a pipe, not the controlling TTY.

    Raises BackendError on non-zero exit or timeout; the install directory
    is left untouched otherwise.
    """
    command = [
        str(steamcmd_path),
        "+force_install_dir", str(install_dir),
        "+login", "anonymous",
        "+app_update", APP_ID, "validate",
        "+quit",
    ]
    return _run_streaming(
        command, timeout,
        "SteamCMD 更新超时（{} 秒）。".format(timeout),
        logger, on_output,
    )
