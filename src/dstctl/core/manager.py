"""DSTManager: the single facade used by CLI, TUI and services.

Lock matrix (flock, non-blocking):

====================  ==============================  =========================
operation             global-operation.lock           cluster-<name>.lock
====================  ==============================  =========================
start/stop/restart    shared                         exclusive
backup/restore/trash  shared                         exclusive
world settings edit   shared                         exclusive
update (SteamCMD)     exclusive                      (none; refuses any
mod download (SteamCMD + linking)                    active shard anywhere)
storage migration     exclusive                      (none; checks every
                                                    cluster inactive first)
====================  ==============================  =========================

Status reads take no locks at all; transient STARTING/STOPPING states come
from operation marker files written atomically by the operating process.
"""

import os
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from ..config import expand_path
from ..errors import SafetyError
from ..locks import file_lock
from .discovery import cluster_path, discover_clusters, discover_shards
from .lifecycle import ClusterLifecycle
from .process import ProcessScanner, server_exe_name
from .runtime import TmuxBackend, window_name
from .state import ShardState, aggregate, classify_pane, read_marker
from ..models import ClusterStatus, ShardStatus
from ..services.monitor import MonitorService


class DSTManager:
    def __init__(self, config, logger, version, backend=None, config_path=None):
        self.config = config
        self.logger = logger
        self.version = version
        self.config_path = config_path

        paths = config["paths"]
        self.cluster_root = expand_path(paths["cluster_root"])
        self.backup_root = expand_path(paths["backup_root"])
        self.state_root = expand_path(paths["state_root"])
        self.log_root = expand_path(paths["log_root"]) or (self.state_root / "logs")
        self.exe_name = server_exe_name(config["server"]["architecture"])

        runtime = config["runtime"]
        self.backend = backend or TmuxBackend(
            runtime["tmux_socket"], logger, remain_on_exit=runtime.get("remain_on_exit", True)
        )
        self.lifecycle = ClusterLifecycle(
            config, self.backend, logger,
            self.cluster_root, self.state_root, self.log_root,
        )
        self.monitor = MonitorService(config, logger, self.state_root)
        self._world_settings = None

    # ------------------------------------------------------------ locking

    def _lock_paths(self, name=None):
        lock_dir = self.state_root / "locks"
        return lock_dir / "global-operation.lock", (lock_dir / "cluster-{}.lock".format(name) if name else None)

    @contextmanager
    def _cluster_locked(self, name):
        """Global shared + per-cluster exclusive lock."""
        global_lock, cluster_lock = self._lock_paths(name)
        with ExitStack() as stack:
            stack.enter_context(file_lock(global_lock, "全局操作", shared=True))
            stack.enter_context(file_lock(cluster_lock, "Cluster {}".format(name)))
            yield

    @contextmanager
    def _global_exclusive(self):
        global_lock, _ = self._lock_paths()
        with file_lock(global_lock, "服务器更新", shared=False):
            yield

    # --------------------------------------------------------- discovery

    def cluster_names(self):
        return discover_clusters(self.cluster_root)

    # ------------------------------------------------------------ status

    def cluster_status(self, name, scanner=None):
        """Observed status of one cluster (no locks; marker-based transients)."""
        layers = discover_shards(cluster_path(self.cluster_root, name))
        session = self.backend.has_session(name)
        panes = {pane.window: pane for pane in self.backend.list_panes(name)} if session else {}
        scanner = scanner or ProcessScanner(self.exe_name)

        accounted = set()
        shards = []
        for layer in layers:
            window = window_name(layer.name)
            pane = panes.get(window)
            if pane is not None:
                if pane.pid:
                    accounted.add(pane.pid)
                state = classify_pane(pane, self.exe_name)
                shards.append(
                    ShardStatus(
                        name=layer.name, state=state.value, window=window,
                        pid=pane.pid, exit_code=pane.exit_code,
                    )
                )
            else:
                state = "MISSING" if session else "STOPPED"
                shards.append(ShardStatus(name=layer.name, state=state, window=window))

        external = [pid for pid in scanner.external_pids(name) if pid not in accounted]
        marker = read_marker(self.state_root, name)
        if marker is not None and marker.op == "stop":
            # the shards are EXPECTED to die now: report them as STOPPING
            # so the anomaly monitor never flags the imminent exits as
            # crashes (false "异常退出" alerts right after stop/X)
            shards = [
                ShardStatus(name=s.name, state="STOPPING", window=s.window,
                            pid=s.pid, exit_code=s.exit_code)
                for s in shards
            ]
        state = aggregate([ShardState(s.state) for s in shards], session, marker, external)
        return ClusterStatus(
            name=name, state=state.value, session_exists=session,
            shards=shards, external_pids=external,
        )

    def all_statuses(self):
        """Status of every discovered cluster with a single /proc sweep."""
        scanner = ProcessScanner(self.exe_name)
        return [self.cluster_status(name, scanner) for name in self.cluster_names()]

    def running_clusters(self):
        return [
            status.name for status in self.all_statuses()
            if status.state in ("RUNNING", "STARTING", "STOPPING", "DEGRADED")
        ]

    # --------------------------------------------------------- lifecycle

    def start(self, name, check_update=False, progress=None):
        if check_update:
            self._notify_update_if_available()
        with self._cluster_locked(name):
            self._prepare_mod_setup(name, progress=progress)
            self.lifecycle.start(name)

    def stop(self, name, force=False, immediate=False, wait=True):
        with self._cluster_locked(name):
            self.lifecycle.stop(name, force=force, immediate=immediate, wait=wait)
        if wait:
            self.monitor.baseline(self.cluster_status(name))
        else:
            self._spawn_stop_waiter(name, force, immediate)

    def _spawn_stop_waiter(self, name, force, immediate):
        """Detached background process that finishes the stop.

        Without a waiter nobody kills the session once every shard pane is
        dead — a clean shutdown would show up as CRASHED forever.  The
        waiter is `dstctl stop --wait` itself (same code path, own process,
        output appended to the dstctl log so the terminal stays clean).
        """
        command = [sys.executable, "-m", "dstctl", "stop", name, "--wait"]
        if force:
            command.append("--force")
        if immediate:
            command.append("--immediate")
        env = dict(os.environ)
        if self.config_path:
            env["DSTCTL_CONFIG"] = str(self.config_path)
        try:
            log_dir = self.log_root
            log_dir.mkdir(parents=True, exist_ok=True)
            with open(log_dir / "dstctl.log", "ab") as output:
                subprocess.Popen(
                    command, env=env, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=output,
                    start_new_session=True, close_fds=True,
                )
        except OSError as exc:
            self.logger.warning("无法启动停止收尾进程：%s（可用 `dstctl stop %s --wait` 收尾）", exc, name)

    def restart(self, name, force=False, check_update=False):
        if check_update:
            self._notify_update_if_available()
        with self._cluster_locked(name):
            self._prepare_mod_setup(name)
            self.lifecycle.restart(name, force=force)

    def attach(self, name, shard=None):
        self.lifecycle.attach(name, shard)

    def send_console(self, name, shard, text):
        with self._cluster_locked(name):
            self.lifecycle.send_console(name, shard, text)

    def tail_log(self, name, shard, lines=100):
        return self.lifecycle.tail_log(name, shard, lines)

    def tail_tool_log(self, lines=200):
        """Last *lines* lines of dstctl's own tool log (dstctl.log)."""
        from ..services.logger import tail_lines

        return tail_lines(self.log_root / "dstctl.log", lines)

    def follow_log(self, name, shard, grep=None):
        self.lifecycle.follow_log(name, shard, grep=grep)

    # ------------------------------------------------------------ update

    def check_update(self):
        from ..services.updater import SteamUpdater

        return SteamUpdater(self.config, self.logger, self.version).check()

    def periodic_update_check(self, force=False):
        """Throttled version check for long-running sessions (FR-028 扩展).

        Hits the network at most once per ``update.check_interval_hours``
        (default 4); the last result is persisted in the state dir so the
        throttle survives across processes.  Returns
        ``(state, installed, latest)`` or None when it was not time to
        check yet.  Never updates anything — that stays a manual step.
        """
        import json
        import time

        interval = self.config["update"].get("check_interval_hours") or 0
        if interval <= 0:
            return None
        state_path = self.state_root / "update-state.json"
        try:
            record = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {}
        last_checked = record.get("checked_at") or 0
        if not force and time.time() - last_checked < interval * 3600:
            return None

        state, installed, latest = self.check_update()
        record = {
            "checked_at": time.time(),
            "state": state,
            "installed": installed,
            "latest": latest,
        }
        try:
            self.state_root.mkdir(parents=True, exist_ok=True)
            tmp = state_path.with_name(state_path.name + ".tmp-{}".format(os.getpid()))
            tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, state_path)
        except OSError:
            self.logger.debug("无法保存更新检查状态", exc_info=True)
        if state == "UPDATE_AVAILABLE":
            self.logger.warning(
                "服务器有新版本：%s -> %s（`dstctl upgrade` 可一条龙升级）", installed, latest
            )
        return state, installed, latest

    def announce(self, name, text):
        with self._cluster_locked(name):
            return self.lifecycle.announce(name, text)

    def save(self, name):
        """Send c_save() to every running shard (immediate world save)."""
        with self._cluster_locked(name):
            count = self.lifecycle.broadcast(name, "c_save()")
        if not count:
            raise SafetyError("Cluster {} 没有运行中的世界层，无法保存。".format(name))
        self.logger.info("已向 %s 的 %d 个世界层发送 c_save()", name, count)
        return count

    def rollback(self, name, days):
        """Send c_rollback(N) to the Master shard (cluster-wide rollback)."""
        if not isinstance(days, int) or days < 0 or days > 15:
            raise SafetyError("回滚天数需为 0-15 的整数（0 = 最近的保存点）。")
        with self._cluster_locked(name):
            self.lifecycle.send_to_shard(name, "Master", "c_rollback({})".format(days))
        self.logger.info("已向 %s/Master 发送 c_rollback(%d)", name, days)

    def upgrade(self, grace_seconds=None, progress=None):
        """One-shot update-and-restart flow (FR-028 extension).

        Checks for an update; when available: broadcasts an in-game notice,
        gracefully stops every RUNNING cluster, runs SteamCMD under the
        global lock, then restarts the clusters that were stopped.
        Returns (state, installed, latest, restarted_list).

        *progress* (optional) receives text like a terminal: lines end
        with ``\\n``, a trailing ``\\r`` replaces the current line
        (countdown).  SteamCMD raw output chunks are forwarded verbatim.
        """
        def report(text):
            if progress:
                try:
                    progress(text)
                except Exception:  # a display callback must never break the flow
                    pass

        report("检查服务器版本…\n")
        state, installed, latest = self.check_update()
        if state != "UPDATE_AVAILABLE":
            report({
                "UP_TO_DATE": "已是最新版本（{}），无需升级。".format(installed),
                "NOT_INSTALLED": "服务器尚未安装，请用 u 直接更新安装。",
                "UNKNOWN": "无法确定更新状态（网络问题？）。",
            }.get(state, state) + "\n")
            return state, installed, latest, []

        running = self.running_clusters()
        report("发现新版本：{} -> {}\n".format(installed, latest))
        if running:
            grace = self.config["runtime"]["shutdown_grace_seconds"] \
                if grace_seconds is None else grace_seconds
            self.logger.info(
                "发现新版本（%s -> %s），通知 %d 个运行中的 Cluster 并停止…",
                installed, latest, len(running),
            )
            report("通知 {} 个运行中的 Cluster（{} 秒后停止）…\n".format(len(running), grace))
            for name in running:
                try:
                    self.lifecycle.announce(
                        name,
                        "服务器发现新版本，即将更新并重启（{} 秒后开始）".format(grace),
                    )
                except Exception:
                    self.logger.warning("向 %s 广播更新通知失败", name)
            if grace > 0:
                import time

                remaining = grace
                while remaining > 0:
                    report("等待宽限期：剩余 {} 秒\r".format(int(remaining)))
                    time.sleep(min(0.5, remaining))
                    remaining -= 0.5
            for name in running:
                # graceful stop: SIGINT + wait (announce already sent)
                report("优雅停止 {}…\n".format(name))
                self.stop(name, immediate=True, wait=True)
                report("{} 已停止。\n".format(name))

        report("运行 SteamCMD 更新…\n")
        self.update(progress=progress)

        for name in running:
            report("重启 {}…\n".format(name))
            self.start(name)
        report("升级完成：{} -> {}，已重启 {}\n".format(
            installed, latest, "、".join(running) or "（无）"))
        self.logger.info("更新完成：%s -> %s，已重启 %s", installed, latest, "、".join(running))
        return state, installed, latest, running

    def _notify_update_if_available(self):
        state, installed, latest = self.check_update()
        if state == "UPDATE_AVAILABLE":
            self.logger.warning(
                "服务器有新版本：本地 %s -> 最新 %s（运行 `dstctl update` 更新）",
                installed, latest,
            )

    def _active_shard_panes_anywhere(self):
        active = []
        for session in self.backend.list_sessions():
            if not session.startswith("dstctl-"):
                continue
            cluster = session[len("dstctl-"):]
            for pane in self.backend.list_panes(cluster):
                if pane.window.startswith("shard-") and not pane.dead:
                    active.append((cluster, pane.window))
        return active

    def update(self, progress=None):
        """Run SteamCMD under the global exclusive lock (FR-027).

        *progress* (optional) receives phase lines and raw SteamCMD output
        chunks so a live UI can display the update.
        """
        def report(text):
            if progress:
                try:
                    progress(text)
                except Exception:  # a display callback must never break the update
                    pass

        with self._global_exclusive():
            active = self._active_shard_panes_anywhere()
            if active:
                raise SafetyError(
                    "以下世界层仍在运行，已拒绝更新共享安装目录：\n{}"
                    "\n请先停止这些 Cluster（更新失败不会影响已有备份）。".format(
                        "\n".join("  {}/{}".format(c, w) for c, w in active)
                    )
                )
            from ..services.steamcmd import resolve_steamcmd_path, run_steamcmd_update

            steamcmd = resolve_steamcmd_path(self.config)
            install_dir = expand_path(self.config["server"]["install_dir"])
            self.logger.info("开始更新 DST 服务器（SteamCMD）…")
            report("开始更新 DST 服务器（SteamCMD）…\n")
            run_steamcmd_update(steamcmd, install_dir, logger=self.logger,
                                on_output=progress)
            self.logger.info("更新完成：%s", install_dir)
            report("更新完成：{}\n".format(install_dir))

    # ------------------------------------------------------------ monitor

    def monitor_check(self):
        """One anomaly sweep; never raises (FR-025)."""
        try:
            return self.monitor.check_once(self.all_statuses())
        except Exception:  # pragma: no cover - defensive
            self.logger.debug("monitor 检查失败", exc_info=True)
            return []

    def monitor_alerts(self):
        return self.monitor.list_alerts()

    def monitor_clear(self):
        self.monitor.clear_alerts()

    # ------------------------------------------------- backup/restore/trash

    def _ensure_cluster_inactive(self, name):
        """Refuse operations while the cluster (or stray processes) run."""
        from ..errors import NotFoundError

        try:
            status = self.cluster_status(name)
        except NotFoundError:
            status = None
        if status is not None:
            busy = [
                shard.name for shard in status.shards
                if shard.state in ("RUNNING", "STARTING", "STOPPING", "UNKNOWN")
            ]
            if busy or status.external_pids:
                raise SafetyError(
                    "Cluster {} 仍在运行（{}），已拒绝操作。\n请先运行 `dstctl stop {}`。".format(
                        name, "、".join(busy) or "发现外部服务器进程", name
                    )
                )
        else:
            scanner = ProcessScanner(self.exe_name)
            pids = scanner.external_pids(name)
            if pids:
                raise SafetyError(
                    "发现 {} 的外部服务器进程（PID {}），已拒绝操作。".format(
                        name, ", ".join(str(pid) for pid in pids)
                    )
                )

    def backup(self, name, allow_running=False):
        from ..services.backup import create_backup

        with self._cluster_locked(name):
            if not allow_running:
                self._ensure_cluster_inactive(name)
            cluster_dir = cluster_path(self.cluster_root, name)
            path = create_backup(
                cluster_dir, self.backup_root, name,
                self.config["backup"]["retention"], self.version,
            )
            self.logger.info("Cluster %s 备份完成：%s", name, path)
            return path

    def backups(self, name=None):
        from ..services.backup import list_cluster_backups

        if name:
            return list_cluster_backups(self.backup_root, name)
        paths = []
        for cluster in self.cluster_names():
            paths.extend(list_cluster_backups(self.backup_root, cluster))
        try:
            paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            pass
        return paths

    def delete_backup(self, filename):
        """Delete one backup archive (and its .sha256 sidecar).

        Only files inside backup_root may be deleted (same safety rule as
        the CLI ``backup --delete``); confirmation UI is the caller's job.
        Returns the removed file name.
        """
        from ..services.backup import _sidecar_path

        path = Path(filename).expanduser()
        if not path.is_file():
            raise SafetyError("备份文件不存在：{}".format(path))
        if self.backup_root.resolve() not in path.resolve().parents:
            raise SafetyError("只能删除备份目录内的文件：{}".format(self.backup_root))
        path.unlink()
        try:
            _sidecar_path(path).unlink()
        except OSError:
            pass
        return path.name

    def restore_from_backup(self, archive, replace=False, auto_backup=None):
        """Full cluster restore (FR-017); the CLI prints the plan first."""
        from ..services.backup import create_backup
        from ..services.restore import execute_restore, inspect_backup

        if auto_backup is None:
            auto_backup = self.config.get("restore", {}).get("auto_backup_current", True)
        plan = inspect_backup(
            archive, self.cluster_root, replace=replace,
            verify_checksum=self.config["backup"].get("verify_checksum", True),
            logger=self.logger,
        )
        with self._cluster_locked(plan.cluster_name):
            self._ensure_cluster_inactive(plan.cluster_name)
            auto_backup_path = None
            if plan.replace and auto_backup and plan.target.exists():
                auto_backup_path = create_backup(
                    plan.target, self.backup_root, plan.cluster_name,
                    self.config["backup"]["retention"], self.version,
                )
                self.logger.info("恢复前自动备份：%s", auto_backup_path)
            return execute_restore(plan, self.logger, auto_backup_path=auto_backup_path)

    def delete_cluster(self, name):
        """Move a cluster to the recycle bin (FR-019)."""
        from ..services.trash import trash_cluster

        with self._cluster_locked(name):
            self._ensure_cluster_inactive(name)
            # leftover dead sessions are cleaned; active ones were refused above
            self.lifecycle.stop(name)
            trash_id = trash_cluster(self.cluster_root, name, self.version)
            self.logger.info("Cluster %s 已移入回收站：%s", name, trash_id)
            return trash_id

    def trashed_clusters(self):
        from ..services.trash import list_trashed

        return list_trashed(self.cluster_root)

    def restore_cluster(self, trash_id):
        """Restore a cluster from the recycle bin (FR-021)."""
        from ..services.trash import restore_trash

        name = trash_id.split("--", 1)[0]
        with self._cluster_locked(name):
            if self.backend.has_session(name):
                raise SafetyError(
                    "同名 tmux 会话仍存在，已拒绝恢复：{}（请先 `dstctl stop {}`）".format(name, name)
                )
            return restore_trash(self.cluster_root, trash_id)

    def purge_cluster(self, trash_id):
        """Permanently delete a trash entry (FR-022)."""
        from ..services.trash import purge_trash

        name = trash_id.split("--", 1)[0]
        with self._cluster_locked(name):
            purge_trash(self.cluster_root, trash_id)

    # ------------------------------------------------------- world settings

    @property
    def world_settings(self):
        if self._world_settings is None:
            from ..world.settings import WorldSettingsService

            self._world_settings = WorldSettingsService(
                self.cluster_root, self.backup_root,
                ensure_cluster_stopped=self._ensure_cluster_inactive,
                retention=self.config["backup"]["retention"],
                logger=self.logger,
            )
        return self._world_settings

    def world_layers(self, name):
        return discover_shards(cluster_path(self.cluster_root, name))

    def world_settings_list(self, name, layer, category=None, known_only=False):
        return self.world_settings.settings(name, layer, category, known_only)

    def preview_world_setting(self, name, layer, key, raw_value=None, use_default=False):
        _document, _node, old_value, new_value = self.world_settings.preview_set(
            name, layer, key, raw_value, use_default
        )
        return old_value, new_value

    def set_world_setting(self, name, layer, key, raw_value=None, use_default=False):
        with self._cluster_locked(name):
            return self.world_settings.set_setting(name, layer, key, raw_value, use_default)

    def world_config_backups(self, name, layer):
        return self.world_settings.config_backups(name, layer)

    def rollback_world_config(self, name, layer, backup_path):
        with self._cluster_locked(name):
            return self.world_settings.rollback_config(name, layer, backup_path)

    # ------------------------------------------------------- cluster config

    # cluster.ini key -> section (everything else stays untouched)
    CLUSTER_INI_SECTIONS = {
        "GAMEPLAY": ("game_mode", "max_players", "pvp", "pause_when_empty", "vote_enabled"),
        "NETWORK": ("cluster_name", "cluster_description", "cluster_password",
                    "cluster_intention", "offline_server", "lan_only_cluster",
                    "whitelist_slots", "steam_group_only", "steam_group_admins",
                    "steam_group_id", "tick_rate"),
        "MISC": ("console_enabled", "max_snapshots"),
        "SHARD": ("shard_enabled", "bind_ip", "master_ip", "master_port"),
    }

    def cluster_config(self, name):
        """cluster.ini values as {key: value} across sections (FR: 服务器设置)."""
        from ..services.cluster_config import cluster_ini_path, read_cluster_ini

        ini = read_cluster_ini(cluster_ini_path(cluster_path(self.cluster_root, name)))
        merged = {}
        for section in self.CLUSTER_INI_SECTIONS:
            merged.update(ini.get(section, {}))
        return merged

    def set_cluster_config(self, name, key, value):
        """Set one cluster.ini key; applies on next start (FR: 服务器人数等)."""
        from ..services.cluster_config import cluster_ini_path, set_cluster_ini

        section = None
        for candidate, keys in self.CLUSTER_INI_SECTIONS.items():
            if key in keys:
                section = candidate
                break
        if section is None:
            raise SafetyError("未识别的 cluster.ini 键：{}（不支持直接修改其他键）".format(key))
        with self._cluster_locked(name):
            ini_path = cluster_ini_path(cluster_path(self.cluster_root, name))
            return set_cluster_ini(ini_path, section, key, value, logger=self.logger)

    def set_storage_root(self, new_root):
        """Move the WHOLE cluster root (configs + saves + trash) elsewhere.

        The dedicated server keeps configs and save data in one folder
        per cluster, so "moving the save location" means moving the
        cluster root itself.  All clusters must be stopped; the target
        must not exist (never merges/overwrites).

        Order matters for crash-safety: the config is prepared (backup +
        staged temp file) BEFORE anything moves, the move runs under the
        global exclusive lock (no concurrent start can boot a server into
        a half-moved directory), and the staged config is committed only
        after the move succeeded.  Returns the new cluster root.
        """
        import json
        import shutil

        from ..config import write_config

        new_root = expand_path(new_root)
        if not new_root or not str(new_root).strip():
            raise SafetyError("新存档位置不能为空。")
        if new_root == self.cluster_root:
            raise SafetyError("新存档位置与当前相同：{}".format(new_root))
        if self.config_path is None:
            raise SafetyError("无法更新配置文件：未提供配置文件路径。")

        # ---- prepare the config BEFORE moving anything -----------------
        path = Path(self.config_path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SafetyError("配置文件无法读取：{}".format(exc))
        backup = path.with_name(
            "{}.pre-storage-{}.bak".format(path.name, time.strftime("%Y%m%d-%H%M%S"))
        )
        try:
            backup.write_bytes(path.read_bytes())
        except OSError as exc:
            raise SafetyError("备份旧配置失败：{}".format(exc))
        raw.setdefault("paths", {})["cluster_root"] = str(new_root)
        staged = path.with_name(path.name + ".staged-{}".format(os.getpid()))
        write_config(staged, raw)
        try:
            # global exclusive: start() takes global shared, so no server
            # can boot while its cluster directory is being relocated.
            # The inactive checks and the target-existence check must run
            # INSIDE the lock too, else a concurrent start could slip a
            # server in between the check and the move.
            with self._global_exclusive():
                for name in self.cluster_names():
                    self._ensure_cluster_inactive(name)
                if new_root.exists():
                    raise SafetyError(
                        "目标位置已存在：{}（不会覆盖或合并任何数据）。".format(new_root)
                    )
                if not self.cluster_root.is_dir():
                    raise SafetyError("Cluster 根目录不存在：{}".format(self.cluster_root))
                new_root.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(self.cluster_root), str(new_root))
                self.logger.info("已移动集群根目录：%s -> %s", self.cluster_root, new_root)
            try:
                os.replace(staged, path)  # commit only after the move succeeded
            except OSError as exc:
                # the data moved but the config still points at the old
                # root: move it back (best effort) and fail with guidance
                try:
                    shutil.move(str(new_root), str(self.cluster_root))
                except OSError:
                    pass
                raise SafetyError(
                    "数据已移动，但配置文件提交失败（{}），已尝试移回。"
                    "请检查 {} 与 {} 两处目录后重试。".format(
                        exc, self.cluster_root, new_root)
                )
        except BaseException:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        self.cluster_root = new_root
        self.config.setdefault("paths", {})["cluster_root"] = str(new_root)
        # keep the in-process lifecycle and caches pointed at the new root
        # (CLI is one-shot, but embedders and tests reuse the manager)
        self.lifecycle.cluster_root = new_root
        self._world_settings = None
        self.logger.info("存档位置已变更：%s（配置备份：%s）", new_root, backup)
        return new_root

    # ------------------------------------------------------- start hooks

    def before_start_hooks(self):
        """Current before-start hook list (from the in-memory config)."""
        return list(self.config.get("hooks", {}).get("before_start", []))

    def set_before_start_hooks(self, lines):
        """Replace the before-start hook list and persist it to the config.

        Each line is typed into every shard window's shell before the
        server binary is exec'd (proxy exports etc.).  The previous config
        is backed up first; the new config is written atomically.
        """
        from ..config import write_config

        hooks = [str(line).strip() for line in lines if str(line).strip()]
        if self.config_path is None:
            raise SafetyError("无法更新配置文件：未提供配置文件路径。")
        path = Path(self.config_path)
        backup = path.with_name(
            "{}.pre-hooks-{}.bak".format(path.name, time.strftime("%Y%m%d-%H%M%S"))
        )
        try:
            backup.write_bytes(path.read_bytes())
        except OSError as exc:
            raise SafetyError("备份旧配置失败：{}".format(exc))
        self.config.setdefault("hooks", {})["before_start"] = hooks
        try:
            write_config(path, self.config)
        except Exception as exc:
            raise SafetyError("写入配置失败：{}".format(exc))
        return hooks

    # ------------------------------------------------------- permission lists

    def perm_list(self, name, kind):
        from ..services.cluster_config import read_perm_list

        return read_perm_list(self.config, name, kind)

    def add_perm(self, name, kind, ku_id):
        from ..services.cluster_config import add_perm

        with self._cluster_locked(name):
            return add_perm(self.config, name, kind, ku_id)

    def remove_perm(self, name, kind, ku_id):
        from ..services.cluster_config import remove_perm

        with self._cluster_locked(name):
            return remove_perm(self.config, name, kind, ku_id)

    def cluster_token(self, name):
        from ..services.cluster_config import read_cluster_token

        return read_cluster_token(self.config, name)

    def set_cluster_token(self, name, token):
        from ..services.cluster_config import write_cluster_token

        with self._cluster_locked(name):
            return write_cluster_token(self.config, name, token)

    # ----------------------------------------------------------- mod setup

    def sync_mod_setup(self, name):
        """Overwrite mods/dedicated_server_mods_setup.lua for cluster *name*.

        Reads the enabled Workshop mods from every world layer's
        modoverrides.lua and writes them as ``ServerModSetup("<id>")``
        lines into the shared install-dir file.  The dedicated server
        reads this file at startup and downloads / updates the mods
        itself (game-server download, no SteamCMD involved).
        Returns (setup_path, written_bare_ids).
        """
        from ..services.mod_config import enabled_mod_ids, write_server_mod_setup

        install_dir = expand_path(self.config["server"]["install_dir"])
        mod_ids = []
        for layer in self.world_layers(name):
            layer_dir = cluster_path(self.cluster_root, name) / layer.name
            for mod_id in enabled_mod_ids(layer_dir):
                if mod_id not in mod_ids:
                    mod_ids.append(mod_id)
        path, written = write_server_mod_setup(install_dir, mod_ids, cluster=name)
        self.logger.info(
            "已写入 %s（%s 启用模组 %d 个）", path, name, len(written))
        return path, written

    def _prepare_mod_setup(self, name, progress=None):
        """Write the cluster's enabled mods into the server mod setup file.

        Runs before start/restart (the DST server downloads/updates mods
        from it at startup).  A broken modoverrides.lua or a write error is
        logged and never blocks the start.
        """
        if not self.config.get("mods", {}).get("auto_download", True):
            return
        try:
            _path, written = self.sync_mod_setup(name)
        except Exception as exc:
            self.logger.warning(
                "写入 dedicated_server_mods_setup.lua 失败，跳过自动更新模组：%s", exc
            )
            return
        if progress:
            try:
                progress("模组清单：{} 个启用模组已写入 dedicated_server_mods_setup.lua\n".format(len(written)))
            except Exception:
                pass

    # ------------------------------------------------------- mod settings

    def mod_settings(self, name, layer):
        from ..services.mod_config import read_mod_settings

        layer_dir = cluster_path(self.cluster_root, name) / layer
        install_dir = expand_path(self.config["server"]["install_dir"])
        return read_mod_settings(install_dir, layer_dir)

    def set_mod_enabled(self, name, layer, mod_id, enabled):
        from ..services.mod_config import set_mod_enabled

        with self._cluster_locked(name):
            self._ensure_cluster_inactive(name)
            layer_dir = cluster_path(self.cluster_root, name) / layer
            return set_mod_enabled(layer_dir, mod_id, enabled)

    def set_mod_option(self, name, layer, mod_id, option_key, value):
        from ..services.mod_config import set_mod_option

        with self._cluster_locked(name):
            self._ensure_cluster_inactive(name)
            layer_dir = cluster_path(self.cluster_root, name) / layer
            return set_mod_option(layer_dir, mod_id, option_key, value)
