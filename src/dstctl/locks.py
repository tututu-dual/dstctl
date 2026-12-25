"""Advisory file locks (fcntl.flock).

Two-level locking scheme used across dstctl:

* global lock  (``<state_root>/locks/global-operation.lock``)
    - shared    : all per-cluster lifecycle / data operations
    - exclusive : operations touching the shared DST installation (update)
* cluster lock (``<state_root>/locks/cluster-<name>.lock``)
    - exclusive : operations on one specific cluster

Locks are non-blocking by default: a conflict raises immediately instead of
queueing, so concurrent CLI invocations fail fast with a clear message.
"""

import fcntl
from contextlib import contextmanager
from pathlib import Path

from .errors import DSTCtlError


@contextmanager
def file_lock(path, label, shared=False, blocking=False):
    """Hold an exclusive (default) or shared advisory lock on *path*.

    :param path: lock file location; parent directories are created.
    :param label: human-readable operation name used in the conflict message.
    :param shared: acquire a shared (read) lock instead of exclusive.
    :param blocking: wait for the lock instead of failing immediately.
    :raises DSTCtlError: the lock is held by another process.
    """
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DSTCtlError("无法创建锁目录 {}：{}".format(path.parent, exc))

    operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    if not blocking:
        operation |= fcntl.LOCK_NB

    try:
        fd = open(path, "a+")
    except OSError as exc:
        raise DSTCtlError("无法打开锁文件 {}：{}".format(path, exc))

    try:
        try:
            fcntl.flock(fd.fileno(), operation)
        except OSError:
            raise DSTCtlError(
                "另一个任务正在执行（{}），请稍后重试。".format(label)
            )
        yield
    finally:
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
        finally:
            fd.close()
