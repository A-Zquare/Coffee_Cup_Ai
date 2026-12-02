"""Tests for M0 repository scaffold and package metadata."""

from __future__ import annotations

from pathlib import Path

import coffee_ai_panel

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_package_version_is_defined() -> None:
    assert coffee_ai_panel.__version__ == "0.1.1"


def test_pyproject_and_gitignore_rules() -> None:
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "coffe-cup-ai"' in pyproject
    assert "--cov=coffee_ai_panel" in pyproject

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", "*.key", "*.pem", "*secret*"):
        assert pattern in gitignore
