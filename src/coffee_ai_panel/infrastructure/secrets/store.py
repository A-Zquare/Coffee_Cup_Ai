"""GNOME Keyring (Secret Service) wrapper with encrypted fallback and log redaction."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from coffee_ai_panel.domain.exceptions import SecretNotFoundError

COLLECTION_NAME = "coffe-cup-ai"
_REDACTED_SECRETS: set[str] = set()
_REDACT_LOCK = threading.Lock()
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    re.compile(r"\b(gsk_[A-Za-z0-9]{12,})\b"),
    re.compile(r"\b(nvapi-[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{16,})\b"),
)


def register_redacted_secret(value: str) -> None:
    """Register a secret string so log filters redact it before emission."""
    clean = value.strip()
    if len(clean) >= 4:
        with _REDACT_LOCK:
            _REDACTED_SECRETS.add(clean)


def clear_redacted_secrets() -> None:
    """Clear registered secret strings (intended for unit tests)."""
    with _REDACT_LOCK:
        _REDACTED_SECRETS.clear()


class SecretRedactionFilter(logging.Filter):
    """Logging filter that strips registered API keys and auth headers."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = self._redact_text(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True

    @staticmethod
    def _redact_text(text: str) -> str:
        with _REDACT_LOCK:
            secrets = sorted(_REDACTED_SECRETS, key=len, reverse=True)
        out = text
        for secret in secrets:
            if secret in out:
                out = out.replace(secret, "[REDACTED]")
        for pattern in _SECRET_PATTERNS:
            if pattern.groups and "Bearer" in pattern.pattern:
                out = pattern.sub(r"\1[REDACTED]", out)
            else:
                out = pattern.sub("[REDACTED]", out)
        return out


def install_log_redaction(logger: logging.Logger | None = None) -> SecretRedactionFilter:
    """Attach SecretRedactionFilter to the target or root logger once."""
    target = logger if logger is not None else logging.getLogger()
    for existing in target.filters:
        if isinstance(existing, SecretRedactionFilter):
            return existing
    filt = SecretRedactionFilter()
    target.addFilter(filt)
    return filt


class SecretServiceStore:
    """Read and write provider API keys strictly via OS Secret Service (GNOME Keyring)."""

    def __init__(
        self,
        backend_module: Any | None = None,
        fallback_path: Path | None = None,
        allow_env_fallback: bool = False,
        use_keyring: bool = True,
    ) -> None:
        self._backend = backend_module
        self._fallback_path = fallback_path
        self._allow_env_fallback = allow_env_fallback
        self._use_keyring = use_keyring

    def get_secret(self, name: str) -> str:
        """Retrieve a provider API key from Secret Service or explicit test fallbacks."""
        clean_name = self._validate_name(name)
        if self._use_keyring:
            value = self._read_from_keyring(clean_name)
            if value is not None:
                register_redacted_secret(value)
                return value

        fallback_val = self._read_from_encrypted_fallback(clean_name)
        if fallback_val is not None:
            register_redacted_secret(fallback_val)
            return fallback_val

        if self._allow_env_fallback:
            env_key = f"MINI_AI_PANEL_{clean_name.upper().replace('-', '_')}_API_KEY"
            env_val = os.environ.get(env_key, "").strip()
            if env_val:
                register_redacted_secret(env_val)
                return env_val

        raise SecretNotFoundError(f"Secret not found for provider '{clean_name}'")

    def set_secret(self, name: str, value: str) -> None:
        """Persist a provider API key in GNOME Keyring (never plaintext local files)."""
        clean_name = self._validate_name(name)
        clean_val = value.strip()
        if not clean_val:
            raise ValueError("Secret value cannot be empty")
        register_redacted_secret(clean_val)

        if self._use_keyring and self._write_to_keyring(clean_name, clean_val):
            return
        if self._fallback_path is not None:
            self._write_to_encrypted_fallback(clean_name, clean_val)
            return
        raise SecretNotFoundError(
            "GNOME Keyring / Secret Service unavailable; "
            f"refusing to store key locally for '{clean_name}'"
        )

    def delete_secret(self, name: str) -> None:
        """Delete a stored provider API key from Secret Service."""
        clean_name = self._validate_name(name)
        if self._use_keyring:
            self._delete_from_keyring(clean_name)
        if self._fallback_path is not None and self._fallback_path.is_file():
            try:
                raw = self._derive_fernet().decrypt(self._fallback_path.read_bytes())
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict) and clean_name in parsed:
                    parsed.pop(clean_name, None)
                    token = self._derive_fernet().encrypt(json.dumps(parsed).encode("utf-8"))
                    self._fallback_path.write_bytes(token)
            except (InvalidToken, OSError, ValueError):
                pass

    def _get_backend(self) -> Any:
        if self._backend is not None:
            return self._backend
        import secretstorage

        return secretstorage

    def _get_or_create_collection(self, ss: Any) -> Any:
        conn = ss.dbus_init()
        for col in ss.get_all_collections(conn):
            if col.get_label() == COLLECTION_NAME:
                if col.is_locked():
                    col.unlock()
                return col
        return ss.create_collection(conn, COLLECTION_NAME)

    def _read_from_keyring(self, name: str) -> str | None:
        try:
            ss = self._get_backend()
            col = self._get_or_create_collection(ss)
            items = list(col.search_items({"application": COLLECTION_NAME, "provider": name}))
            if not items:
                return None
            item = items[0]
            if item.is_locked():
                item.unlock()
            raw = item.get_secret()
            return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        except Exception:
            return None

    def _write_to_keyring(self, name: str, value: str) -> bool:
        try:
            ss = self._get_backend()
            col = self._get_or_create_collection(ss)
            attrs = {"application": COLLECTION_NAME, "provider": name}
            col.create_item(f"provider:{name}", attrs, value.encode("utf-8"), replace=True)
            return True
        except Exception:
            return False

    def _delete_from_keyring(self, name: str) -> None:
        try:
            ss = self._get_backend()
            col = self._get_or_create_collection(ss)
            items = list(col.search_items({"application": COLLECTION_NAME, "provider": name}))
            for item in items:
                item.delete()
        except Exception:
            return

    def _derive_fernet(self) -> Fernet:
        assert self._fallback_path is not None
        key_path = self._fallback_path.with_suffix(".key")
        if key_path.is_file():
            key_bytes = key_path.read_bytes().strip()
            return Fernet(key_bytes)
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_bytes = Fernet.generate_key()
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, key_bytes)
        finally:
            os.close(fd)
        key_path.chmod(0o600)
        return Fernet(key_bytes)

    def _read_from_encrypted_fallback(self, name: str) -> str | None:
        if self._fallback_path is None or not self._fallback_path.is_file():
            return None
        try:
            decrypted = self._derive_fernet().decrypt(self._fallback_path.read_bytes())
            data = json.loads(decrypted.decode("utf-8"))
            val = data.get(name)
            return str(val) if isinstance(val, str) and val else None
        except (InvalidToken, OSError, ValueError):
            return None

    def _write_to_encrypted_fallback(self, name: str, value: str) -> None:
        assert self._fallback_path is not None
        self._fallback_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, str] = {}
        if self._fallback_path.is_file():
            try:
                raw = self._derive_fernet().decrypt(self._fallback_path.read_bytes())
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict):
                    existing = {str(k): str(v) for k, v in parsed.items()}
            except (InvalidToken, OSError, ValueError):
                existing = {}
        existing[name] = value
        token = self._derive_fernet().encrypt(json.dumps(existing).encode("utf-8"))
        self._fallback_path.write_bytes(token)
        self._fallback_path.chmod(0o600)

    @staticmethod
    def _validate_name(name: str) -> str:
        clean = name.strip().lower()
        if not clean:
            raise ValueError("Secret name cannot be empty")
        return clean


_DEFAULT_STORE = SecretServiceStore()


def get_secret(name: str) -> str:
    """Module-level secret getter backed by SecretServiceStore."""
    return _DEFAULT_STORE.get_secret(name)


def set_secret(name: str, value: str) -> None:
    """Module-level secret setter backed by SecretServiceStore."""
    _DEFAULT_STORE.set_secret(name, value)
