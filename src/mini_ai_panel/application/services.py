"""Application services for conversations, search, and streaming chat."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from mini_ai_panel.application.memory import MemoryService
from mini_ai_panel.application.optimistic import OptimisticStateCoordinator
from mini_ai_panel.application.ports import (
    AIProviderProtocol,
    ConversationRepoProtocol,
    SearchRepoProtocol,
)
from mini_ai_panel.domain.models import (
    Conversation,
    Message,
    MessageRole,
    SearchHit,
    SyncStatus,
)

RECENT_WINDOW_MS = 7 * 24 * 60 * 60 * 1000  # 7 days


class ConversationService:
    """Manage New, Recent, and Old conversation workflows."""

    def __init__(
        self,
        conversation_repo: ConversationRepoProtocol,
        optimistic: OptimisticStateCoordinator,
        recent_window_ms: int = RECENT_WINDOW_MS,
    ) -> None:
        self._repo = conversation_repo
        self._optimistic = optimistic
        self._recent_window_ms = recent_window_ms

    def new_conversation(
        self, title: str = "New Conversation"
    ) -> tuple[Conversation, asyncio.Task[Conversation]]:
        """Start an optimistic conversation immediately."""
        return self._optimistic.create_conversation_optimistic(title=title)

    def list_recent(
        self,
        limit: int = 30,
        offset: int = 0,
        now_ms: int | None = None,
    ) -> list[Conversation]:
        """Merge pending optimistic recent conversations with SQLite recent rows."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        cutoff = now - self._recent_window_ms
        db_items = self._repo.list_recent(cutoff_ms=cutoff, limit=limit, offset=offset)
        if offset > 0:
            return db_items

        db_ids = {c.id for c in db_items}
        merged = [
            c
            for c in self._optimistic.state.recent_conversations
            if (
                c.sync_status == SyncStatus.PENDING
                and c.id not in db_ids
                and not c.archived
                and c.updated_at_ms >= cutoff
            )
        ]
        merged.extend(db_items)
        merged.sort(key=lambda c: (-c.updated_at_ms, -c.id))
        return merged[:limit]

    def list_old(
        self,
        limit: int = 30,
        offset: int = 0,
        now_ms: int | None = None,
    ) -> list[Conversation]:
        """Return paginated older/archived conversations from SQLite."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        cutoff = now - self._recent_window_ms
        return self._repo.list_old(cutoff_ms=cutoff, limit=limit, offset=offset)

    def load_messages(self, conversation_id: int) -> list[Message]:
        """Load messages for the selected conversation."""
        return self._optimistic.load_working_messages(conversation_id)

    def delete_conversation(self, conversation_id: int) -> asyncio.Task[None]:
        """Optimistically delete a conversation."""
        return self._optimistic.delete_conversation_optimistic(conversation_id)

    def archive_conversation(self, conversation_id: int, archived: bool = True) -> None:
        """Move a conversation between Recent and Old buckets."""
        resolved_id = self._optimistic.resolve_conversation_id(conversation_id)
        if resolved_id > 0:
            self._repo.set_archived(resolved_id, archived)
        if archived:
            self._optimistic.state.recent_conversations = [
                c for c in self._optimistic.state.recent_conversations if c.id != resolved_id
            ]

    def clear_old(self, now_ms: int | None = None) -> int:
        """Delete all old and archived conversations."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        cutoff = now - self._recent_window_ms
        return self._repo.delete_old(cutoff_ms=cutoff)

    def clear_recent(self, now_ms: int | None = None) -> int:
        """Delete all recent unarchived conversations."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        cutoff = now - self._recent_window_ms
        self._optimistic.state.recent_conversations.clear()
        self._optimistic.state.messages_by_conversation.clear()
        return self._repo.delete_recent(cutoff_ms=cutoff)


class SearchService:
    """Async FTS5 search wrapper for the Search panel."""

    def __init__(self, search_repo: SearchRepoProtocol) -> None:
        self._repo = search_repo

    async def search(self, query: str, limit: int = 25) -> list[SearchHit]:
        """Run FTS5 search in a worker thread without blocking the GTK loop."""
        clean = query.strip()
        if not clean:
            return []
        return await asyncio.to_thread(self._repo.search, clean, limit)


class ChatService:
    """Coordinate optimistic send, 3-tier memory context, and AI streaming."""

    def __init__(
        self,
        optimistic: OptimisticStateCoordinator,
        memory_service: MemoryService,
        provider: AIProviderProtocol,
        conversation_repo: ConversationRepoProtocol,
    ) -> None:
        self._optimistic = optimistic
        self._memory = memory_service
        self._provider = provider
        self._conv_repo = conversation_repo

    def set_provider(self, provider: AIProviderProtocol) -> None:
        """Switch active AI provider adapter."""
        self._provider = provider

    async def send_message(
        self,
        conversation_id: int | None,
        user_text: str,
        on_token: Callable[[str], None],
        on_conversation_ready: Callable[[int], None] | None = None,
    ) -> Message:
        """Send a prompt optimistically, stream assistant tokens, and persist."""
        clean_text = user_text.strip()
        if not clean_text:
            raise ValueError("Cannot send an empty message.")

        conv_task: asyncio.Task[Conversation] | None = None
        if conversation_id is None:
            title = clean_text[:48] + ("..." if len(clean_text) > 48 else "")
            conv, conv_task = self._optimistic.create_conversation_optimistic(title=title)
            active_id = conv.id
            if on_conversation_ready is not None:
                on_conversation_ready(active_id)
        else:
            active_id = self._optimistic.resolve_conversation_id(conversation_id)

        cached = self._optimistic.load_working_messages(active_id)
        context = await asyncio.to_thread(
            self._memory.build_context,
            active_id,
            clean_text,
            cached,
            max_context_tokens=self._provider.capabilities().context_length,
        )
        prompt_messages = context.to_prompt_messages(clean_text)

        _, user_msg_task = self._optimistic.append_message_optimistic(
            conversation_id=active_id,
            role=MessageRole.USER,
            content=clean_text,
            parent_task=conv_task,
        )

        # Auto-title first-turn conversations that used the default placeholder.
        if active_id > 0 and not cached:
            new_title = clean_text[:48] + ("..." if len(clean_text) > 48 else "")
            await asyncio.to_thread(self._conv_repo.rename, active_id, new_title)
            for conv_item in self._optimistic.state.recent_conversations:
                if conv_item.id == active_id:
                    conv_item.title = new_title
                    break

        chunks: list[str] = []
        if self._provider.capabilities().streaming:
            async for token in self._provider.stream_chat(prompt_messages):
                chunks.append(token)
                on_token(token)
        else:
            full_text = await self._provider.complete_chat(prompt_messages)
            if full_text:
                chunks.append(full_text)
                on_token(full_text)

        assistant_text = "".join(chunks)
        saved_user_msg = await user_msg_task
        resolved_conv_id = saved_user_msg.conversation_id
        if on_conversation_ready is not None:
            on_conversation_ready(resolved_conv_id)

        _, assistant_msg_task = self._optimistic.append_message_optimistic(
            conversation_id=resolved_conv_id,
            role=MessageRole.ASSISTANT,
            content=assistant_text,
        )
        saved_assistant_msg = await assistant_msg_task

        await asyncio.to_thread(
            self._memory.extract_and_store_memories,
            clean_text,
            saved_user_msg.id,
        )
        try:
            await self._memory.maybe_refresh_summary(resolved_conv_id, self._provider)
        except Exception as exc:
            logging.getLogger(__name__).debug("Background summary refresh skipped: %s", exc)
        return saved_assistant_msg
