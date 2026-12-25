"""Server settings screen: cluster.ini keys with game-accurate names.

All edits apply on the NEXT start (apply_scope=next_start); the preview
dialog says so explicitly.
"""

import curses

from ..widgets import confirm_dialog, menu_dialog, prompt_dialog, safe_add, zh_join
from .base import Screen, content_window, ensure_visible, enter_key, footer_help, header
from ...world.definitions import DefinitionRegistry

HELP = "j/k 选择  Enter 修改  ? 更多操作  q 返回"


class ClusterSettingsScreen(Screen):
    title = "服务器设置"
    help_keys = [
        ("j / k", "选择设置项"),
        ("Enter", "修改（重启后生效）"),
        ("r", "重新读取 cluster.ini"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster):
        super().__init__(app)
        self.cluster = cluster
        self.selected = 0
        self.offset = 0
        self.registry = DefinitionRegistry().load()
        self.load()

    def load(self):
        try:
            data = self.app.manager.cluster_config(self.cluster)
        except Exception as exc:
            data = {}
            self.app.message = "无法读取 cluster.ini：{}".format(exc)
        self.items = []
        for key, value in sorted(data.items()):
            definition = self.registry.get(key)
            self.items.append({
                "key": key, "value": value,
                "name": definition["name"],
                "type": definition.get("type"),
                "options": definition.get("options"),
                "default": definition.get("default"),
                "known": self.registry.known(key),
            })

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle=self.cluster)
        content = content_window(stdscr, theme, "{} — {}".format(self.title, self.cluster))
        height, width = content.getmaxyx()
        page_size = max(1, height - 4)
        if self.selected >= max(1, len(self.items)):
            self.selected = max(0, len(self.items) - 1)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not self.items:
            safe_add(content, 1, 2, "（cluster.ini 中没有可管理的设置）", theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(self.items))):
            if slot >= page_size:
                break
            item = self.items[index]
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            known = "" if item["known"] else " [未识别]"
            line = "{}{:<24} = {:<14} {}{}".format(
                mark, item["key"], repr(item["value"]), item["name"], known
            )
            safe_add(content, 1 + slot, 2, line[: width - 4], attr)
        safe_add(content, height - 2, 2,
                 "提示：所有修改在下次启动服务器后生效。", theme.attr(theme.PLAIN))
        if len(self.items) > page_size:
            safe_add(content, height - 1, 2,
                     "▲▼ 更多（{}/{}）".format(self.selected + 1, len(self.items))[: width - 4],
                     theme.attr(theme.PLAIN))
        footer_help(self.app, stdscr, HELP)

    def _current(self):
        if not self.items:
            return None
        if self.selected >= len(self.items):
            self.selected = 0
        return self.items[self.selected]

    def on_key(self, key):
        if key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(self.items) - 1), self.selected + 1)
        elif key in (ord("r"), ord("R")):
            self.load()
        elif enter_key(key):
            self._edit()
        return None

    def _edit(self):
        item = self._current()
        if item is None:
            return
        theme = self.app.theme
        if item["type"] == "boolean":
            new_value = not item["value"]
        elif item["options"]:
            options = list(item["options"])
            index = menu_dialog(self.app.stdscr, theme, zh_join("修改", item["name"]),
                                ["{}（当前）".format(o) if o == item["value"] else o for o in options])
            if index is None:
                return
            new_value = options[index]
        else:
            secret = item["key"] in ("cluster_password",)
            current_hint = "（已设置）" if secret and item["value"] else "{!r}".format(item["value"])
            text = prompt_dialog(self.app.stdscr, theme, zh_join("修改", item["name"]),
                                 "{} 当前值：{}\n输入新值：".format(item["key"], current_hint),
                                 input_len=60, secret=secret)
            if text is None:
                return
            new_value = text

        message = "{}\n  当前：{!r}\n  新值：{!r}\n\n重启服务器后生效。".format(
            item["key"], item["value"], new_value
        )
        if not confirm_dialog(self.app.stdscr, theme, "保存前预览", message):
            self.app.message = "已取消。"
            return
        try:
            backup = self.app.manager.set_cluster_config(self.cluster, item["key"], new_value)
        except Exception as exc:
            self.app.message = "保存失败：{}".format(exc)
            return
        if backup is None:
            self.app.message = "值没有变化。"
        else:
            self.app.message = "已保存（备份：{}），重启后生效。".format(backup)
        self.load()
