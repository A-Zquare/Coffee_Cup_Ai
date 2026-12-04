<p align="center">
  <img src="docs/assets/coffee-banner.svg" alt="Coffee AI Animated Banner" width="100%"/>
</p>

<p align="center">
  <a href="https://github.com/A-Zquare/Coffee_Cup_Ai/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/A-Zquare/Coffee_Cup_Ai/ci.yml?style=for-the-badge&label=CI" alt="CI"/></a>
  <a href="https://github.com/A-Zquare/Coffee_Cup_Ai/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/A-Zquare/Coffee_Cup_Ai/release.yml?style=for-the-badge&label=Release%20Builds" alt="Release"/></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"/>
  <img src="https://img.shields.io/badge/GTK4-Libadwaita-4A86CF?style=for-the-badge&logo=gnome&logoColor=white" alt="GTK4"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="MIT License"/>
  <a href="DONATE.md"><img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-UPI-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black" alt="Buy Me a Coffee"/></a>
</p>

**Coffee AI** is an open-source, memory-optimized desktop AI panel for **Linux** (`.deb` / `.flatpak` with GNOME 42–47 top-panel integration + non-GNOME tray support). Bring your own free API key and get answers in seconds directly from your top panel.

---

## ⚡ Why Coffee AI?

When you're deep in coding or studying and hit a quick question, opening a browser tab for ChatGPT or another web AI breaks your flow — by the time the tab loads and you switch windows, you've already lost your train of thought.

**Coffee AI** fixes that: press **`Ctrl+Alt+C`** (or click the Coffee icon in your top panel) to get an instant answer in seconds using **fast, free-tier models** (Groq, Google Gemini, NVIDIA NIM) with **built-in long-term memory** — right above your code, then press **`Esc`** and keep building.

---

## 📸 Screenshots

| Home Panel UI | Provider & API Key Settings |
|---|---|
| <img src="docs/assets/coffee-popup-preview.png" alt="Coffee AI Panel" width="380"/> | <img src="docs/assets/coffee-settings-preview.png" alt="Coffee AI Settings" width="380"/> |

---

## 📦 Install (No Repo Clone Required)

Download the ready-to-install file for your Linux distro directly from [**Releases (`v0.1.1`)**](https://github.com/A-Zquare/Coffee_Cup_Ai/releases/tag/v0.1.1) (all releases: [github.com/A-Zquare/Coffee_Cup_Ai/releases](https://github.com/A-Zquare/Coffee_Cup_Ai/releases)):

### Ubuntu / Debian (`.deb`)
```bash
# Install
sudo apt install ./coffee-ai-panel_0.1.1_all.deb

# Reinstall / update the same version
sudo apt install --reinstall ./coffee-ai-panel_0.1.1_all.deb

# Uninstall (automatically stops the app, removes the shortcut, and disables the panel extension)
sudo apt remove coffee-ai-panel

# Uninstall + remove system config
sudo apt purge coffee-ai-panel
```
- **GNOME Shell 42–47:** Automatically installs the top-panel extension and binds **`Ctrl+Alt+C`**. Log out and back in once on Wayland to activate the panel icon.
- **KDE / XFCE / Cinnamon:** Automatically enables the system-tray Coffee icon and `coffe-cup-ai --toggle`.
- **Restart background service after updating:** `pkill -f coffe-cup-ai`

### Universal Linux (`.flatpak`)
```bash
# First time only (if Flathub isn't added yet)
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo

# Install
flatpak install ./coffee-ai-panel.flatpak

# Uninstall
flatpak uninstall io.github.coffe-cup-ai
```

---

## ✨ What Coffee AI Can Do

- ☕ **Always One Shortcut Away:** Press **`Ctrl+Alt+C`** (or click the Coffee cup in your top bar) to open a calm, Control-Center-style panel right over your work — and press **`Esc`** when you're done. Zero CPU when hidden.
- 🔑 **Bring Your Own Free API Key:** Works out of the box with **Groq (Free Tier)**, **Google Gemini**, **NVIDIA NIM**, and **OpenAI**. Your key is encrypted locally on your device — no annoying OS keyring password popups.
- 🧠 **Remembers You Across Chats (Like ChatGPT):** Naturally remembers your name, tech stack, and study/project context without rigid keywords, and keeps an editable **"About You"** summary in **Settings → Profile** so every new chat already knows your context.
- ✅ **Todos, Reminders & AI Rewrite:** Ask Coffee in plain English (*"Remind me tomorrow at 5 PM to finish my lab work"*) and it schedules a desktop notification automatically — or manage tasks in the **Todos** tab and click **AI Rewrite** to turn messy notes into clear steps.
- 🧩 **Built-In MCP Tools (File Manager & Web Search):**
  - **File Manager MCP:** Ask *"Check the files on my Desktop"* or *"List files in my folder"* to inspect your approved directory safely.
  - **Network Search MCP:** Ask about latest news, docs, or current events and Coffee fetches live web snippets for you (toggle either tool anytime in **Settings → MCP**).
- 🛡️ **Privacy & Secret Protection:** Automatically masks accidentally pasted API keys, tokens, or private keys before anything leaves your machine, plus a **Private Chat Mode** toggle in **Settings → Privacy**.
- 💬 **Clean Reading & Smart Input:** Shows a cozy coffee-pouring animation until the full formatted answer (code blocks, tables, headings, 1-click Copy) is ready. The input bar stays a sleek single line for quick questions and automatically expands into a scrollable box when you paste long code.
- 🔍 **Fast History & Search:** Browse **Recent**, **Chats**, and instant **Search** across past messages and memories powered by SQLite WAL + FTS5.

---

## 🧱 Clean Architecture

Coffee AI separates pure domain logic from infrastructure and the GTK4/Libadwaita UI shell:

```mermaid
flowchart TB
    UI_LINUX["GTK4 / Libadwaita UI + GNOME Extension<br/>(window.py, coffee_pet.py, extension/)"]
    APP["Application Layer<br/>(ChatService, ConversationService, SearchService, MemoryService, OptimisticStateCoordinator)"]
    PORTS["Application Ports (Protocols)<br/>(AIProviderProtocol, RepoProtocols, SecretStoreProtocol)"]
    DOMAIN["Pure Domain Layer<br/>(Conversation, Message, LongTermMemory, TokenBudget, PROVIDER_CATALOG)"]
    INFRA["Infrastructure Layer<br/>(SQLite WAL + FTS5, HTTPX Providers, Encrypted Secrets, Unix IPC)"]

    UI_LINUX --> APP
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
│   ├── db/           # SQLite WAL connection manager, migrations, FTS5, Todo & Profile repos
│   ├── mcp/          # Scoped MCP integration registry (File Manager, Network Search)
│   ├── providers/    # Pooled HTTPX SSE adapters (Groq, NVIDIA NIM, Gemini, OpenAI)
│   ├── secrets/      # 0600 Fernet encrypted local vault + log redaction
│   └── ipc/          # Async Unix domain socket server/client (--toggle, hide, quit)
└── ui/
    ├── window.py     # Main GTK4/Libadwaita AI panel shell & tab stack
    ├── widgets/      # Structured Markdown-to-GTK4 renderer (markdown_view.py)
    ├── dialogs/      # Tabbed Settings & Buy Me a Coffee dialogs
    ├── panels/       # Todo & Reminder panel with AI rewrite (todo_panel.py)
    ├── coffee_pet.py # Cairo CoffeePetWidget & CoffeePourLoader animations
    └── tray.py       # DBus StatusNotifierItem fallback for non-GNOME Linux desktops
extension/            # GNOME Shell 42–44 (legacy) & 45–47 (ESM) top-panel extensions
scripts/build-deb.sh  # Standalone .deb package builder
```

---

## ☕ Support & Community

If **Coffee AI** helps you stay focused while coding or studying, here are a few gentle ways you can support its ongoing development:

- ⭐ **Star this repository** on GitHub so other developers and students can discover it.
- 🤝 **Share ideas or PRs anytime** — whether it's GNOME Shell/Wayland polish, a new AI provider, packaging, translations, or bug reports, every small improvement is warmly appreciated ([CONTRIBUTING.md](CONTRIBUTING.md)).
- 📣 **Share it** with friends on Ubuntu, Fedora, or Arch!

### 💛 Buy Me a Coffee

Coffee AI is built and maintained in spare time as a free, open-source tool. If it saves you time every day, buying me a coffee gently helps support continued updates and maintenance — see [DONATE.md](DONATE.md) ☕.
