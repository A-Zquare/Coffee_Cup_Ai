"""Unit tests for SQLite migrations, repositories, cascade deletes, and FTS5."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from coffee_ai_panel.domain.exceptions import MigrationError
from coffee_ai_panel.domain.models import MessageRole
from coffee_ai_panel.infrastructure.db import (
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def _setup_db(tmp_path: Path) -> SQLiteConnectionManager:
    manager = SQLiteConnectionManager(tmp_path / "assistant.db")
    runner = MigrationRunner(manager, MIGRATIONS_DIR)
    applied = runner.apply_pending()
    assert applied == [1, 2]
    return manager


def test_migration_idempotency_and_pragmas(tmp_path: Path) -> None:
    manager = _setup_db(tmp_path)
    try:
        runner = MigrationRunner(manager, MIGRATIONS_DIR)
        assert runner.apply_pending() == []
        assert runner.applied_versions() == [1, 2]

        conn = manager.get_connection()
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert int(fk) == 1
    finally:
        manager.close_all()


def test_out_of_order_migration_rejected(tmp_path: Path) -> None:
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    (mig_dir / "0002_second.sql").write_text(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at_ms INTEGER NOT NULL);\n",
        encoding="utf-8",
    )
    manager = SQLiteConnectionManager(tmp_path / "test.db")
    try:
        runner = MigrationRunner(manager, mig_dir)
        assert runner.apply_pending() == [2]

        (mig_dir / "0001_first.sql").write_text("SELECT 1;\n", encoding="utf-8")
        with pytest.raises(MigrationError, match="out-of-order"):
            runner.apply_pending()
    finally:
        manager.close_all()


def test_recent_old_and_cascade_delete(tmp_path: Path) -> None:
    manager = _setup_db(tmp_path)
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)

        now_ms = 1_700_000_000_000
        cutoff_ms = now_ms - (7 * 24 * 60 * 60 * 1000)

        recent = conv_repo.create("Recent Chat", now_ms=now_ms - 1000)
        old = conv_repo.create("Old Chat", now_ms=cutoff_ms - 5000)
        archived_recent = conv_repo.create("Archived Chat", now_ms=now_ms - 500)
        conv_repo.set_archived(archived_recent.id, True)

        msg_repo.append(recent.id, MessageRole.USER, "Hello recent", 3, created_at_ms=now_ms - 900)
        sum_repo.upsert(recent.id, "Summary text", 1, updated_at_ms=now_ms - 800)

        recent_list = conv_repo.list_recent(cutoff_ms=cutoff_ms)
        old_list = conv_repo.list_old(cutoff_ms=cutoff_ms)
        assert [c.id for c in recent_list] == [recent.id]
        assert {c.id for c in old_list} == {old.id, archived_recent.id}

        # Verify EXPLAIN QUERY PLAN uses index on conversations
        plan_rows = (
            manager.get_connection()
            .execute(
                "EXPLAIN QUERY PLAN SELECT id FROM conversations "
                "WHERE archived = 0 AND updated_at_ms >= ? "
                "ORDER BY updated_at_ms DESC, id DESC LIMIT 30 OFFSET 0",
                (cutoff_ms,),
            )
            .fetchall()
        )
        plan_text = " ".join(str(r["detail"]) for r in plan_rows)
        assert "idx_conversations_updated" in plan_text

        # Cascade delete removes messages and summaries
        conv_repo.delete(recent.id)
        conn = manager.get_connection()
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0] == 0
    finally:
        manager.close_all()


def test_prune_and_fts5_search(tmp_path: Path) -> None:
    manager = _setup_db(tmp_path)
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)
        search_repo = SQLiteSearchRepository(manager)

        c1 = conv_repo.create("GNOME Shell Panel", now_ms=1000)
        c2 = conv_repo.create("Python Packaging", now_ms=2000)
        c3 = conv_repo.create("Flatpak Runtime", now_ms=3000)

        m1 = msg_repo.append(
            c1.id, MessageRole.USER, "How to build a topbar popup icon in GJS?", 10, 1500
        )
        mem_repo.upsert("stack", "User prefers GTK4 with Libadwaita", 0.9, m1.id, now_ms=1600)

        hits = search_repo.search("topbar popup")
        assert any(h.conversation_id == c1.id and h.source_type == "message" for h in hits)

        mem_hits = search_repo.search("Libadwaita")
        assert any(h.source_type == "memory" for h in mem_hits)

        # Prune keeps only newest 2 conversations
        deleted = conv_repo.prune(max_conversations=2)
        assert deleted == 1
        assert conv_repo.get(c1.id) is None
        assert conv_repo.get(c2.id) is not None
        assert conv_repo.get(c3.id) is not None
        assert sqlite3.Row is not None
    finally:
        manager.close_all()
