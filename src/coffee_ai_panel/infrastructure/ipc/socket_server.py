"""Unix domain socket IPC server and client (toggle, new_conversation, quit)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

from coffee_ai_panel.domain.exceptions import IPCError


def _runtime_dir() -> Path:
    raw = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if raw:
        return Path(raw)
    fallback = Path(f"/tmp/coffe-cup-ai-{os.getuid()}")  # noqa: S108
    fallback.mkdir(mode=0o700, parents=True, exist_ok=True)
    fallback.chmod(0o700)
    return fallback


def default_socket_path() -> Path:
    """Return the runtime Unix domain socket path."""
    return _runtime_dir() / "coffe-cup-ai.sock"


def default_lock_path() -> Path:
    """Return the runtime single-instance lock file path."""
    return _runtime_dir() / "coffe-cup-ai.lock"


class IPCServer:
    """Asyncio Unix domain socket server accepting single-line JSON commands."""

    def __init__(
        self,
        on_command: Callable[[str], None],
        socket_path: Path | None = None,
        lock_path: Path | None = None,
    ) -> None:
        self._on_command = on_command
        self._socket_path = socket_path or default_socket_path()
        self._lock_path = lock_path or default_lock_path()
        self._server: asyncio.Server | None = None

    @property
    def socket_path(self) -> Path:
        """Return configured Unix socket path."""
        return self._socket_path

    @property
    def lock_path(self) -> Path:
        """Return configured lock file path."""
        return self._lock_path

    async def start(self) -> None:
        """Bind Unix domain socket with owner-only permissions and write PID lock."""
        self._socket_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._socket_path.parent.name.startswith("coffe-cup-ai-"):
            self._socket_path.parent.chmod(0o700)
        if self._lock_path.exists():
            try:
                old_pid = int(self._lock_path.read_text(encoding="utf-8").strip())
                if old_pid != os.getpid():
                    os.kill(old_pid, 0)
                    raise IPCError(f"IPC server already running with PID {old_pid}.")
            except PermissionError as exc:
                raise IPCError("IPC lock is owned by another live process.") from exc
            except (ValueError, OSError):
                # Stale lock file from an exited process.
                self._lock_path.unlink(missing_ok=True)
        if self._socket_path.exists():
            self._socket_path.unlink()

        self._lock_path.write_text(str(os.getpid()), encoding="utf-8")
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self._socket_path)
        )
        self._socket_path.chmod(0o600)

    async def stop(self) -> None:
        """Close IPC server and clean up socket and lock files."""
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._socket_path.exists():
            self._socket_path.unlink()
        if self._lock_path.exists():
            self._lock_path.unlink()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=2.0)
            if not raw:
                return
            payload: dict[str, Any] = json.loads(raw.decode("utf-8"))
            cmd = str(payload.get("type", "")).strip()
            if cmd in ("toggle", "hide", "new_conversation", "quit", "ping"):
                if cmd != "ping":
                    self._on_command(cmd)
                ack = json.dumps({"type": "ack", "ok": True}).encode("utf-8") + b"\n"
            else:
                ack = (
                    json.dumps({"type": "error", "message": f"Unknown command: {cmd}"}).encode(
                        "utf-8"
                    )
                    + b"\n"
                )
            try:
                writer.write(ack)
                await writer.drain()
            except OSError:
                pass
        except (TimeoutError, ValueError, UnicodeDecodeError):
            try:
                err = (
                    json.dumps({"type": "error", "message": "Invalid IPC request"}).encode("utf-8")
                    + b"\n"
                )
                writer.write(err)
                await writer.drain()
            except OSError:
                pass
        except OSError:
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass


def send_ipc_command(command: str, socket_path: Path | None = None) -> dict[str, Any]:
    """Send a synchronous JSON-line command to a running assistant instance."""
    target = socket_path or default_socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(str(target))
            msg = json.dumps({"type": command}).encode("utf-8") + b"\n"
            sock.sendall(msg)
            data = sock.recv(4096).decode("utf-8").strip()
            return dict(json.loads(data)) if data else {"type": "ack", "ok": True}
    except (OSError, ValueError) as exc:
        raise IPCError(f"Failed to send IPC command '{command}': {exc}") from exc
