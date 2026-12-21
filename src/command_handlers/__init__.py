"""Modular command handler domains extracted from src/commands.py."""
from .builtin_apps import handle_builtin_app_commands
from .phone import handle_phone_commands
from .security import handle_security_commands
from .system_control import handle_system_control_commands
from .workspace import handle_workspace_commands

ORDERED_COMMAND_HANDLERS = (
    handle_phone_commands,
    handle_security_commands,
    handle_system_control_commands,
    handle_builtin_app_commands,
    handle_workspace_commands,
)

__all__ = [
    "ORDERED_COMMAND_HANDLERS",
    "handle_phone_commands",
    "handle_security_commands",
    "handle_system_control_commands",
    "handle_builtin_app_commands",
    "handle_workspace_commands",
]
