"""Unit tests for Unix domain socket IPC server and client."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from coffee_ai_panel.domain.exceptions import IPCError
from coffee_ai_panel.infrastructure.ipc import IPCServer, send_ipc_command


async def test_ipc_server_accepts_commands_and_cleans_up(tmp_path: Path) -> None:
    sock_path = tmp_path / "assistant.sock"
    lock_path = tmp_path / "assistant.lock"
    received: list[str] = []

    server = IPCServer(
        on_command=received.append,
        socket_path=sock_path,
        lock_path=lock_path,
    )
    await server.start()
    try:
        assert sock_path.exists()
        assert lock_path.exists()

        for cmd in ("ping", "toggle", "new_conversation", "quit"):
            res = await asyncio.to_thread(send_ipc_command, cmd, sock_path)
            assert res == {"type": "ack", "ok": True}

        bad = await asyncio.to_thread(send_ipc_command, "unknown_cmd", sock_path)
        assert bad["type"] == "error"
        assert received == ["toggle", "new_conversation", "quit"]
    finally:
        await server.stop()

    assert not sock_path.exists()
    assert not lock_path.exists()


def test_ipc_client_raises_when_server_not_running(tmp_path: Path) -> None:
    with pytest.raises(IPCError):
        send_ipc_command("toggle", tmp_path / "missing.sock")
