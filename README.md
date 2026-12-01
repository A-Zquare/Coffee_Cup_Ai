# Mini AI in Panel

A GNOME Shell top-navbar AI assistant for Ubuntu & Linux pairing a lightweight ESM extension (`<200` lines) with a Python GTK4 / Libadwaita dropdown panel, optimistic 3-tier memory, SQLite WAL + FTS5 search, and GNOME Keyring secret storage.

> **Dedicated setup & run guide:** See [HOW_TO_RUN.md](HOW_TO_RUN.md) for step-by-step installation, startup commands, top-bar icon activation, and troubleshooting on Ubuntu, Debian, Fedora, and Arch Linux.

## Features

- **Top-Right System Panel Icon** (`extension/extension.js`): Single GNOME Shell top-panel indicator (`session-modes: ["user"]`) placed right beside Accessibility / Quick Settings. Left-click launches or toggles the chatbot immediately; right-click opens `Open Assistant`, `New Conversation`, and `Quit Assistant`.
- **Zero-Lag Background Ready Mode**: Installs an optional `--hidden` login autostart entry so the IPC listener and SQLite WAL pool stay warm while consuming minimal memory.
- **Dropdown Assistant Panel** (`420×640`):
  - Dedicated **`New`**, **`Recent`**, **`Old`**, and **`Search`** buttons.
  - Paginated **Recent** and **Old** conversation lists.
  - Async **Search** panel powered by SQLite FTS5 (`conversations_fts`, `messages_fts`, `memories_fts`).
- **In-Panel Settings (Free & Efficient Models)**:
  - Built-in **Provider & Memory** settings dialog (`Ctrl+,` or gear icon) with live-verified free-tier/efficient presets for **Groq**, **NVIDIA NIM**, and **Google Gemini**, plus custom model ID input.
  - **Keyring-Only Security**: API keys are stored strictly in GNOME Keyring (`secretstorage` collection `mini-ai-panel`) — never written to `.env`, JSON, SQLite, or local files.
- **Optimistic Memory + SQLite WAL**: Instant in-memory UI updates, working memory budget, background conversation summaries, and FTS5 long-term memory retrieval.

## Free-Tier & Keyless Local Providers

| Provider | API Key Requirement | Recommended Efficient Models |
|---|---|---|
| **Ollama (Local)** (`ollama`) | **None (runs offline locally)** | `qwen2.5:1.5b` *(default)*, `llama3.2:1b`, `llama3.2:3b`, `gemma3:4b`, `phi4-mini` |
| **Groq** (`groq`) | Free key at `https://console.groq.com/keys` | `llama-3.1-8b-instant` *(default)*, `llama-3.3-70b-versatile`, `openai/gpt-oss-20b`, `meta-llama/llama-4-scout-17b-16e-instruct`, `qwen/qwen3-32b` |
| **NVIDIA NIM** (`nvidia-nim`) | Free key at `https://build.nvidia.com/` | `google/gemma-3-4b-it` *(default)*, `google/gemma-3-12b-it`, `nvidia/nemotron-3.5-bolt-e4b`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `minimaxai/minimax-m3.1-flash` |
| **Google Gemini** (`gemini`) | Free key at `https://aistudio.google.com/apikey` | `gemini-2.5-flash` *(default)*, `gemini-2.5-flash-lite`, `gemini-2.5-pro` |

## Quick Start

```bash
./scripts/install.sh --start
```

Then verify checks and live endpoints:

```bash
make check
make live-check
```
