"""Read-only status commands: list / running / status."""

from .base import handler

_STATE_HINTS = {
    "RUNNING": None,
    "STARTING": "启动中",
    "STOPPING": "停止中",
    "DEGRADED": "部分世界层异常",
    "CRASHED": "异常退出",
    "UNKNOWN": "无法确定状态",
    "STOPPED": None,
}


def _describe(shard):
    parts = [shard.state]
    if shard.pid:
        parts.append("pid={}".format(shard.pid))
    if shard.state == "CRASHED" and shard.exit_code:
        parts.append("exit={}".format(shard.exit_code))
    if shard.state == "MISSING":
        parts.append("窗口缺失")
    return " ".join(parts)


def _print_status(status, detail=False):
    hint = _STATE_HINTS.get(status.state)
    line = "{}\t{}".format(status.name, status.state)
    if hint:
        line += "（{}）".format(hint)
    print(line)
    for shard in status.shards:
        print("  {:<14} {}".format(shard.name, _describe(shard)))
        if detail and shard.window:
            print("    {:<12} 窗口={}".format("", shard.window))
    if status.external_pids:
        print("  注意：发现 dstctl 之外的服务器进程 PID：{}".format(
            ", ".join(str(pid) for pid in status.external_pids)
        ))


@handler("list")
def list_cmd(ctx):
    names = ctx.manager.cluster_names()
    if not names:
        print("（未发现任何 Cluster，请检查配置 paths.cluster_root）")
        return 0
    for name in names:
        print(name)
    return 0


@handler("running")
def running_cmd(ctx):
    running = ctx.manager.running_clusters()
    if not running:
        print("（没有正在运行的 Cluster）")
        return 0
    for name in running:
        print(name)
    return 0


@handler("status")
def status_cmd(ctx):
    manager = ctx.manager
    if ctx.args.cluster:
        status = manager.cluster_status(ctx.args.cluster)
        _print_status(status, detail=True)
        return 0
    statuses = manager.all_statuses()
    if not statuses:
        print("（未发现任何 Cluster，请检查配置 paths.cluster_root）")
        return 0
    for status in statuses:
        _print_status(status)
    return 0
