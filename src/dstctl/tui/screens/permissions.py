"""Permission lists screen: whitelist / blocklist / adminlist / token.

The lists are read live by the server (whitelist on join, adminlist on
command); the cluster token is read at startup, so it applies on the next
start.
"""

import curses

from ..widgets import display_width, prompt_dialog, safe_add
from .base import Screen, content_window, ensure_visible, footer_help, header

KINDS = ("whitelist", "blocklist", "adminlist", "token")
KIND_NAMES = {"whitelist": "白名单", "blocklist": "黑名单", "adminlist": "管理员名单",
              "token": "令牌"}

HELP = "h/l 名单  j/k 选择  a 添加  ? 更多操作  q 返回"


class PermScreen(Screen):
    title = "权限名单"
    help_keys = [
        ("h / l", "切换名单（白/黑/管理员/令牌）"),
        ("j / k", "选择条目"),
        ("a", "添加 Klei ID / 设置令牌"),
        ("d", "移除选中 ID"),
        ("r", "刷新"),
        ("q", "返回"),
    ]

    def __init__(self, app, cluster):
        super().__init__(app)
        self.cluster = cluster
        self.kind_index = 0
        self.selected = 0
        self.offset = 0
        self.token = None
        self.load()

    @property
    def kind(self):
        return KINDS[self.kind_index]

    def load(self):
        if self.kind == "token":
            try:
                self.token = self.app.manager.cluster_token(self.cluster)
            except Exception as exc:
                self.token = None
                self.app.message = "无法读取令牌：{}".format(exc)
            return
        try:
            self.ids = self.app.manager.perm_list(self.cluster, self.kind)
        except Exception as exc:
            self.ids = []
            self.app.message = "无法读取名单：{}".format(exc)

    def draw(self, stdscr):
        theme = self.app.theme
        header(self.app, stdscr, subtitle=self.cluster)
        content = content_window(stdscr, theme, "{} — {}".format(self.title, self.cluster))
        height, width = content.getmaxyx()

        # kind tabs (row 1: row 0 is the panel's top border); positions are
        # computed from real display widths so labels never overlap
        tab_x = 2
        for index, kind in enumerate(KINDS):
            label = "[{}]".format(KIND_NAMES[kind])
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.kind_index else theme.attr(theme.PLAIN)
            safe_add(content, 1, tab_x, label, attr)
            tab_x += display_width(label) + 2

        if self.kind == "token":
            self._draw_token(content, theme)
        else:
            self._draw_list(content, theme, height, width)
        footer_help(self.app, stdscr, HELP)

    def _draw_token(self, content, theme):
        if self.token:
            masked = "{}…{}".format(self.token[:8], self.token[-4:])
            safe_add(content, 3, 2, "服务器令牌：{}（{} 字符）".format(masked, len(self.token)),
                     theme.attr(theme.RUNNING, bold=True))
        else:
            safe_add(content, 3, 2, "（尚未设置 cluster_token，服务器无法在公共列表显示）",
                     theme.attr(theme.ERROR, bold=True))
        safe_add(content, 5, 2, "按 a 粘贴 Klei 服务器令牌（重启后生效）。", theme.attr(theme.PLAIN))
        safe_add(content, 6, 2, "获取：https://accounts.klei.com/account/game/servers?game=DontStarveTogether",
                 theme.attr(theme.PLAIN))

    def _draw_list(self, content, theme, height, width):
        page_size = max(1, height - 5)
        if self.selected >= max(1, len(self.ids)):
            self.selected = max(0, len(self.ids) - 1)
        self.offset = ensure_visible(self.selected, page_size, self.offset)
        if not self.ids:
            safe_add(content, 3, 2, "（{}为空，按 a 添加 KU_ 开头的 Klei ID）".format(KIND_NAMES[self.kind]),
                     theme.attr(theme.PLAIN))
        for slot, index in enumerate(range(self.offset, len(self.ids))):
            if slot >= page_size:
                break
            ku_id = self.ids[index]
            attr = theme.attr(theme.SELECTED, bold=True) if index == self.selected else theme.attr(theme.PLAIN)
            mark = "▸" if index == self.selected else " "
            safe_add(content, 3 + slot, 2, "{}{}".format(mark, ku_id)[: width - 4], attr)
        safe_add(content, height - 2, 2,
                 "名单保存在集群目录本身（<Cluster>/），服务器启动时读取。",
                 theme.attr(theme.PLAIN))

    def on_key(self, key):
        if key in (curses.KEY_LEFT, ord("h")):
            self.kind_index = max(0, self.kind_index - 1)
            self.selected = 0
            self.offset = 0
            self.load()
        elif key in (curses.KEY_RIGHT, ord("l")):
            self.kind_index = min(len(KINDS) - 1, self.kind_index + 1)
            self.selected = 0
            self.offset = 0
            self.load()
        elif key in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, len(self.ids) - 1), self.selected + 1)
        elif key in (ord("r"), ord("R")):
            self.load()
        elif key in (ord("a"), ord("A")):
            if self.kind == "token":
                self._set_token()
            else:
                self._add()
        elif key in (ord("d"), ord("D")):
            if self.kind != "token":
                self._remove()
        return None

    def _set_token(self):
        text = prompt_dialog(self.app.stdscr, self.app.theme, "设置服务器令牌",
                             "粘贴 Klei 服务器令牌：", input_len=80, secret=True)
        if not text:
            return
        try:
            path = self.app.manager.set_cluster_token(self.cluster, text.strip())
        except Exception as exc:
            self.app.message = "设置失败：{}".format(exc)
            return
        self.app.message = "已写入 {}（重启后生效）".format(path.name)
        self.load()

    def _add(self):
        text = prompt_dialog(self.app.stdscr, self.app.theme,
                             "添加到{}".format(KIND_NAMES[self.kind]),
                             "输入 Klei ID（形如 KU_xxxxxxxx）：")
        if not text:
            return
        try:
            added = self.app.manager.add_perm(self.cluster, self.kind, text.strip())
        except Exception as exc:
            self.app.message = "添加失败：{}".format(exc)
            return
        self.app.message = ("已添加 {}".format(text.strip()) if added
                            else "{} 已在名单中".format(text.strip()))
        self.load()

    def _remove(self):
        if self.selected >= len(self.ids):
            return
        ku_id = self.ids[self.selected]
        try:
            removed = self.app.manager.remove_perm(self.cluster, self.kind, ku_id)
        except Exception as exc:
            self.app.message = "移除失败：{}".format(exc)
            return
        self.app.message = ("已移除 {}".format(ku_id) if removed
                            else "{} 不在名单中".format(ku_id))
        self.selected = max(0, self.selected - 1)
        self.load()
