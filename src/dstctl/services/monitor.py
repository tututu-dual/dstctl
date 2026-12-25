"""Anomaly detection (FR-025).

dstctl runs no daemon: detection happens opportunistically —
* before every CLI command (config.monitor.enabled),
* on every TUI refresh tick,
* explicitly via `dstctl monitor` (cron-friendly).

The previous snapshot is persisted so transitions (RUNNING -> CRASHED etc.)
are caught across separate invocations.  Alerts are deduplicated until the
shard recovers, and are *never* followed by an automatic restart in 2.0.
"""

import json
import os
from datetime import datetime
from pathlib import Path

from ..models import Alert

ALERT_CAP = 200


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def detect_anomalies(previous, statuses):
    """Pure transition detection.

    :param previous: {"clusters": {name: {"shards": {shard: state}, "external": [pids]}}}
    :param statuses: current ClusterStatus list.
    :return: list of Alert.
    """
    alerts = []
    for status in statuses:
        cluster = status.name
        prev = previous.get(cluster, {})
        prev_shards = prev.get("shards", {})
        prev_external = prev.get("external", []) or []

        for shard in status.shards:
            old = prev_shards.get(shard.name)
            new = shard.state
            if new == old:
                continue
            if old == "RUNNING" and new == "CRASHED":
                alerts.append(Alert(
                    cluster=cluster, shard=shard.name, kind="crash",
                    detail="世界层异常退出（退出码：{}）".format(shard.exit_code or "未知"),
                    detected_at=_now(),
                ))
            elif old == "RUNNING" and new == "MISSING":
                alerts.append(Alert(
                    cluster=cluster, shard=shard.name, kind="window_missing",
                    detail="tmux 会话还在但世界层窗口丢失",
                    detected_at=_now(),
                ))
            elif old == "RUNNING" and new == "STOPPED":
                alerts.append(Alert(
                    cluster=cluster, shard=None, kind="session_lost",
                    detail="会话消失，世界层 {} 意外停止（未经 dstctl 停止）".format(shard.name),
                    detected_at=_now(),
                ))
        if status.external_pids and not prev_external:
            alerts.append(Alert(
                cluster=cluster, shard=None, kind="external_process",
                detail="发现 dstctl 之外的服务器进程：PID {}".format(
                    ", ".join(str(pid) for pid in status.external_pids)
                ),
                detected_at=_now(),
            ))
    return alerts


class MonitorService:
    def __init__(self, config, logger, state_root):
        self.config = config
        self.logger = logger
        self.state_root = Path(state_root)
        self._state_path = self.state_root / "monitor.json"
        self._alerts_path = self.state_root / "alerts.json"
        self._active = set()

    # -------------------------------------------------------- persistence

    def _load_state(self):
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self._active = {tuple(key) for key in data.get("active_alerts", [])}
        return data.get("clusters", {})

    def _save_state(self, statuses):
        clusters = {
            status.name: {
                "shards": {shard.name: shard.state for shard in status.shards},
                "external": list(status.external_pids),
            }
            for status in statuses
        }
        self._write_state(clusters)

    def _write_state(self, clusters):
        payload = {
            "clusters": clusters,
            "active_alerts": [list(key) for key in self._active],
        }
        tmp = self._state_path.with_name(self._state_path.name + ".tmp-{}".format(os.getpid()))
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, self._state_path)
        except OSError as exc:
            self.logger.debug("无法保存 monitor 状态：%s", exc)

    def _record_alert(self, alert):
        try:
            alerts = json.loads(self._alerts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            alerts = []
        alerts.append({
            "cluster": alert.cluster,
            "shard": alert.shard,
            "kind": alert.kind,
            "detail": alert.detail,
            "detected_at": alert.detected_at,
        })
        alerts = alerts[-ALERT_CAP:]
        try:
            self._alerts_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._alerts_path.with_name(self._alerts_path.name + ".tmp-{}".format(os.getpid()))
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(alerts, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, self._alerts_path)
        except OSError as exc:
            self.logger.debug("无法保存告警：%s", exc)

    # ------------------------------------------------------------ public

    def check_once(self, statuses):
        """Detect, deduplicate, record and notify; returns new alerts."""
        if not self.config.get("monitor", {}).get("enabled", True):
            return []
        previous = self._load_state()

        # Drop dedup keys for shards that recovered.
        healthy = {
            (status.name, shard.name)
            for status in statuses
            for shard in status.shards
            if shard.state == "RUNNING"
        }
        for key in list(self._active):
            cluster, shard, _kind = key
            if (cluster, shard) in healthy:
                self._active.discard(key)

        alerts = detect_anomalies(previous, statuses)
        new_alerts = []
        for alert in alerts:
            key = (alert.cluster, alert.shard or "", alert.kind)
            if key in self._active:
                continue
            self._active.add(key)
            new_alerts.append(alert)
            self._record_alert(alert)
            if self.config.get("monitor", {}).get("notify", True):
                self._notify(alert)

        self._save_state(statuses)
        return new_alerts

    def baseline(self, status):
        """Store *status* as the snapshot without alerting (used after a
        clean stop/start performed by dstctl itself)."""
        previous = self._load_state()
        previous[status.name] = {
            "shards": {shard.name: shard.state for shard in status.shards},
            "external": list(status.external_pids),
        }
        for key in list(self._active):
            if key[0] == status.name:
                self._active.discard(key)
        self._write_state(previous)

    def list_alerts(self):
        try:
            raw = json.loads(self._alerts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        alerts = []
        for item in raw:
            alerts.append(Alert(
                cluster=item.get("cluster", "?"),
                shard=item.get("shard"),
                kind=item.get("kind", "unknown"),
                detail=item.get("detail", ""),
                detected_at=item.get("detected_at", ""),
            ))
        return alerts

    def clear_alerts(self):
        try:
            self._alerts_path.unlink()
        except OSError:
            pass

    def _notify(self, alert):
        """Record the anomaly in the log.

        Deliberately no terminal output here: presentation is the caller's
        job (CLI pre-check prints, TUI renders an alert line).  Printing
        from the TUI refresh thread would corrupt the curses screen.
        """
        target = "{}{}".format(alert.cluster, "/" + alert.shard if alert.shard else "")
        self.logger.warning("异常检测 [%s] %s：%s", alert.kind, target, alert.detail)
