"""dstctl entry point: parse args, load config, dispatch to handlers.

Exit codes: 0 success, 1 doctor findings, 2 user-facing error, 130 Ctrl-C.
"""

import sys

from . import __version__
from .cli import build_parser
from .commands import backup_restore, cluster_admin, lifecycle, maintenance
from .commands import server_config, status, system, ui, worlds

# Importing the command modules runs their @handler decorators, which is
# what populates HANDLERS.  The reference below documents that intent.
_COMMAND_MODULES = (
    backup_restore, cluster_admin, lifecycle, maintenance,
    server_config, status, system, ui, worlds,
)
from .commands.base import CommandContext, get_handler
from .config import default_config_path, initialize_config, load_config
from .errors import DSTCtlError
from .logging_setup import setup_logging


def _run_completion(args, config):
    """Serve shell-completion callbacks; return exit code or None."""
    if getattr(args, "_complete_clusters", False):
        from .core.discovery import discover_clusters
        from .config import expand_path

        root = expand_path(config["paths"]["cluster_root"]) if config else None
        names = discover_clusters(root) if root else []
        print("\n".join(names))
        return 0
    if getattr(args, "_complete_worlds", False):
        from .config import expand_path
        from .core.discovery import cluster_path, discover_shards

        if not config:
            return 0
        try:
            path = cluster_path(expand_path(config["paths"]["cluster_root"]), args._complete_worlds)
            print("\n".join(layer.name for layer in discover_shards(path)))
        except DSTCtlError:
            pass
        return 0
    if getattr(args, "_complete_trash", False):
        if config:
            from .config import expand_path
            from .services.trash import list_trashed

            root = expand_path(config["paths"]["cluster_root"])
            try:
                print("\n".join(entry.trash_id for entry in list_trashed(root)))
            except DSTCtlError:
                pass
        return 0
    return None


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        print("dstctl {}".format(__version__))
        return 0

    # Completion callbacks may run with or without a config file.
    try:
        config = load_config(args.config or default_config_path())
    except DSTCtlError:
        config = None
    completed = _run_completion(args, config)
    if completed is not None:
        return completed

    command = getattr(args, "command", None)
    action = getattr(args, "action", None)

    if command is None:
        parser.print_help()
        return 0

    # `config init` / `init` must work without an existing config file.
    if (command == "config" and action == "init") or command == "init":
        path = args.config or default_config_path()
        try:
            _path, config = initialize_config(path, args.force)
        except DSTCtlError as exc:
            print("错误：{}".format(exc), file=sys.stderr)
            return 2
        print("已生成配置文件：{}".format(path))
        print("  服务器安装目录：{}".format(config["server"]["install_dir"]))
        print("  SteamCMD：{}".format(config["server"]["steamcmd"]))
        print("  Cluster 根目录：{}".format(config["paths"]["cluster_root"]))
        print("  备份目录：{}".format(config["paths"]["backup_root"]))
        print("其余设置可在配置文件中修改；运行 `dstctl doctor` 验证环境。")
        return 0

    if config is None:
        print("错误：无法加载配置文件 {}".format(args.config or default_config_path()), file=sys.stderr)
        print("提示：运行 `dstctl config init` 生成默认配置，或 `dstctl config migrate` 迁移 1.x 配置。", file=sys.stderr)
        return 2

    logger = setup_logging(config, args.verbose)
    ctx = CommandContext(
        config=config, logger=logger, version=__version__, args=args,
        config_path=args.config or default_config_path(),
    )

    handler = get_handler(command, action)
    if handler is None:
        print("错误：命令 `{}` 尚未实现。".format(command), file=sys.stderr)
        return 2

    try:
        _pre_check_monitor(config, command, ctx, logger)
        _pre_check_update(command, ctx, logger)
        return handler(ctx)
    except DSTCtlError as exc:
        logger.error("%s", exc)
        print("错误：{}".format(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    finally:
        # Close dstctl's own handlers on every exit path: frees the log
        # file (no ResourceWarning in tests) without touching a host
        # application's logging configuration when dstctl is embedded.
        for handler in list(logger.handlers):
            handler.close()


def _pre_check_monitor(config, command, ctx, logger):
    """Opportunistic anomaly sweep before a command runs (FR-025).

    Purely informational: alerts are printed to stderr and never block or
    fail the command itself.
    """
    if not config.get("monitor", {}).get("enabled", True):
        return
    if command in ("config", "hook", "mod-settings", "init", "uninstall",
                   "doctor", "monitor", "ui"):
        return
    try:
        for alert in ctx.manager.monitor_check():
            target = "{}{}".format(alert.cluster, "/" + alert.shard if alert.shard else "")
            print("提示：检测到异常 [{}] {}：{}".format(alert.kind, target, alert.detail), file=sys.stderr)
    except Exception:
        logger.debug("monitor 预检失败", exc_info=True)


def _pre_check_update(command, ctx, logger):
    """Throttled version check before a command runs (FR-028 扩展).

    The network is hit at most once per update.check_interval_hours; the
    result only produces a hint, never an automatic update.
    """
    if command in ("config", "hook", "mod-settings", "init", "uninstall",
                   "doctor", "monitor", "ui", "logs", "update", "upgrade",
                   "check-update", "stop"):
        return
    try:
        result = ctx.manager.periodic_update_check()
    except Exception:
        logger.debug("更新预检失败", exc_info=True)
        return
    if result and result[0] == "UPDATE_AVAILABLE":
        print(
            "提示：服务器有新版本 {} -> {}（`dstctl upgrade` 可一条龙升级）".format(
                result[1], result[2]
            ),
            file=sys.stderr,
        )
