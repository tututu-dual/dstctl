"""Mod settings: modoverrides.lua editing (FR: mod config management).

modoverrides.lua (per world layer, next to leveldataoverride.lua)::

    return {
        ["workshop-378160973"] = { enabled = true },
        ["workshop-462434129"] = {
            enabled = true,
            configuration_options = { mode = "normal" },
        },
    }

The same conservative Lua parser handles it — never executed, span edits
only.  Mod display names and configuration option lists come from each
mod's own ``modinfo.lua`` (``<install_dir>/mods/workshop-<id>/modinfo.lua``);
mods whose info cannot be parsed still show up by workshop id.
"""

import os
import re

# 模组设置功能开关：暂时屏蔽（入口显示提示，代码完整保留）。
# 置 True 即恢复 CLI 与 TUI 的全部模组设置功能。
MOD_SETTINGS_ENABLED = False
MOD_SETTINGS_NOTICE = "模组设置功能暂未开放（开发中），敬请期待。"
import shutil
import tempfile
from pathlib import Path

from ..errors import DSTCtlError, LuaConfigError, NotFoundError
from ..world.lua_parser import LuaConfigDocument, lua_literal


def modoverrides_path(layer_dir):
    return Path(layer_dir) / "modoverrides.lua"


def modinfo_path(install_dir, mod_id):
    return Path(install_dir) / "mods" / mod_id / "modinfo.lua"


def normalize_mod_id(mod_id):
    """裸数字 ID 补 ``workshop-`` 前缀（原版 TryLoadMod 的等价行为）。

    游戏原版在启用模组时会先按原名再补 workshop- 前缀各试一次；
    dstctl 统一把数字 ID 规范成 workshop- 前缀，与 modoverrides 键
    和 mods/ 目录命名一致。非数字名称原样返回（本地目录模组）。
    """
    mod_id = str(mod_id).strip()
    if mod_id.isdigit():
        return "workshop-" + mod_id
    return mod_id


def parse_modoverrides(path):
    """List of {id, enabled, config_options: {key: value}} in file order.

    Returns [] when the file does not exist.
    """
    path = Path(path)
    if not path.is_file():
        return []
    document = LuaConfigDocument.parse_file(path)
    mods = []
    for mod_id, node in document.table_entries():
        if not isinstance(mod_id, str) or node.kind != "table":
            continue
        if mod_id == "client_mods_disabled":
            # 原版 ApplyEnabledOverrides / ApplyConfigOptionOverrides
            # 都显式跳过这个客户端开关条目——它不是模组
            continue
        # 原版 TryLoadMod 对裸数字 ID 会补 workshop- 前缀回退查找；
        # 解析侧同样归一化，与 mods/ 目录命名和 dstctl 写入格式一致
        mod_id = normalize_mod_id(mod_id)
        # 原版只处理 env.enabled ~= nil 的条目：无 enabled 字段 = 不启用
        entry = {"id": mod_id, "enabled": False, "config_options": {}}
        for key, child in node.fields or []:
            if key == "enabled" and child.kind == "boolean":
                entry["enabled"] = child.value
            elif key == "configuration_options" and child.kind == "table":
                for option_key, option_node in child.fields or []:
                    if option_key is not None and option_node.kind in (
                        "string", "number", "boolean"
                    ):
                        entry["config_options"][option_key] = option_node.value
        mods.append(entry)
    return mods


_LONG_BRACKET_OPEN = re.compile(r"\[(=*)\[")


def _skip_long_string(source, i):
    """At ``source[i] == '['``: skip a ``[[..]]`` / ``[=[..]=]`` long string.

    Returns the index after the closing bracket, or None when it isn't a
    long string.
    """
    match = _LONG_BRACKET_OPEN.match(source, i)
    if not match:
        return None
    close = "]" + match.group(1) + "]"
    end = source.find(close, match.end())
    return len(source) if end == -1 else end + len(close)


def _skip_lua_string(source, i, quote):
    i += 1
    while i < len(source):
        if source[i] == "\\":
            i += 2
            continue
        if source[i] == quote:
            return i + 1
        i += 1
    return len(source)


def _skip_lua_comment(source, i):
    """At ``source[i:i+2] == "--"``: skip a line or long-bracket comment
    (any level: ``--[[..]]``, ``--[=[..]=]``, ...)."""
    match = _LONG_BRACKET_OPEN.match(source, i + 2)
    if match:
        close = "]" + match.group(1) + "]"
        end = source.find(close, match.end())
        return len(source) if end == -1 else end + len(close)
    end = source.find("\n", i)
    return len(source) if end == -1 else end


def _find_word(source, word, start=0):
    """First index of *word* (as a whole identifier) outside comments and
    strings, or None.  A plain regex would match inside them."""
    i = start
    n = len(source)
    while i < n:
        ch = source[i]
        if ch == "-" and source.startswith("--", i):
            i = _skip_lua_comment(source, i)
            continue
        if ch in ("'", '"'):
            i = _skip_lua_string(source, i, ch)
            continue
        if ch == "[":
            end = _skip_long_string(source, i)
            if end is not None:
                i = end
                continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            if source[i:j] == word:
                return i
            i = j
            continue
        i += 1
    return None


def _find_assignment(source, keyword):
    """Index just after ``keyword =``, skipping comments/strings, or None.

    A plain regex would match the keyword inside comments or long strings;
    this scanner walks the source so those are skipped.
    """
    position = 0
    while True:
        found = _find_word(source, keyword, position)
        if found is None:
            return None
        j = found + len(keyword)
        while j < len(source) and source[j].isspace():
            j += 1
        if j < len(source) and source[j] == "=":
            return j + 1
        position = found + len(keyword)  # a mention, not an assignment: keep looking


def _extract_name(source):
    """Best-effort top-level mod name.

    Real modinfo headers mix literals with bilingual expressions
    (``name = isCh and "能力勋章" or "Functional Medal"``); take the first
    ``name =`` assignment BEFORE any configuration_options/function code
    and the first quoted string on that line.  Never executes anything.
    """
    cut = len(source)
    for marker in ("configuration_options", "function"):
        index = _find_word(source, marker)
        if index is not None:
            cut = min(cut, index)
    in_long_close = None  # closing bracket of an open long string/comment
    for line in source[:cut].splitlines():
        if in_long_close is not None:
            if in_long_close in line:
                in_long_close = None
            continue
        stripped = line.strip()
        if stripped.startswith("--"):
            match = _LONG_BRACKET_OPEN.search(stripped, 2)
            if match:
                close = "]" + match.group(1) + "]"
                if close not in stripped[match.end():]:
                    in_long_close = close
            continue
        if not re.match(r"^name\s*=", stripped):
            # a bare long string (e.g. version_description continuation)
            # may span lines and contain fake ``name =`` lines
            match = _LONG_BRACKET_OPEN.search(line)
            if match and line.lstrip().startswith("["):
                close = "]" + match.group(1) + "]"
                if close not in line[match.end():]:
                    in_long_close = close
            continue
        match = re.search(r'"([^"]*)"|\'([^\']*)\'', line)
        if match:
            return match.group(1) if match.group(1) is not None else match.group(2)
    return None


def _extract_braced_literal(source, keyword):
    """The balanced ``{ ... }`` literal assigned to *keyword*, or None.

    Real modinfo.lua files mix assignments with executable code
    (functions); this scanner never executes anything — it just finds the
    literal table after ``keyword =``, skipping strings, long strings and
    comments while balancing braces.
    """
    i = _find_assignment(source, keyword)
    if i is None:
        return None
    while i < len(source) and source[i].isspace():
        i += 1
    if i >= len(source) or source[i] != "{":
        return None
    depth = 0
    start = i
    while i < len(source):
        ch = source[i]
        if ch == "-" and source.startswith("--", i):
            i = _skip_lua_comment(source, i)
            continue
        if ch in ("'", '"'):
            i = _skip_lua_string(source, i, ch)
            continue
        if ch == "[":
            end = _skip_long_string(source, i)
            if end is not None:
                i = end
                continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
        i += 1
    return None


def _configs_from_table(config_node):
    """[{name, label, options, default}, ...] from a parsed table node."""
    configs = []
    for _option_key, node in config_node.fields or []:
        if node.kind != "table":
            continue
        name_value = _scalar(_field_node(node, "name"))
        label_value = _scalar(_field_node(node, "label")) or name_value
        options = []
        options_node = _field_node(node, "options")
        if options_node and options_node.kind == "table":
            for _entry_key, entry in options_node.fields or []:
                if entry.kind != "table":
                    continue
                data = _scalar(_field_node(entry, "data"))
                if data is None:
                    continue
                description = _scalar(_field_node(entry, "description"))
                options.append({
                    "label": description if description else str(data),
                    "data": data,
                })
        default = _scalar(_field_node(node, "default"))
        if name_value is not None:
            configs.append({
                "name": name_value,
                "label": label_value if label_value else name_value,
                "options": options,
                "default": default,
            })
    return configs


def parse_modinfo(path):
    """{name, configuration_options: [{name, label, options, default}]}.

    Real modinfo.lua files are bare assignment lists that often contain
    executable code (``function DoInit(...)``).  dstctl NEVER executes
    any of it: a small scanner extracts only the literal ``name`` string
    and the literal ``configuration_options`` table (which the strict
    parser then reads); everything else is ignored.

    Returns {"name": None, "configuration_options": []} when unreadable —
    mods are still manageable by workshop id.
    """
    path = Path(path)
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"name": None, "configuration_options": []}

    name = _extract_name(source)

    configs = []
    literal = _extract_braced_literal(source, "configuration_options")
    if literal is not None:
        try:
            document = LuaConfigDocument("return " + literal)
        except LuaConfigError:
            document = None
        if document is not None and document.root.kind == "table":
            configs = _configs_from_table(document.root)
    return {"name": name, "configuration_options": configs}


def _field_node(table_node, key):
    """Direct child node of a table, or None."""
    return table_node.field_map().get(key) if table_node.kind == "table" else None


def _scalar(node):
    return node.value if node and node.kind in ("string", "number", "boolean") else None


def ugc_modinfo_path(install_dir, layer_dir, mod_id):
    """modinfo.lua of a game-downloaded mod for one shard.

    The dedicated server's built-in downloader (driven by
    ``mods/dedicated_server_mods_setup.lua``) stores each shard's workshop
    items under ``ugc_mods/<cluster>/<shard>/content/322330/<id>/``.
    """
    layer_dir = Path(layer_dir)
    return (Path(install_dir) / "ugc_mods" / layer_dir.parent.name / layer_dir.name
            / "content" / "322330" / bare_mod_id(mod_id) / "modinfo.lua")


def read_mod_settings(install_dir, layer_dir):
    """Merged view: modoverrides entries enriched with modinfo data.

    ``downloaded`` tells whether the mod's modinfo.lua exists in the
    server's ``mods/`` directory (manual installs / legacy links) or in
    the shard's ``ugc_mods`` download area (filled by the game server
    from ``dedicated_server_mods_setup.lua``); ``modinfo_error`` carries
    a parse error for downloaded mods whose modinfo.lua cannot be read.
    """
    overrides = parse_modoverrides(modoverrides_path(layer_dir))
    install_dir = Path(install_dir).expanduser()
    layer_dir = Path(layer_dir)
    for mod in overrides:
        info_path = modinfo_path(install_dir, mod["id"])
        if not info_path.is_file():
            info_path = ugc_modinfo_path(install_dir, layer_dir, mod["id"])
        mod["downloaded"] = info_path.is_file()
        mod["modinfo_error"] = None
        if not mod["downloaded"]:
            mod["name"] = mod["id"]
            mod["config_defs"] = []
            continue
        try:
            info = parse_modinfo(info_path)
            mod["name"] = info["name"] or mod["id"]
            mod["config_defs"] = list(info["configuration_options"])
        except Exception as exc:  # defensive: never break the whole list
            mod["name"] = mod["id"]
            mod["config_defs"] = []
            mod["modinfo_error"] = str(exc)
        # 游戏把该模组的全部可配置项物化在 modoverrides.lua 的
        # configuration_options 里（服务器侧配置的真实快照）。modinfo
        # 解析不出（函数调用等程序生成格式，安全解析器绝不执行）或
        # 不全时，用它补全——保证已下载的模组永远可配置。modinfo
        # 能解析的项保留（带中文标签与枚举值，编辑体验更好）。
        known = {definition["name"] for definition in mod["config_defs"]}
        for key in sorted(mod.get("config_options") or {}):
            if key and key not in known:  # 空键是游戏写入的占位，跳过
                mod["config_defs"].append({
                    "name": key,
                    "label": key,
                    "default": mod["config_options"][key],
                    "options": None,
                })
    return overrides


# ------------------------------------------- server mod setup (download)

def bare_mod_id(mod_id):
    """``workshop-378160973`` -> ``378160973`` (ServerModSetup wants the number)."""
    return mod_id[len("workshop-"):] if mod_id.startswith("workshop-") else mod_id


def enabled_mod_ids(layer_dir):
    """Workshop ids enabled in the layer's modoverrides.lua (file order).

    Ids keep the ``workshop-`` prefix (the modoverrides key format).
    Returns [] when the file does not exist or nothing is enabled.
    """
    return [mod["id"] for mod in parse_modoverrides(modoverrides_path(layer_dir))
            if mod["enabled"]]


def server_mod_setup_path(install_dir):
    """The shared mod download list read by the dedicated server at startup."""
    return Path(install_dir) / "mods" / "dedicated_server_mods_setup.lua"


def write_server_mod_setup(install_dir, mod_ids, cluster=None):
    """Overwrite ``mods/dedicated_server_mods_setup.lua`` for one start.

    The DST dedicated server reads this file at startup and downloads /
    updates the listed Workshop items itself (into ``ugc_mods/<cluster>/
    <shard>/...``).  The file is shared by every cluster of the install,
    so dstctl overwrites it with the mods enabled by the cluster that is
    about to start; a cluster without workshop mods clears it.

    Only numeric Workshop ids (``workshop-<digits>``) can be listed;
    local mod directories are ignored.  Returns ``(path, written_ids)``
    with the bare numeric ids sorted ascending.
    """
    path = server_mod_setup_path(install_dir)
    ids = []
    for mod_id in mod_ids:
        mod_id = str(mod_id).strip()
        bare = bare_mod_id(mod_id)
        if mod_id.startswith("workshop-") and bare.isdigit() and bare not in ids:
            ids.append(bare)
    ids.sort(key=int)
    lines = []
    if cluster:
        lines.append("-- Generated by dstctl for cluster {} (overwritten on every start).".format(cluster))
    lines.extend('ServerModSetup("{}")'.format(mod_id) for mod_id in ids)
    content = "".join(line + "\n" for line in lines)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-{}".format(os.getpid()))
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise DSTCtlError("写入 dedicated_server_mods_setup.lua 失败：{}".format(exc))
    return path, ids


# ------------------------------------------------------------- mutations


def set_mod_enabled(layer_dir, mod_id, enabled):
    """Enable/disable a mod; disabled mods keep their configuration.

    Returns the config backup path (None when nothing changed).  Editing
    requires the cluster stopped, enforced by the manager's lock + check.
    """
    mod_id = normalize_mod_id(mod_id)
    path = modoverrides_path(layer_dir)
    document = LuaConfigDocument.parse_file(path)
    mod_node = document.table_field(document.root, mod_id)
    updated = None
    if mod_node is not None:
        enabled_node = document.table_field(mod_node, "enabled")
        if enabled_node is None:
            # entry exists without `enabled` (unusual) — append the field
            updated = document.insert_field(mod_node, "enabled", lua_literal(enabled))
        elif enabled_node.value != enabled:
            updated = document.replace_node(enabled_node, lua_literal(enabled))
    else:
        # brand-new entry (only allowed for enabling; disabling a missing
        # mod is a no-op)
        if not enabled:
            return None
        updated = document.insert_field(
            document.root, _key_literal(mod_id),
            "{ enabled = " + lua_literal(enabled) + " }",
        )
    if updated is None:
        return None
    return _commit(path, updated)


def set_mod_option(layer_dir, mod_id, option_key, value):
    """Set one configuration option of a mod."""
    mod_id = normalize_mod_id(mod_id)
    path = modoverrides_path(layer_dir)
    document = LuaConfigDocument.parse_file(path)
    mod_node = document.table_field(document.root, mod_id)
    if mod_node is None:
        raise NotFoundError("模组 {} 不在 modoverrides.lua 中，无法设置参数。".format(mod_id))
    config_node = document.table_field(mod_node, "configuration_options")
    if config_node is None:
        updated = document.insert_field(
            mod_node, "configuration_options",
            "{{ {} = {} }}".format(_key_literal(option_key), lua_literal(value)),
        )
        return _commit(path, updated)
    option_node = document.table_field(config_node, option_key)
    literal = lua_literal(value)
    if option_node is not None:
        if option_node.value == value:
            return None
        updated = document.replace_node(option_node, literal)
    else:
        updated = document.insert_field(config_node, _key_literal(option_key), literal)
    return _commit(path, updated)


def _key_literal(key):
    return '["{}"]'.format(key.replace('"', '\\"'))


def _commit(path, updated):
    """Re-parse the candidate, back up the original, atomically replace."""
    LuaConfigDocument(updated)  # the candidate must parse
    backup = _backup(path)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_name, path.stat().st_mode & 0o777)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise DSTCtlError("写入 modoverrides.lua 失败（{}），原文件未改动。".format(exc))
    return backup


def _backup(path):
    from datetime import datetime

    backup = path.with_name(
        "{}.{}.bak".format(path.name, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    )
    shutil.copy2(path, backup)
    return backup
