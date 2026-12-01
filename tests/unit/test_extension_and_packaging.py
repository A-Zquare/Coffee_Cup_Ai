"""Unit tests for GNOME Shell extension metadata/constraints and packaging manifests."""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_gnome_extension_constraints() -> None:
    meta_path = REPO_ROOT / "extension" / "metadata.json"
    ext_path = REPO_ROOT / "extension" / "extension.js"

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["uuid"] == "coffe-cup-ai@io.github.coffe-cup-ai"
    assert meta["session-modes"] == ["user"]
    assert "46" in meta["shell-version"]

    js_lines = ext_path.read_text(encoding="utf-8").splitlines()
    assert len(js_lines) < 200
    js_text = "\n".join(js_lines)
    assert "sqlite" not in js_text.lower()
    assert "secretstorage" not in js_text.lower()
    assert "New Conversation" in js_text
    assert "Quit Assistant" in js_text


def test_desktop_entry_and_flatpak_manifest() -> None:
    desktop = (REPO_ROOT / "packaging" / "io.github.coffe-cup-ai.desktop").read_text(
        encoding="utf-8"
    )
    assert "Type=Application" in desktop
    assert "Exec=coffe-cup-ai" in desktop

    manifest = (REPO_ROOT / "packaging" / "flatpak" / "io.github.coffe-cup-ai.yml").read_text(
        encoding="utf-8"
    )
    assert "app-id: io.github.coffe-cup-ai" in manifest
    assert 'runtime-version: "46"' in manifest
    assert "--talk-name=org.freedesktop.secrets" in manifest
    assert "--own-name=io.github.coffe-cup-ai" in manifest
    assert "gnome-shell/extensions" not in manifest
