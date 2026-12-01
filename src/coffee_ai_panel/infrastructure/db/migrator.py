"""Append-only versioned SQLite schema migration runner."""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from coffee_ai_panel.domain.exceptions import MigrationError
from coffee_ai_panel.infrastructure.db.connection import SQLiteConnectionManager

_MIGRATION_FILENAME_RE = re.compile(r"^(\d{4})_[a-zA-Z0-9_]+\.sql$")


class MigrationRunner:
    """Apply ordered SQL migrations and guard against out-of-order execution."""

    def __init__(self, manager: SQLiteConnectionManager, migrations_dir: Path) -> None:
        self._manager = manager
        self._migrations_dir = migrations_dir

    def discover_migrations(self) -> list[tuple[int, Path]]:
        """Discover and validate ordered SQL migration files."""
        if not self._migrations_dir.is_dir():
            raise MigrationError(f"Migrations directory not found: {self._migrations_dir}")

        discovered: list[tuple[int, Path]] = []
        seen_versions: set[int] = set()
        for path in sorted(self._migrations_dir.iterdir()):
            if not path.is_file() or path.suffix != ".sql":
                continue
            match = _MIGRATION_FILENAME_RE.match(path.name)
            if match is None:
                raise MigrationError(f"Invalid migration filename: {path.name}")
            version = int(match.group(1))
            if version in seen_versions:
                raise MigrationError(f"Duplicate migration version: {version}")
            seen_versions.add(version)
            discovered.append((version, path))

        discovered.sort(key=lambda item: item[0])
        return discovered

    def applied_versions(self) -> list[int]:
        """Return sorted list of already-applied migration versions."""
        conn = self._manager.get_connection()
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if row is None:
            return []
        rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC").fetchall()
        return [int(r["version"]) for r in rows]

    def apply_pending(self) -> list[int]:
        """Apply any unapplied migrations in strict ascending order."""
        migrations = self.discover_migrations()
        applied = self.applied_versions()
        applied_set = set(applied)
        max_applied = max(applied) if applied else 0

        newly_applied: list[int] = []
        for version, path in migrations:
            if version in applied_set:
                continue
            if version < max_applied:
                raise MigrationError(
                    f"Refusing out-of-order migration {path.name} "
                    f"(version {version} < {max_applied})"
                )

            sql = path.read_text(encoding="utf-8")
            conn = self._manager.get_connection()
            try:
                conn.executescript(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at_ms) VALUES (?, ?)",
                    (version, int(time.time() * 1000)),
                )
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise MigrationError(f"Migration {path.name} failed: {exc}") from exc

            max_applied = version
            newly_applied.append(version)

        return newly_applied
