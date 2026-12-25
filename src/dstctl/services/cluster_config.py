"""Cluster-level configuration: cluster.ini and permission lists.

cluster.ini lives in the config cluster dir (cluster_root/<name>/cluster.ini)
and holds the server settings (max players, game mode, name, password…).
Edits are line-preserving: only the value text on the key's line changes,
comments and formatting survive; missing keys are appended to their section.
All changes take effect on the next start (apply_scope=next_start).

The permission lists (whitelist.txt / blocklist.txt / adminlist.txt) live in
the cluster folder itself (<persistent_storage_root>/<conf_dir>/<name>/ —
the dedicated server keeps configs, saves, lists and token in one directory)
and hold one KU_… Klei id per line.  They are read at runtime by the server,
so edits apply live.
"""

import os
import re
import tempfile
from pathlib import Path

from ..config import expand_path
from ..errors import DSTCtlError, NotFoundError

INI_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
INI_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$")
PERM_LIST_NAMES = ("whitelist", "blocklist", "adminlist")


def cluster_ini_path(cluster_dir):
    return Path(cluster_dir) / "cluster.ini"


def read_cluster_ini(path):
    """Parse cluster.ini into {section: {key: value}} with light typing."""
    path = Path(path)
    result = {}
    current = None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return result
    for line in lines:
        section = INI_SECTION_RE.match(line)
        if section:
            current = section.group(1)
            result.setdefault(current, {})
            continue
        entry = INI_KEY_RE.match(line)
        if entry and current is not None:
            value = entry.group(2).strip()
            result[current][entry.group(1)] = _coerce_ini_value(value)
    return result


def _coerce_ini_value(text):
    lowered = text.lower()
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def set_cluster_ini(path, section, key, value, logger=None):
    """Set one key in cluster.ini; preserves every other line byte-for-byte.

    Returns the backup path, or None when the value was unchanged.  A key
    missing from an existing section is inserted right below the section
    header; a missing section is appended at the end of the file.
    """
    path = Path(path)
    if not path.is_file():
        raise NotFoundError("cluster.ini 不存在：{}".format(path))
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)

    target_section_index = None  # last index where the [section] header appeared
    key_line_index = None
    in_target_section = False
    for index, line in enumerate(lines):
        section_match = INI_SECTION_RE.match(line.rstrip("\n"))
        if section_match:
            in_target_section = section_match.group(1) == section
            if in_target_section:
                target_section_index = index
            continue
        if in_target_section:
            entry = INI_KEY_RE.match(line.rstrip("\n"))
            if entry and entry.group(1) == key:
                key_line_index = index
                break

    new_text = _format_ini_value(value)
    if key_line_index is not None:
        entry = INI_KEY_RE.match(lines[key_line_index].rstrip("\n"))
        old_value = entry.group(2)
        if old_value.strip() == new_text.strip():
            return None  # unchanged
        lines[key_line_index] = (
            lines[key_line_index][: entry.start(2)] + new_text +
            lines[key_line_index][entry.end(2):]
        )
    else:
        # append a new key line after the section header (create the
        # section when it does not exist at all)
        if target_section_index is None:
            lines.append("\n[{}]\n".format(section))
            insert_at = len(lines)
        else:
            insert_at = target_section_index + 1
        lines.insert(insert_at, "{} = {}\n".format(key, new_text))

    backup = _write_backup(path, text)
    _atomic_write(path, "".join(lines))
    if logger:
        logger.info("已修改 cluster.ini：%s.%s = %s（备份：%s）", section, key, value, backup)
    return backup


def _format_ini_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _write_backup(path, original_text):
    """Config backup for cluster.ini, next to the backups area convention."""
    from datetime import datetime

    backup = path.with_name(
        "{}.{}.bak".format(path.name, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    )
    backup.write_text(original_text, encoding="utf-8")
    return backup


def _atomic_write(path, text):
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise DSTCtlError("写入失败（{}），原文件未改动。".format(exc))


# -------------------------------------------------------- permission lists

def storage_locations(config, cluster_root=None):
    """Split the cluster root into (persistent_storage_root, conf_dir).

    Per Klei's documented model the dedicated server resolves everything
    as ``<persistent_storage_root>/<conf_dir>/<cluster>/<shard>/``: the
    storage root is an ABSOLUTE base directory, conf_dir is a single
    directory NAME without slashes.  With an empty ``storage`` section
    both default to the cluster root's own parent and name, so a default
    config points straight at paths.cluster_root.
    """
    if cluster_root is None:
        cluster_root = expand_path(config["paths"]["cluster_root"])
    cluster_root = Path(cluster_root)
    storage = config.get("storage", {}) or {}
    if storage.get("persistent_storage_root"):
        root = expand_path(storage["persistent_storage_root"])
    else:
        root = cluster_root.parent
    if storage.get("conf_dir"):
        conf_dir = str(storage["conf_dir"]).strip()
        if "/" in conf_dir or conf_dir in (".", "..") or not conf_dir:
            raise DSTCtlError(
                "storage.conf_dir 只能是一个目录名（不能含 /）：{!r}。"
                "改根目录请用 storage.persistent_storage_root。".format(
                    storage["conf_dir"])
            )
    else:
        conf_dir = cluster_root.name
        if not conf_dir:
            raise DSTCtlError("集群根目录不是有效的目录路径：{}".format(cluster_root))
    return root, conf_dir


def save_cluster_dir(config, cluster):
    """The directory the game reads/writes for *cluster*.

    The DEDICATED server keeps everything in ONE folder: configs AND save
    data AND the permission lists AND the token all live in the cluster
    folder itself (``<persistent_storage_root>/<conf_dir>/<cluster>/``).
    dstctl writes the lists and the token to exactly that folder so the
    game picks them up.
    """
    root, conf_dir = storage_locations(config)
    return Path(root) / conf_dir / cluster


def perm_list_path(config, cluster, kind):
    if kind not in PERM_LIST_NAMES:
        raise DSTCtlError("未知名单类型：{}（可选 {}）".format(kind, "、".join(PERM_LIST_NAMES)))
    return save_cluster_dir(config, cluster) / "{}.txt".format(kind)


def read_perm_list(config, cluster, kind):
    """KU_ ids in the list, in file order."""
    path = perm_list_path(config, cluster, kind)
    if not path.is_file():
        return []
    ids = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry and entry not in ids:
            ids.append(entry)
    return ids


def add_perm(config, cluster, kind, ku_id):
    """Add one Klei id; returns False when it was already present."""
    ku_id = ku_id.strip()
    if not ku_id or " " in ku_id:
        raise DSTCtlError("无效的 Klei ID：{!r}（形如 KU_xxxxxxxx）".format(ku_id))
    ids = read_perm_list(config, cluster, kind)
    if ku_id in ids:
        return False
    ids.append(ku_id)
    _write_perm_list(config, cluster, kind, ids)
    return True


def remove_perm(config, cluster, kind, ku_id):
    """Remove one Klei id; returns False when it was not present."""
    ids = read_perm_list(config, cluster, kind)
    if ku_id.strip() not in ids:
        return False
    ids.remove(ku_id.strip())
    _write_perm_list(config, cluster, kind, ids)
    return True


def _write_perm_list(config, cluster, kind, ids):
    path = perm_list_path(config, cluster, kind)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DSTCtlError("无法创建名单目录：{}".format(exc))
    _atomic_write(path, "".join("{}\n".format(entry) for entry in ids) if ids else "")


# ------------------------------------------------------------ cluster token

def token_path(config, cluster):
    return save_cluster_dir(config, cluster) / "cluster_token.txt"


def read_cluster_token(config, cluster):
    """The server token, or None when the file is absent."""
    path = token_path(config, cluster)
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace").strip()


def write_cluster_token(config, cluster, token):
    """Write the Klei server token; the game reads it at startup."""
    token = (token or "").strip()
    if not token or len(token) < 8 or " " in token or "\n" in token:
        raise DSTCtlError(
            "无效的服务器令牌：应为 Klei 账号页生成的一整行字符串。\n"
            "获取方式：https://accounts.klei.com/account/game/servers?game=DontStarveTogether"
        )
    path = token_path(config, cluster)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DSTCtlError("无法创建存档目录：{}".format(exc))
    _atomic_write(path, token + "\n")
    return path
