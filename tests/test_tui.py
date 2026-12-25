"""TUI logic tests: key routing and state presentation (T20, curses-free)."""

import curses
import unittest
from pathlib import Path
from unittest import mock

from dstctl.models import ClusterStatus, ShardStatus
from dstctl.tui.theme import STATE_COLORS, Theme


class FakeManager:
    def __init__(self, statuses=None):
        self.statuses = statuses or []
        self.actions = []
        self.backups_list = []
        self.trash_list = []
        self.world_settings = []
        self.hook_lines = []
        self.mod_overrides = []
        self.tool_log_lines = []
        self.setup_mod_ids = []
        self.perms = {"whitelist": [], "blocklist": [], "adminlist": []}

    def world_settings_list(self, cluster, layer, category=None, known_only=False):
        return self.world_settings

    def all_statuses(self):
        return self.statuses

    def cluster_status(self, name):
        return self.statuses[0]

    def cluster_names(self):
        return [status.name for status in self.statuses]

    def backups(self, cluster=None):
        return list(self.backups_list)

    def trashed_clusters(self):
        return list(self.trash_list)

    def start(self, cluster, progress=None):
        self.actions.append(("start", cluster))

    def stop(self, cluster, force=False, immediate=False, wait=True):
        if force and immediate:
            self.actions.append(("stop_immediate", cluster))
        else:
            self.actions.append(("stop", cluster))

    def restart(self, cluster, force=False):
        self.actions.append(("restart", cluster))

    def backup(self, cluster):
        self.actions.append(("backup", cluster))

    def update(self, progress=None):
        self.actions.append(("update",))

    def check_update(self):
        return ("UP_TO_DATE", "1", "1")

    def running_clusters(self):
        return [status.name for status in self.statuses]

    def upgrade(self, grace_seconds=None, progress=None):
        self.actions.append(("upgrade",))

    def attach(self, cluster, shard=None):
        self.actions.append(("attach", cluster, shard))

    def save(self, cluster):
        self.actions.append(("save", cluster))
        return 2

    def rollback(self, cluster, days):
        self.actions.append(("rollback", cluster, days))

    def sync_mod_setup(self, cluster):
        self.actions.append(("sync_mod_setup", cluster))
        return Path("dedicated_server_mods_setup.lua"), list(self.setup_mod_ids)

    def delete_cluster(self, cluster):
        self.actions.append(("delete_cluster", cluster))

    def announce(self, cluster, text):
        self.actions.append(("announce", cluster, text))
        return True

    def delete_backup(self, filename):
        self.actions.append(("delete_backup", str(filename)))
        return Path(filename).name

    def tail_tool_log(self, lines=200):
        return list(self.tool_log_lines)

    def before_start_hooks(self):
        return list(self.hook_lines)

    def set_before_start_hooks(self, lines):
        self.hook_lines = list(lines)
        return self.hook_lines

    def mod_settings(self, cluster, layer):
        return list(self.mod_overrides)

    def set_mod_enabled(self, cluster, layer, mod_id, enabled):
        self.actions.append(("set_mod_enabled", cluster, layer, mod_id, enabled))
        return "backup.lua"

    def perm_list(self, cluster, kind):
        return list(self.perms.get(kind, []))

    def add_perm(self, cluster, kind, ku_id):
        if ku_id in self.perms.setdefault(kind, []):
            return False
        self.perms[kind].append(ku_id)
        return True

    def remove_perm(self, cluster, kind, ku_id):
        if ku_id not in self.perms.get(kind, []):
            return False
        self.perms[kind].remove(ku_id)
        return True


class FakeApp:
    def __init__(self, manager):
        self.manager = manager
        self.message = ""
        self.stdscr = None
        self.theme = None
        self.background = []

    def statuses(self):
        return self.manager.statuses

    def status_of(self, cluster):
        for status in self.manager.statuses:
            if status.name == cluster:
                return status
        return None

    def alerts(self):
        return []

    def clear_visible_alerts(self):
        self.visible_alerts = []

    def run_background(self, description, func, on_done=None, task=None):
        from dstctl.tui.tasks import BackgroundTask

        self.background.append(description)
        if task is None:
            task = BackgroundTask(description)  # 与真实 app 一致：返回 task
        # run synchronously in tests, emulating the worker thread
        try:
            result = func()
            task.finish(result, None)
            if on_done:
                on_done(result, None)
        except Exception as exc:
            task.finish(None, exc)
            if on_done:
                on_done(None, exc)
        return task


def make_status(name="Cluster_A", shards=(("Master", "RUNNING"), ("Caves", "RUNNING"))):
    return ClusterStatus(
        name=name, state="RUNNING", session_exists=True,
        shards=[ShardStatus(name=n, state=s) for n, s in shards],
    )


class ScrollOffsetTest(unittest.TestCase):
    def test_ensure_visible_follows_selection(self):
        from dstctl.tui.screens.base import ensure_visible

        # selected inside the current window: offset unchanged
        self.assertEqual(ensure_visible(3, 10, 0), 0)
        self.assertEqual(ensure_visible(9, 10, 0), 0)
        # selected past the bottom: page slides down
        self.assertEqual(ensure_visible(10, 10, 0), 1)
        self.assertEqual(ensure_visible(25, 10, 0), 16)
        # selected above the top: page slides up
        self.assertEqual(ensure_visible(15, 10, 16), 15)
        self.assertEqual(ensure_visible(0, 10, 16), 0)
        # degenerate page sizes never break
        self.assertEqual(ensure_visible(5, 0, 0), 0)

    def test_settings_screen_scrolls_past_one_page(self):
        manager = FakeManager([make_status()])
        manager.world_settings = [
            {"key": "k{}".format(i), "value": "default", "type": "string",
             "name": "k{}".format(i), "category": "测试分类", "description": "",
             "options": None, "default": "default",
             "apply_scope": "unknown", "known": True}
            for i in range(60)
        ]
        app = FakeApp(manager)
        from dstctl.tui.screens.settings import SettingsScreen

        screen = SettingsScreen(app, "Cluster_A", "Master")
        # simulate a terminal tall enough for 10 list rows (list_page=10)
        with mock.patch.object(type(screen), "draw", lambda self, stdscr: None):
            pass
        screen.list_offset = 0
        from dstctl.tui.screens.base import ensure_visible

        screen.selected = 45
        screen.list_offset = ensure_visible(screen.selected, 10, screen.list_offset)
        self.assertEqual(screen.list_offset, 36)  # window 36..45
        screen.selected = 0
        screen.list_offset = ensure_visible(screen.selected, 10, screen.list_offset)
        self.assertEqual(screen.list_offset, 0)


class ClipDisplayTest(unittest.TestCase):
    def test_clip_display_cuts_on_column_boundaries(self):
        from dstctl.tui.widgets import clip_display, display_width

        text = "启动 / 停止 / 立即停止 / 重启"
        for budget in (10, 12, 15, 20):
            clipped = clip_display(text, budget)
            self.assertLessEqual(display_width(clipped), budget, clipped)
            self.assertIn("…", clipped)

    def test_clip_display_no_ellipsis_when_fits(self):
        from dstctl.tui.widgets import clip_display

        self.assertEqual(clip_display("abc", 5), "abc")
        self.assertEqual(clip_display("服务器设置", 20), "服务器设置")


class MaskedInputTest(unittest.TestCase):
    """掩码输入（令牌/密码回显 *）的按键状态机。"""

    def test_typing_backspace_and_accept(self):
        from dstctl.tui.widgets import _mask_key

        buffer = []
        for ch in "pds-g^Ku":
            buffer, action = _mask_key(buffer, ch, 80)
            self.assertIsNone(action)
        self.assertEqual("".join(buffer), "pds-g^Ku")
        buffer, action = _mask_key(buffer, "\x7f", 80)  # DEL
        self.assertEqual("".join(buffer), "pds-g^K")
        buffer, action = _mask_key(buffer, curses.KEY_BACKSPACE, 80)
        self.assertEqual("".join(buffer), "pds-g^")
        buffer, action = _mask_key(buffer, "\n", 80)
        self.assertEqual(action, "accept")

    def test_escape_cancels_both_forms(self):
        from dstctl.tui.widgets import _mask_key

        self.assertEqual(_mask_key([], "\x1b", 80)[1], "cancel")
        self.assertEqual(_mask_key([], 27, 80)[1], "cancel")

    def test_keypad_enter_accepts(self):
        """部分终端（小键盘 Enter）以 curses.KEY_ENTER 整数到达。"""
        from dstctl.tui.widgets import _mask_key

        buffer, action = _mask_key(["a"], curses.KEY_ENTER, 80)
        self.assertEqual(action, "accept")
        self.assertEqual("".join(buffer), "a")

    def test_max_len_respected(self):
        from dstctl.tui.widgets import _mask_key

        buffer = []
        for ch in "123456":
            buffer, action = _mask_key(buffer, ch, 3)
        self.assertEqual("".join(buffer), "123")

    def test_special_keys_ignored(self):
        from dstctl.tui.widgets import _mask_key

        buffer, action = _mask_key(["a"], curses.KEY_LEFT, 80)
        self.assertEqual((buffer, action), (["a"], None))


class LineInputTest(unittest.TestCase):
    """_read_line：普通与掩码输入共用一套行编辑状态机。"""

    class _Dialog:
        def __init__(self, keys):
            self.keys = list(keys)
            self.drawn = []

        def getmaxyx(self):
            return (10, 80)

        def move(self, *args):
            pass

        def clrtoeol(self):
            pass

        def addstr(self, y, x, text):
            self.drawn.append(text)

        def refresh(self):
            pass

        def get_wch(self):
            if not self.keys:
                raise curses.error("no more keys")
            return self.keys.pop(0)

    def test_plain_input_edits_and_accepts(self):
        from dstctl.tui.widgets import _read_line

        dialog = self._Dialog(["a", "b", "\x7f", "c", "\n"])
        self.assertEqual(_read_line(dialog, 1, 2, 20, mask=None), "ac")
        self.assertIn("ab", dialog.drawn)
        self.assertIn("ac", dialog.drawn)

    def test_escape_cancels_instead_of_inserting(self):
        from dstctl.tui.widgets import _read_line

        dialog = self._Dialog(["x", "\x1b"])
        self.assertIsNone(_read_line(dialog, 1, 2, 20, mask=None))
        # 取消前只画过 "x"——Esc 不会作为字符进入缓冲区
        self.assertEqual(dialog.drawn, ["x"])

    def test_mask_echoes_stars(self):
        from dstctl.tui.widgets import _read_line

        dialog = self._Dialog(["s", "e", "c", "\n"])
        self.assertEqual(_read_line(dialog, 1, 2, 20), "sec")
        self.assertIn("***", dialog.drawn)
        self.assertNotIn("sec", dialog.drawn)


class BackgroundTaskTest(unittest.TestCase):
    def test_progress_lines_and_carriage_returns(self):
        from dstctl.tui.tasks import BackgroundTask

        task = BackgroundTask("测试")
        task.progress("第一行\n")
        task.progress("等待宽限期：剩余 30 秒\r")
        task.progress("等待宽限期：剩余 29 秒\r")
        task.progress("下一行\n")
        task.progress("部分行")
        lines, current, finished, _result, error = task.snapshot(10)
        self.assertEqual(lines, ["第一行", "下一行"])
        self.assertEqual(current, "部分行")
        self.assertFalse(finished)
        self.assertIsNone(error)

    def test_steamcmd_progress_ticks_overwrite_within_one_line(self):
        from dstctl.tui.tasks import BackgroundTask

        task = BackgroundTask("更新")
        task.progress('Update state (0x3) reconfiguring, progress: 0.00\r')
        task.progress('Update state (0x3) reconfiguring, progress: 37.21\r')
        lines, current, _finished, _result, _error = task.snapshot(10)
        self.assertEqual(lines, [])
        self.assertIn("37.21", current)  # only the latest tick survives

    def test_finish_records_result_and_error(self):
        from dstctl.tui.tasks import BackgroundTask

        task = BackgroundTask("备份")
        self.assertFalse(task.snapshot(0)[2])
        task.finish("path.tar.gz", None)
        lines, _current, finished, result, error = task.snapshot(0)
        self.assertTrue(finished)
        self.assertEqual(result, "path.tar.gz")
        self.assertIsNone(error)
        task.finish(None, RuntimeError("失败"))
        self.assertEqual(task.snapshot(0)[4].args, ("失败",))


class ThemeTest(unittest.TestCase):
    def test_state_colors_cover_all_states(self):
        for state in ("STOPPED", "STARTING", "RUNNING", "STOPPING",
                      "DEGRADED", "CRASHED", "UNKNOWN", "MISSING"):
            self.assertIn(state, STATE_COLORS)

    def test_state_text(self):
        theme = object.__new__(Theme)
        text = theme.state_text("RUNNING")
        self.assertIn("RUNNING", text)
        self.assertEqual(theme.state_text("CRASHED")[:1], "✖")


class MainScreenKeysTest(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager([make_status("Cluster_A"), make_status("Cluster_B")])
        self.app = FakeApp(self.manager)
        from dstctl.tui.screens.main import MainScreen

        self.screen = MainScreen(self.app)

    def test_arrow_keys_move_within_bounds(self):
        self.screen.on_key(curses.KEY_DOWN)
        self.assertEqual(self.screen.selected, 1)
        self.screen.on_key(curses.KEY_DOWN)
        self.assertEqual(self.screen.selected, 1)  # clamped
        self.screen.on_key(curses.KEY_UP)
        self.screen.on_key(curses.KEY_UP)
        self.assertEqual(self.screen.selected, 0)  # clamped

    def test_enter_opens_detail(self):
        from dstctl.tui.screens.detail import DetailScreen

        result = self.screen.on_key(10)
        self.assertIsInstance(result, DetailScreen)
        self.assertEqual(result.cluster, "Cluster_A")

    def test_mod_settings_d_writes_mod_setup(self):
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        self.manager.setup_mod_ids = ["111111111", "222222222"]
        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        screen.on_key(ord("d"))
        self.assertIn(("sync_mod_setup", "Cluster_A"), self.manager.actions)
        self.assertIn("2 个启用模组", self.app.message)

    def test_mod_settings_d_empty_setup_message(self):
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        screen.on_key(ord("d"))
        self.assertIn(("sync_mod_setup", "Cluster_A"), self.manager.actions)
        self.assertIn("没有启用的 Workshop 模组", self.app.message)

    def test_mod_settings_a_enables_by_bare_id(self):
        """原版做法：启用模组只需填 workshop ID，前缀自动补上。"""
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        self.app.stdscr = mock.MagicMock()
        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        with mock.patch("dstctl.tui.screens.mod_settings.prompt_dialog",
                        return_value="378160973"):
            screen.on_key(ord("a"))
        self.assertIn(("set_mod_enabled", "Cluster_A", "Master",
                       "workshop-378160973", True), self.manager.actions)
        self.assertIn("已启用 workshop-378160973", self.app.message)

    def test_mod_settings_a_full_id_accepted(self):
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        self.app.stdscr = mock.MagicMock()
        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        with mock.patch("dstctl.tui.screens.mod_settings.prompt_dialog",
                        return_value="workshop-378160973"):
            screen.on_key(ord("a"))
        self.assertIn(("set_mod_enabled", "Cluster_A", "Master",
                       "workshop-378160973", True), self.manager.actions)

    def test_mod_settings_a_cancel(self):
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        self.app.stdscr = mock.MagicMock()
        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        with mock.patch("dstctl.tui.screens.mod_settings.prompt_dialog",
                        return_value=None):
            screen.on_key(ord("a"))
        self.assertEqual(self.app.message, "已取消。")
        set_calls = [a for a in self.manager.actions
                     if a and a[0] == "set_mod_enabled"]
        self.assertEqual(set_calls, [])

    def test_mod_settings_a_existing_id_hints_toggle(self):
        from dstctl.tui.screens.mod_settings import ModSettingsScreen

        self.manager.mod_overrides = [{
            "id": "workshop-378160973", "enabled": False, "name": "x",
            "config_options": {}, "config_defs": [], "downloaded": False,
        }]
        self.app.stdscr = mock.MagicMock()
        screen = ModSettingsScreen(self.app, "Cluster_A", "Master")
        with mock.patch("dstctl.tui.screens.mod_settings.prompt_dialog",
                        return_value="378160973"):
            screen.on_key(ord("a"))
        self.assertIn("已在列表中", self.app.message)
        set_calls = [a for a in self.manager.actions
                     if a and a[0] == "set_mod_enabled"]
        self.assertEqual(set_calls, [])

    def test_detail_shortcut_keys_open_new_screens(self):
        from dstctl.tui.screens.cluster_settings import ClusterSettingsScreen
        from dstctl.tui.screens.detail import DetailScreen
        from dstctl.tui.screens.logs import LogScreen
        from dstctl.tui.screens.mod_settings import ModSettingsScreen
        from dstctl.tui.screens.permissions import PermScreen

        screen = DetailScreen(self.app, "Cluster_A")
        self.assertIsInstance(screen.on_key(ord("e")), ClusterSettingsScreen)
        self.assertIsInstance(screen.on_key(ord("w")), PermScreen)
        with mock.patch("dstctl.tui.screens.detail.MOD_SETTINGS_ENABLED", True):
            self.assertIsInstance(screen.on_key(ord("m")), ModSettingsScreen)
        # 日志/控制台用选中的世界层（本页 g/c 为唯一入口）
        log = screen.on_key(ord("g"))
        self.assertIsInstance(log, LogScreen)
        self.assertEqual((log.cluster, log.shard), ("Cluster_A", "Master"))

    def test_detail_m_mod_settings_disabled_shows_notice(self):
        """模组设置屏蔽时：m 只显示提示，不进入界面（代码保留）。"""
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        with mock.patch("dstctl.tui.screens.detail.MOD_SETTINGS_ENABLED", False):
            result = screen.on_key(ord("m"))
        self.assertIsNone(result)
        self.assertIn("暂未开放", self.app.message)

    def test_detail_v_saves_worlds(self):
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("v"))
        self.assertIn(("save", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.menu_dialog", return_value=1)  # 1 天
    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_detail_R_rolls_back_after_confirm(self, _confirm, _menu):
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("R"))
        self.assertIn(("rollback", "Cluster_A", 1), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.menu_dialog", return_value=0)  # 最近保存点
    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=False)
    def test_detail_R_cancel_skips_rollback(self, _confirm, _menu):
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("R"))
        self.assertNotIn(("rollback", "Cluster_A", 0), self.manager.actions)

    @mock.patch("dstctl.tui.screens.main.exact_dialog", return_value=True)
    def test_main_d_deletes_cluster_after_exact_confirm(self, _exact):
        """主界面 d：输入 Cluster 名称确认后移入回收站。"""
        self.screen.on_key(ord("d"))
        self.assertIn(("delete_cluster", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.screens.main.exact_dialog", return_value=False)
    def test_main_d_cancel_does_not_delete(self, _exact):
        self.screen.on_key(ord("d"))
        self.assertNotIn(("delete_cluster", "Cluster_A"), self.manager.actions)
        self.assertEqual(self.app.message, "已取消。")

    @mock.patch("dstctl.tui.screens.main.exact_dialog", return_value=True)
    def test_main_d_busy_does_not_start_delete(self, _exact):
        """已有后台操作时删除未启动。"""
        with mock.patch.object(self.app, "run_background", return_value=None):
            self.screen.on_key(ord("d"))
        self.assertIn("已有操作进行中", self.app.message)
        self.assertNotIn(("delete_cluster", "Cluster_A"), self.manager.actions)

    def test_detail_d_no_longer_deletes(self):
        """删除已移到主界面；详情页 d 不再触发删除。"""
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("d"))
        self.assertNotIn(("delete_cluster", "Cluster_A"), self.manager.actions)

    def test_shortcut_keys_open_screens(self):
        from dstctl.tui.screens.backups import BackupScreen
        from dstctl.tui.screens.trash import TrashScreen

        self.assertIsInstance(self.screen.on_key(ord("t")), TrashScreen)
        self.assertIsInstance(self.screen.on_key(ord("B")), BackupScreen)

    def test_H_opens_hooks_screen(self):
        from dstctl.tui.screens.hooks import HooksScreen

        result = self.screen.on_key(ord("H"))
        self.assertIsInstance(result, HooksScreen)
        self.assertEqual(result.hooks, [])

    def test_vim_jk_moves_selection(self):
        self.screen.on_key(ord("j"))
        self.assertEqual(self.screen.selected, 1)
        self.screen.on_key(ord("j"))
        self.assertEqual(self.screen.selected, 1)  # clamped
        self.screen.on_key(ord("k"))
        self.screen.on_key(ord("k"))
        self.assertEqual(self.screen.selected, 0)

    def test_s_starts_cluster_in_background(self):
        self.screen.on_key(ord("s"))
        self.assertEqual(self.app.background, ["启动 Cluster_A"])
        self.assertIn(("start", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_x_stops_after_confirmation(self, _confirm):
        self.screen.on_key(ord("x"))
        self.assertIn(("stop", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_X_immediate_stop_after_confirmation(self, _confirm):
        self.screen.on_key(ord("X"))
        self.assertIn("立即停止 Cluster_A", self.app.background[0])
        self.assertIn(("stop_immediate", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=False)
    def test_x_cancel_does_not_stop(self, _confirm):
        self.screen.on_key(ord("x"))
        self.assertNotIn(("stop", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_r_restarts_after_confirmation(self, _confirm):
        self.screen.on_key(ord("r"))
        self.assertIn(("restart", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_b_backs_up(self, _confirm):
        self.screen.on_key(ord("b"))
        self.assertIn(("backup", "Cluster_A"), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_u_updates_server_in_background(self, _confirm):
        self.screen.on_key(ord("u"))
        self.assertIn("更新服务器", self.app.background[0])
        self.assertIn(("update",), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_U_upgrade_flow(self, _confirm):
        self.manager.check_update = lambda: ("UPDATE_AVAILABLE", "111", "222")
        self.screen.on_key(ord("U"))
        self.assertEqual(
            self.app.background,
            ["检查服务器更新", "升级服务器（通知→停服→更新→重启）"],
        )
        self.assertIn(("upgrade",), self.manager.actions)

    def test_U_no_update_skips(self):
        self.manager.check_update = lambda: ("UP_TO_DATE", "111", "111")
        self.screen.on_key(ord("U"))
        self.assertEqual(self.app.background, ["检查服务器更新"])
        self.assertNotIn(("upgrade",), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=False)
    def test_u_cancel_skips_update(self, _confirm):
        self.screen.on_key(ord("u"))
        self.assertNotIn(("update",), self.manager.actions)

    @mock.patch("dstctl.tui.widgets.progress_dialog")
    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_u_shows_live_progress_popup(self, _confirm, popup):
        self.app.stdscr = mock.MagicMock()
        self.screen.on_key(ord("u"))
        self.assertIn(("update",), self.manager.actions)
        popup.assert_called_once()
        _stdscr, _theme, title, task = popup.call_args[0]
        self.assertEqual(title, "更新服务器")
        self.assertEqual(task.description, "更新服务器")
        self.assertTrue(task.finished)  # FakeApp runs synchronously

    @mock.patch("dstctl.tui.widgets.progress_dialog")
    @mock.patch("dstctl.tui.widgets.confirm_dialog", return_value=True)
    def test_U_upgrade_shows_check_then_upgrade_popups(self, _confirm, popup):
        self.app.stdscr = mock.MagicMock()
        self.manager.check_update = lambda: ("UPDATE_AVAILABLE", "111", "222")
        self.screen.on_key(ord("U"))
        self.assertIn(("upgrade",), self.manager.actions)
        self.assertEqual(popup.call_count, 2)
        check_title, upgrade_title = [args[0][2] for args in popup.call_args_list]
        self.assertEqual(check_title, "检查服务器更新")
        self.assertEqual(upgrade_title, "升级服务器")

    @mock.patch("dstctl.tui.widgets.progress_dialog")
    def test_U_check_runs_in_background_not_main_thread(self, popup):
        """The network check must not block the UI thread."""
        self.app.stdscr = mock.MagicMock()

        def slow_check():
            self.manager.actions.append(("check_update",))
            return ("UP_TO_DATE", "111", "111")

        self.manager.check_update = slow_check
        self.screen.on_key(ord("U"))
        self.assertIn(("check_update",), self.manager.actions)
        self.assertNotIn(("upgrade",), self.manager.actions)  # nothing to upgrade
        popup.assert_called_once()
        self.assertEqual(self.app.message, "已是最新版本，无需升级。")

    @mock.patch("dstctl.tui.widgets.progress_dialog")
    def test_U_check_error_surfaces_in_message(self, popup):
        self.app.stdscr = mock.MagicMock()

        def broken_check():
            raise RuntimeError("网络不可用")

        self.manager.check_update = broken_check
        self.screen.on_key(ord("U"))
        self.assertIn("网络不可用", self.app.message)
        self.assertNotIn(("upgrade",), self.manager.actions)

    def test_m_clears_alerts(self):
        self.app.visible_alerts = ["x"]
        self.screen.on_key(ord("m"))
        self.assertEqual(self.app.visible_alerts, [])

    def test_a_announces_on_detail(self):
        """公告在详情页：向该集群的运行中世界层广播。"""
        from dstctl.tui.screens.detail import DetailScreen

        self.app.stdscr = mock.MagicMock()
        screen = DetailScreen(self.app, "Cluster_A")
        with mock.patch("dstctl.tui.screens.detail.prompt_dialog",
                        return_value=" 十分钟后重启 "):
            screen.on_key(ord("a"))
        self.assertIn(("announce", "Cluster_A", "十分钟后重启"),
                      self.manager.actions)
        self.assertEqual(self.app.message, "已发送公告。")

    def test_a_announce_cancel(self):
        from dstctl.tui.screens.detail import DetailScreen

        self.app.stdscr = mock.MagicMock()
        screen = DetailScreen(self.app, "Cluster_A")
        with mock.patch("dstctl.tui.screens.detail.prompt_dialog", return_value=None):
            screen.on_key(ord("a"))
        self.assertEqual(self.app.message, "已取消。")
        announce_calls = [a for a in self.manager.actions
                          if a and a[0] == "announce"]
        self.assertEqual(announce_calls, [])

    def test_g_opens_tool_log_screen(self):
        """主界面 g = 工具日志（dstctl.log）；世界层日志在详情页。"""
        from dstctl.tui.screens.logs import LogScreen

        self.manager.tool_log_lines = ["钩子执行记录测试行"]
        result = self.screen.on_key(ord("g"))
        self.assertIsInstance(result, LogScreen)
        self.assertTrue(result.tool)
        result._reload()
        self.assertEqual(result.content, ["钩子执行记录测试行"])

    def test_D_writes_mod_setup_on_detail(self):
        """模组设置暂未开放，但写模组清单保留：详情页（存档界面）D 写 setup 文件。"""
        from dstctl.tui.screens.detail import DetailScreen

        self.manager.setup_mod_ids = ["111111111", "222222222"]
        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("D"))
        self.assertIn(("sync_mod_setup", "Cluster_A"), self.manager.actions)
        self.assertIn("2 个启用模组", self.app.message)

    def test_D_empty_setup_message(self):
        from dstctl.tui.screens.detail import DetailScreen

        screen = DetailScreen(self.app, "Cluster_A")
        screen.on_key(ord("D"))
        self.assertIn(("sync_mod_setup", "Cluster_A"), self.manager.actions)
        self.assertIn("没有启用的 Workshop 模组", self.app.message)


class BackupScreenTest(unittest.TestCase):
    """备份管理对齐 CLI：i 详情、d 删除（输入完整文件名确认）。"""

    def setUp(self):
        self.manager = FakeManager(make_status("Cluster_A"))
        self.app = FakeApp(self.manager)
        from dstctl.tui.screens.backups import BackupScreen

        self.manager.backups_list = [
            Path("/tmp/fake/Cluster_A-20261224-120000-abcdef01.tar.gz"),
        ]
        self.screen = BackupScreen(self.app)

    def test_d_deletes_after_exact_confirm(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.backups.exact_dialog", return_value=True):
            self.screen.on_key(ord("d"))
        self.assertIn(
            ("delete_backup", "/tmp/fake/Cluster_A-20261224-120000-abcdef01.tar.gz"),
            self.manager.actions)
        self.assertIn("已删除备份", self.app.message)

    def test_d_delete_cancel(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.backups.exact_dialog", return_value=False):
            self.screen.on_key(ord("d"))
        self.assertEqual(self.app.message, "已取消。")
        deletes = [a for a in self.manager.actions
                   if a and a[0] == "delete_backup"]
        self.assertEqual(deletes, [])

    def test_i_shows_backup_details(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.services.backup.parse_backup_name",
                        return_value=("Cluster_A", "20261224-120000")):
            with mock.patch("dstctl.services.backup.read_backup_manifest",
                            return_value={"created_at": "2026-12-24 12:00:00",
                                          "file_count": 3, "total_bytes": 123456}):
                with mock.patch("dstctl.services.backup.verify_backup_archive",
                                return_value={"ok": True, "sha256": "abcdef",
                                              "error": None}):
                    with mock.patch(
                            "dstctl.tui.screens.backups.info_dialog",
                            return_value=None) as info:
                        self.screen.on_key(ord("i"))
        self.assertEqual(info.call_args[0][2], "备份详情")
        self.assertIn("Cluster_A", info.call_args[0][3])
        self.assertIn("3", info.call_args[0][3])

    def test_i_verify_failure_reports_message(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.services.backup.parse_backup_name",
                        return_value=None):
            with mock.patch("dstctl.services.backup.read_backup_manifest",
                            return_value={}):
                with mock.patch("dstctl.services.backup.verify_backup_archive",
                                side_effect=OSError("读取失败")):
                    self.screen.on_key(ord("i"))
        self.assertIn("无法读取备份", self.app.message)


class HooksScreenTest(unittest.TestCase):
    """启动前钩子界面：添加/移除/取消。"""

    def setUp(self):
        self.manager = FakeManager(make_status("Cluster_A"))
        self.app = FakeApp(self.manager)
        from dstctl.tui.screens.hooks import HooksScreen

        self.screen = HooksScreen(self.app)

    def test_add_hook_via_prompt(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.hooks.prompt_dialog",
                        return_value="  export https_proxy=http://127.0.0.1:7890  "):
            self.screen.on_key(ord("a"))
        self.assertEqual(self.manager.hook_lines,
                         ["export https_proxy=http://127.0.0.1:7890"])
        self.assertEqual(self.screen.selected, 0)

    def test_add_hook_cancel(self):
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.hooks.prompt_dialog", return_value=None):
            self.screen.on_key(ord("a"))
        self.assertEqual(self.manager.hook_lines, [])
        self.assertEqual(self.app.message, "已取消。")

    def test_remove_hook_after_confirm(self):
        self.manager.hook_lines = ["export A=1", "export B=2"]
        self.screen.load()
        self.screen.selected = 0
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.hooks.confirm_dialog", return_value=True):
            self.screen.on_key(ord("d"))
        self.assertEqual(self.manager.hook_lines, ["export B=2"])

    def test_remove_hook_cancel(self):
        self.manager.hook_lines = ["export A=1"]
        self.screen.load()
        self.app.stdscr = mock.MagicMock()
        with mock.patch("dstctl.tui.screens.hooks.confirm_dialog", return_value=False):
            self.screen.on_key(ord("d"))
        self.assertEqual(self.manager.hook_lines, ["export A=1"])
        self.assertEqual(self.app.message, "已取消。")

    def test_remove_empty_sets_message(self):
        self.screen.on_key(ord("d"))
        self.assertEqual(self.app.message, "没有钩子可移除。")


class PermScreenTest(unittest.TestCase):
    """权限名单界面：添加/移除后的消息与名单状态。"""

    def setUp(self):
        self.manager = FakeManager([make_status("Cluster_A")])
        self.app = FakeApp(self.manager)
        from dstctl.tui.screens.permissions import PermScreen

        self.screen = PermScreen(self.app, "Cluster_A")

    @mock.patch("dstctl.tui.screens.permissions.prompt_dialog", return_value="KU_new")
    def test_add_formats_id_in_message(self, _prompt):
        self.screen.on_key(ord("a"))
        self.assertEqual(self.app.message, "已添加 KU_new")
        self.assertIn("KU_new", self.manager.perms["whitelist"])

    @mock.patch("dstctl.tui.screens.permissions.prompt_dialog", return_value="KU_new")
    def test_add_duplicate_reports_existing_id(self, _prompt):
        self.manager.perms["whitelist"] = ["KU_new"]
        self.screen.load()
        self.screen.on_key(ord("a"))
        self.assertEqual(self.app.message, "KU_new 已在名单中")

    def test_remove_formats_id_in_message(self):
        self.manager.perms["whitelist"] = ["KU_abc"]
        self.screen.load()
        self.screen.on_key(ord("d"))
        self.assertEqual(self.app.message, "已移除 KU_abc")
        self.assertEqual(self.manager.perms["whitelist"], [])


class SettingsScreenLogicTest(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager([make_status()])
        self.manager.world_settings = [
            {"key": "winter", "value": "longseason", "type": "string",
             "name": "冬季长度", "category": "时间与季节", "description": "",
             "options": ["default", "longseason"], "default": "default",
             "apply_scope": "worldgen_only", "known": True},
            {"key": "mod_x", "value": "1", "type": "string",
             "name": "mod_x", "category": "其他 / 未识别设置", "description": "",
             "options": None, "default": None,
             "apply_scope": "unknown", "known": False},
        ]
        self.app = FakeApp(self.manager)
        from dstctl.tui.screens.settings import SettingsScreen

        self.screen = SettingsScreen(self.app, "Cluster_A", "Master")

    def test_categories_extracted_in_order(self):
        self.assertEqual(self.screen.categories, ["时间与季节", "其他 / 未识别设置"])

    def test_category_navigation_and_visible_items(self):
        self.assertEqual([i["key"] for i in self.screen._visible()], ["winter"])
        self.screen.on_key(curses.KEY_RIGHT)
        self.assertEqual([i["key"] for i in self.screen._visible()], ["mod_x"])
        self.screen.on_key(curses.KEY_LEFT)
        self.screen.on_key(curses.KEY_LEFT)
        self.assertEqual(self.screen.category_index, 0)

    def test_filter_matches_key_and_name(self):
        self.screen.filter = "冬季"
        self.assertEqual([i["key"] for i in self.screen._visible()], ["winter"])
        self.screen.filter = "mod"
        self.assertEqual([i["key"] for i in self.screen._visible()], ["mod_x"])
