"""Backup restore: full cycle, replace+auto-backup, malicious archives (T13)."""

import io
import tarfile
import unittest
from pathlib import Path
from unittest import mock

from dstctl.errors import DSTCtlError, SafetyError
from dstctl.services.backup import create_backup
from dstctl.services.restore import execute_restore, inspect_backup

from .helpers import TempEnv


class FakeLogger:
    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def debug(self, *a, **k):
        pass


def _write_tar(path, members):
    """members: list of (name, kind, content) with kind in file/dir/symlink/hard/fifo."""
    with tarfile.open(path, "w:gz") as archive:
        for name, kind, content in members:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            elif kind == "file":
                data = content.encode("utf-8")
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = content
                archive.addfile(info)
            elif kind == "hard":
                info.type = tarfile.LNKTYPE
                info.linkname = content
                archive.addfile(info)
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
                archive.addfile(info)


class RestoreTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.cluster = self.env.make_cluster("Cluster_A")
        (self.cluster / "Master" / "world.txt").write_text("原始内容", encoding="utf-8")
        (self.cluster / "Master" / "leveldataoverride.lua").write_text(
            "return { overrides = { winter = \"default\" } }", encoding="utf-8"
        )

    def tearDown(self):
        self.env.cleanup()

    def _backup(self, name="Cluster_A"):
        return create_backup(self.cluster, self.env.backup_root, name, 10, "test")

    def _plan(self, archive, replace=False):
        return inspect_backup(archive, self.env.cluster_root, replace=replace, logger=FakeLogger())

    def test_full_cycle_restore_after_delete(self):
        archive = self._backup()
        import shutil

        shutil.rmtree(self.cluster)
        plan = self._plan(archive)
        target = execute_restore(plan, FakeLogger())
        self.assertTrue(target.is_dir())
        self.assertEqual(
            (target / "Master" / "world.txt").read_text(encoding="utf-8"), "原始内容"
        )
        self.assertEqual(
            (target / "Master" / "leveldataoverride.lua").read_text(encoding="utf-8"),
            "return { overrides = { winter = \"default\" } }",
        )

    def test_replace_flow_auto_backs_up_current(self):
        archive = self._backup()
        (self.cluster / "Master" / "world.txt").write_text("被覆盖的内容", encoding="utf-8")
        (self.cluster / "Master" / "newfile.txt").write_text("x", encoding="utf-8")

        plan = self._plan(archive, replace=True)
        target = execute_restore(plan, FakeLogger(), auto_backup_path=Path("/fake/auto.tar.gz"))
        self.assertEqual(
            (target / "Master" / "world.txt").read_text(encoding="utf-8"), "原始内容"
        )
        self.assertFalse((target / "Master" / "newfile.txt").exists())
        # staging cleaned up after successful replace
        self.assertFalse(plan.staging.exists())

    def test_restore_refuses_existing_target_without_replace(self):
        archive = self._backup()
        with self.assertRaises(SafetyError) as caught:
            self._plan(archive)
        self.assertIn("--replace", str(caught.exception))

    def test_checksum_mismatch_refused(self):
        archive = self._backup()
        sidecar = Path(str(archive) + ".sha256")
        sidecar.write_text("0" * 64 + "  " + archive.name + "\n", encoding="ascii")
        with self.assertRaises(SafetyError):
            self._plan(archive)

    def test_rollback_on_failed_verification(self):
        archive = self._backup()
        (self.cluster / "Master" / "world.txt").write_text("恢复前的内容", encoding="utf-8")
        plan = self._plan(archive, replace=True)
        with mock.patch("dstctl.services.restore._verify", side_effect=SafetyError("验证失败")):
            with self.assertRaises(DSTCtlError) as caught:
                execute_restore(plan, FakeLogger(), auto_backup_path=Path("/fake/auto.tar.gz"))
        self.assertIn("已回滚", str(caught.exception))
        # the pre-restore data is back in place
        self.assertEqual(
            (self.cluster / "Master" / "world.txt").read_text(encoding="utf-8"),
            "恢复前的内容",
        )


class MaliciousArchiveTest(unittest.TestCase):
    """Path traversal and symlink escape attacks must all be refused."""

    def setUp(self):
        self.env = TempEnv()
        self.backup_root = self.env.backup_root

    def tearDown(self):
        self.env.cleanup()

    def _rejected(self, members, message_part):
        archive = self.backup_root / "Cluster_A-20240101-120000.tar.gz"
        _write_tar(archive, members)
        with self.assertRaises(SafetyError) as caught:
            inspect_backup(archive, self.env.cluster_root, logger=FakeLogger())
        self.assertIn(message_part, str(caught.exception))

    def test_path_traversal_rejected(self):
        self._rejected([("../evil.txt", "file", "x")], "路径穿越")

    def test_absolute_path_rejected(self):
        self._rejected([("/tmp/evil.txt", "file", "x")], "非法路径")

    def test_member_outside_top_dir_rejected(self):
        self._rejected([("Cluster_A/Master/../../evil", "file", "x")], "路径穿越")

    def test_symlink_escape_rejected(self):
        self._rejected(
            [("Cluster_A/link", "symlink", "/etc/passwd")], "符号链接"
        )

    def test_symlink_relative_escape_rejected(self):
        self._rejected(
            [("Cluster_A/link", "symlink", "../../etc/passwd")], "符号链接"
        )

    def test_file_under_symlink_rejected(self):
        self._rejected(
            [
                ("Cluster_A/sub", "symlink", "/tmp"),
                ("Cluster_A/sub/evil", "file", "x"),
            ],
            "符号链接",
        )

    def test_hardlink_rejected(self):
        self._rejected(
            [
                ("Cluster_A/Master", "dir", ""),
                ("Cluster_A/hard", "hard", "Cluster_A/Master"),
            ],
            "硬链接",
        )

    def test_fifo_rejected(self):
        self._rejected([("Cluster_A/pipe", "fifo", "")], "成员类型")

    def test_garbage_archive_rejected(self):
        archive = self.backup_root / "Cluster_A-20240101-120000.tar.gz"
        archive.write_bytes(b"garbage")
        with self.assertRaises(SafetyError):
            inspect_backup(archive, self.env.cluster_root, logger=FakeLogger())

    def test_benign_symlink_inside_cluster_is_allowed(self):
        archive = self.backup_root / "Cluster_A-20240101-120000.tar.gz"
        _write_tar(
            archive,
            [
                ("Cluster_A/Master", "dir", ""),
                ("Cluster_A/Master/world.txt", "file", "x"),
                ("Cluster_A/Master/link.txt", "symlink", "world.txt"),
            ],
        )
        plan = inspect_backup(archive, self.env.cluster_root, logger=FakeLogger())
        target = execute_restore(plan, FakeLogger())
        self.assertTrue((target / "Master" / "link.txt").is_symlink())
        self.assertEqual(
            (target / "Master" / "link.txt").resolve(), (target / "Master" / "world.txt").resolve()
        )
