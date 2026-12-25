"""Shared test helpers: real directory fixtures on temp filesystems."""

import json
import os
import tempfile
from pathlib import Path


class TempEnv:
    """A temp directory carrying config/state/cluster/backup roots.

    All tests that touch real files build on this so the suite exercises
    actual filesystem behaviour (FRS: 涉及存档的功能必须真实文件测试).
    """

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="dstctl-test-"))
        self.cluster_root = self.root / "clusters"
        self.backup_root = self.root / "backups"
        self.state_root = self.root / "state"
        self.log_root = self.state_root / "logs"
        for path in (self.cluster_root, self.backup_root, self.state_root, self.log_root):
            path.mkdir(parents=True, exist_ok=True)

    def config_path(self):
        return self.root / "config.json"

    def write_config(self, overrides=None):
        config = make_config(
            cluster_root=self.cluster_root,
            backup_root=self.backup_root,
            state_root=self.state_root,
            log_root=self.log_root,
        )
        if overrides:
            config = deep_update(config, overrides)
        self.config_path().write_text(json.dumps(config, indent=2), encoding="utf-8")
        return config

    def make_cluster(self, name="TestCluster", shards=("Master", "Caves")):
        """Create a minimal valid cluster directory tree."""
        cluster = self.cluster_root / name
        (cluster / "cluster.ini").parent.mkdir(parents=True, exist_ok=True)
        (cluster / "cluster.ini").write_text("[GAMEPLAY]\n", encoding="utf-8")
        for shard in shards:
            layer = cluster / shard
            layer.mkdir(parents=True, exist_ok=True)
            (layer / "server.ini").write_text("[NETWORK]\n", encoding="utf-8")
        return cluster

    def cleanup(self):
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)


def make_config(cluster_root, backup_root, state_root, log_root):
    from dstctl.config import DEFAULT_CONFIG

    config = json.loads(json.dumps(DEFAULT_CONFIG))
    config["paths"].update(
        {
            "cluster_root": str(cluster_root),
            "backup_root": str(backup_root),
            "state_root": str(state_root),
            "log_root": str(log_root),
        }
    )
    return config


def deep_update(base, overrides):
    """Return a deep copy of *base* with *overrides* merged in (pure)."""
    import copy

    result = copy.deepcopy(base)

    def merge(target, patch):
        for key, value in patch.items():
            if key in target and isinstance(target[key], dict) and isinstance(value, dict):
                merge(target[key], value)
            else:
                target[key] = copy.deepcopy(value)

    merge(result, overrides)
    return result


def with_env(config_path):
    """Context manager setting DSTCTL_CONFIG for CLI-level tests."""

    class _Env:
        def __enter__(self):
            self._old = os.environ.get("DSTCTL_CONFIG")
            os.environ["DSTCTL_CONFIG"] = str(config_path)
            return self

        def __exit__(self, *exc):
            if self._old is None:
                os.environ.pop("DSTCTL_CONFIG", None)
            else:
                os.environ["DSTCTL_CONFIG"] = self._old

    return _Env()
