"""World layer commands: worlds / world-settings / world-set / world-history."""

from .base import confirm_yes_no, handler
from ..errors import DSTCtlError

WORLDGEN_WARNING = (
    "注意：该参数仅在世界生成时生效——修改不会改变已生成的地图；dstctl 不会自动重置世界。"
)


def _apply_scope_hint(apply_scope):
    if apply_scope == "worldgen_only":
        return "（仅生成时生效）"
    if apply_scope == "next_start":
        return "（重启后生效）"
    return ""


@handler("worlds")
def worlds_cmd(ctx):
    layers = ctx.manager.world_layers(ctx.args.cluster)
    if not layers:
        print("（Cluster {} 内没有发现世界层）".format(ctx.args.cluster))
        return 0
    print("Cluster {} 的世界层：".format(ctx.args.cluster))
    for layer in layers:
        markers = []
        if layer.has_server_ini:
            markers.append("server.ini")
        if layer.has_leveldataoverride:
            markers.append("leveldataoverride.lua")
        if layer.has_modoverrides:
            markers.append("modoverrides.lua")
        print("  {:<16} {}".format(layer.name, "、".join(markers) or "（无配置文件）"))
    return 0


@handler("world-settings")
def world_settings_cmd(ctx):
    items = ctx.manager.world_settings_list(
        ctx.args.cluster, ctx.args.world,
        category=ctx.args.category, known_only=ctx.args.known_only,
    )
    if not items:
        print("（没有可显示的设置{}）".format(
            "；分类不存在：{}".format(ctx.args.category) if ctx.args.category else ""
        ))
        return 0
    print("{} / {} 的世界设置：".format(ctx.args.cluster, ctx.args.world))
    grouped = {}
    for item in items:
        grouped.setdefault(item["category"], []).append(item)
    for category, entries in grouped.items():
        print()
        print("【{}】".format(category))
        for item in sorted(entries, key=lambda i: i["key"].lower()):
            known_mark = "" if item["known"] else " [未识别]"
            line = "  {:<28} = {!r:<22} ({})  {}{}".format(
                item["key"], item["value"], item["type"],
                item["name"] + known_mark, _apply_scope_hint(item["apply_scope"]),
            )
            print(line)
    return 0


@handler("world-set")
def world_set_cmd(ctx):
    manager = ctx.manager
    if ctx.args.default and ctx.args.value is not None:
        raise DSTCtlError("--default 与 value 不能同时使用。")
    if not ctx.args.default and ctx.args.value is None:
        raise DSTCtlError("请提供新值，或用 --default 恢复定义库默认值。")

    old_value, new_value = manager.preview_world_setting(
        ctx.args.cluster, ctx.args.world, ctx.args.key,
        raw_value=ctx.args.value, use_default=ctx.args.default,
    )
    from ..world.definitions import DefinitionRegistry

    definition = DefinitionRegistry().load().get(ctx.args.key)
    print("设置：{}（{}）".format(ctx.args.key, definition["name"]))
    print("  当前值：{!r}".format(old_value))
    print("  新值：  {!r}".format(new_value))
    if definition["apply_scope"] == "worldgen_only":
        print()
        print(WORLDGEN_WARNING)
    if not ctx.args.yes:
        confirm_yes_no("确认保存修改？（保存前自动备份配置）")

    backup = manager.set_world_setting(
        ctx.args.cluster, ctx.args.world, ctx.args.key,
        raw_value=ctx.args.value, use_default=ctx.args.default,
    )
    if backup is None:
        print("值没有变化，未做修改。")
    else:
        print("已保存；配置备份：{}".format(backup))
    return 0


@handler("world-history")
def world_history_cmd(ctx):
    manager = ctx.manager
    if not ctx.args.rollback:
        backups = manager.world_config_backups(ctx.args.cluster, ctx.args.world)
        if not backups:
            print("（{} / {} 没有配置历史）".format(ctx.args.cluster, ctx.args.world))
            return 0
        print("{} / {} 的配置历史：".format(ctx.args.cluster, ctx.args.world))
        for path in backups:
            print("  {}".format(path.name))
        return 0
    if not ctx.args.yes:
        confirm_yes_no("确认回滚配置到 {}？".format(ctx.args.rollback))
    target = manager.rollback_world_config(ctx.args.cluster, ctx.args.world, ctx.args.rollback)
    print("已回滚：{}".format(target))
    return 0
