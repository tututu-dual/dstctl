"""Command handler registry and shared CLI helpers."""

import sys
from dataclasses import dataclass
from typing import Optional

from ..errors import DSTCtlError

# (command, action) -> handler; action is None for plain commands.
HANDLERS = {}


def handler(command, action=None):
    """Decorator registering a command handler::

        @handler("config", "show")
        def config_show(ctx): ...
    """

    def register(func):
        HANDLERS[(command, action)] = func
        return func

    return register


def get_handler(command, action=None):
    """Look up a handler; falls back to the plain command handler."""
    return HANDLERS.get((command, action)) or HANDLERS.get((command, None))


@dataclass
class CommandContext:
    """Everything a command handler needs.

    ``manager`` is built lazily on first use so that read-only commands like
    ``config show`` never touch the runtime backend.
    """

    config: dict
    logger: object
    version: str
    args: object
    config_path: object = None
    _manager: Optional[object] = None

    @property
    def manager(self):
        if self._manager is None:
            from ..core.manager import DSTManager

            self._manager = DSTManager(
                self.config, self.logger, self.version, config_path=self.config_path
            )
        return self._manager


def confirm_yes_no(prompt, default=False):
    """Interactive [y/N] confirmation; refuses to guess on non-tty."""
    if not sys.stdin.isatty():
        raise DSTCtlError("非交互终端：请使用 -y/--yes 显式确认。")
    hint = "[Y/n]" if default else "[y/N]"
    answer = input("{} {} ".format(prompt, hint)).strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def confirm_exact(prompt, expected):
    """Require typing the exact expected string (used for deletes)."""
    if not sys.stdin.isatty():
        raise DSTCtlError("非交互终端：请使用 -y/--yes 显式确认。")
    answer = input(prompt).strip()
    return answer == expected
