"""Cluster and world layer discovery rules (T03 / FR-001/005/006)."""

import unittest

from dstctl.core.discovery import (
    discover_clusters,
    discover_shards,
    cluster_path,
    validate_cluster_name,
    validate_layer_name,
)
from dstctl.errors import NotFoundError

from .helpers import TempEnv


class ClusterDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()

    def tearDown(self):
        self.env.cleanup()

    def test_finds_valid_clusters(self):
        self.env.make_cluster("Cluster_A")
        self.env.make_cluster("Cluster_B", shards=("Master",))
        names = discover_clusters(self.env.cluster_root)
        self.assertEqual(names, ["Cluster_A", "Cluster_B"])

    def test_skips_dir_without_master(self):
        (self.env.cluster_root / "NotACluster").mkdir()
        (self.env.cluster_root / "NotACluster" / "README.txt").write_text("x")
        self.assertEqual(discover_clusters(self.env.cluster_root), [])

    def test_skips_symlinked_cluster(self):
        real = self.env.make_cluster("RealCluster")
        (self.env.cluster_root / "FakeLink").symlink_to(real, target_is_directory=True)
        names = discover_clusters(self.env.cluster_root)
        self.assertEqual(names, ["RealCluster"])

    def test_skips_invalid_names(self):
        self.env.make_cluster("good_name.1-2")
        self.env.make_cluster("带中文名")
        names = discover_clusters(self.env.cluster_root)
        self.assertEqual(names, ["good_name.1-2"])

    def test_cluster_path_rejects_escape(self):
        with self.assertRaises(NotFoundError):
            cluster_path(self.env.cluster_root, "../outside")
        with self.assertRaises(NotFoundError):
            cluster_path(self.env.cluster_root, "missing")

    def test_validate_cluster_name(self):
        with self.assertRaises(NotFoundError):
            validate_cluster_name("bad/name")
        self.assertEqual(validate_cluster_name("ok.Cluster-1"), "ok.Cluster-1")


class ShardDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()

    def tearDown(self):
        self.env.cleanup()

    def test_discovers_arbitrary_layers(self):
        cluster = self.env.make_cluster("Cluster_A", shards=("Master", "Caves", "MoonIsland", "CustomWorld"))
        layers = discover_shards(cluster)
        self.assertEqual([layer.name for layer in layers],
                         ["Caves", "CustomWorld", "Master", "MoonIsland"])
        master = next(layer for layer in layers if layer.name == "Master")
        self.assertTrue(master.has_server_ini)

    def test_single_marker_is_enough(self):
        cluster = self.env.make_cluster("Cluster_A", shards=("Master",))
        mod_layer = cluster / "ModWorld"
        mod_layer.mkdir()
        (mod_layer / "leveldataoverride.lua").write_text("return {}", encoding="utf-8")
        layers = discover_shards(cluster)
        self.assertIn("ModWorld", [layer.name for layer in layers])

    def test_plain_folder_is_not_a_layer(self):
        cluster = self.env.make_cluster("Cluster_A", shards=("Master",))
        (cluster / "notes").mkdir()
        (cluster / "notes" / "todo.txt").write_text("x")
        layers = discover_shards(cluster)
        self.assertEqual([layer.name for layer in layers], ["Master"])

    def test_symlinked_layer_skipped(self):
        cluster = self.env.make_cluster("Cluster_A", shards=("Master",))
        real = cluster / "Caves"
        real.mkdir()
        (real / "server.ini").write_text("x")
        (cluster / "CavesLink").symlink_to(real, target_is_directory=True)
        names = [layer.name for layer in discover_shards(cluster)]
        self.assertIn("Caves", names)          # the real directory is a layer
        self.assertNotIn("CavesLink", names)   # the symlink is not

    def test_validate_layer_name(self):
        for bad in ("", ".", "..", "a/b", "a\\b", "a\x00b"):
            with self.assertRaises(NotFoundError):
                validate_layer_name(bad)
        self.assertEqual(validate_layer_name("Mod层"), "Mod层")
