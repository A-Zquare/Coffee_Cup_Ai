#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

PKG_NAME="coffee-ai-panel"
VERSION="0.1.0"
ARCH="all"
STAGE_DIR="$REPO_DIR/build/deb-stage"
DIST_DIR="$REPO_DIR/dist"
DEB_FILE="$DIST_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"
EXT_UUID="mini-ai-panel@io.github.mini-ai-panel"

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
cp -r "$REPO_DIR/src/mini_ai_panel" "$STAGE_DIR/usr/lib/python3/dist-packages/"
find "$STAGE_DIR/usr/lib/python3/dist-packages/mini_ai_panel" -type d -name "__pycache__" -exec rm -rf {} +

# 2. Migrations & extension variants
cp "$REPO_DIR/migrations/"*.sql "$STAGE_DIR/usr/share/coffee-ai-panel/migrations/"
cp "$REPO_DIR/extension/metadata.json" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/metadata.json"
cp "$REPO_DIR/extension/extension.js" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/extension-esm.js"
cp "$REPO_DIR/extension/extension-legacy.js" "$STAGE_DIR/usr/share/coffee-ai-panel/extension/extension-legacy.js"

# 3. Executable launcher
cat > "$STAGE_DIR/usr/bin/mini-ai-panel" <<'EOF'
#!/usr/bin/env bash
exec /usr/bin/python3 -m mini_ai_panel.main "$@"
EOF
chmod 0755 "$STAGE_DIR/usr/bin/mini-ai-panel"

# 4. Desktop entries & icon
cp "$REPO_DIR/packaging/io.github.mini-ai-panel.desktop" "$STAGE_DIR/usr/share/applications/io.github.mini-ai-panel.desktop"
sed 's|^Exec=mini-ai-panel$|Exec=/usr/bin/mini-ai-panel --hidden|' \
    "$REPO_DIR/packaging/io.github.mini-ai-panel.desktop" > "$STAGE_DIR/etc/xdg/autostart/io.github.mini-ai-panel.desktop"
cp "$REPO_DIR/packaging/io.github.mini-ai-panel.svg" "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps/io.github.mini-ai-panel.svg"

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

if [ -n "\${SUDO_USER:-}" ] && command -v gsettings >/dev/null 2>&1; then
    USER_UID="\$(id -u "\$SUDO_USER" 2>/dev/null || true)"
    BUS_ADDR="unix:path=/run/user/\${USER_UID}/bus"
    su - "\$SUDO_USER" -c "
        export DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}'
        gsettings set org.gnome.shell disable-user-extensions false
        EXTS=\$(gsettings get org.gnome.shell enabled-extensions)
        if ! echo \"\$EXTS\" | grep -q '${EXT_UUID}'; then
            if [ \"\$EXTS\" = '@as []' ] || [ \"\$EXTS\" = '[]' ]; then
                NEW_EXTS=\"['${EXT_UUID}']\"
            else
                NEW_EXTS=\$(echo \"\$EXTS\" | sed \"s/]$/, '${EXT_UUID}']/\")
            fi
            gsettings set org.gnome.shell enabled-extensions \"\$NEW_EXTS\"
        fi
    " >/dev/null 2>&1 || true
    if command -v gnome-extensions >/dev/null 2>&1; then
        su - "\$SUDO_USER" -c "export DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}'; gnome-extensions enable ${EXT_UUID}" >/dev/null 2>&1 || true
    fi
fi

if [ -n "\${SUDO_USER:-}" ] && command -v gsettings >/dev/null 2>&1; then
    USER_UID="\$(id -u "\$SUDO_USER" 2>/dev/null || true)"
    BUS_ADDR="unix:path=/run/user/\${USER_UID}/bus"
    KB_PATH="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/coffee-ai/"
    su - "\$SUDO_USER" -c "
        export DBUS_SESSION_BUS_ADDRESS='\${BUS_ADDR}'
        CUR=\$(gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings)
        if ! echo \"\$CUR\" | grep -q 'coffee-ai'; then
            if [ \"\$CUR\" = '@as []' ] || [ \"\$CUR\" = '[]' ]; then
                NEW=\"['\${KB_PATH}']\"
            else
                NEW=\$(echo \"\$CUR\" | sed \"s/]$/, '\${KB_PATH}']/\")
            fi
            gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings \"\$NEW\"
        fi
        gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:\${KB_PATH} name 'Coffee AI'
        gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:\${KB_PATH} command '/usr/bin/mini-ai-panel --toggle'
        gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:\${KB_PATH} binding '<Control><Alt>c'
    " >/dev/null 2>&1 || true
fi
EOF
chmod 0755 "$STAGE_DIR/DEBIAN/postinst"

# 7. DEBIAN/prerm
cat > "$STAGE_DIR/DEBIAN/prerm" <<EOF
#!/usr/bin/env bash
set -e
rm -rf "/usr/share/gnome-shell/extensions/${EXT_UUID}"
EOF
chmod 0755 "$STAGE_DIR/DEBIAN"
chmod 0644 "$STAGE_DIR/DEBIAN/control"
chmod 0755 "$STAGE_DIR/DEBIAN/postinst"
chmod 0755 "$STAGE_DIR/DEBIAN/prerm"

dpkg-deb --build --root-owner-group "$STAGE_DIR" "$DEB_FILE"
rm -rf "$STAGE_DIR"
echo "Built standalone package: $DEB_FILE"
