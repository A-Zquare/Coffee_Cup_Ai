"""Dedicated asyncio event loop thread bridged to GTK via GLib.idle_add."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any, TypeVar

from gi.repository import GLib

_T = TypeVar("_T")


class AsyncioGtkBridge:
    """Execute async coroutines off the GTK main thread and marshal UI callbacks."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="mini-ai-panel-asyncio", daemon=True
        )
        self._started = False

    def start(self) -> None:
        """Start the background asyncio thread if not already running."""
        if not self._started:
            self._started = True
            self._thread.start()

    def stop(self) -> None:
        """Stop the background asyncio loop cleanly."""
        if self._started and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=2.0)
            self._started = False

    def submit(self, coro: Coroutine[Any, Any, _T]) -> Future[_T]:
        """Schedule a coroutine onto the background asyncio loop."""
        if not self._started:
            self.start()
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    @staticmethod
    def run_on_main(callback: Callable[..., object], *args: Any) -> None:
        """Schedule a callback on the GTK main loop via GLib.idle_add."""

        def _idle_wrapper() -> bool:
            callback(*args)
            return False

        GLib.idle_add(_idle_wrapper)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()
