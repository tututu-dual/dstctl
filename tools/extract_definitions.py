#!/usr/bin/env python3
"""Extract the vanilla world settings definition library from game data.

Reads Klei's own definitions (scripts/map/customize.lua inside the game's
databundles/scripts.zip) and the official Chinese translation
(scripts/languages/chinese_t.po), and writes the dstctl definitions JSON.

Re-run after every game update to refresh names and options:

    unzip -o databundles/scripts.zip \
        scripts/map/customize.lua scripts/languages/chinese_t.po -d /tmp/dst
    python3 tools/extract_definitions.py \
        --customize /tmp/dst/scripts/map/customize.lua \
        --po /tmp/dst/scripts/languages/chinese_t.po \
        --out src/dstctl/definitions/vanilla/settings.json

The game's own tabs are used as categories: the WORLDGEN tab (world
generation options) gets apply_scope=worldgen_only, the World Settings tab
gets apply_scope=unknown (dstctl cannot verify when the game reads them).
"""

import argparse
import json
import re
import sys
from pathlib import Path

GROUP_NAMES = ("WORLDGEN_GROUP", "WORLDSETTINGS_GROUP")
PO_NAME_CTX = "STRINGS.UI.CUSTOMIZATIONSCREEN."
PO_GROUP_CTX = "STRINGS.UI.SANDBOXMENU."


def parse_po(path):
    """Return {context: msgstr} for the two context prefixes we need."""
    translations = {}
    current_ctx = None
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("msgctxt "):
                current_ctx = line[len("msgctxt "):].strip().strip('"')
            elif line.startswith("msgstr ") and current_ctx:
                if current_ctx.startswith((PO_NAME_CTX, PO_GROUP_CTX)):
                    translations[current_ctx] = line[len("msgstr "):].strip().strip('"')
                current_ctx = None
    return translations


def parse_desc_tables(source):
    """All top-level description tables: name -> [data values in order].

    Tables may sit inside ``if ... then`` blocks (leading tabs) and may be
    assigned twice (PS4 branch / else branch) — the last assignment wins.
    The ``ocean_*`` variants are built with ``table[i] = {...}`` loop lines,
    which are handled in a second pass.
    """
    tables = {}
    pattern = re.compile(r"^\t*\{ text = [^,]+,\s*data = \"([^\"]*)\"\s*\}\s*,?\s*$")
    current = None
    pending = []
    last_ipairs_src = None
    for line in source.splitlines():
        stripped = line.strip()
        match = re.match(r"^local (\w+) = \{\s*(--.*)?$", line) \
            or re.match(r"^\s*(\w+) = \{\s*(--.*)?$", line)
        if match and not stripped.startswith("--"):
            current = match.group(1)
            pending = []
            continue
        ipairs_match = re.search(r"ipairs\((\w+)\)", line)
        if ipairs_match:
            last_ipairs_src = ipairs_match.group(1)
        # assembled variants: name[i] = {text = d.text, data = "prefix"..d.field}
        ocean_re = re.match(
            r"^\s*(\w+)\[i\]\s*=\s*\{text\s*=\s*[\w.]+,\s*data\s*=\s*\"([^\"]*)\"\.\.(\w+)\.(\w+)\s*\}",
            line,
        )
        if ocean_re and last_ipairs_src:
            name, prefix = ocean_re.group(1), ocean_re.group(2)
            source = tables.get(last_ipairs_src, [])
            tables.setdefault(name, []).extend(prefix + value for value in source)
            continue
        if current is None:
            continue
        if re.match(r"^\s*\}", line):
            # tables assigned twice (IsNotConsole()/else branches): keep the
            # longer list — the console branch hides options the PC version
            # (and the server itself) still accepts.
            if pending and len(pending) >= len(tables.get(current, [])):
                tables[current] = pending
            elif current not in tables:
                tables[current] = pending
            current = None
            pending = []
            continue
        entry = pattern.match(line)
        if entry:
            pending.append(entry.group(1))
    return tables


def extract_table_block(source, group_name):
    """The raw Lua text of ``local <group_name> = { ... }``."""
    start = source.index("local {} = {{".format(group_name))
    depth = 0
    for index in range(start, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise SystemExit("无法定位 {} 表".format(group_name))


def parse_group_block(block, apply_scope):
    """Yield (key, group_display_key, desc_name, default, world_restriction).

    The group's Lua key (e.g. "monsters") differs from its display string
    key (e.g. "WORLDGENERATION_HOSTILE_CREATURES" on the ``text`` line);
    the display key is what the translation file indexes.
    """
    current_group = None
    group_display = {}
    current_desc = None
    item_re = re.compile(
        r'^\s*\["([a-z0-9_|]+)"\]\s*=\s*\{value\s*=\s*"([^"]*)"'
    )
    for line in block.splitlines():
        if line.strip().startswith("--"):
            continue
        group_match = re.match(r'^\t\["([a-z_]+)"\] = \{$', line)
        if group_match:
            current_group = group_match.group(1)
            group_display.setdefault(current_group, current_group.upper())
            current_desc = None
            continue
        text_match = re.search(r"text\s*=\s*STRINGS\.UI\.SANDBOXMENU\.(\w+)", line)
        if text_match and current_group:
            group_display[current_group] = text_match.group(1)
            continue
        desc_match = re.match(r"^\t\tdesc\s*=\s*(\w+),\s*$", line)
        if desc_match and current_group and desc_match.group(1) != "nil":
            current_desc = desc_match.group(1)
            continue
        item_match = item_re.match(line)
        if item_match and current_group:
            key, default = item_match.group(1), item_match.group(2)
            # `desc` may appear anywhere in the item line (options_remap etc.)
            item_desc = re.search(r"desc\s*=\s*(\w+)", line)
            desc_name = item_desc.group(1) if item_desc else current_desc
            restriction = None
            if "world" in line:
                if '"cave"' in line and '"forest"' not in line:
                    restriction = "仅洞穴世界"
                elif '"forest"' in line and '"cave"' not in line:
                    restriction = "仅地面世界"
            yield key, group_display[current_group], desc_name, default, restriction


def parse_add_calls(paths, pattern):
    """Options from module files: AddStartLocation("id") / AddTaskSet("id")."""
    values = []
    for path in paths:
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            if match.group(1) not in values:
                values.append(match.group(1))
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customize", required=True, type=Path)
    parser.add_argument("--po", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--startlocations", type=Path, nargs="*", default=[])
    parser.add_argument("--tasksets", type=Path, nargs="*", default=[])
    args = parser.parse_args()

    source = args.customize.read_text(encoding="utf-8")
    translations = parse_po(args.po)
    desc_tables = parse_desc_tables(source)
    desc_tables["startlocations"] = parse_add_calls(
        args.startlocations, re.compile(r'AddStartLocation\("([a-z_]+)"')
    )
    desc_tables["tasksets"] = parse_add_calls(
        args.tasksets, re.compile(r'AddTaskSet\("([a-z0-9_]+)"')
    )

    settings = {}
    warnings = []
    for group_name in GROUP_NAMES:
        block = extract_table_block(source, group_name)
        apply_scope = "worldgen_only" if group_name == "WORLDGEN_GROUP" else "unknown"
        for key, group_key, desc_name, default, restriction in parse_group_block(
            block, apply_scope
        ):
            name_ctx = PO_NAME_CTX + key.upper()
            group_ctx = PO_GROUP_CTX + group_key.upper()
            name = translations.get(name_ctx)
            category = translations.get(group_ctx)
            if not name:
                warnings.append("缺少名称翻译：{}（{}）".format(key, name_ctx))
                name = key
            if not category:
                warnings.append("缺少分组翻译：{}（{}）".format(group_key, group_ctx))
                category = "世界生成" if group_name == "WORLDGEN_GROUP" else "世界设置"
            options = desc_tables.get(desc_name)
            if options is None:
                warnings.append("未知选项表 {}（{}）".format(desc_name, key))
                options = []
            settings[key] = {
                "name": name,
                "category": category,
                "description": restriction or "",
                "type": "string",
                "options": list(options),
                "default": default,
                "apply_scope": apply_scope,
            }

    for warning in warnings:
        print("警告：{}".format(warning), file=sys.stderr)

    payload = {"schema_version": 1, "settings": dict(sorted(settings.items()))}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("已写入 {} 个设置定义 -> {}".format(len(settings), args.out))


if __name__ == "__main__":
    main()
