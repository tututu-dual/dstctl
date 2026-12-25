# 模组设置定义目录

把模组提供的世界设置说明（JSON 格式）放在这个目录，dstctl 会自动加载。
用户也可以把定义放在 `~/.config/dstctl/definitions/` 下（同名键会覆盖内置定义）。

定义文件格式与内置定义一致：

```json
{
  "schema_version": 1,
  "settings": {
    "mod_world_key": {
      "name": "模组参数显示名",
      "category": "模组设置",
      "description": "参数说明。",
      "type": "string",
      "options": ["default", "a", "b"],
      "default": "default",
      "apply_scope": "worldgen_only"
    }
  }
}
```

未在定义库中的参数仍然可以正常显示和修改：dstctl 会保留原始键名与值，
只是缺少中文说明和合法选项校验。
