# Implementation Plan: GNOME Shell AI Panel Extension

## Overview
Build a GNOME Shell AI panel extension (ESM JS-only, <200 lines, session-modes ["user"]) paired with a Python GTK4/Libadwaita assistant window + shared desktop entry. TDD with 80%+ test coverage.

---

## Milestones

### M0 — Repo Scaffold
- Create `pyproject.toml` with project config, test dependencies (pytest, pytest-asyncio, httpx, custom markers).
- Create `tests/` directory with initial test file skeleton (`test_scaffold.py`).
- Configure linting/formatting (Biome/Prettier for JS, ruff/black for Python).
- Add `.gitignore` entries for node_modules, __pycache__, .cache.
- Verify `git status` is clean (only `README.md` tracked, `.agents/` untracked).

### M1 — GNOME Shell Extension Scaffold
- Generate extension UUID (`uuidgen`).
- Create `~/.local/share/gnome-shell/extensions/<uuid>/` directory.
- Write `metadata.json` with:
  - `name`, `uuid`, `version`, `description`
  - `shell-version` `["45"]`
  - `localability` `["gjs"]`
  - `panels` `[]` (no panels for button-only extension)
  - `session-modes` `["user"]`
- Write `extension.js` (ESM, <200 lines) skeleton:
  - Import `St`, `Main`, `Gi`, `Glib`, `Gio`
  - Define `ExtAppAssistant` object with `enable/disable`
  - Create panel button (`St.Bin`, icon, tooltip)
  - Left-click: launch/focus assistant via Unix socket or lock file (`$XDG_RUNTIME_DIR/assistant.sock` or `lock`)
  - Right-click menu: `New Conversation` / `Quit Assistant`
  - Running-assistant detection: check for Unix socket existence or lock file
  - Log via `console.error` only, never write files
- Write `package.json` with `"scripts": {"test": "echo \"Error: no test specified\""}`.
- Create `tests/extension-test.js` (Jest/Vitest skeleton, placeholder tests for button creation, menu actions).

### M2 — Python GTK4/Libadwaita Assistant Window
- Create `pyproject.toml` test dependencies: `pytest`, `pytest-asyncio`, `gtk4`, `libadwaita`, `httpx`.
- Write `assistant_window.py`:
  - `GObject.Object` view-model with `is_busy`, `streaming_text`, `error_text`
  - `Gtk.Application` subclass with `activate` method
  - Thin signal handlers → one service method + one view-model property
  - HTTPX on asyncio loop bridged via `GLib.idle_add`
  - Disable send button + spinner while in flight
  - Stream tokens into single `Gtk.TextView` buffer
  - `Ctrl+Enter` send, `Escape` cancel, `Ctrl+N` clear
  - Default window 420×640
  - Announce streaming to accessibility (accessible name/role)
  - CSS loaded once from one stylesheet (`assets/style.css`)
  - Close = hide, not terminate (Quit menu only)
- Write `tests/test_assistant_window.py` (pytest with gtk4 test event loop, skeleton tests for view-model, window creation, shortcuts).

### M3 — Shared Desktop Entry
- Write `assistant.desktop`:
  - `Type` `Application`
  - `Name` `AI Assistant`
  - `Exec` `python3 -m assistant_window` (or appropriate entry point)
  - `NoDisplay` `false`
  - `Keywords` `assistant;ai;gnome`
  - `X-GNOME-Autostart` `true`
  - `X-GNOME-Autostart-Phase` `login`
  - Place in `~/.local/share/applications/`
- Ensure extension’s running-assistant detection reads from same Unix socket / lock file that this desktop entry triggers.

### M4 — Cross-Component Contract
- Define contract between extension and Python process:
  - Unix socket protocol (JSON lines):
    - `{"type": "send", "text": "..."}` → assistant sends to LLM
    - `{"type": "response", "tokens": ["..."]}` → stream tokens into TextView
    - `{"type": "error", "message": "..."}` → show error_text
  - Session modes: extension only `["user"]`; Python process respects single-instance (lock file at `$XDG_RUNTIME_DIR/assistant.lock`).
  - Start-up sequence:
    1. Extension starts, creates lock file, tries to connect to existing socket; if exists, focus window; else spawn Python `Gtk.Application` (unique name via `.desktop`).
    2. Python window receives first token, sets accessible name.
  - Shutdown: extension removes lock file, sends `quit` message, Python hides window.

### M5 — Testing & Coverage
- Write TDD tests per milestone:
  - M0: `test_pyproject`, `test_gitignore`
  - M1: `test_extension_creation`, `test_button_click`, `test_menu_actions`, `test_running_detection`
  - M2: `test_view_model`, `test_shortcuts`, `test_css`, `test_accessibility`
  - M3: `test_desktop_entry`, `test_single_instance`
  - M4: `test_contract_protocol`, `test_startup_sequence`, `test_shutdown`
- Achieve 80%+ coverage across all test files (run `pytest --cov`).
- Add `__main__.py` for `python3 -m assistant_window` entry point.

---

## Cross-Component Contract
| Direction | Message | Format |
|-----------|---------|--------|
| Extension → Python | `send` | JSON line via Unix socket: `{"type":"send","text":"..."}` |
| Python → Extension | `response` | JSON line: `{"type":"response","tokens":["..."]}` |
| Either → Either | `error` | JSON line: `{"type":"error","message":"..."}` |
| Either → Either | `quit` | JSON line: `{"type":"quit"}` |

Session management:
- Lock file at `$XDG_RUNTIME_DIR/assistant.lock` (extension creates on enable, removes on disable).
- Python `Gtk.Application` unique name: `org.gnome.aiassistant`.
- First connection from extension either spawns new Python process or focuses existing window.

---

## Risks & Open Questions (defaults)
- **HTTP endpoint**: OpenAI-compatible HTTP endpoint, configurable via env `AI_BASE_URL` (default `https://api.openai.com/v1`).
- **API key**: Configurable via env `AI_API_KEY`; never hardcoded; read from environment at runtime.
- **Single-instance design**: Lock file + Unix socket; fallback if lock file stale.
- **Panel button**: Exactly one button (icon + tooltip); no sub-panels.
- **Extension lines**: <200 lines total (excluding metadata, tests, assets).
- **AI logic**: Extension contains no AI/network/DB logic; all AI calls from Python process only.

---

## Test Coverage Strategy
- Use `pytest` with `--cov` on all test files.
- Target: each milestone file at least 80% statements/lines coverage.
- Coverage report generated in `coverage/` directory.
- Fail CI if coverage < 80%.

---

## Next Immediate Steps
1. Write `pyproject.toml` (project config, test deps).
2. Create `tests/` directory and initial test file skeletons.
3. Configure format-code and lint-check tools for JS and Python.
4. Write M0 test (`test_scaffold.py`) and verify it passes (initially fails, then scaffold).
5. Proceed to M1 extension scaffolding per `gnome-extension-engineering/SKILL.md`.
