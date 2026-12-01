"""Local Unix domain socket IPC for extension-to-assistant control."""

from __future__ import annotations

from coffee-ai-panel.infrastructure.ipc.socket_server import (
    IPCServer,
    default_lock_path,
    default_socket_path,
    send_ipc_command,
)

__all__ = [
    "IPCServer",
    "default_lock_path",
    "default_socket_path",
    "send_ipc_command",
]
