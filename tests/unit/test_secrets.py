"""Unit tests for SecretServiceStore and log redaction using a fake keyring backend."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from coffee_ai_panel.domain.exceptions import SecretNotFoundError
from coffee_ai_panel.infrastructure.secrets.store import (
    COLLECTION_NAME,
    SecretServiceStore,
    clear_redacted_secrets,
    install_log_redaction,
)


class _FakeItem:
    def __init__(self, label: str, attrs: dict[str, str], secret: bytes) -> None:
        self.label = label
        self.attrs = attrs
        self._secret = secret
        self.locked = False

    def is_locked(self) -> bool:
        return self.locked

    def unlock(self) -> None:
        self.locked = False

    def get_secret(self) -> bytes:
        return self._secret


class _FakeCollection:
    def __init__(self, label: str) -> None:
        self._label = label
        self.items: list[_FakeItem] = []

    def get_label(self) -> str:
        return self._label

    def is_locked(self) -> bool:
        return False

    def unlock(self) -> None:
        return None

    def search_items(self, attrs: dict[str, str]) -> list[_FakeItem]:
        return [
            item for item in self.items if all(item.attrs.get(k) == v for k, v in attrs.items())
        ]

    def create_item(
        self, label: str, attrs: dict[str, str], secret: bytes, replace: bool = False
    ) -> _FakeItem:
        if replace:
            self.items = [i for i in self.items if i.attrs != attrs]
        item = _FakeItem(label, attrs, secret)
        item.delete = lambda: self.items.remove(item)  # type: ignore[attr-defined]
        self.items.append(item)
        return item


class _FakeSecretStorage:
    def __init__(self) -> None:
        self.collections: list[_FakeCollection] = []

    def dbus_init(self) -> object:
        return SimpleNamespace(connected=True)

    def get_all_collections(self, _conn: object) -> list[_FakeCollection]:
        return self.collections

    def create_collection(self, _conn: object, label: str) -> _FakeCollection:
        col = _FakeCollection(label)
        self.collections.append(col)
        return col


def test_secret_store_roundtrip_and_redaction(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    clear_redacted_secrets()
    fake_backend = _FakeSecretStorage()
    store = SecretServiceStore(
        backend_module=fake_backend,
        fallback_path=tmp_path / "fallback.enc",
        allow_env_fallback=False,
    )

    store.set_secret("groq", "test-secret-value-999")
    assert len(fake_backend.collections) == 1
    assert fake_backend.collections[0].get_label() == COLLECTION_NAME
    assert fake_backend.collections[0].items[0].label == "provider:groq"
    assert store.get_secret("groq") == "test-secret-value-999"

    logger = logging.getLogger("mini_ai_panel.test_secrets")
    install_log_redaction(logger)
    with caplog.at_level(logging.INFO, logger="mini_ai_panel.test_secrets"):
        logger.info("Connecting with key %s", "test-secret-value-999")

    assert "test-secret-value-999" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_encrypted_fallback_when_keyring_unavailable(tmp_path: Path) -> None:
    clear_redacted_secrets()

    class _BrokenBackend:
        def dbus_init(self) -> object:
            raise RuntimeError("No D-Bus session")

    fallback = tmp_path / "vault.enc"
    store = SecretServiceStore(
        backend_module=_BrokenBackend(),
        fallback_path=fallback,
        allow_env_fallback=False,
    )
    store.set_secret("gemini", "fallback-secret-1234")
    assert fallback.is_file()
    assert "fallback-secret-1234" not in fallback.read_bytes().decode("latin1")
    assert store.get_secret("gemini") == "fallback-secret-1234"

    with pytest.raises(SecretNotFoundError):
        store.get_secret("nvidia-nim")


def test_keyring_only_refuses_local_storage_and_supports_delete_and_pattern_redaction(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clear_redacted_secrets()

    class _BrokenBackend:
        def dbus_init(self) -> object:
            raise RuntimeError("No D-Bus session")

    strict_store = SecretServiceStore(
        backend_module=_BrokenBackend(), fallback_path=None, allow_env_fallback=False
    )
    with pytest.raises(SecretNotFoundError, match="refusing to store key locally"):
        strict_store.set_secret("groq", "gsk_AbCdEfGhIjKlMnOpQrSt")
    assert not (tmp_path / "secrets.enc").exists()

    with pytest.raises(ValueError):
        strict_store.set_secret("groq", "   ")
    with pytest.raises(ValueError):
        strict_store.get_secret("  ")

    fake_backend = _FakeSecretStorage()
    store = SecretServiceStore(backend_module=fake_backend, fallback_path=None)
    store.set_secret("groq", "gsk_AbCdEfGhIjKlMnOpQrSt")
    assert store.get_secret("groq") == "gsk_AbCdEfGhIjKlMnOpQrSt"
    store.delete_secret("groq")
    with pytest.raises(SecretNotFoundError):
        store.get_secret("groq")

    monkeypatch.setenv("MINI_AI_PANEL_GEMINI_API_KEY", "AIzaSyTestPatternKey123456")
    env_store = SecretServiceStore(
        backend_module=_BrokenBackend(), fallback_path=None, allow_env_fallback=True
    )
    assert env_store.get_secret("gemini") == "AIzaSyTestPatternKey123456"

    logger = logging.getLogger("mini_ai_panel.test_patterns")
    install_log_redaction(logger)
    with caplog.at_level(logging.INFO, logger="mini_ai_panel.test_patterns"):
        logger.info("Auth Bearer nvapi-SecretToken987654321 and gsk_OtherLeak1234567890")
    assert "nvapi-SecretToken987654321" not in caplog.text
    assert "gsk_OtherLeak1234567890" not in caplog.text
    assert "[REDACTED]" in caplog.text
