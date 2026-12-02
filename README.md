<p align="center">
  <img src="docs/assets/coffee-banner.svg" alt="Coffee AI Animated Banner" width="100%"/>
</p>

<p align="center">
  <a href="https://github.com/A-Zquare/Coffee_Cup_Ai/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/A-Zquare/Coffee_Cup_Ai/ci.yml?style=for-the-badge&label=CI" alt="CI"/></a>
  <a href="https://github.com/A-Zquare/Coffee_Cup_Ai/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/A-Zquare/Coffee_Cup_Ai/release.yml?style=for-the-badge&label=Release%20Builds" alt="Release"/></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"/>
  <img src="https://img.shields.io/badge/GTK4-Libadwaita-4A86CF?style=for-the-badge&logo=gnome&logoColor=white" alt="GTK4"/>
  <img src="https://img.shields.io/badge/Windows-PySide6-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="MIT License"/>
</p>

**Coffee AI** is an open-source, memory-optimized desktop AI popup for **Linux** (`.deb` / `.flatpak` with GNOME 42–47 top-panel integration + non-GNOME tray support) and **Windows** (`CoffeeAI.exe`). Bring your own API key and chat directly from your system panel without opening browser tabs.

---

## Screenshots

| Top-Right Control-Center-Style Popup | Clean Chat History & Summary |
|---|---|
| <img src="docs/assets/coffee-popup-preview.jpg" alt="Coffee AI Popup" width="420"/> | <img src="docs/assets/coffee-history-preview.png" alt="Coffee AI History" width="320"/> |

---

## Install (No Repo Clone Required)

Download the ready-to-install file for your OS directly from [**Releases (`v0.1.0`)**](https://github.com/A-Zquare/Coffee_Cup_Ai/releases/tag/v0.1.0) (all releases: [github.com/A-Zquare/Coffee_Cup_Ai/releases](https://github.com/A-Zquare/Coffee_Cup_Ai/releases)):

### Ubuntu / Debian (`.deb`)
```bash
sudo apt install ./coffee-ai-panel_0.1.0_all.deb
```
- **GNOME Shell 42–47:** Automatically installs the top-panel extension and binds **`Ctrl+Alt+C`**. Log out and back in once on Wayland to activate the panel icon.
- **KDE / XFCE / Cinnamon:** Automatically enables the system-tray Coffee icon and `coffe-cup-ai --toggle`.

### Universal Linux (`.flatpak`)
```bash
flatpak install ./coffee-ai-panel.flatpak
```

### Windows (`CoffeeAI.exe`)
Download **`CoffeeAI.exe`** from GitHub Releases and double-click to launch Coffee in your Windows system tray.

---

## Features

- **Animated Coffee Pet & Pouring Loader:** 24 FPS Cairo companion (`CoffeePetWidget` + `CoffeePourLoader`) with 0% CPU when hidden.
- **Bring Your Own API Key (Encrypted Local Vault):** Inline first-run setup for **Groq**, **NVIDIA NIM**, **Google Gemini**, and **OpenAI** — no OS keyring password prompts.
- **Structured Markdown Output:** Renders tables (`Gtk.Grid`), code blocks, headings, and lists cleanly with 1-click Copy.
- **Memory-Optimized Core:** Bounded `httpx.AsyncClient` connection pool, SQLite WAL with `cache_size=-2000` + `PRAGMA shrink_memory`, `malloc_trim(0)` on hide, and capped visible message widgets.
- **3-Tier Memory & FTS5 Search:** Working memory, conversation summaries, and SQLite FTS5 full-text search across **Recent** (last 6), **Chats** (all history), and **Search**.

---

## Clean Architecture

Coffee AI separates pure domain logic from infrastructure and OS-specific UI shells so Linux (GTK4) and Windows (PySide6) share the exact same core:

```mermaid
flowchart TB
    UI_LINUX["GTK4 / Libadwaita UI + GNOME Extension<br/>(window.py, coffee_pet.py, extension/)"]
    UI_WIN["Windows PySide6 Tray UI<br/>(windows_app.py)"]
    APP["Application Layer<br/>(ChatService, ConversationService, SearchService, MemoryService, OptimisticStateCoordinator)"]
    PORTS["Application Ports (Protocols)<br/>(AIProviderProtocol, RepoProtocols, SecretStoreProtocol)"]
    DOMAIN["Pure Domain Layer<br/>(Conversation, Message, LongTermMemory, TokenBudget, PROVIDER_CATALOG)"]
    INFRA["Infrastructure Layer<br/>(SQLite WAL + FTS5, HTTPX Providers, Encrypted Secrets, Unix IPC)"]

    UI_LINUX --> APP
    UI_WIN --> APP
    APP --> PORTS
    APP --> DOMAIN
    INFRA -. implements .-> PORTS
    INFRA --> DOMAIN
```

### Repository Structure

```text
src/coffee_ai_panel/
├── domain/           # Pure dataclasses, enums, TokenBudget, PROVIDER_CATALOG, exceptions
├── application/      # Use-case services, 3-tier MemoryService, OptimisticStateCoordinator, ports
├── infrastructure/
│   ├── db/           # SQLite WAL connection manager, migrations, FTS5 repositories
│   ├── providers/    # Pooled HTTPX SSE adapters (Groq, NVIDIA NIM, Gemini, OpenAI)
│   ├── secrets/      # 0600 Fernet encrypted local vault + log redaction
│   └── ipc/          # Async Unix domain socket server/client (--toggle, hide, quit)
└── ui/
    ├── window.py     # GTK4/Libadwaita popup, Markdown table/code renderer, rename/delete
    ├── coffee_pet.py # Cairo CoffeePetWidget & CoffeePourLoader animations
    ├── tray.py       # DBus StatusNotifierItem fallback for non-GNOME Linux desktops
    └── windows_app.py# Windows PySide6 system-tray popup
extension/            # GNOME Shell 42–44 (legacy) & 45–47 (ESM) top-panel extensions
scripts/build-deb.sh  # Standalone .deb package builder
```

---

## Support & Contribute

If **Coffee AI** saves you time, please consider supporting the project:

- **Star this repository** on GitHub to help others find it!
- **Contribute code, bug reports, or UI ideas** — see [CONTRIBUTING.md](CONTRIBUTING.md).
- **Share** it with friends on Ubuntu, Fedora, Arch, or Windows!
