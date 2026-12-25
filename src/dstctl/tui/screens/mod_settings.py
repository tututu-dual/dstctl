"""Mod settings screen: modoverrides.lua per world layer.

Requires the cluster stopped (the manager refuses edits while running).
"""

import curses

from ..widgets import confirm_dialog, menu_dialog, prompt_dialog, safe_add, zh_join
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header
from ...services.mod_config import normalize_mod_id

HELP = "j/k 选择  Enter 参数  Space 启停  a 添加  d 写清单  ? 更多操作  q 返回"


class ModSettingsScreen(Screen):
    title = "模组设置"
    help_keys = [
        ("j / k", "选择模组"),
        ("Enter", "修改选中模组的参数"),
        ("Space", "启用 / 禁用模组"),
        ("a", "添加模组（输入 workshop ID 即可，前缀可省略）"),
        ("d", "写入模组清单（dedicated_server_mods_setup.lua，启动时游戏下载/更新）"),
        ("r", "刷新"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster, layer):
        super().__init__(app)
        self.cluster = cluster
        self.layer = layer
        self.selected = 0
        self.offset = 0
        self.load()

    def load(self):
        try:
            self.mods = self.app.manager.mod_settings(self.cluster, self.layer)
        except Exception as exc:
            self.mods = []
            self.app.message = "无法读取模组设置：{}".format(exc)

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle="{}/{}".format(self.cluster, self.layer))
        content = content_window(
            stdscr, theme, "{} — {} / {}".format(self.title, self.cluster, self.layer)
        )
        height, width = content.getmaxyx()
        page_size = max(1, height - 5)
        if self.selected >= max(1, len(self.mods)):
            self.selected = max(0, len(self.mods) - 1)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not self.mods:
            safe_add(content, 1, 2, "（modoverrides.lua 中没有模组条目）", theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(self.mods))):
            if slot >= page_size:
                break
            mod = self.mods[index]
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            state = "启用" if mod["enabled"] else "禁用"
            # the id column already identifies the mod; a name equal to the
            # id (unparsed info) adds nothing
            name = mod["name"] if mod["name"] != mod["id"] else ""
            downloaded = "" if mod.get("downloaded", True) else " 未下载"
            line = "{}{:<2} {:<28} {}{}".format(mark, state, mod["id"], name, downloaded)
            safe_add(content, 1 + slot, 2, line[: width - 4], attr)
            if index == self.selected:
                options = mod.get("config_options") or {}
                hint = "参数：{}".format("、".join(
                    "{}={!r}".format(k, v) for k, v in options.items()
                ) or "（无）")
                if not mod.get("downloaded", True):
                    hint += "　⚠ 未下载（按 d 写清单，启动时游戏自动下载/更新）"
                safe_add(content, height - 4, 2, hint[: width - 4], theme.attr(theme.PLAIN))
        safe_add(content, height - 2, 2,
                 "修改模组设置需要 Cluster 已停止（会自动拒绝运行中的服务器）。",
                 theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, HELP)

    def _current(self):
        if not self.mods:
            return None
        if self.selected >= len(self.mods):
            self.selected = 0
        return self.mods[self.selected]

    def on_key(self, key):
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(self.mods) - 1), self.selected + 1)
        elif key in (ord("r"), ord("R")):
            self.load()
        elif key == ord(" "):
            self._toggle()
        elif key in (ord("a"), ord("A")):
            self._add()
        elif key == ord("d"):
            self._sync_mod_setup()
        elif enter_key(key):
            self._edit_option()
        return None

    def _sync_mod_setup(self):
        """d: 把该 Cluster 启用的模组写入 dedicated_server_mods_setup.lua。"""
        try:
            path, written = self.app.manager.sync_mod_setup(self.cluster)
        except Exception as exc:
            self.app.message = "写入模组清单失败：{}".format(exc)
            return
        if written:
            self.app.message = "已写入 {} 个启用模组到 {}（启动时游戏自动下载/更新）。".format(
                len(written), path.name)
        else:
            self.app.message = "已写入空清单 {}（{} 没有启用的 Workshop 模组）。".format(
                path.name, self.cluster)

    def _add(self):
        """原版做法：在存档里启用模组只需填 workshop ID（前缀可省略）。"""
        raw = prompt_dialog(
            self.app.stdscr, self.app.theme, "添加模组",
            "输入 Workshop ID（例：378160973 或 workshop-378160973）",
            input_len=30,
        )
        if raw is None or not raw.strip():
            self.app.message = "已取消。"
            return
        mod_id = normalize_mod_id(raw)
        if any(mod["id"] == mod_id for mod in self.mods):
            self.app.message = "{} 已在列表中（用 Space 切换启用）。".format(mod_id)
            return
        try:
            self.app.manager.set_mod_enabled(
                self.cluster, self.layer, mod_id, True)
        except Exception as exc:
            self.app.message = "添加失败：{}".format(exc)
            return
        self.load()
        for index, mod in enumerate(self.mods):
            if mod["id"] == mod_id:
                self.selected = index
                break
        self.app.message = "已启用 {}（启动时由游戏自动下载/更新）。".format(mod_id)

    def _toggle(self):
        mod = self._current()
        if mod is None:
            return
        try:
            backup = self.app.manager.set_mod_enabled(
                self.cluster, self.layer, mod["id"], not mod["enabled"]
            )
        except Exception as exc:
            self.app.message = "失败：{}".format(exc)
            return
        if backup is None:
            self.app.message = "没有变化。"
        else:
            self.app.message = "已{} {}（备份：{}）".format(
                "启用" if not mod["enabled"] else "禁用", mod["id"], backup
            )
        self.load()

    def _edit_option(self):
        mod = self._current()
        if mod is None:
            return
        definitions = mod.get("config_defs", [])
        if not definitions:
            if not mod.get("downloaded", True):
                self.app.message = (
                    "{0} 未下载到本地（mods/ 与 ugc_mods/ 下都没有该模组），无法读取参数定义。\n"
                    "启动服务器时 dstctl 会把启用模组写入 dedicated_server_mods_setup.lua，\n"
                    "由游戏服务器自动下载/更新（mods.auto_download），"
                    "也可手动运行 `dstctl mod-download {0}`。"
                ).format(mod["id"])
            elif mod.get("modinfo_error"):
                self.app.message = "{} 的 modinfo.lua 无法解析：{}".format(
                    mod["id"], mod["modinfo_error"]
                )
            else:
                self.app.message = "{} 没有可配置参数。".format(mod["id"])
            return
        options = [
            "{}：{!r}".format(definition["label"], mod["config_options"].get(definition["name"], definition.get("default")))
            for definition in definitions
        ]
        index = menu_dialog(self.app.stdscr, self.app.theme,
                            zh_join("修改", mod["name"]) + " 的参数", options)
        if index is None:
            return
        definition = definitions[index]
        option_key = definition["name"]
        current = mod["config_options"].get(option_key, definition.get("default"))
        if definition.get("options"):
            value_options = ["{}（当前）".format(o["label"]) if o["data"] == current else o["label"]
                             for o in definition["options"]]
            value_index = menu_dialog(self.app.stdscr, self.app.theme,
                                      "{} 的值".format(definition["label"]), value_options)
            if value_index is None:
                return
            new_value = definition["options"][value_index]["data"]
        elif isinstance(definition.get("default"), bool):
            new_value = not bool(current)
            if not confirm_dialog(self.app.stdscr, self.app.theme, "切换布尔值",
                                  "{}: {!r} -> {!r}".format(option_key, current, new_value)):
                return
        else:
            text = prompt_dialog(self.app.stdscr, self.app.theme,
                                 "{} 的新值".format(definition["label"]),
                                 "当前值：{!r}\n输入：".format(current))
            if text is None:
                return
            new_value = text
        try:
            backup = self.app.manager.set_mod_option(
                self.cluster, self.layer, mod["id"], option_key, new_value
            )
        except Exception as exc:
            self.app.message = "保存失败：{}".format(exc)
            return
        self.app.message = "已保存（备份：{}）".format(backup)
        self.load()
