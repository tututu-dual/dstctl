"""The `ui` command: launch the TUI."""

from .base import handler


@handler("ui")
def ui_cmd(ctx):
    from ..tui.app import run_tui

    return run_tui(ctx.manager, ctx.logger, ctx.version)
