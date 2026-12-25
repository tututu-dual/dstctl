"""Configuration handling: schema v2, validation, 1.x migration, atomic writes.

Configuration file location: ``$DSTCTL_CONFIG`` or ``~/.config/dstctl/config.json``.

The on-disk schema is version 2.  Config files written by dstctl 1.x (a flat
key/value dict) are migrated transparently in memory by :func:`load_config`
and persisted by :func:`migrate_config` (which first writes a timestamped
backup).  Unknown sections and keys are preserved, so configs created by
older 2.0 pre-releases keep working unchanged.

All writes are atomic: temp file in the same directory + ``os.replace``.
"""

import copy
import json
import os
import sys
import time
from pathlib import Path

from .errors import ConfigError

SCHEMA_VERSION = 2

DEFAULT_CONFIG = {
    "schema_version": SCHEMA_VERSION,
    "server": {
        "steamcmd": "~/.local/opt/steamcmd/steamcmd.sh",
        "install_dir": "~/.local/opt/dstserver",
        "architecture": "x64",
    },
    "paths": {
        "cluster_root": "~/klei/clusters",
        "backup_root": "~/klei/backups",
        "state_root": "~/.local/state/dstctl",
        "log_root": "~/.local/state/dstctl/logs",
    },
    "runtime": {
        "backend": "tmux",
        "tmux_socket": "dstctl",
        "shutdown_grace_seconds": 60,
        "shutdown_timeout_seconds": 300,
        "startup_timeout_seconds": 8,
        "remain_on_exit": True,
    },
    "update": {
        "policy": "manual",
        "check_interval_hours": 4,
        "request_timeout_seconds": 15,
    },
    "mods": {
        # start/restart 前读取该 Cluster 各世界层启用的 Workshop 模组，覆盖
        # <install_dir>/mods/dedicated_server_mods_setup.lua；游戏服务器启动时
        # 据此自动下载/更新模组（存入自身的 ugc_mods 目录）。
        "auto_download": True,
    },
    "hooks": {
        # 启动前钩子：每个世界层窗口在 exec 服务器二进制之前，逐条执行
        # 这些 shell 命令（例：export https_proxy=http://127.0.0.1:7890
        # 给服务器设置代理）。用 `dstctl hook add/list/remove` 管理。
        "before_start": [],
    },
    "backup": {
        "retention": 10,
        "verify_checksum": True,
    },
    "restore": {
        "auto_backup_current": True,
    },
    "storage": {
        # 集群目录拆分（Klei 官方语义）：游戏把路径拼成
        # <persistent_storage_root>/<conf_dir>/<cluster>/<shard>/；
        # storage 根必须是绝对路径，conf_dir 是目录名（不含 /）。
        # 两项留空 = 取 paths.cluster_root 的父级 + 目录名。
        "persistent_storage_root": None,
        "conf_dir": None,
    },
    "monitor": {
        "enabled": True,
        "notify": True,
        "auto_restart": False,
    },
    "clusters": {},
}

# 1.x flat config keys -> (v2 section, v2 key).  auto_update / auto_watch
# are intentionally dropped: 2.0 defaults to manual update and no watchdog.
LEGACY_KEY_MAP = {
    "cluster_dir": ("paths", "cluster_root"),
    "backup_dir": ("paths", "backup_root"),
    "log_dir": ("paths", "log_root"),
    "state_dir": ("paths", "state_root"),
    "tmux_socket": ("runtime", "tmux_socket"),
    "steamcmd": ("server", "steamcmd"),
    "install_dir": ("server", "install_dir"),
    "architecture": ("server", "architecture"),
    "shutdown_grace": ("runtime", "shutdown_grace_seconds"),
    "shutdown_timeout": ("runtime", "shutdown_timeout_seconds"),
    "startup_timeout": ("runtime", "startup_timeout_seconds"),
    "backup_retention": ("backup", "retention"),
    "backup_verify_checksum": ("backup", "verify_checksum"),
}


def default_config_path():
    """Resolve the config file path: $DSTCTL_CONFIG or ~/.config/dstctl/config.json."""
    override = os.environ.get("DSTCTL_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path("~/.config/dstctl/config.json").expanduser()


def expand_path(value):
    """Expand a path from the config: tilde + symlink resolution."""
    if not value:
        return None
    try:
        return Path(value).expanduser().resolve()
    except OSError:
        return Path(value).expanduser()


def _deep_merge(base, override):
    """Recursively merge *override* into a copy of *base*."""
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def legacy_to_v2(legacy):
    """Convert a 1.x flat config dict into a v2 structure (FR-031)."""
    config = copy.deepcopy(DEFAULT_CONFIG)
    for old_key, (section, new_key) in LEGACY_KEY_MAP.items():
        if old_key in legacy:
            config[section][new_key] = legacy[old_key]
    return config


def validate_config(config):
    """Type-check and normalize a v2 config; raises ConfigError on problems."""
    try:
        if config.get("schema_version") != SCHEMA_VERSION:
            raise ConfigError("配置 schema_version 必须为 {}。".format(SCHEMA_VERSION))
        if config["runtime"].get("backend") != "tmux":
            raise ConfigError("dstctl 2.0 仅支持 tmux 进程后端（runtime.backend = \"tmux\"）。")
        arch = config["server"].get("architecture")
        if arch not in ("x64", "x86"):
            raise ConfigError("server.architecture 必须是 x64 或 x86。")
        policy = config["update"].get("policy")
        if policy not in ("manual", "notify"):
            raise ConfigError("update.policy 必须是 manual 或 notify。")
        for path_key in ("cluster_root", "backup_root", "state_root", "log_root"):
            if not str(config["paths"].get(path_key, "")).strip():
                raise ConfigError("paths.{} 不能为空。".format(path_key))
        if not str(config["server"].get("install_dir", "")).strip():
            raise ConfigError("server.install_dir 不能为空。")
        for section, keys in (
            ("runtime", ("shutdown_grace_seconds", "shutdown_timeout_seconds", "startup_timeout_seconds")),
            ("update", ("request_timeout_seconds",)),
        ):
            for key in keys:
                try:
                    config[section][key] = int(config[section][key])
                except (KeyError, TypeError, ValueError):
                    raise ConfigError("{}.{} 必须是整数。".format(section, key))
                if config[section][key] <= 0:
                    raise ConfigError("{}.{} 必须大于 0。".format(section, key))
        # check_interval_hours: 0 disables the periodic version check
        try:
            config["update"]["check_interval_hours"] = int(config["update"]["check_interval_hours"])
        except (KeyError, TypeError, ValueError):
            raise ConfigError("update.check_interval_hours 必须是整数。")
        if config["update"]["check_interval_hours"] < 0:
            raise ConfigError("update.check_interval_hours 不能为负数（0 表示关闭定时检查）。")
        try:
            config["backup"]["retention"] = int(config["backup"]["retention"])
        except (KeyError, TypeError, ValueError):
            raise ConfigError("backup.retention 必须是整数。")
        if not isinstance(config.get("clusters", {}), dict):
            raise ConfigError("clusters 必须是 JSON 对象。")
    except KeyError as exc:
        raise ConfigError("配置缺少字段：{}".format(exc))
    return config


def load_config(path):
    """Load, deep-merge with defaults, migrate (1.x) and validate a config."""
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        raise ConfigError("配置文件不存在：{}（可运行 `dstctl config init` 初始化）".format(path))
    except json.JSONDecodeError as exc:
        raise ConfigError("配置文件 JSON 格式错误：{}".format(exc))
    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是 JSON 对象。")

    if raw.get("schema_version") == SCHEMA_VERSION:
        config = _deep_merge(DEFAULT_CONFIG, raw)
    else:
        config = _deep_merge(DEFAULT_CONFIG, legacy_to_v2(raw))
        config["schema_version"] = SCHEMA_VERSION
    return validate_config(config)


def write_config(path, config):
    """Atomically write *config* to *path* (temp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-{}".format(os.getpid()))
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ConfigError("写入配置文件失败：{}".format(exc))


def initialize_config(path, force=False):
    """Create a fresh config at *path*, prompting for the key paths.

    Interactive terminals are asked for SteamCMD, the server install dir
    and the cluster/backup roots (Enter keeps the default); non-interactive
    invocations (scripts, cron) silently use the defaults.
    """
    path = Path(path)
    if path.exists() and not force:
        raise ConfigError("配置文件已存在：{}（使用 --force 覆盖，或 `dstctl config migrate` 迁移旧配置）".format(path))

    config = copy.deepcopy(DEFAULT_CONFIG)
    interactive = sys.stdin.isatty()
    for section, key, label in (
        ("server", "steamcmd", "SteamCMD 脚本路径"),
        ("server", "install_dir", "DST 服务器安装目录（含 bin64/ 与 data/）"),
        ("paths", "cluster_root", "Cluster 根目录（存放各 Cluster 配置）"),
        ("paths", "backup_root", "备份目录"),
    ):
        default = config[section][key]
        if interactive:
            answer = input("{} [默认 {}]：".format(label, default)).strip()
            value = answer or default
        else:
            value = default
        config[section][key] = str(Path(value).expanduser())

    write_config(path, config)
    return path, config


def migrate_config(path):
    """Migrate a 1.x flat config on disk to v2 (FR-031).

    The original file is backed up next to the config before writing.
    Returns the backup path, or None when nothing needed migrating.
    """
    path = Path(path)
    if not path.exists():
        raise ConfigError("配置文件不存在：{}".format(path))
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError("配置文件 JSON 格式错误：{}".format(exc))

    if isinstance(raw, dict) and raw.get("schema_version") == SCHEMA_VERSION:
        return None

    backup = path.with_name("{}.v1-{}.bak".format(path.name, time.strftime("%Y%m%d-%H%M%S")))
    try:
        backup.write_bytes(path.read_bytes())
    except OSError as exc:
        raise ConfigError("备份旧配置失败：{}".format(exc))

    migrated = _deep_merge(DEFAULT_CONFIG, legacy_to_v2(raw))
    write_config(path, migrated)
    return backup
