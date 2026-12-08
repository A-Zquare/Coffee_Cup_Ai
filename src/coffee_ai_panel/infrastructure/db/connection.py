"""Thread-safe SQLite connection management with WAL and foreign keys."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from coffee_ai_panel.domain.exceptions import PersistenceError


class SQLiteConnectionManager:
    """Manage one SQLite connection per thread with mandatory pragmas."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[sqlite3.Connection] = []
        self._epoch: int = 0
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        """Return configured database path."""
        return self._db_path

    def get_connection(self) -> sqlite3.Connection:
        """Return a thread-local connection configured with WAL and FK pragmas."""
        conn: sqlite3.Connection | None = getattr(self._local, "connection", None)
        local_epoch: int = getattr(self._local, "epoch", -1)
        with self._lock:
            current_epoch = self._epoch
        if conn is not None and local_epoch == current_epoch:
            return conn

        try:
            # Each connection stays thread-affine via threading.local;
            # check_same_thread=False allows deterministic close_all() on shutdown.
            conn = sqlite3.connect(str(self._db_path), timeout=30.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA cache_size=-1000")
            conn.execute("PRAGMA wal_autocheckpoint=100")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA mmap_size=0")
            conn.execute("PRAGMA journal_size_limit=4194304")
        except sqlite3.Error as exc:
            raise PersistenceError(f"Failed to open SQLite database: {exc}") from exc

        self._local.connection = conn
        with self._lock:
            self._local.epoch = self._epoch
            self._connections.append(conn)
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a database block inside an atomic transaction."""
        conn = self.get_connection()
        try:
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise PersistenceError(f"SQLite transaction failed: {exc}") from exc
        except Exception:
            conn.rollback()
            raise

    def close_all(self) -> None:
        """Close all tracked thread-local connections."""
        with self._lock:
            self._epoch += 1
            for conn in self._connections:
                conn.close()
            self._connections.clear()
        if hasattr(self._local, "connection"):
            delattr(self._local, "connection")
        if hasattr(self._local, "epoch"):
            delattr(self._local, "epoch")
