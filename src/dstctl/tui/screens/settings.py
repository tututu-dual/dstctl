"""World settings editor: categories, search, edit with preview (FR-034).

Layout: one row per setting; the selected item's description, options and
apply-scope hint render in a fixed detail area under the list, so long
lists scroll cleanly (the list page follows the selection).
"""

import curses

from ..widgets import clip_display, confirm_dialog, display_width, menu_dialog, prompt_dialog, safe_add, zh_join
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header, layout_profile

WORLDGEN_WARNING = "该参数仅在世界生成时生效，修改不会改变已生成的地图；dstctl 不会自动重置世界。"

SETTINGS_HELP = "h/l 分类  j/k 选择  Enter 修改  d 恢复默认  ? 更多操作  q 返回"


class SettingsScreen(Screen):
    title = "世界设置"
    help_keys = [
        ("h / l", "切换分类"),
        ("j / k", "选择设置项"),
        ("Enter", "修改（保存前预览）"),
        ("d", "恢复为游戏默认值"),
        ("/", "搜索（键名或中文名）"),
        ("r", "重新读取配置"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster, layer):
        super().__init__(app)
        self.cluster = cluster
        self.layer = layer
        self.selected = 0
        self.category_index = 0
        self.filter = ""
        self.list_offset = 0
        self.category_offset = 0
        self.load()

    def load(self):
        try:
            self.items = self.app.manager.world_settings_list(self.cluster, self.layer)
        except Exception as exc:
            self.items = []
            self.app.message = "无法读取配置：{}".format(exc)
        self.categories = []
        for item in self.items:
            if item["category"] not in self.categories:
                self.categories.append(item["category"])

    def _visible(self):
        if self.filter:
            needle = self.filter.lower()
            return [item for item in self.items
                    if needle in item["key"].lower() or needle in item["name"].lower()]
        if self.category_index < len(self.categories):
            return [item for item in self.items
                    if item["category"] == self.categories[self.category_index]]
        return self.items

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle="{}/{}".format(self.cluster, self.layer))
        content = content_window(
            stdscr, theme, "{} — {} / {}".format(self.title, self.cluster, self.layer)
        )
        height, width = content.getmaxyx()
        narrow = layout_profile(width) == "narrow"

        left_width = min(20, max(10, width // 4))
        # ---- category column (with its own scrolling) ----
        category_page = max(1, height - 5)
        self.category_offset = ensure_visible(
            self.category_index, category_page, self.category_offset
        )
        for slot, index in enumerate(range(self.category_offset, len(self.categories))):
            if slot >= category_page:
                break
            attr = theme.attr(theme.SELECTED, bold=True) \
                if index == self.category_index and not self.filter else theme.attr(theme.PLAIN)
            safe_add(content, 1 + slot, 2,
                     clip_display(self.categories[index], left_width - 2), attr)
        if len(self.categories) > category_page:
            safe_add(content, height - 1, 2,
                     clip_display("▲▼ 更多分类", left_width - 2), theme.attr(theme.PLAIN))

        # ---- settings list (one row per item, page follows selection) ----
        visible = self._visible()
        if self.selected >= max(1, len(visible)):
            self.selected = max(0, len(visible) - 1)
        list_page = max(1, height - 5)  # leaves room for the detail area
        self.list_offset = ensure_visible(self.selected, list_page, self.list_offset)

        right_x = left_width + 2
        if self.filter:
            label = "搜索：{}".format(self.filter)
            # right-align on the panel border so it never covers the title
            label_x = max(right_x, width - display_width(label) - 3)
            safe_add(content, 0, label_x, label, theme.attr(theme.ACCENT, bold=True))
        # adaptive row format: narrow terminals get tighter columns
        key_width, value_width = (24, 16) if not narrow else (16, 10)
        for slot, index in enumerate(range(self.list_offset, len(visible))):
            if slot >= list_page:
                break
            item = visible[index]
            attr = theme.attr(theme.SELECTED, bold=True) \
                if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            known = "" if item["known"] else " [未识别]"
            line = "{}{:<{}} = {!r:<{}} {}{}".format(
                mark, item["key"], key_width, item["value"], value_width,
                item["name"], known,
            )
            safe_add(content, 1 + slot, right_x, line[: width - right_x - 2], attr)

        # ---- fixed detail area for the selected item ----
        if visible and 0 <= self.selected < len(visible):
            item = visible[self.selected]
            scope = {"worldgen_only": "（仅生成时生效）", "next_start": "（重启后生效）"}.get(
                item["apply_scope"], ""
            )
            detail_row = height - 4
            hint = "说明：{}{}".format(item["description"] or "（无）", scope)
            safe_add(content, detail_row, right_x, hint[: width - right_x - 2],
                     theme.attr(theme.PLAIN))
            # the options line needs a lot of columns: wide terminals only
            if item["options"] and not narrow:
                safe_add(content, detail_row + 1, right_x,
                         "可选值：{}".format("、".join(item["options"]))[: width - right_x - 2],
                         theme.attr(theme.PLAIN))
        if len(visible) > list_page:
            safe_add(content, height - 1, right_x,
                     "▲▼ 更多设置（{}/{}）".format(self.selected + 1, len(visible))[: width - right_x - 2],
                     theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, SETTINGS_HELP)

    def _current(self):
        visible = self._visible()
        if not visible:
            return None
        if self.selected >= len(visible):
            self.selected = 0
        return visible[self.selected]

    def on_key(self, key):
        # vim-style movement
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(self._visible()) - 1), self.selected + 1)
        elif key in (curses.KEY_LEFT, ord("h")) and not self.filter:
            self.category_index = max(0, self.category_index - 1)
            self.selected = 0
            self.list_offset = 0
        elif key in (curses.KEY_RIGHT, ord("l")) and not self.filter:
            self.category_index = min(len(self.categories) - 1, self.category_index + 1)
            self.selected = 0
            self.list_offset = 0
        elif key == ord("/"):
            text = prompt_dialog(self.app.stdscr, self.app.theme, "搜索",
                                 "按键名或名称搜索（留空清除）：")
            self.filter = (text or "").strip()
            self.selected = 0
            self.list_offset = 0
        elif key in (ord("r"), ord("R")):
            self.load()
            self.selected = 0
            self.list_offset = 0
        elif key in (ord("d"), ord("D")):
            self._restore_default()
        elif enter_key(key):
            self._edit()
        return None

    def _edit(self):
        item = self._current()
        if item is None:
            return
        theme = self.app.theme
        if item["type"] == "table":
            self.app.message = "表格类型暂不支持编辑：{}".format(item["key"])
            return
        if item["type"] == "boolean":
            new_value = not item["value"]
        elif item["options"]:
            options = list(item["options"]) + ["自定义输入…"]
            index = menu_dialog(self.app.stdscr, theme, zh_join("修改", item["name"]),
                                ["{}（当前）".format(o) if o == item["value"] else o
                                 for o in options])
            if index is None:
                return
            if index == len(item["options"]):
                text = prompt_dialog(self.app.stdscr, theme, "自定义值",
                                     "输入 {} 的新值：".format(item["key"]))
                if text is None:
                    return
                new_value = text
            else:
                new_value = item["options"][index]
        else:
            text = prompt_dialog(self.app.stdscr, theme, zh_join("修改", item["name"]),
                                 "{} 当前值：{!r}\n输入新值：".format(item["key"], item["value"]))
            if text is None:
                return
            new_value = text

        message = "{}\n  当前：{!r}\n  新值：{!r}".format(item["key"], item["value"], new_value)
        if item["apply_scope"] == "worldgen_only":
            message += "\n\n" + WORLDGEN_WARNING
        if not confirm_dialog(self.app.stdscr, theme, "保存前预览", message):
            self.app.message = "已取消。"
            return
        try:
            backup = self.app.manager.set_world_setting(
                self.cluster, self.layer, item["key"], str(new_value)
            )
        except Exception as exc:
            self.app.message = "保存失败：{}".format(exc)
            return
        if backup is None:
            self.app.message = "值没有变化。"
        else:
            self.app.message = "已保存（备份：{}）".format(backup)
        self.load()

    def _restore_default(self):
        item = self._current()
        if item is None:
            return
        if item["default"] is None:
            self.app.message = "{} 在定义库中没有默认值。".format(item["key"])
            return
        if not confirm_dialog(self.app.stdscr, self.app.theme, "恢复默认值",
                              "将 {} 恢复为默认值 {!r}？".format(item["key"], item["default"])):
            return
        try:
            backup = self.app.manager.set_world_setting(
                self.cluster, self.layer, item["key"], use_default=True
            )
        except Exception as exc:
            self.app.message = "失败：{}".format(exc)
            return
        self.app.message = "已恢复默认值（备份：{}）".format(backup)
        self.load()
