"""dstctl's own logging: console + rotating file."""

import logging
import logging.handlers
import sys
from pathlib import Path

LOG_FORMAT = "[%(asctime)s][%(levelname)s] %(message)s"


def setup_logging(config, verbose=False):
    """Configure the ``dstctl`` logger.

    Console handler prints INFO (DEBUG with --verbose); a RotatingFileHandler
    (5 MB x 5) keeps a full DEBUG history under ``paths.log_root/dstctl.log``.
    If the log directory cannot be created, logging continues on console only.
    """
    logger = logging.getLogger("dstctl")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(formatter)
    logger.addHandler(console)

    log_dir = expand_log_dir(config)
    try:
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                log_dir / "dstctl.log", maxBytes=5 * 1024 * 1024, backupCount=5,
                encoding="utf-8",
            )
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
    except OSError as exc:
        logger.warning("日志目录不可用，仅输出到终端：%s", exc)

    return logger


def expand_log_dir(config):
    """Resolve paths.log_root, or None when unset/unusable."""
    value = config.get("paths", {}).get("log_root")
    if not value:
        return None
    try:
        return Path(value).expanduser().resolve()
    except OSError:
        return None
