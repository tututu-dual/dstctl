"""Definition registry: builtin load, merge, fallback, validation (T06)."""

import json
import unittest

from dstctl.errors import LuaConfigError
from dstctl.world.definitions import DefinitionRegistry

from .helpers import TempEnv


class DefinitionRegistryTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.registry = DefinitionRegistry(
            builtin_root=self.env.root / "builtin",
            user_root=self.env.root / "user",
        )

    def tearDown(self):
        self.env.cleanup()

    def _write(self, root, kind, key, definition):
        path = root / kind
        path.mkdir(parents=True, exist_ok=True)
        (path / "custom.json").write_text(json.dumps({
            "schema_version": 1,
            "settings": {key: definition},
        }), encoding="utf-8")

    def test_builtin_definitions_load(self):
        registry = DefinitionRegistry().load()
        # names/categories come straight from the game's official Chinese
        definition = registry.get("winter")
        self.assertEqual(definition["name"], "冬")
        self.assertEqual(definition["type"], "string")
        self.assertIn("longseason", definition["options"])
        self.assertEqual(definition["apply_scope"], "unknown")  # 世界设置 tab
        self.assertEqual(definition["source"], "vanilla")
        spiders = registry.get("spiders")
        self.assertEqual(spiders["name"], "蜘蛛巢")
        self.assertEqual(spiders["apply_scope"], "worldgen_only")  # 世界生成 tab
        categories = registry.categories()
        self.assertIn("敌对生物以及刷新点", categories)
        self.assertIn("世界", categories)
        self.assertIn("其他 / 未识别设置", categories)
        # the game-derived library is comprehensive
        self.assertGreater(len(categories), 8)
        self.assertTrue(registry.known("rifts_enabled"))
        self.assertTrue(registry.known("ocean_waterplant"))

    def test_user_definition_overrides_field_wise(self):
        self._write(self.env.root / "builtin", "vanilla", "winter",
                    {"name": "内置冬季", "category": "时间与季节", "type": "string"})
        self._write(self.env.root / "user", "vanilla", "winter", {"name": "自定义冬季"})
        definition = self.registry.load().get("winter")
        self.assertEqual(definition["name"], "自定义冬季")     # overridden
        self.assertEqual(definition["category"], "时间与季节")  # inherited
        self.assertEqual(definition["source"], "user")

    def test_unknown_key_fallback(self):
        definition = self.registry.load().get("some_mod_key")
        self.assertFalse(self.registry.known("some_mod_key"))
        self.assertEqual(definition["name"], "some_mod_key")
        self.assertEqual(definition["category"], "其他 / 未识别设置")
        self.assertEqual(definition["apply_scope"], "unknown")
        self.assertEqual(definition["source"], "unknown")

    def test_validate_options(self):
        self._write(self.env.root / "builtin", "vanilla", "mode",
                    {"type": "string", "options": ["a", "b"]})
        registry = self.registry.load()
        registry.validate("mode", "a")  # ok
        with self.assertRaises(LuaConfigError) as caught:
            registry.validate("mode", "z")
        self.assertIn("合法选项", str(caught.exception))

    def test_validate_type(self):
        self._write(self.env.root / "builtin", "vanilla", "flag", {"type": "boolean"})
        registry = self.registry.load()
        registry.validate("flag", True)
        with self.assertRaises(LuaConfigError):
            registry.validate("flag", "true")

    def test_invalid_apply_scope_normalized_to_unknown(self):
        self._write(self.env.root / "builtin", "vanilla", "x",
                    {"type": "string", "apply_scope": "bogus"})
        definition = self.registry.load().get("x")
        self.assertEqual(definition["apply_scope"], "unknown")

    def test_default_mismatching_type_is_dropped(self):
        self._write(self.env.root / "builtin", "vanilla", "x",
                    {"type": "boolean", "default": "not-a-bool"})
        definition = self.registry.load().get("x")
        self.assertIsNone(definition["default"])

    def test_broken_file_is_skipped(self):
        path = self.env.root / "builtin" / "vanilla"
        path.mkdir(parents=True)
        (path / "broken.json").write_text("{not json", encoding="utf-8")
        self._write(self.env.root / "builtin", "vanilla", "good", {"type": "string"})
        registry = self.registry.load()
        self.assertTrue(registry.known("good"))
