# How to Install, Run, and Start Mini AI in Panel (Ubuntu & Linux)

This guide covers full installation, starting, configuring free API keys, activating the top-bar icon next to Accessibility, and running tests on Ubuntu, Debian, Fedora, and Arch Linux.

---

## 1. One-Command Full Install (Ubuntu / Fedora / Arch)

```bash
./scripts/install.sh --start
```

What `./scripts/install.sh` does:
1. Installs OS dependencies (`python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gnome-keyring`, `libsecret`, `eslint`, etc.) using `apt-get`, `dnf`, or `pacman`.
2. Creates `.venv` with `--system-site-packages` and installs `mini-ai-panel` + dev dependencies.
3. Links `~/.local/bin/mini-ai-panel` and installs:
   - GNOME Shell extension → `~/.local/share/gnome-shell/extensions/mini-ai-panel@io.github.mini-ai-panel/`
   - Desktop app launcher → `~/.local/share/applications/io.github.mini-ai-panel.desktop`
   - Login pre-warm autostart (`--hidden`) → `~/.config/autostart/io.github.mini-ai-panel.desktop`
   - App icon → `~/.local/share/icons/hicolor/scalable/apps/io.github.mini-ai-panel.svg`
4. Enables user extensions and activates `mini-ai-panel@io.github.mini-ai-panel`.
5. With `--start`, starts the background IPC service (`--hidden`) so clicking the top-bar icon opens instantly with zero lag.

*(If system packages are already installed, run `make install` or `./scripts/install.sh --skip-deps`.)*

---

## 2. Activate the Top-Navbar Icon (Next to Accessibility)

GNOME Shell scans newly added user extensions when the shell restarts:

- **Ubuntu / Linux on X11**: press `Alt+F2`, type `r`, and press `Enter`.
- **Ubuntu / Linux on Wayland**: log out and log back in once.

Verify the extension is active:

```bash
gnome-extensions info mini-ai-panel@io.github.mini-ai-panel
```

You will see the chat icon in the **top-right system bar next to Accessibility / Quick Settings**:
- **Left-click**: opens / focuses / hides the assistant panel immediately.
- **Right-click**: `Open Assistant`, `New Conversation`, `Quit Assistant`.

---

## 3. How to Start & Run the App

### From the Top Navbar or App Launcher
- Click the chat icon in the top-right system bar, or open **Mini AI Assistant** from the Ubuntu App Grid (`Super`).

### From the Terminal

```bash
# Open the panel window immediately
mini-ai-panel
# or
make run

# Start pre-warmed in background (no window until top-bar icon is clicked)
mini-ai-panel --hidden
# or
make run-hidden
```

### Keyboard Shortcuts Inside the Panel
- `Ctrl+Enter` — Send prompt
- `Ctrl+N` — Start a clean new conversation draft
- `Ctrl+K` — Open Search (`FTS5` across messages, titles, and memories)
- `Ctrl+,` — Open Provider & Memory Settings
- `Escape` — Cancel active stream or close dropdown

---

## 4. Choose Local Keyless AI (Ollama) or Free Cloud API Keys

- **No API Key Needed (Local AI)**: Select **Ollama (Local — No API Key)** in Settings (`Ctrl+,`) if you have `ollama` installed (e.g. `qwen2.5:1.5b`, `llama3.2:1b`, `gemma3:4b`). When Ollama is running on `127.0.0.1:11434` and no cloud keys are stored, Mini AI automatically defaults to local Ollama.
- **Cloud Providers (GNOME Keyring Only)**: Groq, NVIDIA NIM, and Google Gemini are cloud-hosted APIs and require a free personal API key. Keys are stored **strictly in GNOME Keyring (`secretstorage`, collection `mini-ai-panel`)** and are **never** written to `.env`, JSON files, SQLite, or local disk.

1. Click the **Settings** (gear) icon (or press `Ctrl+,`).
2. Pick a provider and efficient model:
   - **Groq**: `llama-3.1-8b-instant`, `llama-3.3-70b-versatile`, `openai/gpt-oss-20b`, `meta-llama/llama-4-scout-17b-16e-instruct`, `qwen/qwen3-32b`
     - Free key: `https://console.groq.com/keys`
   - **NVIDIA NIM**: `google/gemma-3-4b-it`, `google/gemma-3-12b-it`, `nvidia/nemotron-3.5-bolt-e4b`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `minimaxai/minimax-m3.1-flash`
     - Free key: `https://build.nvidia.com/`
   - **Google Gemini**: `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.5-pro`
     - Free key: `https://aistudio.google.com/apikey`
3. Paste your key and click **Save Provider & Model** (use **Clear Key** to remove it from GNOME Keyring at any time).

---

## 5. Run Tests, Linters & Live API Endpoint Checks

```bash
# Full verification (ruff lint + format + eslint + mypy --strict + pytest >=80% coverage)
make check
# or
./scripts/verify.sh

# Live HTTPS endpoint & model catalog check (Groq, NVIDIA NIM, Gemini)
make live-check
```

---

## 6. Uninstall

```bash
./scripts/uninstall.sh
```
