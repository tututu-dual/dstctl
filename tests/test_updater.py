"""SteamUpdater: ACF parsing and API states with a stubbed network (T16)."""

import json
import unittest
from unittest import mock

from dstctl.services.updater import SteamUpdater

from .helpers import TempEnv


class FakeLogger:
    def warning(self, *a, **k):
        pass

    def debug(self, *a, **k):
        pass


def make_response(buildid):
    payload = {
        "data": {"343050": {"depots": {"branches": {"public": {"buildid": buildid}}}}}
    }

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(payload).encode()

    return Response()


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.install = self.env.root / "dstserver"
        self.install.mkdir()
        config = {
            "server": {"install_dir": str(self.install), "architecture": "x64"},
            "update": {"request_timeout_seconds": 5},
        }
        self.updater = SteamUpdater(config, FakeLogger(), version="test")

    def tearDown(self):
        self.env.cleanup()

    def _write_manifest(self, buildid):
        manifest = self.install / "steamapps" / "appmanifest_343050.acf"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            '"AppState"\n{{\n\t"appid"\t\t"343050"\n\t"buildid"\t\t"{}"\n}}'.format(buildid),
            encoding="utf-8",
        )

    def test_installed_build_id(self):
        self.assertIsNone(self.updater.installed_build_id())
        self._write_manifest("12345678")
        self.assertEqual(self.updater.installed_build_id(), "12345678")

    @mock.patch("dstctl.services.updater.urllib.request.urlopen")
    def test_not_installed(self, urlopen):
        urlopen.return_value = make_response("999")
        state, installed, latest = self.updater.check()
        self.assertEqual((state, installed, latest), ("NOT_INSTALLED", None, "999"))

    @mock.patch("dstctl.services.updater.urllib.request.urlopen")
    def test_up_to_date(self, urlopen):
        self._write_manifest("12345678")
        urlopen.return_value = make_response("12345678")
        state, installed, latest = self.updater.check()
        self.assertEqual((state, installed, latest), ("UP_TO_DATE", "12345678", "12345678"))

    @mock.patch("dstctl.services.updater.urllib.request.urlopen")
    def test_update_available(self, urlopen):
        self._write_manifest("111")
        urlopen.return_value = make_response("222")
        state, installed, latest = self.updater.check()
        self.assertEqual((state, installed, latest), ("UPDATE_AVAILABLE", "111", "222"))

    @mock.patch("dstctl.services.updater.urllib.request.urlopen")
    def test_network_failure_is_unknown_not_crash(self, urlopen):
        urlopen.side_effect = OSError("no network")
        state, installed, latest = self.updater.check()
        self.assertEqual(state, "UNKNOWN")
        self.assertIsNone(latest)
