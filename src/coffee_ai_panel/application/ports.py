"""Application-layer protocols (dependency inversion ports)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

from coffee_ai_panel.domain.models import (
    Conversation,
    ConversationSummary,
    LongTermMemory,
    Message,
    MessageRole,
    PromptMessage,
    SearchHit,
    TodoItem,
)


@dataclass(slots=True, frozen=True)
class ProviderCapabilities:
    """Capabilities supported by a configured AI provider/model."""

    streaming: bool = True
    function_calling: bool = False
    structured_output: bool = False
    image_input: bool = False
    reasoning_controls: bool = False
    context_length: int = 8192


class ConversationRepoProtocol(Protocol):
    """Persistence contract for conversations."""

    def create(self, title: str, now_ms: int | None = None) -> Conversation: ...
    def get(self, conversation_id: int) -> Conversation | None: ...
    def rename(self, conversation_id: int, title: str, now_ms: int | None = None) -> None: ...
    def delete(self, conversation_id: int) -> None: ...
    def list_recent(
        self, cutoff_ms: int, limit: int = 30, offset: int = 0
    ) -> list[Conversation]: ...
    def list_old(self, cutoff_ms: int, limit: int = 30, offset: int = 0) -> list[Conversation]: ...
    def prune(self, max_conversations: int = 500, older_than_ms: int | None = None) -> int: ...


class MessageRepoProtocol(Protocol):
    """Persistence contract for messages."""

    def append(
        self,
        conversation_id: int,
        role: MessageRole,
        content: str,
        token_count: int,
        created_at_ms: int | None = None,
    ) -> Message: ...

    def list_by_conversation(
        self,
        conversation_id: int,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Message]: ...

    def list_recent_for_context(self, conversation_id: int, limit: int) -> list[Message]: ...

    def list_older_than_id(
        self,
        conversation_id: int,
        after_id: int,
        before_id_exclusive: int,
    ) -> list[Message]: ...


class SummaryRepoProtocol(Protocol):
    """Persistence contract for conversation summaries."""

    def get_by_conversation(self, conversation_id: int) -> ConversationSummary | None: ...

    def upsert(
        self,
        conversation_id: int,
        summary_text: str,
        covered_until_message_id: int,
        updated_at_ms: int | None = None,
    ) -> ConversationSummary: ...


class MemoryRepoProtocol(Protocol):
    """Persistence contract for long-term memories."""

    def upsert(
        self,
        category: str,
        content: str,
        importance: float,
        source_message_id: int | None,
        now_ms: int | None = None,
    ) -> LongTermMemory: ...

    def update(self, memory_id: int, category: str, content: str, importance: float) -> None: ...
    def delete(self, memory_id: int) -> None: ...
    def list_all(self, limit: int = 100, offset: int = 0) -> list[LongTermMemory]: ...
    def search_relevant(self, query: str, limit: int = 6) -> list[LongTermMemory]: ...


class SearchRepoProtocol(Protocol):
    """Persistence contract for FTS5 search."""

    def search(self, query: str, limit: int = 25) -> list[SearchHit]: ...


class AIProviderProtocol(Protocol):
    """Provider-independent interface for LLM backends."""

    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def capabilities(self) -> ProviderCapabilities: ...

    def validate_config(self) -> None: ...

    def stream_chat(self, messages: list[PromptMessage]) -> AsyncIterator[str]: ...

    async def complete_chat(self, messages: list[PromptMessage]) -> str: ...


class SecretStoreProtocol(Protocol):
    """Contract for reading and storing provider secrets."""

    def get_secret(self, name: str) -> str: ...
    def set_secret(self, name: str, value: str) -> None: ...


class TodoRepoProtocol(Protocol):
    """Persistence contract for todo items and reminder states."""

    def create(
        self,
        title: str,
        notes: str = "",
        due_at_ms: int | None = None,
        priority: str = "normal",
    ) -> TodoItem: ...

    def list_all(self, include_completed: bool = True) -> list[TodoItem]: ...
    def list_due_unreminded(self, now_ms: int | None = None) -> list[TodoItem]: ...
    def update(self, todo_id: int, title: str, notes: str, priority: str) -> None: ...
    def set_completed(self, todo_id: int, completed: bool) -> None: ...
    def mark_reminded(self, todo_id: int) -> None: ...
    def delete(self, todo_id: int) -> None: ...


class UserProfileRepoProtocol(Protocol):
    """Key-value persistence contract for global user profile & privacy settings."""

    def get(self, key: str, default: str = "") -> str: ...
    def set(self, key: str, value: str) -> None: ...
