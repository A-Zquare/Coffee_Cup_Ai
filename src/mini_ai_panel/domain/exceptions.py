"""Domain exceptions for Mini AI in Panel."""

from __future__ import annotations


class MiniAIError(Exception):
    """Base exception for all application domain errors."""


class PersistenceError(MiniAIError):
    """Raised when local SQLite persistence fails."""


class MigrationError(PersistenceError):
    """Raised when database migrations are invalid or out of order."""


class OptimisticRollbackError(PersistenceError):
    """Raised when an optimistic state change must be rolled back."""


class ProviderError(MiniAIError):
    """Base exception for AI provider integration errors."""


class AuthenticationError(ProviderError):
    """Raised when provider credentials are missing or rejected."""


class RateLimitError(ProviderError):
    """Raised when an AI provider throttles requests."""


class ProviderTimeoutError(ProviderError):
    """Raised when an AI provider request times out."""


class ProviderResponseError(ProviderError):
    """Raised when an AI provider returns malformed or invalid data."""


class SecretNotFoundError(MiniAIError):
    """Raised when a requested secret is absent from the secret store."""


class IPCError(MiniAIError):
    """Raised on Unix socket IPC communication errors."""
