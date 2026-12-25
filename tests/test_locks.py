"""fcntl file locks: exclusive conflicts, shared compatibility (T02)."""

import multiprocessing
import unittest

from dstctl.errors import DSTCtlError
from dstctl.locks import file_lock

from .helpers import TempEnv


def _hold_lock(path, shared, queue):
    import os

    os.environ.pop("DSTCTL_CONFIG", None)
    try:
        with file_lock(path, "test", shared=shared):
            queue.put("locked")
            queue.get(timeout=10)  # wait for release signal
    except DSTCtlError:
        queue.put("conflict")
    except Exception:  # pragma: no cover
        queue.put("error")


class LockTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.lock_path = self.env.state_root / "locks" / "test.lock"

    def tearDown(self):
        self.env.cleanup()

    def test_exclusive_blocks_exclusive(self):
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        holder = ctx.Process(target=_hold_lock, args=(self.lock_path, False, queue))
        holder.start()
        self.assertEqual(queue.get(timeout=15), "locked")
        try:
            with self.assertRaises(DSTCtlError):
                with file_lock(self.lock_path, "test", shared=False):
                    pass
        finally:
            queue.put("release")
            holder.join(timeout=15)

    def test_shared_allows_shared(self):
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        holder = ctx.Process(target=_hold_lock, args=(self.lock_path, True, queue))
        holder.start()
        self.assertEqual(queue.get(timeout=15), "locked")
        try:
            with file_lock(self.lock_path, "test", shared=True):
                pass  # must not raise
        finally:
            queue.put("release")
            holder.join(timeout=15)

    def test_exclusive_blocks_shared(self):
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        holder = ctx.Process(target=_hold_lock, args=(self.lock_path, False, queue))
        holder.start()
        self.assertEqual(queue.get(timeout=15), "locked")
        try:
            with self.assertRaises(DSTCtlError):
                with file_lock(self.lock_path, "test", shared=True):
                    pass
        finally:
            queue.put("release")
            holder.join(timeout=15)

    def test_lock_creates_parent_dirs(self):
        nested = self.env.state_root / "deep" / "nested" / "x.lock"
        with file_lock(nested, "test"):
            self.assertTrue(nested.exists())
