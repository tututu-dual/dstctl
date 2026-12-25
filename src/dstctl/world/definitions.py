"""World settings definition registry (FR-010/011/014).

Definitions live in JSON files (never in business code):

* builtin: ``<package>/definitions/vanilla/*.json`` and ``.../mods/*.json``
* user override: ``~/.config/dstctl/definitions/{vanilla,mods}/*.json``
  (``$DSTCTL_DEFINITIONS`` changes the user root)

Load order (later wins, per-field): builtin vanilla -> builtin mods ->
user vanilla -> user mods.  A user file may override just ``name`` for one
key and inherit everything else.

Per-key fields: name (显示名), category, description, type
(string/boolean/number), options (list), default, apply_scope
(``next_start`` / ``worldgen_only`` / ``unknown``).  ``worldgen_only``
means the value only matters while the map is generated — the UI must
warn that editing never changes an existing map (dstctl never resets
worlds).
"""

import json
import logging
from pathlib import Path

DEFAULT_USER_ROOT = Path("~/.config/dstctl/definitions").expanduser()

APPLY_SCOPES = ("next_start", "worldgen_only", "unknown")

UNKNOWN_FALLBACK = {
    "name": None,  # filled with the raw key
    "category": "其他 / 未识别设置",
    "description": "参数来自游戏版本或模组，保留原始键名和值；可选值请参考模组文档。",
    "type": None,
    "options": None,
    "default": None,
    "apply_scope": "unknown",
    "source": "unknown",
}


def _builtin_root():
    return Path(__file__).resolve().parent.parent / "definitions"


class DefinitionRegistry:
    def __init__(self, builtin_root=None, user_root=None):
        import os

        self.builtin_root = Path(builtin_root) if builtin_root else _builtin_root()
        self.user_root = (
            Path(user_root)
            if user_root
            else Path(os.environ.get("DSTCTL_DEFINITIONS", DEFAULT_USER_ROOT))
        )
        self.logger = logging.getLogger("dstctl")
        self._definitions = {}

    # ------------------------------------------------------------- loading

    def load(self):
        """(Re)load all definition files in merge order."""
        self._definitions = {}
        for root, source in (
            (self.builtin_root / "vanilla", "vanilla"),
            (self.builtin_root / "mods", "mods"),
            (self.user_root / "vanilla", "user"),
            (self.user_root / "mods", "user"),
        ):
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.json")):
                self._load_file(path, source)
        return self

    def _load_file(self, path, source):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.logger.warning("忽略无法读取的设置定义 %s：%s", path, exc)
            return
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            self.logger.warning("忽略设置定义 %s：schema_version 不是 1", path)
            return
        settings = data.get("settings")
        if not isinstance(settings, dict):
            return
        for key, raw in settings.items():
            if not isinstance(raw, dict):
                continue
            merged = dict(self._definitions.get(key, {}))
            for field, value in raw.items():
                if value is None:
                    continue
                merged[field] = value
            merged["key"] = key
            merged["source"] = source
            self._definitions[key] = merged
        self._normalize()

    def _normalize(self):
        for key, definition in self._definitions.items():
            definition.setdefault("name", definition.get("label", key))
            definition.setdefault("category", "其他 / 未识别设置")
            definition.setdefault("description", "")
            if definition.get("apply_scope") not in APPLY_SCOPES:
                self.logger.warning(
                    "设置 %s 的 apply_scope %r 无效，按 unknown 处理",
                    key, definition.get("apply_scope"),
                )
                definition["apply_scope"] = "unknown"
            if definition.get("type") not in ("string", "boolean", "number", None):
                definition["type"] = None
            if definition.get("options") is not None and not isinstance(definition["options"], list):
                definition["options"] = None
            # default must match type when both are present
            definition_type = definition.get("type")
            default = definition.get("default")
            if definition_type and default is not None:
                if not _default_matches(definition_type, default):
                    self.logger.warning("设置 %s 的 default 与 type 不符，已忽略 default", key)
                    definition["default"] = None

    # -------------------------------------------------------------- query

    def known(self, key):
        return key in self._definitions

    def get(self, key):
        """Full definition; unknown keys get the conservative fallback."""
        if key in self._definitions:
            return self._definitions[key]
        fallback = dict(UNKNOWN_FALLBACK)
        fallback["name"] = key
        return fallback

    def validate(self, key, value):
        """Raise LuaConfigError when *value* violates options/type."""
        from ..errors import LuaConfigError

        definition = self.get(key)
        definition_type = definition.get("type")
        if definition_type == "boolean" and not isinstance(value, bool):
            raise LuaConfigError("设置 {} 需要布尔值。".format(key))
        if definition_type == "number" and not isinstance(value, (int, float)):
            raise LuaConfigError("设置 {} 需要数字。".format(key))
        if definition_type == "string" and not isinstance(value, str):
            raise LuaConfigError("设置 {} 需要字符串。".format(key))
        options = definition.get("options")
        if options is not None and isinstance(value, str) and value not in options:
            raise LuaConfigError(
                "设置 {} 的值 {!r} 不在合法选项中：{}".format(key, value, "、".join(options))
            )

    def categories(self):
        """Category names in a stable order (defined order first)."""
        seen = []
        for definition in self._definitions.values():
            category = definition.get("category")
            if category and category not in seen:
                seen.append(category)
        if UNKNOWN_FALLBACK["category"] not in seen:
            seen.append(UNKNOWN_FALLBACK["category"])
        return seen


def _default_matches(definition_type, default):
    if definition_type == "boolean":
        return isinstance(default, bool)
    if definition_type == "number":
        return isinstance(default, (int, float)) and not isinstance(default, bool)
    if definition_type == "string":
        return isinstance(default, str)
    return True
