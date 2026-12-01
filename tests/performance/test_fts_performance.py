"""Performance benchmark tests for SQLite FTS5 search."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from coffee-ai-panel.infrastructure.db import (
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteSearchRepository,
)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


@pytest.mark.performance
def test_fts5_search_under_50ms_for_10k_messages(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "perf.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        conv = conv_repo.create("Benchmark Conversation", now_ms=1000)

        with manager.transaction() as conn:
            rows = [
                (
                    conv.id,
                    "user" if i % 2 == 0 else "assistant",
                    (
                        f"Message {i}: optimizing GNOME panel latency and needleword_{i}"
                        if i == 7777
                        else f"Message {i}: standard desktop conversation payload"
                    ),
                    12,
                    1000 + i,
                )
                for i in range(10_000)
            ]
            conn.executemany(
                """
                INSERT INTO messages (conversation_id, role, content, token_count, created_at_ms)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows,
            )

        search_repo = SQLiteSearchRepository(manager)
        start = time.perf_counter()
        hits = search_repo.search("needleword_7777", limit=10)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        assert len(hits) == 1
        assert elapsed_ms < 50.0, f"FTS5 search took {elapsed_ms:.2f} ms (limit: 50 ms)"
    finally:
        manager.close_all()
