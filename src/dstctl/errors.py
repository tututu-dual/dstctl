"""dstctl exception hierarchy.

All user-facing failures derive from :class:`DSTCtlError`; ``main()`` catches
it, prints the message to stderr and exits with code 2.
"""


class DSTCtlError(Exception):
    """Base error for all user-facing dstctl failures."""


class ConfigError(DSTCtlError):
    """Invalid, unreadable or unmigratable configuration."""


class SafetyError(DSTCtlError):
    """An operation was refused to protect user data or running servers."""


class NotFoundError(DSTCtlError):
    """A cluster, shard, backup or trash entry does not exist."""


class BackendError(DSTCtlError):
    """The runtime backend (tmux) failed or returned unexpected output."""


class LuaConfigError(DSTCtlError):
    """A Lua world configuration cannot be parsed or edited safely."""
