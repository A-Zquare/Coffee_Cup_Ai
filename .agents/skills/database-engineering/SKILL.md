# Database Engineering Skill

## Purpose

Design and evolve the local SQLite database that stores conversations, messages, summaries, long-term memories, and FTS5 indexes. This skill complements `system-architecture` and `memory-engineering` with schema, migration, and query rules.

## Target stack

- SQLite via the stdlib `sqlite3` module in WAL mode.
- FTS5 for full-text search over messages and long-term memories.
- Migrations as ordered SQL files under `migrations/` applied by a small runner.
- Python 3 with full type annotations.

## Mandatory practices

1. Enable `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, and `PRAGMA synchronous=NORMAL` on every connection.
2. Use one connection per thread with a `threading.local` holder, or a single connection guarded by a lock. Never share a connection across threads.
3. Store timestamps as UTC ISO-8601 strings or integer epoch milliseconds. Pick one and document it in the ERD.
4. Every table has an integer primary key `id` unless a natural key is proven stable.
5. Foreign keys always declare `ON DELETE` behavior. Deleting a conversation cascades to messages and summaries.
6. FTS5 tables are external-content tables backed by the real message and memory tables. A trigger keeps them in sync.
7. Migrations are append-only. Never edit an applied migration. Add a new numbered file instead.
8. The migration runner records applied versions in a `schema_migrations` table and refuses to run out of order.
9. All reads use parameterized queries. Never build SQL by string concatenation.
10. Long-running queries in the UI path must be `EXPLAIN QUERY PLAN` reviewed before merge.
11. Conversation growth is bounded by a retention policy documented in the ERD. Provide a `prune` function, not an unbounded table.

## Standards

- Schema lives in `migrations/0001_init.sql` and later numbered files.
- Repository classes live under `src/mini_ai_panel/infrastructure/db/`.
- Repositories return typed dataclasses, never raw `sqlite3.Row` objects outside the db package.
- Every repository method has a unit test with an in-memory or temp-file database.
- `pytest` covers migrations up and down where reversals exist.

## Prohibited practices

- Never use an ORM in the MVP. Hand-written SQL keeps the schema visible.
- Never store API keys, tokens, or provider credentials in any table.
- Never store full raw HTTP payloads from providers.
- Never run migrations automatically on every startup without a version check.
- Never delete rows in a migration file that is already applied in any environment.
- Never query the database from the GTK main thread without an async wrapper.

## Completion criteria

- Fresh database initializes from `0001_init.sql` alone.
- Migration runner applies N files in order and is idempotent.
- FTS5 search returns ranked message hits within 50 ms for 10k messages.
- Cascade deletes leave no orphan rows, verified by a test.
- `pytest` covers every repository method and every migration.
- `ruff` and `mypy` pass on all db modules.
