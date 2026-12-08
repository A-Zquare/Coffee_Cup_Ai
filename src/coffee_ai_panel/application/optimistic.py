"""Optimistic UI/working-memory coordinator backed by async SQLite commits."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from coffee_ai_panel.application.ports import ConversationRepoProtocol, MessageRepoProtocol
from coffee_ai_panel.domain.exceptions import OptimisticRollbackError, PersistenceError
from coffee_ai_panel.domain.models import Conversation, Message, MessageRole, SyncStatus

_T = TypeVar("_T")
_MAX_CACHED_CONVERSATIONS = 20


def estimate_tokens(text: str) -> int:
    """Estimate token count cheaply without external tokenizer dependencies."""
    stripped = text.strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


@dataclass(slots=True)
class OptimisticConversationState:
    """In-memory optimistic state for conversations and active working messages."""

    recent_conversations: list[Conversation] = field(default_factory=list)
    messages_by_conversation: dict[int, list[Message]] = field(default_factory=dict)
    pending_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    _temp_id_seq: int = -1

    def next_temp_id(self) -> int:
        """Return a negative temporary ID prior to SQLite commit."""
        temp_id = self._temp_id_seq
        self._temp_id_seq -= 1
        return temp_id


class OptimisticStateCoordinator:
    """Apply instant in-memory updates and reconcile asynchronously with SQLite."""

    def __init__(
        self,
        conversation_repo: ConversationRepoProtocol,
        message_repo: MessageRepoProtocol,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._conv_repo = conversation_repo
        self._msg_repo = message_repo
        self._on_error = on_error
        self.state = OptimisticConversationState()
        self._id_map: dict[int, int] = {}
        self._deleted_temp_ids: set[int] = set()
        self._max_cached_conversations = _MAX_CACHED_CONVERSATIONS

    def resolve_conversation_id(self, conversation_id: int) -> int:
        """Map a temporary negative ID to its committed SQLite ID if available."""
        return self._id_map.get(conversation_id, conversation_id)

    def create_conversation_optimistic(
        self,
        title: str = "New Conversation",
        now_ms: int | None = None,
    ) -> tuple[Conversation, asyncio.Task[Conversation]]:
        """Create a conversation in memory immediately and persist asynchronously."""
        ts = int(time.time() * 1000) if now_ms is None else now_ms
        temp_id = self.state.next_temp_id()
        clean_title = title.strip() or "New Conversation"
        optimistic = Conversation(
            id=temp_id,
            title=clean_title,
            created_at_ms=ts,
            updated_at_ms=ts,
            archived=False,
            preview="",
            sync_status=SyncStatus.PENDING,
        )
        self.state.recent_conversations.insert(0, optimistic)
        self.state.messages_by_conversation[temp_id] = []
        self._touch_cache(temp_id)

        async def _persist() -> Conversation:
            try:
                saved = await asyncio.to_thread(self._conv_repo.create, clean_title, ts)
            except Exception as exc:
                self._rollback_conversation(temp_id, str(exc))
                raise OptimisticRollbackError(f"Failed to persist conversation: {exc}") from exc

            if temp_id in self._deleted_temp_ids:
                self._deleted_temp_ids.discard(temp_id)
                self.state.messages_by_conversation.pop(temp_id, None)
                try:
                    await asyncio.to_thread(self._conv_repo.delete, saved.id)
                except PersistenceError:
                    pass
                return saved

            self._id_map[temp_id] = saved.id
            optimistic.id = saved.id
            optimistic.sync_status = SyncStatus.PERSISTED
            msgs = self.state.messages_by_conversation.pop(temp_id, [])
            existing = self.state.messages_by_conversation.setdefault(saved.id, [])
            for msg in msgs:
                msg.conversation_id = saved.id
            existing.extend(msgs)
            self._touch_cache(saved.id)
            return saved

        task = self._track_task(asyncio.create_task(_persist()))
        return optimistic, task

    def append_message_optimistic(
        self,
        conversation_id: int,
        role: MessageRole,
        content: str,
        parent_task: asyncio.Task[Conversation] | None = None,
        now_ms: int | None = None,
    ) -> tuple[Message, asyncio.Task[Message]]:
        """Append a message immediately to working memory and commit asynchronously."""
        ts = int(time.time() * 1000) if now_ms is None else now_ms
        temp_msg_id = self.state.next_temp_id()
        tokens = estimate_tokens(content)
        resolved_conv_id = self.resolve_conversation_id(conversation_id)

        optimistic = Message(
            id=temp_msg_id,
            conversation_id=resolved_conv_id,
            role=role,
            content=content,
            token_count=tokens,
            created_at_ms=ts,
            sync_status=SyncStatus.PENDING,
        )
        bucket = self.state.messages_by_conversation.setdefault(resolved_conv_id, [])
        bucket.append(optimistic)
        self._touch_cache(resolved_conv_id)
        self._promote_recent_conversation(resolved_conv_id, content[:120], ts)

        async def _persist() -> Message:
            target_conv_id = resolved_conv_id
            if parent_task is not None:
                saved_conv = await parent_task
                target_conv_id = saved_conv.id
            else:
                target_conv_id = self.resolve_conversation_id(conversation_id)

            try:
                saved = await asyncio.to_thread(
                    self._msg_repo.append,
                    target_conv_id,
                    role,
                    content,
                    tokens,
                    ts,
                )
            except Exception as exc:
                self._rollback_message(target_conv_id, temp_msg_id, str(exc))
                raise OptimisticRollbackError(f"Failed to persist message: {exc}") from exc

            optimistic.id = saved.id
            optimistic.conversation_id = saved.conversation_id
            optimistic.sync_status = SyncStatus.PERSISTED
            return saved

        task = self._track_task(asyncio.create_task(_persist()))
        return optimistic, task

    def delete_conversation_optimistic(
        self,
        conversation_id: int,
    ) -> asyncio.Task[None]:
        """Remove a conversation immediately from memory and delete in SQLite."""
        resolved_id = self.resolve_conversation_id(conversation_id)
        removed_conv: Conversation | None = None
        removed_idx = -1
        for idx, conv in enumerate(self.state.recent_conversations):
            if conv.id == resolved_id:
                removed_conv = conv
                removed_idx = idx
                break
        if removed_idx >= 0:
            self.state.recent_conversations.pop(removed_idx)
        removed_msgs = self.state.messages_by_conversation.pop(resolved_id, None)
        if resolved_id < 0:
            self._deleted_temp_ids.add(resolved_id)

        async def _persist_delete() -> None:
            if resolved_id < 0:
                return
            try:
                await asyncio.to_thread(self._conv_repo.delete, resolved_id)
            except PersistenceError as exc:
                if removed_conv is not None:
                    self.state.recent_conversations.insert(
                        min(removed_idx, len(self.state.recent_conversations)),
                        removed_conv,
                    )
                if removed_msgs is not None:
                    self.state.messages_by_conversation[resolved_id] = removed_msgs
                self._notify_error(f"Delete failed and was reverted: {exc}")
                raise

        return self._track_task(asyncio.create_task(_persist_delete()))

    def load_working_messages(self, conversation_id: int, limit: int = 50) -> list[Message]:
        """Return cached working messages or hydrate from SQLite if missing."""
        resolved_id = self.resolve_conversation_id(conversation_id)
        if resolved_id in self.state.messages_by_conversation:
            self._touch_cache(resolved_id)
            return list(self.state.messages_by_conversation[resolved_id])
        if resolved_id < 0:
            return []
        loaded = self._msg_repo.list_recent_for_context(resolved_id, limit)
        self.state.messages_by_conversation[resolved_id] = list(loaded)
        self._touch_cache(resolved_id)
        return loaded

    async def flush(self) -> None:
        """Await all pending optimistic persistence tasks."""
        if not self.state.pending_tasks:
            return
        tasks = list(self.state.pending_tasks)
        await asyncio.gather(*tasks, return_exceptions=True)

    def _promote_recent_conversation(self, conversation_id: int, preview: str, ts: int) -> None:
        for idx, conv in enumerate(self.state.recent_conversations):
            if conv.id == conversation_id:
                conv.updated_at_ms = ts
                if preview:
                    conv.preview = preview
                if idx > 0:
                    self.state.recent_conversations.pop(idx)
                    self.state.recent_conversations.insert(0, conv)
                break

    def _rollback_conversation(self, temp_id: int, reason: str) -> None:
        self.state.recent_conversations = [
            c for c in self.state.recent_conversations if c.id != temp_id
        ]
        self.state.messages_by_conversation.pop(temp_id, None)
        self._notify_error(f"Conversation save failed: {reason}")

    def _rollback_message(self, conversation_id: int, temp_msg_id: int, reason: str) -> None:
        msgs = self.state.messages_by_conversation.get(conversation_id)
        if msgs is not None:
            for msg in msgs:
                if msg.id == temp_msg_id:
                    msg.sync_status = SyncStatus.FAILED
                    break
            self.state.messages_by_conversation[conversation_id] = [
                m for m in msgs if m.id != temp_msg_id
            ]
        self._notify_error(f"Message save failed: {reason}")

    def _notify_error(self, message: str) -> None:
        if self._on_error is not None:
            self._on_error(message)

    def _touch_cache(self, conversation_id: int) -> None:
        bucket = self.state.messages_by_conversation.pop(conversation_id, None)
        if bucket is not None:
            self.state.messages_by_conversation[conversation_id] = bucket
        while len(self.state.messages_by_conversation) > self._max_cached_conversations:
            evict_id = next(
                (
                    cid
                    for cid in self.state.messages_by_conversation
                    if cid != conversation_id and cid > 0
                ),
                None,
            )
            if evict_id is None:
                break
            self.state.messages_by_conversation.pop(evict_id, None)

    def _track_task(self, task: asyncio.Task[_T]) -> asyncio.Task[_T]:
        self.state.pending_tasks.add(task)
        task.add_done_callback(self.state.pending_tasks.discard)
        return task
