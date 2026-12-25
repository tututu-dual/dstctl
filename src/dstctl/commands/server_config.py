"""Server-side settings: cluster.ini, permission lists, mod settings."""

from .base import handler
from ..errors import DSTCtlError
from ..world.definitions import DefinitionRegistry


@handler("cluster-config")
def cluster_config_cmd(ctx):
    manager = ctx.manager
    registry = DefinitionRegistry().load()
    if ctx.args.set:
        key, raw = ctx.args.set
        definition = registry.get(key)
        value = _coerce_cli_value(definition.get("type"), raw)
        registry.validate(key, value)
        backup = manager.set_cluster_config(ctx.args.cluster, key, value)
        if backup is None:
            print("值没有变化。")
        else:
            print("已设置 {} = {}（{}）。注意：重启服务器后生效。".format(
                definition["name"], value, definition.get("apply_scope", "next_start")
            ))
        return 0
    data = manager.cluster_config(ctx.args.cluster)
    if not data:
        print("（cluster.ini 中没有可管理的设置）")
        return 0
    print("{} 的服务器设置（cluster.ini）：".format(ctx.args.cluster))
    for key, value in sorted(data.items()):
        definition = registry.get(key)
        known = "" if registry.known(key) else " [未识别]"
        print("  {:<22} = {:<12} {}{}".format(key, repr(value), definition["name"], known))
    print("提示：使用 `dstctl cluster-config {} --set KEY VALUE` 修改；重启后生效。".format(ctx.args.cluster))
    return 0


def _coerce_cli_value(definition_type, raw):
    from ..world.lua_parser import coerce_value

    kind = definition_type or "string"
    return coerce_value(kind, raw)


def _perm_cmd(ctx, kind, name_hint):
    manager = ctx.manager
    cluster = ctx.args.cluster
    if ctx.args.add:
        added = manager.add_perm(cluster, kind, ctx.args.add)
        print("已添加" if added else "已在名单中：", ctx.args.add)
    elif ctx.args.remove:
        removed = manager.remove_perm(cluster, kind, ctx.args.remove)
        print("已移除" if removed else "不在名单中：", ctx.args.remove)
    else:
        ids = manager.perm_list(cluster, kind)
        if not ids:
            print("（{} 为空）".format(name_hint))
            return 0
        print("{}：".format(name_hint))
        for ku_id in ids:
            print("  {}".format(ku_id))
    return 0


@handler("whitelist")
def whitelist_cmd(ctx):
    return _perm_cmd(ctx, "whitelist", "白名单")


@handler("blocklist")
def blocklist_cmd(ctx):
    return _perm_cmd(ctx, "blocklist", "黑名单")


@handler("adminlist")
def adminlist_cmd(ctx):
    return _perm_cmd(ctx, "adminlist", "管理员名单")


@handler("cluster-token")
def cluster_token_cmd(ctx):
    cluster = ctx.args.cluster
    if ctx.args.set:
        path = ctx.manager.set_cluster_token(cluster, ctx.args.set)
        print("已写入：{}".format(path))
        print("重启服务器后生效（token 在启动时读取）。")
        return 0
    token = ctx.manager.cluster_token(cluster)
    if not token:
        print("（{} 尚未设置 cluster_token，服务器无法在公共列表显示）".format(cluster))
        print("获取方式：https://accounts.klei.com/account/game/servers?game=DontStarveTogether")
        print("设置：dstctl cluster-token {} --set <token>".format(cluster))
        return 0
    masked = "{}…{}".format(token[:6], token[-4:])
    print("{} 的服务器令牌：{}（{} 字符）".format(cluster, masked, len(token)))
    return 0


@handler("mod-settings")
def mod_settings_cmd(ctx):
    from ..services.mod_config import MOD_SETTINGS_ENABLED, MOD_SETTINGS_NOTICE

    if not MOD_SETTINGS_ENABLED:
        print(MOD_SETTINGS_NOTICE)
        return 0

    manager = ctx.manager
    cluster, world = ctx.args.cluster, ctx.args.world

    if ctx.args.enable or ctx.args.disable:
        mod_id = ctx.args.enable or ctx.args.disable
        backup = manager.set_mod_enabled(cluster, world, mod_id, bool(ctx.args.enable))
        if backup is None:
            print("没有变化。")
        else:
            print("已{}模组 {}（配置备份：{}）。".format(
                "启用" if ctx.args.enable else "禁用", mod_id, backup
            ))
        return 0
    if ctx.args.set:
        mod_id, option_key, raw = ctx.args.set
        mods = manager.mod_settings(cluster, world)
        entry = next((m for m in mods if m["id"] == mod_id), None)
        definition = None
        if entry:
            for option in entry.get("config_defs", []):
                if option["name"] == option_key:
                    definition = option
                    break
        value = _coerce_mod_value(definition, raw)
        backup = manager.set_mod_option(cluster, world, mod_id, option_key, value)
        if backup is None:
            print("值没有变化。")
        else:
            print("已设置 {}.{} = {!r}（配置备份：{}）。".format(mod_id, option_key, value, backup))
        return 0

    mods = manager.mod_settings(cluster, world)
    if not mods:
        print("（{} / {} 没有启用的模组）".format(cluster, world))
        return 0
    print("{} / {} 的模组：".format(cluster, world))
    missing = 0
    for mod in mods:
        state = "启用" if mod["enabled"] else "禁用"
        downloaded = "" if mod.get("downloaded", True) else " [未下载]"
        line = "  [{:<2}] {:<28} {}{}".format(state, mod["id"], mod["name"], downloaded)
        print(line)
        for key, value in mod["config_options"].items():
            print("       {} = {!r}".format(key, value))
        if not mod.get("downloaded", True):
            missing += 1
    if missing:
        print("提示：{} 个模组未下载到本地。启动时 dstctl 会把该 Cluster 的启用模组写入 "
              "dedicated_server_mods_setup.lua，由游戏服务器自动下载/更新；"
              "也可运行 `dstctl mod-download {}`。".format(missing, cluster))
    return 0


def _coerce_mod_value(definition, raw):
    from ..world.lua_parser import coerce_value

    if definition is None:
        return raw
    kind = "string"
    if isinstance(definition.get("default"), bool):
        kind = "boolean"
    elif isinstance(definition.get("default"), (int, float)):
        kind = "number"
    value = coerce_value(kind, raw)
    options = definition.get("options") or []
    data_values = [option["data"] for option in options]
    if data_values and value not in data_values:
        raise DSTCtlError("值 {!r} 不在可选范围：{}".format(value, data_values))
    return value
