"""Typed SQLite repositories for conversations, messages, memory, and FTS5 search."""

from __future__ import annotations

import re
import sqlite3
import time

from coffee_ai_panel.domain.models import (
    Conversation,
    ConversationSummary,
    LongTermMemory,
    Message,
    MessageRole,
    SearchHit,
    SyncStatus,
    TodoItem,
)
from coffee_ai_panel.infrastructure.db.connection import SQLiteConnectionManager

_FTS_TOKEN_RE = re.compile(r"[^\w]+", re.UNICODE)


def _now_ms() -> int:
    return int(time.time() * 1000)


def build_fts_query(raw_query: str) -> str:
    """Convert raw user search text into a safe FTS5 prefix query."""
    tokens = [tok for tok in _FTS_TOKEN_RE.split(raw_query.strip()) if tok]
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens)


class SQLiteConversationRepository:
    """CRUD, Recent/Old pagination, and retention pruning for conversations."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def create(self, title: str, now_ms: int | None = None) -> Conversation:
        """Insert a new conversation and return its typed record."""
        ts = _now_ms() if now_ms is None else now_ms
        with self._manager.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversations (title, created_at_ms, updated_at_ms, archived)
                VALUES (?, ?, ?, 0)
                """,
                (title.strip() or "New Conversation", ts, ts),
            )
            conv_id = int(cur.lastrowid or 0)
        return Conversation(
            id=conv_id,
            title=title.strip() or "New Conversation",
            created_at_ms=ts,
            updated_at_ms=ts,
            archived=False,
            preview="",
            sync_status=SyncStatus.PERSISTED,
        )

    def get(self, conversation_id: int) -> Conversation | None:
        """Fetch a single conversation by ID."""
        conn = self._manager.get_connection()
        row = conn.execute(
            """
            SELECT c.id, c.title, c.created_at_ms, c.updated_at_ms, c.archived,
                   COALESCE(
                       (SELECT substr(m.content, 1, 120)
                        FROM messages m
                        WHERE m.conversation_id = c.id
                        ORDER BY m.created_at_ms DESC, m.id DESC
                        LIMIT 1),
                       ''
                   ) AS preview
            FROM conversations c
            WHERE c.id = ?
            """,
            (conversation_id,),
        ).fetchone()
        return self._row_to_conversation(row) if row is not None else None

    def rename(self, conversation_id: int, title: str, now_ms: int | None = None) -> None:
        """Update conversation title and modification timestamp."""
        ts = _now_ms() if now_ms is None else now_ms
        with self._manager.transaction() as conn:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at_ms = ? WHERE id = ?",
                (title.strip() or "New Conversation", ts, conversation_id),
            )

    def touch(self, conversation_id: int, now_ms: int | None = None) -> None:
        """Bump updated_at_ms when new messages arrive."""
        ts = _now_ms() if now_ms is None else now_ms
        with self._manager.transaction() as conn:
            conn.execute(
                "UPDATE conversations SET updated_at_ms = MAX(updated_at_ms, ?) WHERE id = ?",
                (ts, conversation_id),
            )

    def set_archived(self, conversation_id: int, archived: bool) -> None:
        """Mark or unmark a conversation as archived (Old)."""
        with self._manager.transaction() as conn:
            conn.execute(
                "UPDATE conversations SET archived = ? WHERE id = ?",
                (1 if archived else 0, conversation_id),
            )

    def delete(self, conversation_id: int) -> None:
        """Delete a conversation and cascade to messages and summaries."""
        with self._manager.transaction() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def list_recent(
        self,
        cutoff_ms: int,
        limit: int = 30,
        offset: int = 0,
    ) -> list[Conversation]:
        """Return paginated unarchived conversations updated at or after cutoff_ms."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT c.id, c.title, c.created_at_ms, c.updated_at_ms, c.archived,
                   COALESCE(
                       (SELECT substr(m.content, 1, 120)
                        FROM messages m
                        WHERE m.conversation_id = c.id
                        ORDER BY m.created_at_ms DESC, m.id DESC
                        LIMIT 1),
                       ''
                   ) AS preview
            FROM conversations c
            WHERE c.archived = 0 AND c.updated_at_ms >= ?
            ORDER BY c.updated_at_ms DESC, c.id DESC
            LIMIT ? OFFSET ?
            """,
            (cutoff_ms, limit, offset),
        ).fetchall()
        return [self._row_to_conversation(r) for r in rows]

    def list_old(
        self,
        cutoff_ms: int,
        limit: int = 30,
        offset: int = 0,
    ) -> list[Conversation]:
        """Return paginated older or archived conversations before cutoff_ms."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT c.id, c.title, c.created_at_ms, c.updated_at_ms, c.archived,
                   COALESCE(
                       (SELECT substr(m.content, 1, 120)
                        FROM messages m
                        WHERE m.conversation_id = c.id
                        ORDER BY m.created_at_ms DESC, m.id DESC
                        LIMIT 1),
                       ''
                   ) AS preview
            FROM conversations c
            WHERE c.archived = 1 OR c.updated_at_ms < ?
            ORDER BY c.updated_at_ms DESC, c.id DESC
            LIMIT ? OFFSET ?
            """,
            (cutoff_ms, limit, offset),
        ).fetchall()
        return [self._row_to_conversation(r) for r in rows]

    def prune(
        self,
        max_conversations: int = 500,
        older_than_ms: int | None = None,
    ) -> int:
        """Enforce retention policy by deleting stale or excess conversations."""
        deleted = 0
        with self._manager.transaction() as conn:
            if older_than_ms is not None:
                cur = conn.execute(
                    "DELETE FROM conversations WHERE updated_at_ms < ?",
                    (older_than_ms,),
                )
                deleted += cur.rowcount

            if max_conversations >= 0:
                cur = conn.execute(
                    """
                    DELETE FROM conversations
                    WHERE id IN (
                        SELECT id FROM conversations
                        ORDER BY updated_at_ms DESC, id DESC
                        LIMIT -1 OFFSET ?
                    )
                    """,
                    (max_conversations,),
                )
                deleted += cur.rowcount
        return deleted

    @staticmethod
    def _row_to_conversation(row: sqlite3.Row) -> Conversation:
        return Conversation(
            id=int(row["id"]),
            title=str(row["title"]),
            created_at_ms=int(row["created_at_ms"]),
            updated_at_ms=int(row["updated_at_ms"]),
            archived=bool(row["archived"]),
            preview=str(row["preview"]),
            sync_status=SyncStatus.PERSISTED,
        )


class SQLiteMessageRepository:
    """Repository for conversation messages."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def append(
        self,
        conversation_id: int,
        role: MessageRole,
        content: str,
        token_count: int,
        created_at_ms: int | None = None,
    ) -> Message:
        """Append a message and update parent conversation timestamp."""
        ts = _now_ms() if created_at_ms is None else created_at_ms
        with self._manager.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, token_count, created_at_ms)
                VALUES (?, ?, ?, ?, ?)
                """,
                (conversation_id, role.value, content, token_count, ts),
            )
            msg_id = int(cur.lastrowid or 0)
            conn.execute(
                "UPDATE conversations SET updated_at_ms = MAX(updated_at_ms, ?) WHERE id = ?",
                (ts, conversation_id),
            )
        return Message(
            id=msg_id,
            conversation_id=conversation_id,
            role=role,
            content=content,
            token_count=token_count,
            created_at_ms=ts,
            sync_status=SyncStatus.PERSISTED,
        )

    def list_by_conversation(
        self,
        conversation_id: int,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Message]:
        """Return messages ordered chronologically for a conversation."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, token_count, created_at_ms
            FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at_ms ASC, id ASC
            LIMIT ? OFFSET ?
            """,
            (conversation_id, limit, offset),
        ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def list_recent_for_context(self, conversation_id: int, limit: int) -> list[Message]:
        """Return the latest N messages in chronological order."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, token_count, created_at_ms
            FROM (
                SELECT id, conversation_id, role, content, token_count, created_at_ms
                FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at_ms DESC, id DESC
                LIMIT ?
            )
            ORDER BY created_at_ms ASC, id ASC
            """,
            (conversation_id, limit),
        ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def list_older_than_id(
        self,
        conversation_id: int,
        after_id: int,
        before_id_exclusive: int,
    ) -> list[Message]:
        """Return messages strictly between after_id and before_id_exclusive."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, token_count, created_at_ms
            FROM messages
            WHERE conversation_id = ? AND id > ? AND id < ?
            ORDER BY created_at_ms ASC, id ASC
            """,
            (conversation_id, after_id, before_id_exclusive),
        ).fetchall()
        return [self._row_to_message(r) for r in rows]

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> Message:
        return Message(
            id=int(row["id"]),
            conversation_id=int(row["conversation_id"]),
            role=MessageRole(str(row["role"])),
            content=str(row["content"]),
            token_count=int(row["token_count"]),
            created_at_ms=int(row["created_at_ms"]),
            sync_status=SyncStatus.PERSISTED,
        )


class SQLiteSummaryRepository:
    """Repository for incremental conversation summaries."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def get_by_conversation(self, conversation_id: int) -> ConversationSummary | None:
        """Return stored summary for a conversation, if any."""
        conn = self._manager.get_connection()
        row = conn.execute(
            """
            SELECT id, conversation_id, summary_text, covered_until_message_id, updated_at_ms
            FROM conversation_summaries
            WHERE conversation_id = ?
            """,
            (conversation_id,),
        ).fetchone()
        if row is None:
            return None
        return ConversationSummary(
            id=int(row["id"]),
            conversation_id=int(row["conversation_id"]),
            summary_text=str(row["summary_text"]),
            covered_until_message_id=int(row["covered_until_message_id"]),
            updated_at_ms=int(row["updated_at_ms"]),
        )

    def upsert(
        self,
        conversation_id: int,
        summary_text: str,
        covered_until_message_id: int,
        updated_at_ms: int | None = None,
    ) -> ConversationSummary:
        """Insert or update the summary for a conversation."""
        ts = _now_ms() if updated_at_ms is None else updated_at_ms
        with self._manager.transaction() as conn:
            conn.execute(
                """
                INSERT INTO conversation_summaries (
                    conversation_id, summary_text, covered_until_message_id, updated_at_ms
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    summary_text = excluded.summary_text,
                    covered_until_message_id = excluded.covered_until_message_id,
                    updated_at_ms = excluded.updated_at_ms
                """,
                (conversation_id, summary_text, covered_until_message_id, ts),
            )
            row = conn.execute(
                "SELECT id FROM conversation_summaries WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        return ConversationSummary(
            id=int(row["id"]) if row is not None else 0,
            conversation_id=conversation_id,
            summary_text=summary_text,
            covered_until_message_id=covered_until_message_id,
            updated_at_ms=ts,
        )


class SQLiteMemoryRepository:
    """Repository for deduplicated, provenance-tracked long-term memories."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def upsert(
        self,
        category: str,
        content: str,
        importance: float,
        source_message_id: int | None,
        now_ms: int | None = None,
    ) -> LongTermMemory:
        """Insert or deduplicate/update a long-term memory by normalized key."""
        ts = _now_ms() if now_ms is None else now_ms
        norm_key = self._normalize_key(category, content)
        clamped_importance = max(0.0, min(1.0, importance))
        with self._manager.transaction() as conn:
            conn.execute(
                """
                INSERT INTO long_term_memories (
                    category, content, normalized_key, importance,
                    source_message_id, created_at_ms, updated_at_ms
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(normalized_key) DO UPDATE SET
                    content = excluded.content,
                    importance = MAX(long_term_memories.importance, excluded.importance),
                    source_message_id = COALESCE(
                        excluded.source_message_id, long_term_memories.source_message_id
                    ),
                    updated_at_ms = excluded.updated_at_ms
                """,
                (
                    category.strip() or "general",
                    content.strip(),
                    norm_key,
                    clamped_importance,
                    source_message_id,
                    ts,
                    ts,
                ),
            )
            row = conn.execute(
                """
                SELECT id, category, content, importance, source_message_id,
                       created_at_ms, updated_at_ms
                FROM long_term_memories
                WHERE normalized_key = ?
                """,
                (norm_key,),
            ).fetchone()
        return self._row_to_memory(row)

    def update(self, memory_id: int, category: str, content: str, importance: float) -> None:
        """Edit an existing long-term memory entry."""
        ts = _now_ms()
        norm_key = self._normalize_key(category, content)
        with self._manager.transaction() as conn:
            conn.execute(
                """
                UPDATE long_term_memories
                SET category = ?, content = ?, normalized_key = ?,
                    importance = ?, updated_at_ms = ?
                WHERE id = ?
                """,
                (
                    category.strip() or "general",
                    content.strip(),
                    norm_key,
                    max(0.0, min(1.0, importance)),
                    ts,
                    memory_id,
                ),
            )

    def delete(self, memory_id: int) -> None:
        """Delete a long-term memory entry."""
        with self._manager.transaction() as conn:
            conn.execute("DELETE FROM long_term_memories WHERE id = ?", (memory_id,))

    def list_all(self, limit: int = 100, offset: int = 0) -> list[LongTermMemory]:
        """List memories ordered by importance and recency for user review."""
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT id, category, content, importance, source_message_id,
                   created_at_ms, updated_at_ms
            FROM long_term_memories
            ORDER BY importance DESC, updated_at_ms DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def search_relevant(self, query: str, limit: int = 6) -> list[LongTermMemory]:
        """Retrieve relevant long-term memories via SQLite FTS5."""
        fts_query = build_fts_query(query)
        if not fts_query:
            return []
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT m.id, m.category, m.content, m.importance, m.source_message_id,
                   m.created_at_ms, m.updated_at_ms
            FROM memories_fts f
            JOIN long_term_memories m ON m.id = f.rowid
            WHERE memories_fts MATCH ?
            ORDER BY bm25(memories_fts) ASC, m.importance DESC
            LIMIT ?
            """,
            (fts_query, limit),
        ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    @staticmethod
    def _normalize_key(category: str, content: str) -> str:
        cat = category.strip().lower() or "general"
        body = " ".join(content.strip().lower().split())
        return f"{cat}:{body}"

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> LongTermMemory:
        return LongTermMemory(
            id=int(row["id"]),
            category=str(row["category"]),
            content=str(row["content"]),
            importance=float(row["importance"]),
            source_message_id=(
                int(row["source_message_id"]) if row["source_message_id"] is not None else None
            ),
            created_at_ms=int(row["created_at_ms"]),
            updated_at_ms=int(row["updated_at_ms"]),
        )


class SQLiteSearchRepository:
    """Unified FTS5 search across conversations, messages, and long-term memories."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def search(self, query: str, limit: int = 25) -> list[SearchHit]:
        """Run ranked FTS5 search across conversations, messages, and memories."""
        fts_query = build_fts_query(query)
        if not fts_query:
            return []

        conn = self._manager.get_connection()
        conv_rows = conn.execute(
            """
            SELECT c.id AS record_id,
                   c.id AS conversation_id,
                   c.title AS title,
                   snippet(conversations_fts, 0, '[', ']', '...', 12) AS snippet,
                   bm25(conversations_fts) AS rank,
                   c.updated_at_ms AS created_at_ms
            FROM conversations_fts
            JOIN conversations c ON c.id = conversations_fts.rowid
            WHERE conversations_fts MATCH ?
            ORDER BY rank ASC
            LIMIT ?
            """,
            (fts_query, limit),
        ).fetchall()

        msg_rows = conn.execute(
            """
            SELECT m.id AS record_id,
                   m.conversation_id AS conversation_id,
                   c.title AS title,
                   snippet(messages_fts, 0, '[', ']', '...', 14) AS snippet,
                   bm25(messages_fts) AS rank,
                   m.created_at_ms AS created_at_ms
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.rowid
            JOIN conversations c ON c.id = m.conversation_id
            WHERE messages_fts MATCH ?
            ORDER BY rank ASC
            LIMIT ?
            """,
            (fts_query, limit),
        ).fetchall()

        mem_rows = conn.execute(
            """
            SELECT lm.id AS record_id,
                   NULL AS conversation_id,
                   lm.category AS title,
                   snippet(memories_fts, 1, '[', ']', '...', 12) AS snippet,
                   bm25(memories_fts) AS rank,
                   lm.updated_at_ms AS created_at_ms
            FROM memories_fts
            JOIN long_term_memories lm ON lm.id = memories_fts.rowid
            WHERE memories_fts MATCH ?
            ORDER BY rank ASC
            LIMIT ?
            """,
            (fts_query, limit),
        ).fetchall()

        hits: list[SearchHit] = []
        for source_type, rows in (
            ("conversation", conv_rows),
            ("message", msg_rows),
            ("memory", mem_rows),
        ):
            for row in rows:
                hits.append(
                    SearchHit(
                        source_type=source_type,
                        record_id=int(row["record_id"]),
                        conversation_id=(
                            int(row["conversation_id"])
                            if row["conversation_id"] is not None
                            else None
                        ),
                        title=str(row["title"]),
                        snippet=str(row["snippet"]),
                        rank=float(row["rank"]),
                        created_at_ms=int(row["created_at_ms"]),
                    )
                )

        hits.sort(key=lambda h: (h.rank, -h.created_at_ms))
        return hits[:limit]


class SQLiteTodoRepository:
    """SQLite persistence for todo tasks and reminder notifications."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def create(
        self,
        title: str,
        notes: str = "",
        due_at_ms: int | None = None,
        priority: str = "normal",
    ) -> TodoItem:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Todo title cannot be empty.")
        now = _now_ms()
        conn = self._manager.get_connection()
        with conn:
            cur = conn.execute(
                """
                INSERT INTO todos
                    (title, notes, due_at_ms, reminded, completed, priority,
                     created_at_ms, updated_at_ms)
                VALUES (?, ?, ?, 0, 0, ?, ?, ?)
                """,
                (clean_title, notes.strip(), due_at_ms, priority, now, now),
            )
        todo_id = int(cur.lastrowid or 0)
        return TodoItem(
            id=todo_id,
            title=clean_title,
            notes=notes.strip(),
            due_at_ms=due_at_ms,
            reminded=False,
            completed=False,
            priority=priority,
            created_at_ms=now,
            updated_at_ms=now,
        )

    def list_all(self, include_completed: bool = True) -> list[TodoItem]:
        conn = self._manager.get_connection()
        sql = (
            "SELECT id, title, notes, due_at_ms, reminded, completed, priority, "
            "created_at_ms, updated_at_ms FROM todos "
        )
        if not include_completed:
            sql += "WHERE completed = 0 "
        sql += "ORDER BY completed ASC, COALESCE(due_at_ms, 9999999999999) ASC, id DESC"
        rows = conn.execute(sql).fetchall()
        return [self._row_to_todo(r) for r in rows]

    def list_due_unreminded(self, now_ms: int | None = None) -> list[TodoItem]:
        now = _now_ms() if now_ms is None else now_ms
        conn = self._manager.get_connection()
        rows = conn.execute(
            """
            SELECT id, title, notes, due_at_ms, reminded, completed, priority,
                   created_at_ms, updated_at_ms
            FROM todos
            WHERE completed = 0 AND reminded = 0 AND due_at_ms IS NOT NULL AND due_at_ms <= ?
            ORDER BY due_at_ms ASC
            """,
            (now,),
        ).fetchall()
        return [self._row_to_todo(r) for r in rows]

    def update(self, todo_id: int, title: str, notes: str, priority: str) -> None:
        conn = self._manager.get_connection()
        with conn:
            conn.execute(
                "UPDATE todos SET title = ?, notes = ?, priority = ?, updated_at_ms = ? "
                "WHERE id = ?",
                (title.strip(), notes.strip(), priority, _now_ms(), todo_id),
            )

    def set_completed(self, todo_id: int, completed: bool) -> None:
        conn = self._manager.get_connection()
        with conn:
            conn.execute(
                "UPDATE todos SET completed = ?, updated_at_ms = ? WHERE id = ?",
                (1 if completed else 0, _now_ms(), todo_id),
            )

    def mark_reminded(self, todo_id: int) -> None:
        conn = self._manager.get_connection()
        with conn:
            conn.execute(
                "UPDATE todos SET reminded = 1, updated_at_ms = ? WHERE id = ?",
                (_now_ms(), todo_id),
            )

    def delete(self, todo_id: int) -> None:
        conn = self._manager.get_connection()
        with conn:
            conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))

    @staticmethod
    def _row_to_todo(row: sqlite3.Row) -> TodoItem:
        return TodoItem(
            id=int(row["id"]),
            title=str(row["title"]),
            notes=str(row["notes"]),
            due_at_ms=int(row["due_at_ms"]) if row["due_at_ms"] is not None else None,
            reminded=bool(row["reminded"]),
            completed=bool(row["completed"]),
            priority=str(row["priority"]),
            created_at_ms=int(row["created_at_ms"]),
            updated_at_ms=int(row["updated_at_ms"]),
        )


class SQLiteUserProfileRepository:
    """SQLite key-value store for global user summary memory and privacy preferences."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._manager = manager

    def get(self, key: str, default: str = "") -> str:
        conn = self._manager.get_connection()
        row = conn.execute("SELECT value FROM user_profile WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default

    def set(self, key: str, value: str) -> None:
        conn = self._manager.get_connection()
        with conn:
            conn.execute(
                """
                INSERT INTO user_profile (key, value, updated_at_ms)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at_ms = excluded.updated_at_ms
                """,
                (key, value, _now_ms()),
            )
