"""Backup creation, manifest, checksum, retention, legacy names (T12)."""

import tarfile
import unittest
from pathlib import Path

from dstctl.errors import DSTCtlError
from dstctl.services.backup import (
    create_backup,
    list_cluster_backups,
    parse_backup_name,
    read_backup_manifest,
    sha256_file,
    verify_backup_archive,
)

from .helpers import TempEnv


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.cluster = self.env.make_cluster("Cluster_A")
        (self.cluster / "Master" / "world.txt").write_text("存档内容", encoding="utf-8")
        (self.cluster / "Caves" / "data.bin").write_bytes(b"\x00\x01\x02" * 100)

    def tearDown(self):
        self.env.cleanup()

    def test_create_backup_produces_archive_and_sidecar(self):
        path = create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        self.assertTrue(path.is_file())
        sidecar = Path(str(path) + ".sha256")
        self.assertTrue(sidecar.is_file())
        self.assertEqual(
            sidecar.read_text(encoding="ascii").strip(),
            "{}  {}".format(sha256_file(path), path.name),
        )

    def test_archive_layout_and_manifest(self):
        path = create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        with tarfile.open(path, "r:gz") as archive:
            names = archive.getnames()
        self.assertEqual(names[0], "dstctl-manifest.json")
        self.assertIn("Cluster_A/Master/world.txt", names)
        self.assertIn("Cluster_A/Caves/data.bin", names)
        # every member lives under the cluster top dir (except the manifest)
        for name in names[1:]:
            self.assertTrue(name == "Cluster_A" or name.startswith("Cluster_A/"))

        manifest = read_backup_manifest(path)
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["cluster_name"], "Cluster_A")
        # cluster.ini + 2x server.ini (fixture) + world.txt + data.bin
        self.assertEqual(manifest["file_count"], 5)
        self.assertGreater(manifest["total_bytes"], 0)
        self.assertEqual(len(manifest["files"]), 5)

    def test_verify_backup_archive(self):
        path = create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        result = verify_backup_archive(path)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["sha256"], sha256_file(path))

    def test_corrupt_archive_fails_verification(self):
        path = create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        path.write_bytes(b"not a tar archive")
        result = verify_backup_archive(path)
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_checksum_mismatch_detected(self):
        path = create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        result = verify_backup_archive(path, checksum="0" * 64)
        self.assertFalse(result["ok"])
        self.assertIn("SHA256", result["error"])

    def test_retention_prunes_old_backups(self):
        for _ in range(3):
            create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        self.assertEqual(len(list_cluster_backups(self.env.backup_root, "Cluster_A")), 3)
        create_backup(self.cluster, self.env.backup_root, "Cluster_A", 3, "test")
        self.assertEqual(len(list_cluster_backups(self.env.backup_root, "Cluster_A")), 3)

    def test_legacy_second_precision_names_are_listed(self):
        create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        legacy = self.env.backup_root / "Cluster_A-20200101-123456.tar.gz"
        legacy.write_bytes(b"fake")
        self.assertEqual(len(list_cluster_backups(self.env.backup_root, "Cluster_A")), 2)

    def test_other_clusters_are_not_listed(self):
        create_backup(self.cluster, self.env.backup_root, "Cluster_A", 10, "test")
        other = self.env.make_cluster("Cluster_B")
        create_backup(other, self.env.backup_root, "Cluster_B", 10, "test")
        self.assertEqual(len(list_cluster_backups(self.env.backup_root, "Cluster_A")), 1)

    def test_parse_backup_name(self):
        self.assertEqual(
            parse_backup_name("My.Cluster-20240101-120000-123456.tar.gz"),
            ("My.Cluster", "20240101-120000-123456"),
        )
        self.assertEqual(
            parse_backup_name("My.Cluster-20240101-120000.tar.gz"),
            ("My.Cluster", "20240101-120000"),
        )
        self.assertIsNone(parse_backup_name("random.tar.gz"))
        self.assertIsNone(parse_backup_name("../evil.tar.gz"))

    def test_backup_missing_cluster_fails(self):
        with self.assertRaises(DSTCtlError):
            create_backup(self.env.root / "nope", self.env.backup_root, "X", 10, "test")
