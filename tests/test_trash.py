"""Recycle bin: trash/restore/purge, manifest v1 compat, protections (T14)."""

import json
import shutil
import unittest

from dstctl.errors import DSTCtlError, NotFoundError, SafetyError
from dstctl.services.trash import (
    TRASH_ID_RE,
    list_trashed,
    purge_trash,
    restore_trash,
    trash_cluster,
    trash_root,
)

from .helpers import TempEnv


class TrashTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.cluster = self.env.make_cluster("Cluster_A")
        (self.cluster / "Master" / "world.txt").write_text("存档", encoding="utf-8")

    def tearDown(self):
        self.env.cleanup()

    def test_trash_restore_cycle(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        self.assertRegex(trash_id, TRASH_ID_RE)
        self.assertFalse(self.cluster.exists())
        entry = trash_root(self.env.cluster_root) / trash_id
        self.assertTrue((entry / "manifest.json").is_file())
        self.assertTrue((entry / "cluster" / "Master" / "world.txt").is_file())
        manifest = json.loads((entry / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["cluster_name"], "Cluster_A")
        self.assertEqual(manifest["original_path"], str(self.cluster))
        self.assertEqual(manifest["tool_version"], "test")

        entries = list_trashed(self.env.cluster_root)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0].valid)
        self.assertEqual(entries[0].cluster_name, "Cluster_A")

        restored = restore_trash(self.env.cluster_root, trash_id)
        self.assertEqual(restored, self.cluster)
        self.assertEqual(
            (self.cluster / "Master" / "world.txt").read_text(encoding="utf-8"), "存档"
        )
        self.assertFalse(entry.exists())
        self.assertEqual(list_trashed(self.env.cluster_root), [])

    def test_restore_refuses_overwrite(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        self.env.make_cluster("Cluster_A")  # same name reappears
        with self.assertRaises(SafetyError) as caught:
            restore_trash(self.env.cluster_root, trash_id)
        self.assertIn("禁止覆盖", str(caught.exception))

    def test_purge_removes_only_the_entry(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        outside = self.env.root / "keep-me.txt"
        outside.write_text("独立文件", encoding="utf-8")
        purge_trash(self.env.cluster_root, trash_id)
        self.assertFalse((trash_root(self.env.cluster_root) / trash_id).exists())
        self.assertTrue(outside.exists())

    def test_purge_does_not_follow_symlinks(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        entry = trash_root(self.env.cluster_root) / trash_id
        sentinel_dir = self.env.root / "sentinel"
        sentinel_dir.mkdir()
        sentinel = sentinel_dir / "important.txt"
        sentinel.write_text("不能删", encoding="utf-8")
        (entry / "cluster" / "escape-link").symlink_to(sentinel_dir, target_is_directory=True)
        purge_trash(self.env.cluster_root, trash_id)
        self.assertTrue(sentinel.exists())  # untouched

    def test_legacy_v1_manifest_is_readable(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        entry = trash_root(self.env.cluster_root) / trash_id
        legacy = {
            "schema_version": 1,
            "cluster_name": "Cluster_A",
            "trashed_at": "2024-01-01T00:00:00+08:00",
            "tool_version": "2.0.0-alpha.3",
        }
        (entry / "manifest.json").write_text(json.dumps(legacy), encoding="utf-8")
        entries = list_trashed(self.env.cluster_root)
        self.assertEqual(entries[0].original_path, str(self.cluster))
        restored = restore_trash(self.env.cluster_root, trash_id)
        self.assertEqual(restored, self.cluster)

    def test_symlinked_cluster_refused(self):
        target = self.env.root / "real-cluster"
        target.mkdir()
        # replace the real cluster with a symlink pointing elsewhere
        shutil.rmtree(self.cluster)
        link = self.env.cluster_root / "Cluster_A"
        link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(NotFoundError):
            trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        self.assertTrue(target.is_dir())

    def test_invalid_trash_id_rejected(self):
        for bad in ("../Cluster_A", "Cluster_A--20240101-120000", "x", ""):
            with self.assertRaises(NotFoundError):
                restore_trash(self.env.cluster_root, bad)
            with self.assertRaises(NotFoundError):
                purge_trash(self.env.cluster_root, bad)

    def test_corrupted_manifest_shows_invalid_and_cannot_purge(self):
        trash_id = trash_cluster(self.env.cluster_root, "Cluster_A", "test")
        entry = trash_root(self.env.cluster_root) / trash_id
        (entry / "manifest.json").write_text("{broken", encoding="utf-8")
        entries = list_trashed(self.env.cluster_root)
        self.assertFalse(entries[0].valid)
        with self.assertRaises(DSTCtlError):
            purge_trash(self.env.cluster_root, trash_id)
        # data survives
        self.assertTrue((entry / "cluster").is_dir())

    def test_missing_entry_raises(self):
        with self.assertRaises(NotFoundError):
            restore_trash(self.env.cluster_root, "Cluster_X--20240101-120000-abcdef12")
