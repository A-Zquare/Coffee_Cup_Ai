#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

if [ -S "${XDG_RUNTIME_DIR:-/tmp}/coffe-cup-ai.sock" ]; then
    .venv/bin/python -c "from coffee_ai_panel.infrastructure.ipc import send_ipc_command; send_ipc_command('quit')" || true
fi

make uninstall-extension
echo "Uninstalled Mini AI in Panel."
