"""Cluster lifecycle orchestration: start / stop / restart / attach / logs.

Locks are held by the manager around these calls; this module owns the
actual tmux conversation:

* start  — marker -> session -> one window per shard -> poll until RUNNING
* stop   — marker -> announce -> grace -> SIGINT (Ctrl-C) -> poll -> kill session
* attach — prefer a live Master window, fall back to the first live shard
"""

import shlex
import time

from ..config import expand_path
from ..errors import BackendError, NotFoundError, SafetyError
from .discovery import cluster_path, discover_shards, validate_layer_name
from .process import matches_server, server_binary_path, server_exe_name
from .runtime import window_name
from .state import clear_marker, write_marker

# 停止时 SIGINT 补发的间隔（游戏处理 SIGINT 即时可靠，这是兜底）
_CTRL_C_RETRY_SECONDS = 15


def _sleep_chunks(seconds):
    """Sleep in 0.5s chunks so Ctrl-C stays responsive."""
    remaining = seconds
    while remaining > 0:
        chunk = min(0.5, remaining)
        time.sleep(chunk)
        remaining -= chunk


class ClusterLifecycle:
    def __init__(self, config, backend, logger, cluster_root, state_root, log_root):
        self.config = config
        self.backend = backend
        self.logger = logger
        self.cluster_root = cluster_root
        self.state_root = state_root
        self.log_root = log_root
        self.exe_name = server_exe_name(config["server"]["architecture"])

    # ------------------------------------------------------------ helpers

    def _cluster_dir(self, name):
        return cluster_path(self.cluster_root, name)

    def _layers(self, name):
        layers = discover_shards(self._cluster_dir(name))
        if not layers:
            raise NotFoundError("Cluster {} 内没有发现世界层。".format(name))
        return layers

    def _server_binary(self):
        """Resolved server binary path (tilde-expanded config value)."""
        install_dir = expand_path(self.config["server"]["install_dir"])
        binary = server_binary_path(
            install_dir, self.config["server"]["architecture"]
        )
        if not binary.is_file():
            raise BackendError(
                "服务器二进制不存在：{}（请检查 server.install_dir，或运行 dstctl doctor）".format(binary)
            )
        return binary

    def _server_working_dir(self):
        """Working directory for shard windows.

        DST dedicated servers must run with the binary's directory as cwd
        (``bin64/`` or ``bin/``): the game resolves ``../data`` and
        ``../databundles`` relative to it.  With any other cwd it fails to
        mount its data bundles and dies at ``Error loading main.lua``.
        """
        return self._server_binary().parent

    def _server_command(self, cluster, shard):
        """The exec command sent into a shard window.

        Per Klei's documented model the game resolves directories as
        ``<persistent_storage_root>/<conf_dir>/<cluster>/<shard>/``: an
        ABSOLUTE storage root plus a bare conf_dir NAME (no slashes).
        With an empty ``storage`` section both derive from the cluster
        root's parent and name, so configs, saves, lists and the token
        all live in the cluster folder itself.
        """
        from ..services.cluster_config import storage_locations

        binary = self._server_binary()
        storage_root, conf_dir = storage_locations(self.config, self.cluster_root)
        args = [
            "-persistent_storage_root", str(storage_root),
            "-conf_dir", conf_dir,
            "-cluster", cluster, "-shard", shard,
        ]
        return "exec " + shlex.join([str(binary)] + args)

    def shard_log_path(self, cluster, shard):
        """The GAME's own log for the shard (server_log.txt in the save).

        dstctl does not capture the tmux pane output — the game keeps its
        full history there, so ``dstctl logs`` reads it directly.
        """
        return self._cluster_dir(cluster) / shard / "server_log.txt"

    # -------------------------------------------------------------- start

    def start(self, name):
        """Start every world layer of cluster *name* and wait for RUNNING."""
        layers = self._layers(name)
        self._server_binary()  # fails early with a clear message

        write_marker(self.state_root, name, "start")
        try:
            cluster_dir = self._cluster_dir(name)
            # refuse to double-start; clean up leftover dead windows instead
            existing = {pane.window: pane for pane in self.backend.list_panes(name)}
            alive = [window for window, pane in existing.items()
                     if window.startswith("shard-") and not pane.dead]
            if alive:
                raise SafetyError(
                    "Cluster {} 仍有运行中的世界层（{}），请先停止。".format(name, "、".join(alive))
                )
            for window, pane in existing.items():
                if window.startswith("shard-") and pane.dead:
                    self.backend.kill_window(name, window)
            # control window: the cluster dir (handy for manual work)
            if not self.backend.has_session(name):
                self.backend.create_session(name, cwd=cluster_dir)
            # shard windows: the server binary's dir, or the game cannot
            # find its data bundles (Error loading main.lua)
            working_dir = self._server_working_dir()
            # 启动前钩子：每个世界层窗口在 exec 服务器之前逐条执行
            # （如 export https_proxy=... 设置代理，环境变量随 exec 继承）。
            # 命令行记入 dstctl.log；执行输出也重定向进 dstctl.log——
            # 用追加重定向而不是管道（管道会让命令跑在子 shell 里，
            # export 类环境变量就丢了），tmux 屏幕不做捕获。
            pre_commands = [
                line for line in self.config.get("hooks", {}).get(
                    "before_start", [])
                if isinstance(line, str) and line.strip()
            ]
            for line in pre_commands:
                self.logger.info("启动前钩子（%s）：%s", name, line)
            hook_log = self.log_root / "dstctl.log"
            for layer in layers:
                self.backend.create_shard(
                    name,
                    layer.name,
                    cwd=working_dir,
                    command=self._server_command(name, layer.name),
                    pre_commands=[
                        "{} >> {} 2>&1".format(line, shlex.quote(str(hook_log)))
                        for line in pre_commands
                    ],
                )

            timeout = self.config["runtime"]["startup_timeout_seconds"]
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                panes = {pane.window: pane for pane in self.backend.list_panes(name)}
                crashed, pending = None, []
                for layer in layers:
                    pane = panes.get(window_name(layer.name))
                    if pane is None:
                        pending.append(layer.name)
                        continue
                    if pane.dead:
                        crashed = (layer.name, pane.exit_code)
                        break
                    if pane.pid is None:
                        pending.append(layer.name)
                        continue
                    # Alive but not (yet) the server binary: the shell is
                    # still exec-ing.  Only a dead pane counts as a crash.
                    if matches_server(pane.pid, self.exe_name) is not True:
                        pending.append(layer.name)
                if crashed is not None:
                    shard, exit_code = crashed
                    raise BackendError(
                        "世界层 {} 启动失败（退出码：{}）；窗口与日志已保留，可运行 "
                        "`dstctl logs {} {}` 排查。".format(shard, exit_code or "未知", name, shard)
                    )
                if not pending:
                    self.logger.info("Cluster %s 启动完成（%d 个世界层）", name, len(layers))
                    return
                time.sleep(0.5)
            # 超时收尾：区分「游戏还没起来」和「卡在启动前钩子上」
            final_panes = {pane.window: pane
                           for pane in self.backend.list_panes(name)}
            suspect = []
            for layer in layers:
                pane = final_panes.get(window_name(layer.name))
                if (pane is not None and not pane.dead
                        and pane.pid is not None
                        and matches_server(pane.pid, self.exe_name) is False):
                    suspect.append(layer.name)
            hint = ""
            if suspect:
                hint = ("（{} 的窗口进程不是服务器，可能卡在启动前钩子；"
                        "检查 hooks.before_start 后重试）").format("、".join(suspect))
            raise BackendError(
                "启动超时（{} 未进入 RUNNING，超过 {} 秒）；窗口与日志已保留。{}".format(
                    "、".join(pending), timeout, hint
                )
            )
        finally:
            clear_marker(self.state_root, name)

    def _signal_shards(self, name, panes):
        """Send the stop signal to each pane, classifying by process.

        游戏进程发 Ctrl-C（SIGINT：实测走存档+优雅退出，且 tty 驱动
        即时处理）。进程不是服务器的窗口（shell 还卡在启动前钩子）
        直接关窗——对它发 SIGINT 只会打死钩子、让队列里的 exec 把
        游戏开起来，适得其反。
        """
        for pane in panes:
            if (pane.pid is not None
                    and matches_server(pane.pid, self.exe_name) is False):
                self.logger.warning(
                    "窗口 %s 的进程不是服务器（可能卡在启动前钩子），直接关闭窗口。",
                    pane.window)
                self.backend.kill_window(name, pane.window)
            else:
                self.backend.send_ctrl_c(name, pane.window)

    # --------------------------------------------------------------- stop

    def stop(self, name, force=False, immediate=False, wait=True):
        """Shutdown: announce, grace, SIGINT (Ctrl-C), poll, kill session.

        The stop signal is Ctrl-C: the dedicated server handles SIGINT
        with the same save-and-exit as c_shutdown() (empirically verified),
        and the tty driver acts on it immediately — input-queue junk
        cannot corrupt it, and it reaches the game even while its console
        is not ready.

        * immediate=True skips the announce/grace phase entirely.
        * wait=False returns right away (the CLI default): it only marks
          STOPPING; the detached waiter (``dstctl stop --wait``) performs
          the actual shutdown.  For a normal stop that is announce →
          grace → SIGINT → poll → cleanup, so the grace period really
          delays the SIGINT; for an immediate stop the SIGINT goes out
          here at once and the waiter skips announce/grace.

        Never kills the game process directly: the server exits on its own
        after SIGINT; only tmux windows are removed on timeout+force.
        """
        if not self.backend.has_session(name):
            clear_marker(self.state_root, name)
            return
        panes = self.backend.list_panes(name)
        active = [pane for pane in panes if pane.window.startswith("shard-") and not pane.dead]
        if not active:
            self.backend.kill_session(name)
            clear_marker(self.state_root, name)
            return

        if not wait:
            # fire and forget: mark STOPPING and return at once.
            # Mark the stop FIRST so other processes' status checks (TUI
            # refresh, CLI pre-checks) see STOPPING instead of flagging the
            # imminent shard exits as crashes.
            # A normal stop leaves the announce + grace + SIGINT entirely to
            # the detached waiter (`dstctl stop --wait`), so players get the
            # full grace period; an immediate stop sends SIGINT right now and
            # its waiter skips announce/grace.
            write_marker(self.state_root, name, "stop")
            if immediate:
                try:
                    self._signal_shards(name, active)
                except BaseException:
                    clear_marker(self.state_root, name)
                    raise
            self.logger.info(
                "已发送%s停止指令（不等待）；可用 `dstctl status %s` 查看进度。",
                "立即" if immediate else "", name,
            )
            return

        write_marker(self.state_root, name, "stop")
        try:
            if not immediate:
                for pane in active:
                    self.backend.send_keys(name, pane.window,
                                           'c_announce("Server stopping soon.")')
                grace = self.config["runtime"]["shutdown_grace_seconds"]
                if grace > 0:
                    self.logger.info("已通知玩家，等待 %d 秒…", grace)
                    _sleep_chunks(grace)

            self._signal_shards(name, active)

            timeout = self.config["runtime"]["shutdown_timeout_seconds"]
            deadline = time.monotonic() + timeout
            ctrl_c_retries = 2
            last_ctrl_c = time.monotonic()
            while time.monotonic() < deadline:
                remaining = [
                    pane for pane in self.backend.list_panes(name)
                    if pane.window.startswith("shard-") and not pane.dead
                ]
                if not remaining:
                    self.backend.kill_session(name)
                    self.logger.info("Cluster %s 已停止", name)
                    return
                # 兜底清扫：中途才变成非游戏进程的窗口直接关窗
                for pane in list(remaining):
                    if (pane.pid is not None
                            and matches_server(pane.pid, self.exe_name) is False):
                        self.logger.warning(
                            "窗口 %s 的进程不是服务器（可能卡在启动前钩子），直接关闭窗口。",
                            pane.window)
                        self.backend.kill_window(name, pane.window)
                # SIGINT 即时可靠，正常情况下一次就够；仍未退出的
                # （如恰逢信号处理被占用的阶段）间隔后补发，最多 2 次
                if (ctrl_c_retries > 0
                        and time.monotonic() - last_ctrl_c >= _CTRL_C_RETRY_SECONDS):
                    ctrl_c_retries -= 1
                    last_ctrl_c = time.monotonic()
                    self._signal_shards(name, remaining)
                time.sleep(1)

            if force:
                self.logger.warning("停止超时，按 --force 强制关闭 tmux 窗口（不 kill 游戏进程）")
                for pane in remaining:
                    self.backend.kill_window(name, pane.window)
                self.backend.kill_session(name)
                return
            raise BackendError(
                "停止超时（超过 {} 秒）；游戏进程可能仍在收尾，dstctl 不会强制结束它。\n"
                "请稍后重试，或确认后使用 `dstctl stop {} --force` 强制关闭 tmux 窗口。".format(
                    timeout, name
                )
            )
        finally:
            clear_marker(self.state_root, name)

    def restart(self, name, force=False):
        self.stop(name, force=force)
        self.start(name)

    # -------------------------------------------------------- attach/console

    def attach(self, name, shard=None):
        """Pick the best window and hand the terminal over to tmux."""
        if not self.backend.has_session(name):
            raise BackendError("Cluster {} 未运行（无 tmux 会话）。".format(name))
        panes = {pane.window: pane for pane in self.backend.list_panes(name)}
        if shard is not None:
            validate_layer_name(shard)
            return self.backend.attach(name, window_name(shard))

        master = window_name("Master")
        if master in panes and not panes[master].dead:
            return self.backend.attach(name, master)
        for pane in panes.values():
            if pane.window.startswith("shard-") and not pane.dead:
                return self.backend.attach(name, pane.window)
        if master in panes:
            return self.backend.attach(name, master)  # dead: let the user see why
        if "control" in panes:
            return self.backend.attach(name, "control")
        raise BackendError("Cluster {} 没有可附加的窗口。".format(name))

    def broadcast(self, name, text):
        """Send a raw console command to every active shard window.

        Returns the number of shards the command was sent to.
        """
        panes = self.backend.list_panes(name)
        active = [pane for pane in panes if pane.window.startswith("shard-") and not pane.dead]
        for pane in active:
            self.backend.send_keys(name, pane.window, text)
        return len(active)

    def send_to_shard(self, name, shard, text):
        """Send a raw console command to one specific shard window."""
        validate_layer_name(shard)
        panes = {pane.window: pane for pane in self.backend.list_panes(name)}
        pane = panes.get(window_name(shard))
        if pane is None or pane.dead:
            raise BackendError("世界层 {} 没有运行中的窗口。".format(shard))
        self.backend.send_keys(name, pane.window, text)

    def announce(self, name, text):
        """Broadcast a c_announce to every active shard (in-game notice)."""
        escaped = text.replace('\\', '\\\\').replace('"', '\\"')
        count = self.broadcast(name, 'c_announce("{}")'.format(escaped))
        if count:
            self.logger.info("已向 %s 广播公告：%s", name, text)
        return count > 0

    def send_console(self, name, shard, text):
        """Send one console command into a shard window (console --cmd)."""
        validate_layer_name(shard)
        panes = {pane.window: pane for pane in self.backend.list_panes(name)}
        pane = panes.get(window_name(shard))
        if pane is None:
            raise BackendError("世界层 {} 没有运行中的窗口。".format(shard))
        if pane.dead:
            raise BackendError("世界层 {} 的窗口已结束（退出码：{}）。".format(shard, pane.exit_code))
        self.backend.send_keys(name, pane.window, text)
        self.logger.info("已向 %s/%s 发送控制台命令：%s", name, shard, text)

    # ---------------------------------------------------------------- logs

    def tail_log(self, name, shard, lines=100):
        """Last *lines* lines of a shard log (bounded memory)."""
        from ..services.logger import tail_lines

        validate_layer_name(shard)
        path = self.shard_log_path(name, shard)
        return tail_lines(path, lines)

    def follow_log(self, name, shard, grep=None):
        """Follow a shard log until Ctrl-C (bounded reads)."""
        from ..services.logger import follow, grep_filter

        validate_layer_name(shard)
        filter_fn = grep_filter(grep) if grep else None
        follow(self.shard_log_path(name, shard), filter_fn=filter_fn)
