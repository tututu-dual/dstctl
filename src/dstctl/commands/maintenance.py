"""Maintenance commands: update / check-update / upgrade / doctor / monitor."""

from .base import confirm_yes_no, handler

_UPDATE_MESSAGES = {
    "UP_TO_DATE": "已是最新版本（buildid {installed}）。",
    "UPDATE_AVAILABLE": "发现新版本：本地 {installed} -> 最新 {latest}。运行 `dstctl update` 更新（更新前会要求所有 Cluster 停止）。",
    "NOT_INSTALLED": "服务器尚未安装（最新 buildid {latest}）。运行 `dstctl update` 安装。",
    "UNKNOWN": "无法确定更新状态（本地 {installed}）。请检查网络或稍后重试。",
}


@handler("check-update")
def check_update_cmd(ctx):
    state, installed, latest = ctx.manager.check_update()
    message = _UPDATE_MESSAGES.get(state, state).format(installed=installed or "-", latest=latest or "-")
    print(message)
    return 0


@handler("update")
def update_cmd(ctx):
    print("更新会写入共享安装目录；存在运行中的世界层时会自动拒绝。")
    ctx.manager.update()
    state, installed, latest = ctx.manager.check_update()
    if state == "UP_TO_DATE":
        print("更新完成：buildid {}。".format(installed))
    else:
        print("更新流程结束；当前状态：{}（buildid {}）。".format(state, installed))
    return 0


@handler("upgrade")
def upgrade_cmd(ctx):
    manager = ctx.manager
    state, installed, latest = manager.check_update()
    if state == "UP_TO_DATE":
        print("已是最新版本（buildid {}），无需升级。".format(installed))
        return 0
    if state == "UNKNOWN":
        print("无法确定更新状态（网络问题？），请稍后重试。")
        return 0
    if state == "NOT_INSTALLED":
        print("服务器尚未安装；直接运行 `dstctl update` 安装。")
        return 0

    running = manager.running_clusters()
    if running:
        print("发现新版本：{} -> {}".format(installed, latest))
        print("将依次执行：游戏内通知玩家 → 优雅停止 {} → SteamCMD 更新 → 自动重启。".format(
            "、".join(running)
        ))
        if not ctx.args.yes:
            confirm_yes_no("确认升级（会停服并重启）？")
    else:
        print("发现新版本：{} -> {}；没有运行中的 Cluster，直接更新。".format(installed, latest))

    _state, _installed, _latest, restarted = manager.upgrade(grace_seconds=ctx.args.grace)
    print("升级完成：{} -> {}。".format(installed, latest))
    if restarted:
        print("已自动重启：{}".format("、".join(restarted)))
        print("可用 `dstctl status` 确认状态。")
    return 0


@handler("mod-download")
def mod_download_cmd(ctx):
    manager = ctx.manager
    path, written = manager.sync_mod_setup(ctx.args.cluster)
    if written:
        print("已写入 {}（{} 个启用的 Workshop 模组）：{}".format(
            path, len(written), "、".join(written)))
    else:
        print("已写入 {}（{} 没有启用的 Workshop 模组）。".format(
            path, ctx.args.cluster))
    print("下次启动该 Cluster 时，游戏服务器会据此自动下载/更新这些模组。")
    return 0


@handler("doctor")
def doctor_cmd(ctx):
    from ..services.doctor import collect

    checks = collect(ctx.config, ctx.logger, ctx.version)
    errors = 0
    for label, status, detail in checks:
        if status == "ERROR":
            marker, errors = "✗", errors + 1
        elif status == "WARN":
            marker = "!"
        else:
            marker = "✓"
        print("[{}] {:<14} {}".format(marker, label, detail))
    print()
    if errors:
        print("发现 {} 个错误，请按提示修复后重试。".format(errors))
        return 1
    print("环境检查全部通过。")
    return 0


@handler("monitor")
def monitor_cmd(ctx):
    manager = ctx.manager
    if ctx.args.alerts:
        alerts = manager.monitor_alerts()
        if not alerts:
            print("（没有历史告警）")
            return 0
        for alert in alerts:
            target = "{}{}".format(alert.cluster, "/" + alert.shard if alert.shard else "")
            print("[{}] {} {}: {}".format(alert.detected_at, alert.kind, target, alert.detail))
        return 0
    if ctx.args.clear:
        manager.monitor_clear()
        print("告警记录已清空。")
        return 0
    alerts = manager.monitor_check()
    if not alerts:
        print("未检测到异常。")
    else:
        for alert in alerts:
            target = "{}{}".format(alert.cluster, "/" + alert.shard if alert.shard else "")
            print("异常 [{}] {}: {}".format(alert.kind, target, alert.detail))
        print("共 {} 条新告警（`dstctl monitor --alerts` 查看历史；不会自动重启）。".format(len(alerts)))
    return 0
