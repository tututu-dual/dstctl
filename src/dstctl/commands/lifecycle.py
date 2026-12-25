"""Lifecycle and session commands: start / stop / restart / attach / console / logs / save / rollback."""

from .base import confirm_yes_no, handler


@handler("start")
def start_cmd(ctx):
    print("正在启动 {} …".format(ctx.args.cluster))
    ctx.manager.start(ctx.args.cluster, check_update=ctx.args.check_update)
    status = ctx.manager.cluster_status(ctx.args.cluster)
    print("{} 已启动：{}（{} 个世界层）".format(
        ctx.args.cluster, status.state, len(status.shards)
    ))
    return 0


@handler("stop")
def stop_cmd(ctx):
    cluster = ctx.args.cluster
    if ctx.args.wait:
        print("正在停止 {} …".format(cluster))
        ctx.manager.stop(cluster, force=ctx.args.force, immediate=ctx.args.immediate)
        print("{} 已停止。".format(cluster))
        return 0
    # default: fire the shutdown console commands and return at once
    ctx.manager.stop(cluster, force=ctx.args.force, immediate=ctx.args.immediate, wait=False)
    if ctx.args.immediate:
        print("已发送立即停止指令（{}）；可用 `dstctl status {}` 查看进度。".format(cluster, cluster))
    else:
        print("已发送停止指令（{}）；服务器会先通知玩家。可用 `dstctl status {}` 查看进度。".format(cluster, cluster))
    return 0


@handler("restart")
def restart_cmd(ctx):
    print("正在重启 {} …".format(ctx.args.cluster))
    ctx.manager.restart(
        ctx.args.cluster, force=ctx.args.force, check_update=ctx.args.check_update
    )
    print("{} 已重启。".format(ctx.args.cluster))
    return 0


@handler("attach")
def attach_cmd(ctx):
    ctx.manager.attach(ctx.args.cluster, ctx.args.shard)
    return 0  # unreachable: attach execs tmux


@handler("announce")
def announce_cmd(ctx):
    sent = ctx.manager.announce(ctx.args.cluster, ctx.args.text)
    if not sent:
        print("{} 没有运行中的世界层，公告未发送。".format(ctx.args.cluster))
        return 1
    print("公告已发送到 {} 的所有运行中世界层。".format(ctx.args.cluster))
    return 0


@handler("console")
def console_cmd(ctx):
    if ctx.args.cmd:
        ctx.manager.send_console(ctx.args.cluster, ctx.args.shard, ctx.args.cmd)
        return 0
    ctx.manager.attach(ctx.args.cluster, ctx.args.shard)
    return 0  # unreachable: attach execs tmux


@handler("logs")
def logs_cmd(ctx):
    grep = ctx.args.grep
    if not ctx.args.cluster:
        # 缺省：工具日志 dstctl.log（钩子执行、SteamCMD 输出、动作记录）；
        # 指定了 Cluster/世界层（存档里的世界）才看游戏自己的日志
        from ..services.logger import follow, grep_filter, tail_lines

        path = ctx.manager.log_root / "dstctl.log"
        if ctx.args.follow:
            print("实时跟踪工具日志 {}（Ctrl-C 退出）…".format(path))
            filter_fn = grep_filter(grep) if grep else None
            follow(path, filter_fn=filter_fn)
        else:
            lines = tail_lines(path, ctx.args.lines)
            if grep:
                lines = [line for line in lines if grep in line]
            for line in lines:
                print(line)
        return 0
    if ctx.args.follow:
        print("实时跟踪 {}/{} 日志（Ctrl-C 退出）…".format(ctx.args.cluster, ctx.args.shard))
        ctx.manager.follow_log(ctx.args.cluster, ctx.args.shard, grep=grep)
        return 0
    lines = ctx.manager.tail_log(ctx.args.cluster, ctx.args.shard, ctx.args.lines)
    if grep:
        lines = [line for line in lines if grep in line]
    for line in lines:
        print(line)
    return 0


@handler("save")
def save_cmd(ctx):
    count = ctx.manager.save(ctx.args.cluster)
    print("已向 {} 个世界层发送 c_save()。".format(count))
    return 0


@handler("rollback")
def rollback_cmd(ctx):
    days = ctx.args.days
    if not ctx.args.yes:
        label = "最近保存点" if days == 0 else "{} 天".format(days)
        confirm_yes_no("回滚将丢失 {} 之后的进度，确认？".format(label))
    ctx.manager.rollback(ctx.args.cluster, days)
    print("已向 Master 发送 c_rollback({})；服务器将回滚世界存档。".format(days))
    return 0
