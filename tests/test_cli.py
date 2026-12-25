"""CLI tree: every command parses, dangerous ones carry -y, hidden flags (T19)."""

import io
import os
import unittest
from pathlib import Path
from contextlib import redirect_stdout

from dstctl.cli import build_parser
from dstctl.main import main

from .helpers import TempEnv


class CliParserTest(unittest.TestCase):
    def setUp(self):
        self.parser = build_parser()

    def _choices(self):
        return self.parser._subparsers._group_actions[0].choices

    def test_all_plain_commands_exist(self):
        for command in (
            "ui", "list", "running", "status", "start", "stop", "restart",
            "attach", "console", "logs", "worlds", "world-settings", "world-set",
            "world-history", "backup", "restore", "update", "check-update",
            "doctor", "monitor", "uninstall", "init", "cluster", "config",
            "cluster-config", "whitelist", "blocklist", "adminlist", "mod-settings",
            "mod-download", "hook",
        ):
            self.assertIn(command, self._choices())

    def test_logs_without_args_is_tool_log(self):
        args = self.parser.parse_args(["logs"])
        self.assertIsNone(args.cluster)
        args = self.parser.parse_args(["logs", "C", "Master", "--grep", "ERROR"])
        self.assertEqual((args.cluster, args.shard), ("C", "Master"))

    def test_hook_subcommands_parse(self):
        args = self.parser.parse_args(["hook", "add", "export https_proxy=http://127.0.0.1:7890"])
        self.assertEqual((args.action, args.hook_command),
                         ("add", "export https_proxy=http://127.0.0.1:7890"))
        args = self.parser.parse_args(["hook", "remove", "2"])
        self.assertEqual((args.action, args.index), ("remove", 2))
        args = self.parser.parse_args(["hook", "list"])
        self.assertEqual(args.action, "list")

    def test_server_config_commands_parse(self):
        args = self.parser.parse_args(["cluster-config", "C", "--set", "max_players", "12"])
        self.assertEqual(args.set, ["max_players", "12"])
        args = self.parser.parse_args(["whitelist", "C", "--add", "KU_abc123"])
        self.assertEqual(args.add, "KU_abc123")
        args = self.parser.parse_args(["cluster-token", "C", "--set", "pds-token123"])
        self.assertEqual(args.set, "pds-token123")
        args = self.parser.parse_args(["upgrade", "--grace", "30", "-y"])
        self.assertEqual(args.grace, 30)
        args = self.parser.parse_args(["announce", "C", "服务器 10 分钟后重启"])
        self.assertEqual(args.text, "服务器 10 分钟后重启")
        args = self.parser.parse_args(["save", "C"])
        self.assertEqual(args.cluster, "C")
        args = self.parser.parse_args(["rollback", "C", "3", "-y"])
        self.assertEqual((args.days, args.yes), (3, True))
        args = self.parser.parse_args(["rollback", "C"])
        self.assertEqual(args.days, 1)  # default
        args = self.parser.parse_args(["logs", "C", "Master", "--grep", "ERROR"])
        self.assertEqual(args.grep, "ERROR")
        args = self.parser.parse_args(["blocklist", "C", "--remove", "KU_abc123"])
        self.assertEqual(args.remove, "KU_abc123")
        args = self.parser.parse_args(["mod-settings", "C", "Master", "--set", "workshop-1", "mode", "hard"])
        self.assertEqual(args.set, ["workshop-1", "mode", "hard"])
        args = self.parser.parse_args(["mod-settings", "C", "Master", "--disable", "workshop-1"])
        self.assertEqual(args.disable, "workshop-1")

    def test_cluster_subcommands_parse(self):
        args = self.parser.parse_args(["cluster", "delete", "MyCluster", "-y"])
        self.assertEqual((args.command, args.action, args.name), ("cluster", "delete", "MyCluster"))
        for action, rest in (
            ("trash", []),
            ("restore", ["id-1"]),
            ("purge", ["id-1", "-y"]),
        ):
            args = self.parser.parse_args(["cluster", action] + rest)
            self.assertEqual(args.action, action)

    def test_config_subcommands_parse(self):
        for action in ("show", "init", "migrate"):
            args = self.parser.parse_args(["config", action])
            self.assertEqual((args.command, args.action), ("config", action))

    def test_hidden_completion_flags_parse_but_absent_from_help(self):
        help_text = self.parser.format_help()
        self.assertNotIn("_complete", help_text)
        args = self.parser.parse_args(["--_complete-clusters"])
        self.assertTrue(args._complete_clusters)
        args = self.parser.parse_args(["--_complete-worlds", "MyCluster"])
        self.assertEqual(args._complete_worlds, "MyCluster")
        args = self.parser.parse_args(["--_complete-trash"])
        self.assertTrue(args._complete_trash)

    def test_every_subcommand_has_help(self):
        # --help on each subcommand must print usage and exit 0
        for command in (
            "ui", "list", "running", "status", "start", "stop", "restart",
            "attach", "console", "logs", "worlds", "world-settings", "world-set",
            "world-history", "backup", "restore", "update", "check-update",
            "doctor", "monitor", "config", "uninstall", "init", "cluster",
        ):
            with self.assertRaises(SystemExit) as caught, redirect_stdout(io.StringIO()):
                self.parser.parse_args([command, "--help"])
            self.assertEqual(caught.exception.code, 0)

    def test_version_flag(self):
        args = self.parser.parse_args(["--version"])
        self.assertTrue(args.version)


class CompletionCallbackTest(unittest.TestCase):
    """The hidden shell-completion callbacks work against a real config."""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.env.config_path())

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def _run(self, argv):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue()

    def test_complete_clusters(self):
        code, output = self._run(["--_complete-clusters"])
        self.assertEqual(code, 0)
        self.assertEqual(output.split(), ["Cluster_A"])

    def test_complete_worlds(self):
        code, output = self._run(["--_complete-worlds", "Cluster_A"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(output.split()), ["Caves", "Master"])

    def test_complete_trash_empty(self):
        code, output = self._run(["--_complete-trash"])
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), "")

    def test_complete_worlds_unknown_cluster_is_empty(self):
        code, output = self._run(["--_complete-worlds", "nope"])
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), "")


class LogsToolLogTest(unittest.TestCase):
    """dstctl logs 缺省显示工具日志；指定集群/世界层才看游戏日志。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        (self.env.state_root / "logs").mkdir(parents=True, exist_ok=True)
        (self.env.state_root / "logs" / "dstctl.log").write_text(
            "旧日志第一行\n启动前钩子（Cluster_A）：proxyon\n最新一行\n",
            encoding="utf-8")
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.env.config_path())

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def _run(self, argv):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue()

    def test_logs_shows_tool_log_by_default(self):
        code, output = self._run(["logs"])
        self.assertEqual(code, 0, output)
        self.assertIn("启动前钩子（Cluster_A）：proxyon", output)

    def test_logs_grep_filters_tool_log(self):
        code, output = self._run(["logs", "--grep", "proxyon"])
        self.assertEqual(code, 0, output)
        self.assertIn("proxyon", output)
        self.assertNotIn("旧日志第一行", output)


class ModSettingsDisabledTest(unittest.TestCase):
    """模组设置暂未开放：CLI 显示提示、不执行任何修改。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.env.config_path())

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def _run(self, argv):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue()

    def test_mod_settings_prints_notice_and_does_nothing(self):
        cases = (
            ["mod-settings", "Cluster_A", "Master"],
            ["mod-settings", "Cluster_A", "Master", "--enable", "workshop-111111111"],
            ["mod-settings", "Cluster_A", "Master", "--set", "workshop-1", "a", "b"],
        )
        for argv in cases:
            code, output = self._run(argv)
            self.assertEqual(code, 0, output)
            self.assertIn("暂未开放", output)
        overrides = self.env.cluster_root / "Cluster_A" / "Master" / "modoverrides.lua"
        if overrides.is_file():  # 屏蔽时不应创建或修改该文件
            self.assertNotIn(
                "workshop-111111111", overrides.read_text(encoding="utf-8"))


class HookCommandTest(unittest.TestCase):
    """hook add/list/remove：启动前钩子持久化到配置文件。"""

    def setUp(self):
        self.env = TempEnv()
        self.env.make_cluster("Cluster_A")
        self.env.write_config()
        self.old_env = os.environ.get("DSTCTL_CONFIG")
        os.environ["DSTCTL_CONFIG"] = str(self.env.config_path())

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("DSTCTL_CONFIG", None)
        else:
            os.environ["DSTCTL_CONFIG"] = self.old_env
        self.env.cleanup()

    def _run(self, argv):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(argv)
        return code, output.getvalue()

    def test_hook_add_list_remove(self):
        code, output = self._run(
            ["hook", "add", "export https_proxy=http://127.0.0.1:7890"])
        self.assertEqual(code, 0, output)
        self.assertIn("已添加", output)
        code, output = self._run(["hook", "add", "export no_proxy=localhost"])
        self.assertEqual(code, 0, output)

        code, output = self._run(["hook", "list"])
        self.assertEqual(code, 0, output)
        self.assertIn("https_proxy", output)
        self.assertIn("no_proxy", output)

        # 已落盘
        import json
        saved = json.loads(Path(self.env.config_path()).read_text(encoding="utf-8"))
        self.assertEqual(saved["hooks"]["before_start"], [
            "export https_proxy=http://127.0.0.1:7890",
            "export no_proxy=localhost",
        ])

        code, output = self._run(["hook", "remove", "1"])
        self.assertEqual(code, 0, output)
        code, output = self._run(["hook", "list"])
        self.assertNotIn("https_proxy", output)
        self.assertIn("no_proxy", output)

    def test_hook_remove_out_of_range(self):
        code, _output = self._run(["hook", "remove", "3"])
        self.assertEqual(code, 2)

    def test_hook_list_empty(self):
        code, output = self._run(["hook", "list"])
        self.assertEqual(code, 0, output)
        self.assertIn("没有启动前钩子", output)


class UninstallPathsTest(unittest.TestCase):
    """卸载必须针对“当前正在运行的安装”，而不是硬编码 ~/.local。"""

    def test_default_layout_falls_back_to_home(self):
        from dstctl.uninstall import _installed_paths

        paths = _installed_paths(library="/nonexistent/lib/dstctl")
        self.assertEqual(paths["launcher"], Path.home() / ".local" / "bin" / "dstctl")
        self.assertEqual(paths["library"], Path.home() / ".local" / "lib" / "dstctl")

    def test_custom_prefix_derived_from_library_location(self):
        from dstctl.uninstall import _installed_paths

        env = TempEnv()
        try:
            bin_dir = env.root / "bin"
            bin_dir.mkdir()
            (bin_dir / "dstctl").write_text("# Generated by dstctl install.sh\n")
            paths = _installed_paths(library=env.root / "lib" / "dstctl")
            self.assertEqual(paths["launcher"], env.root / "bin" / "dstctl")
            self.assertEqual(paths["library"], env.root / "lib" / "dstctl")
        finally:
            env.cleanup()

    def test_launcher_marker_gates_removal(self):
        from dstctl.uninstall import LAUNCHER_MARKER, _remove_if_ours

        env = TempEnv()
        try:
            ours = env.root / "ours"
            foreign = env.root / "foreign"
            ours.write_text(LAUNCHER_MARKER + "\n")
            foreign.write_text("not dstctl\n")
            removed_ours = _remove_if_ours(ours, LAUNCHER_MARKER, _FakeLogger())
            removed_foreign = _remove_if_ours(foreign, LAUNCHER_MARKER, _FakeLogger())
            self.assertTrue(removed_ours)
            self.assertFalse(removed_foreign)
            self.assertTrue(foreign.exists())  # 非本工具文件绝不删除
        finally:
            env.cleanup()


class _FakeLogger:
    def warning(self, *args, **kwargs):
        pass
