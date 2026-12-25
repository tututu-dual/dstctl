"""Safe Lua parser: literals, spans, format preservation, rejections (T04/08)."""

import unittest

from dstctl.errors import LuaConfigError
from dstctl.world.lua_parser import (
    LuaConfigDocument,
    coerce_value,
    lua_literal,
)

SAMPLE_LUA = """-- 世界配置
return {
    -- 基础设置
    overrides = {
        winter = "long",        -- 冬季
        spiders = 'more',
        world_size = "huge",
        has_ocean = true,
        resettime = 30,
        nested = { deep = "value" },
        ["quoted-key"] = "x",
        mod_unknown = "keep-me",
    },
    -- 其他内容
    some_other_field = "whatever",
}
"""


class LuaParserTest(unittest.TestCase):
    def _doc(self, source=SAMPLE_LUA):
        return LuaConfigDocument(source)

    def test_parses_sample_and_lists_settings(self):
        document = self._doc()
        self.assertTrue(document.is_editable())
        keys = {setting.key for setting in document.settings()}
        self.assertIn("winter", keys)
        self.assertIn("spiders", keys)
        self.assertIn("has_ocean", keys)
        self.assertIn("mod_unknown", keys)  # unknown fields are kept visible
        settings = {s.key: s for s in document.settings()}
        self.assertEqual(settings["winter"].value, "long")
        self.assertEqual(settings["has_ocean"].value, True)
        self.assertEqual(settings["resettime"].value, 30)
        self.assertEqual(settings["winter"].type_name, "string")

    def test_rejects_code_execution(self):
        for evil in (
            'return { overrides = { x = os.execute("echo unsafe") } }',
            'return { overrides = { x = io.open("/etc/passwd") } }',
            'return { overrides = { x = dofile("x") } }',
        ):
            with self.assertRaises(LuaConfigError):
                LuaConfigDocument(evil)

    def test_rejects_non_return_documents(self):
        for source in (
            "return 42",
            "overrides = {}",
            'return { overrides = {} }; print("hi")',
        ):
            with self.assertRaises(LuaConfigError):
                LuaConfigDocument(source)

    def test_rejects_duplicate_keys(self):
        with self.assertRaises(LuaConfigError):
            LuaConfigDocument(
                "return { overrides = { winter = \"long\", winter = \"short\" } }"
            )

    def test_replace_preserves_everything_else(self):
        source = "return {\r\n  -- 注释保留\r\n  overrides = {\r\n    winter = \"long\", -- 行尾注释\r\n    unknown_mod_field = { 1, 2, 3 },\r\n  },\r\n}\r\n"
        document = LuaConfigDocument(source)
        updated = document.replace_setting("winter", '"verylong"')
        # only the value span changed
        self.assertIn('winter = "verylong",', updated)
        self.assertIn("-- 注释保留", updated)
        self.assertIn("-- 行尾注释", updated)
        self.assertIn("unknown_mod_field = { 1, 2, 3 }", updated)
        self.assertIn("\r\n", updated)  # CRLF preserved
        # and the result re-parses to the new value
        reparsed = LuaConfigDocument(updated)
        winter = {s.key: s for s in reparsed.settings()}["winter"]
        self.assertEqual(winter.value, "verylong")

    def test_replace_rejects_unknown_key(self):
        document = self._doc()
        with self.assertRaises(LuaConfigError):
            document.replace_setting("no_such_key", '"x"')

    def test_replace_rejects_table_values(self):
        document = self._doc()
        with self.assertRaises(LuaConfigError):
            document.replace_setting("nested", '"x"')

    def test_escapes_roundtrip(self):
        source = r'return { overrides = { text = "line1\nline2\t\"quoted\" \\ end" } }'
        document = LuaConfigDocument(source)
        text = {s.key: s for s in document.settings()}["text"]
        self.assertEqual(text.value, 'line1\nline2\t"quoted" \\ end')

    def test_long_strings_and_long_comments(self):
        source = 'return { --[[ 块注释 ]] overrides = { x = [[多行\n字符串]] } }'
        document = LuaConfigDocument(source)
        value = {s.key: s for s in document.settings()}["x"].value
        self.assertEqual(value, "多行\n字符串")

    def test_unknown_escape_rejected(self):
        with self.assertRaises(LuaConfigError):
            LuaConfigDocument('return { overrides = { x = "bad \\q escape" } }')

    def test_negative_numbers(self):
        document = LuaConfigDocument("return { overrides = { temp = -5 } }")
        self.assertEqual(document.settings()[0].value, -5)
        updated = document.replace_setting("temp", "-12")
        self.assertEqual(LuaConfigDocument(updated).settings()[0].value, -12)

    def test_lua_literal(self):
        self.assertEqual(lua_literal("x"), '"x"')
        self.assertEqual(lua_literal('a"b'), '"a\\"b"')
        self.assertEqual(lua_literal("a\\b"), '"a\\\\b"')
        self.assertEqual(lua_literal(True), "true")
        self.assertEqual(lua_literal(42), "42")
        self.assertEqual(lua_literal(1.5), "1.5")
        with self.assertRaises(LuaConfigError):
            lua_literal(float("nan"))

    def test_generic_node_editing_for_modoverrides(self):
        source = (
            'return {\n'
            '\t["workshop-378160973"] = {\n'
            '\t\tenabled = true,\n'
            '\t},\n'
            '\t["workshop-462434129"] = {\n'
            '\t\tenabled = true,\n'
            '\t\tconfiguration_options = {\n'
            '\t\t\tmode = "normal",\n'
            '\t\t},\n'
            '\t},\n'
            '}\n'
        )
        document = LuaConfigDocument(source)
        # table_entries lists root-level mods in order
        entries = document.table_entries()
        self.assertEqual([key for key, _ in entries],
                         ["workshop-378160973", "workshop-462434129"])

        # find and flip `enabled` of the second mod
        second = dict(entries)["workshop-462434129"]
        enabled = document.table_field(second, "enabled")
        self.assertEqual(enabled.value, True)
        updated = document.replace_node(enabled, "false")
        self.assertIn("enabled = false", updated)

        # edit a nested configuration option
        reparsed = LuaConfigDocument(updated)
        second = dict(reparsed.table_entries())["workshop-462434129"]
        config = reparsed.table_field(second, "configuration_options")
        mode = reparsed.table_field(config, "mode")
        self.assertEqual(mode.value, "normal")
        updated2 = reparsed.replace_node(mode, '"hard"')
        self.assertIn('mode = "hard"', updated2)
        # comments/format survive; the doc still parses
        final = LuaConfigDocument(updated2)
        self.assertEqual(final.table_field(
            final.table_field(dict(final.table_entries())["workshop-462434129"],
                              "configuration_options"), "mode").value, "hard")

    def test_insert_field_appends_new_mod_entry(self):
        source = 'return {\n\t["workshop-1"] = {\n\t\tenabled = true,\n\t},\n}\n'
        document = LuaConfigDocument(source)
        updated = document.insert_field(document.root, '["workshop-2"]', '{ enabled = true }')
        reparsed = LuaConfigDocument(updated)
        keys = [key for key, _ in reparsed.table_entries()]
        self.assertEqual(keys, ["workshop-1", "workshop-2"])
        self.assertIn('\t["workshop-2"] = { enabled = true },', updated)

    def test_insert_field_respects_space_indentation(self):
        source = 'return {\n    ["workshop-1"] = { enabled = true },\n}\n'
        document = LuaConfigDocument(source)
        updated = document.insert_field(document.root, '["workshop-2"]', '{ enabled = true }')
        reparsed = LuaConfigDocument(updated)
        self.assertEqual([key for key, _ in reparsed.table_entries()],
                         ["workshop-1", "workshop-2"])
        self.assertIn('    ["workshop-2"]', updated)

    def test_coerce_value(self):
        self.assertEqual(coerce_value("string", "anything"), "anything")
        self.assertEqual(coerce_value("boolean", "true"), True)
        self.assertEqual(coerce_value("boolean", "FALSE"), False)
        with self.assertRaises(LuaConfigError):
            coerce_value("boolean", "yes")
        self.assertEqual(coerce_value("number", "42"), 42)
        self.assertEqual(coerce_value("number", "-3"), -3)
        self.assertEqual(coerce_value("number", "2.5"), 2.5)
        with self.assertRaises(LuaConfigError):
            coerce_value("number", "nan")
        with self.assertRaises(LuaConfigError):
            coerce_value("table", "x")
