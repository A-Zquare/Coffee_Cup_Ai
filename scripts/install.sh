#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

SKIP_DEPS=false
START_HIDDEN=false
for arg in "$@"; do
    case "$arg" in
        --skip-deps) SKIP_DEPS=true ;;
        --start) START_HIDDEN=true ;;
    esac
done

install_linux_deps() {
    if command -v apt-get >/dev/null 2>&1; then
        echo "[install] Detected apt (Ubuntu/Debian)"
        sudo apt-get update
        sudo apt-get install -y \
            python3-venv python3-gi python3-gi-cairo \
            gir1.2-gtk-4.0 gir1.2-adw-1 \
            gnome-shell-extension-prefs gnome-keyring libsecret-1-0 \
            desktop-file-utils gtk-update-icon-cache eslint
    elif command -v dnf >/dev/null 2>&1; then
        echo "[install] Detected dnf (Fedora/RHEL)"
        sudo dnf install -y \
            python3 python3-gobject gtk4 libadwaita \
            gnome-extensions-app gnome-keyring libsecret \
            desktop-file-utils nodejs-eslint
    elif command -v pacman >/dev/null 2>&1; then
        echo "[install] Detected pacman (Arch Linux)"
        sudo pacman -Sy --needed --noconfirm \
            python python-gobject gtk4 libadwaita \
            gnome-shell gnome-keyring libsecret \
            desktop-file-utils eslint
    else
        echo "[install] Unsupported package manager; ensure Python 3.10+, GTK4, Libadwaita, PyGObject, and GNOME Keyring are installed."
    fi
}

if [ "$SKIP_DEPS" = false ]; then
    install_linux_deps
fi

if [ ! -d ".venv" ]; then
    python3 -m venv --system-site-packages .venv
fi
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -e .

make install-extension

if [ "$START_HIDDEN" = true ]; then
    nohup setsid "$HOME/.local/bin/mini-ai-panel" --hidden >/tmp/mini-ai-panel.log 2>&1 </dev/null &
    echo "[install] Started mini-ai-panel in background (--hidden)."
fi

echo ""
echo "Installation complete."
echo " - On Ubuntu/Linux X11: press Alt+F2, type 'r', and press Enter to load the top-bar icon."
echo " - On Wayland: log out and log back in once."
echo " - See HOW_TO_RUN.md for full startup, API key, and troubleshooting commands."
