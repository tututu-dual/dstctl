"""World settings service: safe read/edit of leveldataoverride.lua.

Write pipeline (FR-012): locks (held by the manager) -> cluster-stopped
check -> parse -> validate -> build candidate source -> re-parse candidate
-> auto-backup the original -> atomic replace (mkstemp + fsync + chmod +
os.replace + parent-dir fsync) -> prune config backups.  On any failure
the original file is untouched and the backup remains.

Config backups (FR-018) live separately from full cluster backups:
``<backup_root>/config/<cluster>/<world>/leveldataoverride-<stamp>.lua``
"""

import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from ..errors import DSTCtlError, LuaConfigError, NotFoundError
from .definitions import DefinitionRegistry
from .discovery import validate_layer_name
from .lua_parser import LuaConfigDocument, coerce_value, lua_literal

CONFIG_BACKUP_RE = re.compile(r"^leveldataoverride-\d{8}-\d{6}(?:-\d{6})?\.lua$")


class WorldSettingsService:
    def __init__(self, cluster_root, backup_root, ensure_cluster_stopped,
                 definitions_root=None, retention=10, logger=None):
        self.cluster_root = Path(cluster_root)
        self.backup_root = Path(backup_root)
        self.ensure_cluster_stopped = ensure_cluster_stopped
        self.retention = retention
        self.logger = logger
        self.registry = DefinitionRegistry(definitions_root).load()

    # ------------------------------------------------------------- paths

    def _cluster_dir(self, cluster):
        from ..core.discovery import cluster_path

        return cluster_path(self.cluster_root, cluster)

    def config_path(self, cluster, layer):
        """Safety-checked path of a layer's leveldataoverride.lua.

        Refuses symlinks at every level and paths escaping the cluster.
        """
        validate_layer_name(layer)
        cluster_dir = self._cluster_dir(cluster)
        raw = cluster_dir / layer
        if raw.is_symlink():
            raise NotFoundError("世界层是符号链接，已拒绝访问：{}".format(raw))
        layer_dir = raw.resolve()
        if layer_dir.parent != cluster_dir or not layer_dir.is_dir():
            raise NotFoundError("世界层不存在：{}".format(raw))
        path = layer_dir / "leveldataoverride.lua"
        if path.is_symlink():
            raise NotFoundError("配置文件是符号链接，已拒绝访问：{}".format(path))
        return path

    # ------------------------------------------------------------ reading

    def settings(self, cluster, layer, category=None, known_only=False):
        """All settings of one layer, enriched from the definition registry."""
        path = self.config_path(cluster, layer)
        if not path.is_file():
            raise NotFoundError("世界配置文件不存在：{}".format(path))
        document = LuaConfigDocument.parse_file(path)
        items = []
        for setting in document.settings():
            definition = self.registry.get(setting.key)
            if category and definition["category"] != category:
                continue
            if known_only and not self.registry.known(setting.key):
                continue
            items.append({
                "key": setting.key,
                "value": setting.value,
                "type": setting.type_name,
                "name": definition["name"],
                "category": definition["category"],
                "description": definition.get("description", ""),
                "options": definition.get("options"),
                "default": definition.get("default"),
                "apply_scope": definition["apply_scope"],
                "known": self.registry.known(setting.key),
            })
        return items

    # ------------------------------------------------------------ editing

    def preview_set(self, cluster, layer, key, raw_value=None, use_default=False):
        """Old value, new literal and new python value for one edit."""
        path = self.config_path(cluster, layer)
        document = LuaConfigDocument.parse_file(path)
        node = document.setting_node(key)

        if use_default:
            definition = self.registry.get(key)
            new_value = definition.get("default")
            if new_value is None:
                raise LuaConfigError("设置 {} 在定义库中没有默认值。".format(key))
        else:
            new_value = coerce_value(node.kind, raw_value)
        # a no-op edit must never fail validation: the file's current value
        # may legitimately predate the definition's option list
        if new_value != node.value:
            self.registry.validate(key, new_value)
        new_literal = lua_literal(new_value)
        return document, node, new_value, new_literal

    def set_setting(self, cluster, layer, key, raw_value=None, use_default=False):
        """Apply one edit; returns the config backup path (None if unchanged)."""
        self.ensure_cluster_stopped(cluster)
        path = self.config_path(cluster, layer)
        document, node, new_value, new_literal = self.preview_set(
            cluster, layer, key, raw_value, use_default
        )
        updated = document.replace_setting(key, new_literal)

        # the candidate must parse again before anything is written
        LuaConfigDocument(updated)
        if updated == document.source:
            return None

        backup_path = self._backup_config(cluster, layer, path)
        self._atomic_replace(path, updated)
        self._prune_config_backups(cluster, layer)
        if self.logger:
            self.logger.info(
                "已修改 %s/%s 的设置 %s（备份：%s）", cluster, layer, key, backup_path
            )
        return backup_path

    def restore_default(self, cluster, layer, key):
        """Reset one setting to its definition default (FR-034)."""
        return self.set_setting(cluster, layer, key, use_default=True)

    # ------------------------------------------------------- config backups

    def _backup_dir(self, cluster, layer):
        return self.backup_root / "config" / cluster / layer

    def _backup_config(self, cluster, layer, path):
        """Copy the original file into the config backup area (FR-018)."""
        backup_dir = self._backup_dir(cluster, layer)
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / "leveldataoverride-{}.lua".format(
                datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            )
            shutil.copy2(path, backup)
        except OSError as exc:
            raise DSTCtlError(
                "修改前自动备份失败（{}），已中止，配置文件未改动。".format(exc)
            )
        return backup

    def config_backups(self, cluster, layer):
        """All config backups for one layer, newest first."""
        backup_dir = self._backup_dir(cluster, layer)
        if not backup_dir.is_dir():
            return []
        backups = []
        for path in sorted(backup_dir.iterdir()):
            if path.is_file() and CONFIG_BACKUP_RE.fullmatch(path.name):
                try:
                    backups.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        backups.sort(reverse=True)
        return [path for _mtime, path in backups]

    def rollback_config(self, cluster, layer, backup_path):
        """Restore a layer config from a config backup."""
        self.ensure_cluster_stopped(cluster)
        target = self.config_path(cluster, layer)
        backup = Path(backup_path)
        if not backup.is_file():
            raise NotFoundError("配置备份不存在：{}".format(backup))
        expected_dir = self._backup_dir(cluster, layer).resolve()
        if backup.resolve().parent != expected_dir:
            raise NotFoundError("配置备份不在该世界层的备份目录中：{}".format(backup))
        document = LuaConfigDocument.parse_file(backup)
        if not document.is_editable():
            raise LuaConfigError("备份文件不含 overrides 表，无法回滚。")
        # safety net: back up the current file before overwriting it
        self._backup_config(cluster, layer, target)
        with open(backup, "r", encoding="utf-8", newline="") as handle:
            content = handle.read()  # newline="" keeps CRLF byte-exact
        self._atomic_replace(target, content)
        if self.logger:
            self.logger.info("已回滚 %s/%s 的配置：%s", cluster, layer, backup_path)
        return target

    def _prune_config_backups(self, cluster, layer):
        if self.retention <= 0:
            return
        backups = self.config_backups(cluster, layer)
        for path in backups[self.retention:]:
            try:
                path.unlink()
            except OSError:
                pass

    @staticmethod
    def _atomic_replace(path, content):
        """Same-directory temp file + fsync + chmod + os.replace (FR-012)."""
        path = Path(path)
        original_mode = None
        try:
            original_mode = path.stat().st_mode & 0o777
        except OSError:
            pass
        fd, tmp_name = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if original_mode is not None:
                os.chmod(tmp_name, original_mode)
            os.replace(tmp_name, path)
            try:
                dir_fd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise DSTCtlError("写入配置文件失败（{}），原文件未改动。".format(exc))
