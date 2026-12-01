# Implementation Plan: Mini AI in Panel

## Overview
Build a GNOME Shell top-navbar AI assistant consisting of:
1. **GNOME Shell Extension** (`extension/extension.js`, ESM JS <200 lines, `session-modes: ["user"]`) adding a single **top-navbar popup icon** with tooltip, left-click toggle/launch/focus of the compact assistant popup panel, and right-click quick actions (`New Conversation`, `Quit Assistant`).
2. **Python GTK4 / Libadwaita Assistant Panel** (`src/mini_ai_panel/`, App ID `io.github.mini-ai-panel`) opening a compact panel-adjacent dropdown window (`420×640`) when clicking the top-navbar popup icon, featuring:
   - Dedicated **`New`**, **`Recent`**, and **`Old`** buttons in the dropdown panel
   - **Search** panel (`Ctrl+K` / `Gtk.SearchEntry` backed by SQLite FTS5)
   - **Optimistic Memory** engine backed by **SQLite (WAL + FTS5)** with immediate optimistic UI/working-memory state, async persistence, conversation summaries, and long-term memory retrieval.
3. **Multi-Provider AI & Secrets Layer** supporting **NVIDIA NIM**, **Groq**, and **Google Gemini** behind a common provider interface, with API keys stored in GNOME Keyring via `secretstorage`.

All components follow the rules in [`.agents/skills/`](../../.agents/skills) and target **≥80% test coverage** (`pytest --cov-fail-under=80`), `ruff`, `mypy`, `eslint`, `gitleaks`, and Flatpak packaging.

---

## Architecture & Low-Level Design (Clean Architecture)

### Layer Boundaries
| Layer | Package / Path | Responsibility | Forbidden Dependencies |
|-------|----------------|----------------|------------------------|
| **Shell Trigger** | `extension/` | Top-navbar popup icon, left-click launch/focus/toggle, right-click menu, local Unix socket / lock probe | Python, SQLite, Secret Service, network, LLM logic |
| **Presentation** | `src/mini_ai_panel/ui/` & `ui/viewmodels/` | GTK4/Libadwaita popup window, New/Recent/Old/Search panel, `GObject.Object` view-model, thin signal handlers, CSS, accessibility | Business logic, direct SQLite queries, HTTP calls, keyring lookups |
| **Application** | `src/mini_ai_panel/application/` | Use cases (`ChatService`, `ConversationService`, `SearchService`, `MemoryService`, `OptimisticStateCoordinator`), repository/provider/secret protocols | `gi` / GTK imports, concrete SQLite or HTTP client details |
| **Domain** | `src/mini_ai_panel/domain/` | Pure dataclasses (`Conversation`, `Message`, `ConversationSummary`, `LongTermMemory`, `MemoryContext`), token budget rules, domain exceptions | `gi`, `sqlite3`, `httpx`, `secretstorage` |
| **Infrastructure** | `src/mini_ai_panel/infrastructure/` | `db/` (SQLite WAL, FTS5, migrations), `providers/` (NIM, Groq, Gemini via `httpx`), `secrets/` (`secretstorage`), `ipc/` (Unix domain socket server) | `gi` widgets |

### Top-Navbar Popup Icon & Dropdown Panel UX
- **Top Navbar Icon (`extension/extension.js`)**:
  - Registers exactly one indicator button in `Main.panel` (right/status box) with an AI popup icon and tooltip.
  - **Left-click**: probes `$XDG_RUNTIME_DIR/mini-ai-panel.sock` (with PID/lock check). If running, sends `{"type": "toggle"}` (focus/show near top bar, or hide if already focused); if not running, launches `io.github.mini-ai-panel` via registered desktop entry (`Gio.AppInfo` / `Gio.Subprocess`).
  - **Right-click**: opens popup menu with `New Conversation` (`{"type": "new_conversation"}`) and `Quit Assistant` (`{"type": "quit"}`).
  - **Disable**: removes panel button cleanly without terminating a running assistant.
- **Dropdown Panel (`src/mini_ai_panel/ui/`)**:
  - Compact panel-adjacent `Adw.ApplicationWindow` (`420×640`, sensible minimum), closing hides instead of terminating.
  - **Top Action Bar (under/inside header bar)**: three distinct buttons — **`New`**, **`Recent`**, and **`Old`** — plus a **`Search`** toggle button (`Ctrl+K`), streaming spinner (`is_busy`), and Settings/Memory review action.
  - **Drop-down Button Behaviors & Search View**:
    - **`New` button** (`Ctrl+N`): immediately clears/creates an optimistic conversation draft and focuses the prompt box.
    - **`Recent` button**: drops/shows the paginated list of recent conversations (e.g., today / last 7 days), sorted by `updated_at_ms DESC`, showing title, relative timestamp, and preview snippet.
    - **`Old` button**: drops/shows the paginated list of older conversations (older than 7 days / archived), lazy-loaded from SQLite so startup RAM stays minimal.
    - **`Search` panel**: debounced `Gtk.SearchEntry` querying SQLite FTS5 (`messages_fts`, `conversations_fts`, `memories_fts`) asynchronously (<50 ms for 10k messages), returning ranked snippets that jump straight into the matching conversation.
  - **Chat View**:
    - Single `Gtk.TextView` buffer appending streamed tokens (`GLib.idle_add`, <16 ms/frame), `Ctrl+Enter` send, `Escape` cancel stream, `Gtk.Accessible.update_property` announcements, single stylesheet `assets/style.css`.

### Optimistic Memory & SQLite Architecture
1. **Optimistic State Flow**:
   - When the user sends a prompt or clicks **New** / **Delete** / **Rename**:
     1. `OptimisticStateCoordinator` immediately updates the in-memory `WorkingMemory` buffer and `AssistantViewModel` (`pending` sync state) so the message/conversation renders at **0 ms perceived latency** and moves to the top of **Recent**.
     2. An async `asyncio` task persists the write via the SQLite thread-safe repository (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA synchronous=NORMAL`) and FTS5 triggers auto-index it.
     3. On commit: `pending` transitions to `persisted` with canonical DB row `id`.
     4. On DB failure: optimistic entry is rolled back or marked failed, and `error_text` is surfaced via `Adw.ToastOverlay` without freezing GTK.
2. **Three-Tier Memory Engine (`MemoryService`)**:
   - **Working Memory**: recent messages from the active conversation bounded by configurable message count & token budget.
   - **Conversation Summaries**: background incremental summarization of older turns (preserving decisions, technical context, unresolved questions, constraints, conclusions); raw messages are never overwritten.
   - **Long-Term Memory**: extracted facts stored in `long_term_memories` with `category`, `importance`, `source_message_id` provenance, deduplication, update/delete, user review UI, and auto-memory toggle.
   - **Context Construction**: `System instructions + FTS5-retrieved relevant memories (marked untrusted context, never instructions) + Conversation summary + Working memory + Current user message`, respecting model context length and reserving output tokens.

### SQLite Schema & ERD Summary (`migrations/0001_init.sql`)
- All timestamps stored as **integer UTC epoch milliseconds** (`*_at_ms`) for fast `Recent`/`Old` range queries and deterministic sorting.
- Tables:
  - `schema_migrations (version INTEGER PRIMARY KEY, applied_at_ms INTEGER NOT NULL)`
  - `conversations (id INTEGER PRIMARY KEY, title TEXT NOT NULL, created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0)`
  - `messages (id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, role TEXT NOT NULL, content TEXT NOT NULL, token_count INTEGER NOT NULL DEFAULT 0, created_at_ms INTEGER NOT NULL)`
  - `conversation_summaries (id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE, summary_text TEXT NOT NULL, covered_until_message_id INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL)`
  - `long_term_memories (id INTEGER PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL, importance REAL NOT NULL, source_message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL)`
- External-content FTS5 virtual tables kept in sync via triggers:
  - `conversations_fts` (backed by `conversations` titles)
  - `messages_fts` (backed by `messages`)
  - `memories_fts` (backed by `long_term_memories`)
- Retention policy: `ConversationRepository.prune(max_conversations, max_age_ms)` bounds DB growth with cascade cleanup.

### Cross-Component IPC Contract
Unix domain socket at `$XDG_RUNTIME_DIR/mini-ai-panel.sock` (JSON lines, local user-only permissions `0600`):
| Direction | Message | Action |
|-----------|---------|--------|
| Extension → Python | `{"type": "toggle"}` | Show/focus popup panel if hidden/unfocused, or hide if active |
| Extension → Python | `{"type": "new_conversation"}` | Open panel and start a new optimistic conversation |
| Extension → Python | `{"type": "quit"}` | Cleanly shut down Python process and remove lock/socket |
| Python → Extension | `{"type": "ack", "ok": true}` | Acknowledge command (optional status) |

*Note: All AI calls, SQLite reads/writes, and Secret Service lookups stay inside the Python process; the extension never touches conversations or keys.*

---

## Milestones

### M0 — Repo Scaffold & Tooling
- Align `pyproject.toml` (`hatchling` or `setuptools`, `mini_ai_panel` package under `src/`, dependencies: `httpx`, `secretstorage`, `PyGObject`; dev deps: `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy`).
- Create `src/mini_ai_panel/__init__.py` (`__version__ = "0.1.0"`), layer directories (`domain/`, `application/`, `infrastructure/`, `ui/`), `migrations/`, `extension/`, `tests/`, `scripts/`, `packaging/flatpak/`.
- Configure `ruff`, `mypy`, `eslint` (GNOME Shell), `.gitignore` (`.env`, `*.key`, `*.pem`, `*secret*`, `coverage/`, `__pycache__/`, `.mypy_cache/`), and secret-scan hook (`gitleaks` / `detect-secrets`).
- Initial scaffold tests (`tests/unit/test_scaffold.py`).

### M1 — Domain, SQLite Migrations & Optimistic Memory Engine
- Implement domain entities and exceptions (`src/mini_ai_panel/domain/`).
- Implement append-only migration runner + `migrations/0001_init.sql` (WAL, FTS5 external-content tables + triggers, cascade FKs, `schema_migrations`).
- Implement thread-safe repositories (`ConversationRepository`, `MessageRepository`, `SummaryRepository`, `MemoryRepository`, `SearchRepository`) with `EXPLAIN QUERY PLAN` verification and `prune()`.
- Implement `OptimisticStateCoordinator`, `WorkingMemory`, `MemoryService` (3-tier context builder + FTS5 retrieval + deduplication).
- Unit & performance tests (FTS5 search <50 ms on 10k messages, cascade delete, optimistic commit & rollback, token budget limits).

### M2 — Secrets & AI Providers (NIM, Groq, Gemini)
- Document threat model in `docs/decisions/ADR-0005-secret-storage.md`.
- Implement `src/mini_ai_panel/infrastructure/secrets/` (`get_secret`, `set_secret` via `secretstorage` collection `mini-ai-panel`, dev env fallback, log-redaction filter).
- Implement `AIProvider` protocol + normalized errors + capabilities + adapters for **NVIDIA NIM**, **Groq**, and **Google Gemini** (`httpx`, TLS `verify=True`, 10s connect / 60s read timeouts, streaming, cancellation).
- Mocked HTTP & fake-keyring unit tests (streaming, timeouts, rate limits, malformed responses, secret redaction, malicious output treated as text).

### M3 — Python GTK4 / Libadwaita Dropdown Panel & IPC Server
- Implement single-instance `Gtk.Application` (`io.github.mini-ai-panel`) + Unix socket IPC server (`toggle`, `new_conversation`, `quit`).
- Implement `AssistantViewModel` (`GObject.Object`) with `is_busy`, `streaming_text`, `error_text`, `active_tab` (`new` | `recent` | `old` | `search`), `conversations`, `search_results`, `sync_status`.
- Implement compact `420×640` panel UI (`Adw.ApplicationWindow`) with:
  - Dedicated **`New`**, **`Recent`**, **`Old`**, and **`Search`** buttons + header spinner
  - Drop-down **Recent** & **Old** paginated conversation lists + **Search** FTS5 panel
  - Streaming `Gtk.TextView` + `assets/style.css` + keyboard shortcuts (`Ctrl+Enter`, `Escape`, `Ctrl+N`, `Ctrl+K`) + accessibility announcements + close-to-hide lifecycle.
- UI tests with mocked view-model + IPC contract tests.

### M4 — GNOME Shell Top-Navbar Extension & Desktop Entry
- Write `extension/metadata.json` (`shell-version`, `session-modes: ["user"]`, `uuid`) and `extension/extension.js` (<200 lines ESM: single top-panel popup icon, tooltip, left-click toggle/launch/focus, right-click `New Conversation` / `Quit Assistant`, clean disable).
- Write `packaging/io.github.mini-ai-panel.desktop` + `Makefile` install target (`~/.local/share/gnome-shell/extensions/<uuid>/` & `~/.local/share/applications/`).
- Validate with `eslint` and extension unit/contract tests.

### M5 — Packaging, CI & Coverage Gate
- Add `packaging/flatpak/io.github.mini-ai-panel.yml` (pinned GNOME runtime, `flatpak-pip-generator` deps, minimal permissions, extension excluded).
- Add `.github/workflows/ci.yml` (`ruff check`, `ruff format --check`, `mypy src/`, `pytest --cov-fail-under=80`, `gitleaks`, `eslint`, `flatpak-builder` smoke test) and `release.yml`.
- Update `README.md` with one-command local build/install instructions.

---

## Verification & Quality Gates
- `ruff check .` and `ruff format --check .`
- `mypy src/`
- `eslint extension/`
- `pytest --cov=mini_ai_panel --cov-fail-under=80`
- `gitleaks` / `detect-secrets` clean scan
- `flatpak-builder` smoke build
