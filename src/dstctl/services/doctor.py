"""Environment diagnostics (FR-029).

Every check returns (label, status, detail) with status OK / WARN / ERROR;
the CLI prints them as a table and exits 1 when any ERROR is present.
"""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import expand_path
from ..core.discovery import discover_clusters, discover_shards
from ..core.process import server_binary_path

OK = "OK"
WARN = "WARN"
ERROR = "ERROR"


def _check(checks, label, ok, detail=""):
    checks.append((label, OK if ok else ERROR, detail))


def collect(config, logger, version):
    """Run all environment checks."""
    checks = []

    # Python
    _check(
        checks, "Python 版本",
        sys.version_info >= (3, 9),
        platform.python_version(),
    )

    # tmux
    _check(
        checks, "tmux",
        shutil.which("tmux") is not None,
        shutil.which("tmux") or "未安装（apt install tmux）",
    )

    # SteamCMD
    try:
        from .steamcmd import resolve_steamcmd_path

        steamcmd = resolve_steamcmd_path(config)
        _check(checks, "SteamCMD", True, str(steamcmd))
    except Exception as exc:
        _check(checks, "SteamCMD", False, str(exc))

    # server binary
    try:
        binary = server_binary_path(
            config["server"]["install_dir"], config["server"]["architecture"]
        )
        binary = Path(binary).expanduser()
        if binary.is_file() and binary.stat().st_mode & 0o111:
            _check(checks, "DST 服务器二进制", True, str(binary))
        else:
            _check(checks, "DST 服务器二进制", False, "{} 不存在或不可执行（运行 dstctl update 安装）".format(binary))
    except Exception as exc:
        _check(checks, "DST 服务器二进制", False, str(exc))

    # game data directory (missing -> Error loading main.lua at startup)
    install_dir = Path(config["server"]["install_dir"]).expanduser()
    data_dir = install_dir / "data"
    if data_dir.is_dir():
        _check(checks, "DST 数据目录", True, str(data_dir))
    else:
        _check(checks, "DST 数据目录", False,
               "{} 不存在，服务器将无法启动（Error loading main.lua）".format(data_dir))

    # dynamic libraries
    binary = Path(
        server_binary_path(config["server"]["install_dir"], config["server"]["architecture"])
    ).expanduser()
    if binary.is_file():
        checks.append(_ldd_check(binary))
    else:
        checks.append(("动态库依赖", WARN, "服务器二进制不存在，跳过"))

    # cluster root
    cluster_root = expand_path(config["paths"]["cluster_root"])
    if cluster_root and cluster_root.is_dir():
        clusters = discover_clusters(cluster_root)
        if clusters:
            parts = []
            for name in clusters:
                try:
                    shards = discover_shards(cluster_root / name)
                    parts.append("{}（{} 个世界层）".format(name, len(shards)))
                except OSError:
                    parts.append(name)
            checks.append(("Cluster 目录", OK, "；".join(parts)))
        else:
            checks.append(("Cluster 目录", WARN, "{} 存在但没有发现 Cluster".format(cluster_root)))
    else:
        checks.append(("Cluster 目录", ERROR, "{} 不存在（检查 paths.cluster_root）".format(cluster_root)))

    # state dir writable
    state_root = expand_path(config["paths"]["state_root"])
    try:
        state_root.mkdir(parents=True, exist_ok=True)
        probe = state_root / ".write-test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        checks.append(("状态目录", OK, str(state_root)))
    except OSError as exc:
        checks.append(("状态目录", ERROR, "{} 不可写：{}".format(state_root, exc)))

    # backup dir
    backup_root = expand_path(config["paths"]["backup_root"])
    if backup_root and backup_root.is_dir():
        checks.append(("备份目录", OK, str(backup_root)))
    else:
        checks.append(("备份目录", WARN, "{} 不存在（首次备份时自动创建）".format(backup_root)))

    # disk space
    for label, path in (
        ("Cluster 磁盘空间", cluster_root),
        ("安装目录磁盘空间", Path(config["server"]["install_dir"]).expanduser()),
    ):
        try:
            usage = shutil.disk_usage(path)
            free_gb = usage.free / (1024 ** 3)
            if free_gb < 2:
                checks.append((label, ERROR, "剩余 {:.1f} GB".format(free_gb)))
            elif free_gb < 10:
                checks.append((label, WARN, "剩余 {:.1f} GB".format(free_gb)))
            else:
                checks.append((label, OK, "剩余 {:.1f} GB".format(free_gb)))
        except OSError:
            checks.append((label, WARN, "无法统计（目录不存在？）"))

    # managed sessions
    try:
        from ..core.runtime import TmuxBackend

        backend = TmuxBackend(config["runtime"]["tmux_socket"], logger)
        sessions = backend.list_sessions()
        if sessions:
            checks.append(("tmux 会话", OK, "{} 个会话：{}".format(len(sessions), "、".join(sessions))))
        else:
            checks.append(("tmux 会话", OK, "无运行中的会话"))
    except Exception as exc:
        checks.append(("tmux 会话", WARN, str(exc)))

    checks.append(("dstctl 版本", OK, version))
    return checks


def _ldd_check(binary):
    """Look for unresolved dynamic libraries via ldd."""
    try:
        result = subprocess.run(
            ["ldd", str(binary)], capture_output=True, text=True, timeout=30
        )
    except FileNotFoundError:
        return ("动态库依赖", WARN, "未找到 ldd，跳过检查")
    except (subprocess.TimeoutExpired, OSError) as exc:
        return ("动态库依赖", WARN, "ldd 失败：{}".format(exc))
    missing = [
        line.strip() for line in result.stdout.splitlines() if "not found" in line
    ]
    if missing:
        return ("动态库依赖", ERROR, "缺少库：{}".format("；".join(missing)))
    return ("动态库依赖", OK, "依赖完整")
