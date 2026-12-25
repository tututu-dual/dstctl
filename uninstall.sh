#!/bin/sh
# dstctl 卸载脚本：转发给 dstctl uninstall 命令。
# 卸载不会删除服务器数据、存档和备份。
# 用法：./uninstall.sh [--prefix DIR]   （默认 ~/.local，与 install.sh 对应）
set -eu

PREFIX="${HOME}/.local"
if [ "${1:-}" = "--prefix" ] && [ $# -ge 2 ]; then
    PREFIX="$2"
    shift 2
fi

if [ -x "$PREFIX/bin/dstctl" ]; then
    exec "$PREFIX/bin/dstctl" uninstall "$@"
fi
if command -v dstctl >/dev/null 2>&1; then
    exec dstctl uninstall "$@"
fi
echo "未找到 dstctl 命令；可能已卸载。" >&2
exit 1
