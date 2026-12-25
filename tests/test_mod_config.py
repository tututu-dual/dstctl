"""modoverrides.lua reading/editing and modinfo parsing."""

import unittest
from pathlib import Path

from dstctl.errors import NotFoundError
from dstctl.services.mod_config import (
    parse_modinfo,
    parse_modoverrides,
    read_mod_settings,
    set_mod_enabled,
    set_mod_option,
)

from .helpers import TempEnv

MODOVERRIDES = """-- 模组配置
return {
\t["workshop-378160973"] = {
\t\tenabled = true,
\t},
\t["workshop-462434129"] = {
\t\tenabled = true,
\t\tconfiguration_options = {
\t\t\tmode = "normal",
\t\t\tamount = 3,
\t\t},
\t},
}
"""

MODINFO = """return {
    name = "模组名称",
    configuration_options = {
        {
            name = "mode",
            label = "模式",
            options = {
                { description = "普通", data = "normal" },
                { description = "困难", data = "hard" },
            },
            default = "normal",
        },
        {
            name = "amount",
            label = "数量",
            default = 1,
        },
    },
}
"""


class ModOverridesTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.layer = self.env.make_cluster("Cluster_A") / "Master"
        self.overrides = self.layer / "modoverrides.lua"
        self.overrides.write_text(MODOVERRIDES, encoding="utf-8")
        self.install = self.env.root / "dstserver"
        mod_dir = self.install / "mods" / "workshop-462434129"
        mod_dir.mkdir(parents=True)
        (mod_dir / "modinfo.lua").write_text(MODINFO, encoding="utf-8")

    def tearDown(self):
        self.env.cleanup()

    def test_parse_modoverrides(self):
        mods = parse_modoverrides(self.overrides)
        self.assertEqual(len(mods), 2)
        first, second = mods
        self.assertEqual(first["id"], "workshop-378160973")
        self.assertTrue(first["enabled"])
        self.assertEqual(second["config_options"], {"mode": "normal", "amount": 3})

    def test_missing_file_returns_empty(self):
        self.assertEqual(parse_modoverrides(self.layer / "nope.lua"), [])

    def test_client_mods_disabled_entry_is_skipped(self):
        """原版把 client_mods_disabled 当客户端开关显式跳过，不是模组。"""
        path = self.layer / "edge.lua"
        path.write_text(
            'return {\n'
            '\t["client_mods_disabled"] = true,\n'
            '\t["workshop-111111111"] = { enabled = true },\n'
            '}\n', encoding="utf-8")
        mods = parse_modoverrides(path)
        self.assertEqual([m["id"] for m in mods], ["workshop-111111111"])

    def test_entry_without_enabled_field_is_disabled(self):
        """原版只处理 env.enabled ~= nil 的条目：无 enabled = 不启用。"""
        path = self.layer / "edge.lua"
        path.write_text(
            'return {\n'
            '\t["workshop-111111111"] = { configuration_options = { a = 1 } },\n'
            '}\n', encoding="utf-8")
        mods = parse_modoverrides(path)
        self.assertFalse(mods[0]["enabled"])
        self.assertEqual(mods[0]["config_options"], {"a": 1})

    def test_bare_digit_key_normalized_to_workshop_prefix(self):
        """原版 TryLoadMod 有 workshop- 前缀回退；解析侧同样归一化。"""
        path = self.layer / "edge.lua"
        path.write_text(
            'return {\n'
            '\t["378160973"] = { enabled = true },\n'
            '}\n', encoding="utf-8")
        mods = parse_modoverrides(path)
        self.assertEqual(mods[0]["id"], "workshop-378160973")

    def test_parse_modinfo(self):
        info = parse_modinfo(self.install / "mods" / "workshop-462434129" / "modinfo.lua")
        self.assertEqual(info["name"], "模组名称")
        self.assertEqual([c["name"] for c in info["configuration_options"]], ["mode", "amount"])
        mode = info["configuration_options"][0]
        self.assertEqual(mode["options"], [
            {"label": "普通", "data": "normal"},
            {"label": "困难", "data": "hard"},
        ])
        self.assertEqual(mode["default"], "normal")

    def test_parse_modinfo_bare_assignments_real_format(self):
        """真实 modinfo.lua 是裸赋值列表：无 return、字段间无逗号。"""
        bare = '''name = "真实模组"
description = "由游戏本体下载的真实格式"
version = "1.2.3"
api_version = 10
dst_compatible = true
all_clients_require_mod = true
icon_atlas = "modicon.xml"
icon = "modicon.tex"
configuration_options =
{
    {
        name = "difficulty",
        label = "难度",
        default = "normal",
        options =
        {
            { description = "普通", data = "normal" },
            { description = "困难", data = "hard" },
        },
    },
}
'''
        bare_path = self.install / "mods" / "workshop-123456" / "modinfo.lua"
        bare_path.parent.mkdir(parents=True)
        bare_path.write_text(bare, encoding="utf-8")
        info = parse_modinfo(bare_path)
        self.assertEqual(info["name"], "真实模组")
        self.assertEqual([c["name"] for c in info["configuration_options"]], ["difficulty"])
        self.assertEqual(info["configuration_options"][0]["default"], "normal")

    def test_parse_modinfo_never_executes_code(self):
        """含可执行代码的 modinfo：字面量字段照常提取，代码绝不执行。"""
        evil = 'name = "x"\nrequire("os").execute("touch /tmp/evil-ran")\n'
        evil_path = self.install / "mods" / "workshop-evil" / "modinfo.lua"
        evil_path.parent.mkdir(parents=True)
        evil_path.write_text(evil, encoding="utf-8")
        info = parse_modinfo(evil_path)
        self.assertEqual(info["name"], "x")  # 字面量 name 无害，照常提取
        self.assertEqual(info["configuration_options"], [])
        self.assertFalse((Path("/tmp/evil-ran")).exists())  # 从未执行

    def test_parse_modinfo_real_style_with_functions(self):
        """真实 modinfo：函数 + 长括号 + 注释混排，字面量仍能提取。"""
        real = '''name = "Epic Healthbar"
author = "Tykvesh"
version = "105"
version_description = --comment
[[
Minor fixes.
]]

function DoInit(locale, env)
\tSTRINGS = locale ~= nil and LOCALE[locale:upper():sub(0, 2)] or LOCALE.EN
end

configuration_options =
{
    {
        name = "show_percent",
        label = "显示百分比",
        default = true,
    },
    {
        name = "size",
        label = "大小",
        default = 1,
        options =
        {
            { description = "小", data = 1 },
            { description = "大", data = 5 },
        },
    },
}
'''
        real_path = self.install / "mods" / "workshop-real" / "modinfo.lua"
        real_path.parent.mkdir(parents=True)
        real_path.write_text(real, encoding="utf-8")
        info = parse_modinfo(real_path)
        self.assertEqual(info["name"], "Epic Healthbar")
        self.assertEqual([c["name"] for c in info["configuration_options"]],
                         ["show_percent", "size"])
        self.assertEqual(info["configuration_options"][1]["default"], 1)

    def test_parse_modinfo_bilingual_expression_name(self):
        """双语条件表达式名字：name = isCh and "中文" or "English"。"""
        bilingual = '''name = isCh and "能力勋章" or "Functional Medal"
author = "x"
configuration_options = {
    { name = "language_switch", label = "语言", default = "ch" },
}
'''
        path = self.install / "mods" / "workshop-bi" / "modinfo.lua"
        path.parent.mkdir(parents=True)
        path.write_text(bilingual, encoding="utf-8")
        info = parse_modinfo(path)
        self.assertEqual(info["name"], "能力勋章")  # 取首个引号串，不取选项名
        self.assertEqual([c["name"] for c in info["configuration_options"]],
                         ["language_switch"])

    def test_parse_modinfo_commented_out_assignment_not_matched(self):
        """注释里的假 configuration_options/name 不得命中。"""
        tricky = '''-- configuration_options = { name = "fake" }
name = "真名"
configuration_options = {
    { name = "real_option", label = "真实选项" },
}
'''
        path = self.install / "mods" / "workshop-tricky" / "modinfo.lua"
        path.parent.mkdir(parents=True)
        path.write_text(tricky, encoding="utf-8")
        info = parse_modinfo(path)
        self.assertEqual(info["name"], "真名")
        self.assertEqual([c["name"] for c in info["configuration_options"]],
                         ["real_option"])

    def test_parse_modinfo_leveled_long_brackets(self):
        """分级长括号注释/字符串（--[==[...]==] / [=[...]=]）不截断提取。"""
        leveled = '''name = "x"
--[==[
    configuration_options = { stray }
]==]
version_description = [=[
包含 } 和 " 的长字符串
]=]
configuration_options = {
    { name = "opt", label = "L" },
}
'''
        path = self.install / "mods" / "workshop-leveled" / "modinfo.lua"
        path.parent.mkdir(parents=True)
        path.write_text(leveled, encoding="utf-8")
        info = parse_modinfo(path)
        self.assertEqual([c["name"] for c in info["configuration_options"]],
                         ["opt"])

    def test_read_mod_settings_enriches_names(self):
        mods = read_mod_settings(self.install, self.layer)
        by_id = {mod["id"]: mod for mod in mods}
        self.assertEqual(by_id["workshop-462434129"]["name"], "模组名称")
        self.assertEqual(by_id["workshop-378160973"]["name"], "workshop-378160973")

    def test_read_mod_settings_finds_game_downloaded_mod_in_ugc_mods(self):
        """游戏服务器从 dedicated_server_mods_setup.lua 下载的模组落在
        ugc_mods/<Cluster>/<Shard>/content/322330/<id>/，同样识别为已下载。"""
        mod_dir = (self.install / "ugc_mods" / "Cluster_A" / "Master"
                   / "content" / "322330" / "378160973")
        mod_dir.mkdir(parents=True)
        (mod_dir / "modinfo.lua").write_text(
            'return {\n  name = "UGC 模组",\n  configuration_options = {},\n}\n',
            encoding="utf-8")
        mods = {m["id"]: m for m in read_mod_settings(self.install, self.layer)}
        mod = mods["workshop-378160973"]
        self.assertTrue(mod["downloaded"])
        self.assertEqual(mod["name"], "UGC 模组")

    def test_config_defs_synthesized_from_modoverrides(self):
        """modinfo 的 configuration_options 是程序生成格式（函数调用，
        安全解析器不执行、取不到）时，用游戏落盘在 modoverrides.lua
        里的 configuration_options 合成参数定义——已下载的模组永远可配置。"""
        mod_dir = self.install / "mods" / "workshop-999888777"
        mod_dir.mkdir(parents=True)
        (mod_dir / "modinfo.lua").write_text(
            "return {\n"
            "  name = \"生成配置的模组\",\n"
            "  configuration_options = BuildOptions(),\n"
            "}\n", encoding="utf-8")
        self.overrides.write_text(
            'return {\n'
            '\t["workshop-378160973"] = {\n'
            '\t\tenabled = true,\n'
            '\t},\n'
            '\t["workshop-999888777"] = {\n'
            '\t\tenabled = true,\n'
            '\t\tconfiguration_options = {\n'
            '\t\t\tBatCloister = "not set",\n'
            '\t\t\tCaveSwamp = "must not have",\n'
            '\t\t\tenable_thing = true,\n'
            '\t\t\tamount = 5,\n'
            '\t\t},\n'
            '\t},\n'
            '\t["workshop-462434129"] = {\n'
            '\t\tenabled = true,\n'
            '\t\tconfiguration_options = {\n'
            '\t\t\tmode = "normal",\n'
            '\t\t\tamount = 3,\n'
            '\t\t},\n'
            '\t},\n'
            '}\n', encoding="utf-8")

        mods = {m["id"]: m for m in read_mod_settings(self.install, self.layer)}
        mod = mods["workshop-999888777"]
        self.assertTrue(mod["downloaded"])
        # BuildOptions() 是函数调用：安全解析器跳过、绝不执行，定义由
        # modoverrides.lua 的 configuration_options 合成
        self.assertEqual(mod["name"], "生成配置的模组")
        self.assertEqual([d["name"] for d in mod["config_defs"]],
                         ["BatCloister", "CaveSwamp", "amount", "enable_thing"])
        by_name = {d["name"]: d for d in mod["config_defs"]}
        self.assertEqual(by_name["BatCloister"]["default"], "not set")
        self.assertEqual(by_name["enable_thing"]["default"], True)
        self.assertEqual(by_name["amount"]["default"], 5)
        self.assertIsNone(by_name["amount"]["options"])  # 合成项无枚举，按值类型编辑

    def test_modoverrides_defs_fill_modinfo_gaps_only(self):
        """modinfo 能解析的项保留原定义（标签/枚举），modoverrides
        多出的键才合成——不覆盖、不重复。"""
        overrides = self.overrides.read_text(encoding="utf-8")
        overrides = overrides.replace(
            '\t\t\tamount = 3,\n',
            '\t\t\tamount = 3,\n\t\t\textra_key = "bonus",\n')
        self.overrides.write_text(overrides, encoding="utf-8")

        mods = {m["id"]: m for m in read_mod_settings(self.install, self.layer)}
        defs = mods["workshop-462434129"]["config_defs"]
        self.assertEqual([d["name"] for d in defs], ["mode", "amount", "extra_key"])
        mode = defs[0]
        self.assertEqual(mode["label"], "模式")  # modinfo 原样保留
        self.assertEqual(len(mode["options"]), 2)
        extra = defs[2]
        self.assertEqual((extra["label"], extra["default"], extra["options"]),
                         ("extra_key", "bonus", None))

    def test_disable_mod_keeps_configuration(self):
        backup = set_mod_enabled(self.layer, "workshop-462434129", False)
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        second = next(m for m in mods if m["id"] == "workshop-462434129")
        self.assertFalse(second["enabled"])
        self.assertEqual(second["config_options"], {"mode": "normal", "amount": 3})
        # comments and the other mod survive
        text = self.overrides.read_text(encoding="utf-8")
        self.assertIn("-- 模组配置", text)
        self.assertIn("workshop-378160973", text)

    def test_enable_new_mod_appends_entry(self):
        backup = set_mod_enabled(self.layer, "workshop-999", True)
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        self.assertIn("workshop-999", [m["id"] for m in mods])
        self.assertTrue(next(m for m in mods if m["id"] == "workshop-999")["enabled"])

    def test_enable_by_bare_workshop_id(self):
        """原版做法：只填数字 ID 也能启用（自动补 workshop- 前缀）。"""
        backup = set_mod_enabled(self.layer, "987654321", True)
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        self.assertIn("workshop-987654321", [m["id"] for m in mods])
        # 带前缀的 ID 指向同一条目：已启用再启用 = 无变化
        self.assertIsNone(set_mod_enabled(self.layer, "workshop-987654321", True))

    def test_disable_missing_mod_is_noop(self):
        self.assertIsNone(set_mod_enabled(self.layer, "workshop-999", False))

    def test_set_mod_option(self):
        backup = set_mod_option(self.layer, "workshop-462434129", "mode", "hard")
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        second = next(m for m in mods if m["id"] == "workshop-462434129")
        self.assertEqual(second["config_options"]["mode"], "hard")

    def test_set_mod_option_accepts_bare_id(self):
        """裸数字 ID 同样定位到 workshop- 前缀的条目（与 set_mod_enabled 一致）。"""
        backup = set_mod_option(self.layer, "462434129", "amount", 7)
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        second = next(m for m in mods if m["id"] == "workshop-462434129")
        self.assertEqual(second["config_options"]["amount"], 7)

    def test_set_mod_option_unchanged_returns_none(self):
        self.assertIsNone(
            set_mod_option(self.layer, "workshop-462434129", "mode", "normal")
        )

    def test_set_option_for_mod_without_config_creates_block(self):
        backup = set_mod_option(self.layer, "workshop-378160973", "level", 5)
        self.assertIsNotNone(backup)
        mods = parse_modoverrides(self.overrides)
        first = next(m for m in mods if m["id"] == "workshop-378160973")
        self.assertEqual(first["config_options"], {"level": 5})

    def test_set_option_for_missing_mod_raises(self):
        with self.assertRaises(NotFoundError):
            set_mod_option(self.layer, "workshop-999", "x", 1)
