"""Log helpers: bounded tail and grep filtering (FR-024)."""

import unittest

from dstctl.services.logger import grep_filter, tail_lines

from .helpers import TempEnv


class TailLinesTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.path = self.env.root / "shard.log"

    def tearDown(self):
        self.env.cleanup()

    def test_tail_returns_last_n_lines(self):
        self.path.write_text("\n".join("line{}".format(i) for i in range(50)),
                             encoding="utf-8")
        lines = tail_lines(self.path, 5)
        self.assertEqual(lines, ["line45", "line46", "line47", "line48", "line49"])

    def test_missing_file_placeholder(self):
        lines = tail_lines(self.env.root / "nope.log", 5)
        self.assertEqual(len(lines), 1)
        self.assertIn("不存在", lines[0])


class GrepFilterTest(unittest.TestCase):
    def test_filter_keeps_matching_lines(self):
        keep = grep_filter("ERROR")
        self.assertTrue(keep("[00:00:01] ERROR bad thing"))
        self.assertTrue(keep("ERROR at startup"))
        self.assertFalse(keep("[00:00:01] normal line"))
        self.assertFalse(keep("error lowercase only"))
