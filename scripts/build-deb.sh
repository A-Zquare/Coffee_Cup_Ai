#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

PKG_NAME="coffee-ai-panel"
VERSION="0.1.1"
ARCH="all"
STAGE_DIR="$REPO_DIR/build/deb-stage"
DIST_DIR="$REPO_DIR/dist"
DEB_FILE="$DIST_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"
EXT_UUID="coffe-cup-ai@io.github.coffe-cup-ai"

rm -rf "$STAGE_DIR"
mkdir -p "$DIST_DIR"
mkdir -p "$STAGE_DIR/DEBIAN"
mkdir -p "$STAGE_DIR/usr/bin"
mkdir -p "$STAGE_DIR/usr/lib/python3/dist-packages"
mkdir -p "$STAGE_DIR/usr/share/coffee-ai-panel/migrations"
mkdir -p "$STAGE_DIR/usr/share/coffee-ai-panel/extension"
mkdir -p "$STAGE_DIR/usr/share/applications"
mkdir -p "$STAGE_DIR/etc/xdg/autostart"
mkdir -p "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps"

# 1. Python package (exclude __pycache__)
cp -r "$REPO_DIR/src/coffee_ai_panel" "$STAGE_DIR/usr/lib/python3/dist-packages/"
find "$STAGE_DIR/usr/lib/python3/dist-packages/coffee_ai_panel" -type d -name "__pycache__" -exec rm -rf {} +

# 2. Migrations & extension variants
cp "$REPO_DIR/migrations/"*.sql "$STAGE_DIR/usr/share/coffee-ai-panel/migrations/"
cp "$REPO_DIR/extension/metadata.json" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/metadata.json"
cp "$REPO_DIR/extension/extension.js" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/extension-esm.js"
cp "$REPO_DIR/extension/extension-legacy.js" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/extension-legacy.js"

# 3. Executable launcher
cat > "$STAGE_DIR/usr/bin/coffe-cup-ai" <<'EOF'
#!/usr/bin/env bash
exec /usr/bin/python3 -m coffee_ai_panel.main "$@"
EOF
chmod 0755 "$STAGE_DIR/usr/bin/coffe-cup-ai"

# 4. Desktop entries & icon
cp "$REPO_DIR/packaging/io.github.coffe-cup-ai.desktop" "$STAGE_DIR/usr/share/applications/io.github.coffe-cup-ai.desktop"
sed 's|^Exec=coffe-cup-ai$|Exec=/usr/bin/coffe-cup-ai --hidden|' \
    "$REPO_DIR/packaging/io.github.coffe-cup-ai.desktop" > "$STAGE_DIR/etc/xdg/autostart/io.github.coffe-cup-ai.desktop"
cp "$REPO_DIR/packaging/io.github.coffe-cup-ai.svg" "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps/io.github.coffe-cup-ai.svg"

# 5. DEBIAN/control
cat > "$STAGE_DIR/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: Coffee AI <coffee-ai@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-adw-1, python3-httpx, python3-secretstorage, python3-cryptography, gnome-keyring, libsecret-1-0
Description: Coffee AI — Compact GNOME top-panel AI assistant popup
 A lightweight, memory-optimized GNOME Shell top-panel AI assistant
 with an animated Coffee pet companion, in-app API key setup (Groq,
 NVIDIA NIM, Google Gemini, OpenAI), encrypted keyring storage, and
 SQLite FTS5 conversation search.
EOF

# 6. DEBIAN/postinst
cat > "$STAGE_DIR/DEBIAN/postinst" <<EOF
#!/usr/bin/env bash
set -e

pkill -f "coffee_ai_panel.main" >/dev/null 2>&1 || true

EXT_DIR="/usr/share/gnome-shell/extensions/${EXT_UUID}"
SRC_EXT="/usr/share/coffee-ai-panel/extension"

mkdir -p "\$EXT_DIR"
cp "\$SRC_EXT/metadata.json" "\$EXT_DIR/metadata.json"

SHELL_MAJOR=""
if command -v gnome-shell >/dev/null 2>&1; then
    SHELL_MAJOR="\$(gnome-shell --version 2>/dev/null | sed -n 's/.* \([0-9][0-9]*\)\..*/\1/p' || true)"
fi

if [ -n "\$SHELL_MAJOR" ] && [ "\$SHELL_MAJOR" -lt 45 ]; then
    cp "\$SRC_EXT/extension-legacy.js" "\$EXT_DIR/extension.js"
else
    cp "\$SRC_EXT/extension-esm.js" "\$EXT_DIR/extension.js"
fi

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi

if command -v gnome-shell >/dev/null 2>&1; then
    for BUS_SOCK in /run/user/*/bus; do
        [ -S "\$BUS_SOCK" ] || continue
        USER_UID="\$(basename "\$(dirname "\$BUS_SOCK")")"
        TARGET_USER="\$(id -nu "\$USER_UID" 2>/dev/null || true)"
        [ -n "\$TARGET_USER" ] || continue
        BUS_ADDR="unix:path=\$BUS_SOCK"
        su - "\$TARGET_USER" -c "DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}' gnome-extensions enable '${EXT_UUID}'" >/dev/null 2>&1 || true
        su - "\$TARGET_USER" -c "DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}' /usr/bin/python3 - <<'PYEOF'
from gi.repository import Gio

shell_settings = Gio.Settings.new('org.gnome.shell')
shell_settings.set_boolean('disable-user-extensions', False)
exts = list(shell_settings.get_strv('enabled-extensions'))
if '${EXT_UUID}' not in exts:
    exts.append('${EXT_UUID}')
    shell_settings.set_strv('enabled-extensions', exts)

mk = Gio.Settings.new('org.gnome.settings-daemon.plugins.media-keys')
kb_path = '/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/coffee-ai/'
kbs = list(mk.get_strv('custom-keybindings'))
if kb_path not in kbs:
    kbs.append(kb_path)
    mk.set_strv('custom-keybindings', kbs)

kb = Gio.Settings.new_with_path('org.gnome.settings-daemon.plugins.media-keys.custom-keybinding', kb_path)
kb.set_string('name', 'Coffee AI')
kb.set_string('command', '/usr/bin/coffe-cup-ai --toggle')
kb.set_string('binding', '<Control><Alt>c')
Gio.Settings.sync()
PYEOF
" >/dev/null 2>&1 || true
    done
fi
EOF
chmod 0755 "$STAGE_DIR/DEBIAN/postinst"

# 7. DEBIAN/prerm
cat > "$STAGE_DIR/DEBIAN/prerm" <<EOF
#!/usr/bin/env bash
set -e
pkill -f "coffee_ai_panel.main" >/dev/null 2>&1 || true

case "\${1:-}" in
    remove|purge)
        for BUS_SOCK in /run/user/*/bus; do
            [ -S "\$BUS_SOCK" ] || continue
            USER_UID="\$(basename "\$(dirname "\$BUS_SOCK")")"
            TARGET_USER="\$(id -nu "\$USER_UID" 2>/dev/null || true)"
            [ -n "\$TARGET_USER" ] || continue
            BUS_ADDR="unix:path=\$BUS_SOCK"
            su - "\$TARGET_USER" -c "DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}' gnome-extensions disable '${EXT_UUID}'" >/dev/null 2>&1 || true
            su - "\$TARGET_USER" -c "DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}' /usr/bin/python3 - <<'PYEOF'
from gi.repository import Gio

shell_settings = Gio.Settings.new('org.gnome.shell')
exts = [e for e in shell_settings.get_strv('enabled-extensions') if e != '${EXT_UUID}']
shell_settings.set_strv('enabled-extensions', exts)

mk = Gio.Settings.new('org.gnome.settings-daemon.plugins.media-keys')
kb_path = '/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/coffee-ai/'
kbs = [p for p in mk.get_strv('custom-keybindings') if p != kb_path]
mk.set_strv('custom-keybindings', kbs)
Gio.Settings.sync()
PYEOF
" >/dev/null 2>&1 || true
            USER_HOME="\$(getent passwd "\$TARGET_USER" | cut -d: -f6 || true)"
            if [ -n "\$USER_HOME" ]; then
                rm -rf "\$USER_HOME/.local/share/gnome-shell/extensions/${EXT_UUID}"
            fi
        done

        rm -rf "/usr/share/gnome-shell/extensions/${EXT_UUID}"
        ;;
esac
EOF
chmod 0755 "$STAGE_DIR/DEBIAN"
chmod 0644 "$STAGE_DIR/DEBIAN/control"
chmod 0755 "$STAGE_DIR/DEBIAN/postinst"
chmod 0755 "$STAGE_DIR/DEBIAN/prerm"

dpkg-deb --build --root-owner-group "$STAGE_DIR" "$DEB_FILE"
rm -rf "$STAGE_DIR"
echo "Built standalone package: $DEB_FILE"
