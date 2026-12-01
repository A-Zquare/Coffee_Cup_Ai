# Mini AI in Panel

![GitHub last commit](https://img.shields.io/github/last-commit/billa/REPOSE/Mini-Ai-in-panel?color=lightgrey "GitHub last commit")
![License](https://img.shields.io/badge/license-MIT-green "License: MIT")
![Python](https://img.shields.io/badge/python-3.12+-blue "Python 3.12+")

A lightweight, open-source GNOME Shell top-panel AI popup for Linux (GNOME 42–47). Click the top-right panel icon to open a compact Quick-Settings-style AI popup, paste your own API key directly inside the app, and chat in real time without opening a browser tab.

## Table of Contents

- [Highlights](#highlights)
- [Install](#install)
- [Supported Providers](#supported-providers)
- [Contributing](#contributing)
- [License](#license)

## Highlights

- **Quick-Settings-Style Top Panel Popup**: Anchors right below the top-right GNOME panel (`420×640`, borderless rounded dark card) on GNOME 42–47 (X11 & Wayland).
- **Bring Your Own API Key (In-App Setup)**: Paste your API key directly in the welcome card or Settings (`Ctrl+,`) for **Groq**, **NVIDIA NIM**, **Google Gemini**, or **OpenAI**. Keys are stored in **GNOME Keyring** (with automatic `0600` encrypted vault fallback if Keyring is unavailable).
- **Memory-Optimized Architecture**:
  - Pooled `httpx.AsyncClient` connections with bounded keep-alive (`max_connections=4`).
  - Bounded SQLite WAL page cache (`cache_size=-2000`, `journal_size_limit=4MB`) with FTS5 full-text search.
  - Capped visible chat bubble rendering (`60` latest messages) and automatic GC on hide.
- **Instant History & Search**: Dedicated **New**, **Recent**, **Old**, and **Search** tabs (`Ctrl+K`) plus automatic 3-tier long-term memory.

## Install

```bash
./scripts/install.sh --start
```

Then activate the top-bar icon:
- **X11**: press `Alt+F2`, type `r`, and press `Enter`.
- **Wayland**: log out and log back in once.

Or launch anytime from the App Grid (**Mini AI Assistant**) or terminal (`coffe-cup-ai`).

## Supported Providers

| Provider | API Key Source | Default Model |
|---|---|---|
| **Groq** | `console.groq.com/keys` | `llama-3.1-8b-instant` |
| **NVIDIA NIM** | `build.nvidia.com` | `google/gemma-3-4b-it` |
| **Google Gemini** | `aistudio.google.com/apikey` | `gemini-2.5-flash` |
| **OpenAI** | `platform.openai.com/api-keys` | `gpt-4o-mini` |

## Uninstall

```bash
./scripts/uninstall.sh
```
