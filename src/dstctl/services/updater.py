"""Server version check via SteamCMD API (FR-026/028).

Network failures never crash the caller: the check reports UNKNOWN and the
update remains a fully manual step (`dstctl update`).
"""

import json
import re
import urllib.request

from ..config import expand_path

APP_ID = "343050"
INFO_URL = "https://api.steamcmd.net/v1/info/{}".format(APP_ID)

ACF_MANIFEST_REL = "steamapps/appmanifest_{}.acf".format(APP_ID)


class SteamUpdater:
    def __init__(self, config, logger, version=""):
        self.config = config
        self.logger = logger
        self.version = version
        self.install_dir = expand_path(config["server"]["install_dir"])
        self.timeout = config["update"]["request_timeout_seconds"]

    def installed_build_id(self):
        """Local buildid from the Steam appmanifest, or None."""
        try:
            text = (self.install_dir / ACF_MANIFEST_REL).read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return None
        match = re.search(r'"buildid"\s+"(\d+)"', text)
        return match.group(1) if match else None

    def latest_build_id(self):
        """Remote buildid from the SteamCMD API (may raise on network errors)."""
        request = urllib.request.Request(
            INFO_URL, headers={"User-Agent": "dstctl/{}".format(self.version)}
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.load(response)
        branch = payload["data"][APP_ID]["depots"]["branches"]["public"]
        return str(branch["buildid"])

    def check(self):
        """Return (state, installed_buildid, latest_buildid).

        state: UNKNOWN / NOT_INSTALLED / UPDATE_AVAILABLE / UP_TO_DATE
        """
        installed = self.installed_build_id()
        try:
            latest = self.latest_build_id()
        except Exception as exc:
            self.logger.warning("无法查询服务器最新版本（网络问题？）：%s", exc)
            return ("UNKNOWN", installed, None)
        if installed is None:
            return ("NOT_INSTALLED", None, latest)
        if installed != latest:
            return ("UPDATE_AVAILABLE", installed, latest)
        return ("UP_TO_DATE", installed, latest)
