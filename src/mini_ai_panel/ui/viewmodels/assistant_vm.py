"""Single GObject.Object view-model for the assistant popup panel."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from gi.repository import GObject

from mini_ai_panel.application.memory import MemoryService
from mini_ai_panel.application.services import ChatService, ConversationService, SearchService
from mini_ai_panel.domain.models import (
    Conversation,
    ConversationBucket,
    LongTermMemory,
    Message,
    SearchHit,
    get_provider_preset,
)
from mini_ai_panel.ui.async_bridge import AsyncioGtkBridge

PAGE_SIZE = 30


class AssistantViewModel(GObject.Object):
    """Reactive GObject view-model bridging services and GTK4 widgets."""

    __gtype_name__ = "AssistantViewModel"

    is_busy = GObject.Property(type=bool, default=False)
    streaming_text = GObject.Property(type=str, default="")
    error_text = GObject.Property(type=str, default="")
    active_tab = GObject.Property(type=str, default=ConversationBucket.NEW.value)
    dropdown_open = GObject.Property(type=bool, default=False)
    search_query = GObject.Property(type=str, default="")
    sync_status = GObject.Property(type=str, default="idle")
    active_conversation_id = GObject.Property(type=int, default=0)
    active_conversation_title = GObject.Property(type=str, default="New Conversation")
    active_provider_name = GObject.Property(type=str, default="groq")
    active_model_name = GObject.Property(type=str, default="llama-3.1-8b-instant")
    auto_memory_enabled = GObject.Property(type=bool, default=True)

    def __init__(
        self,
        conversation_service: ConversationService,
        search_service: SearchService,
        chat_service: ChatService,
        bridge: AsyncioGtkBridge,
        memory_service: MemoryService | None = None,
        on_configure_provider: Callable[[str, str | None, str | None], None] | None = None,
        on_check_secret: Callable[[str], bool] | None = None,
        on_delete_secret: Callable[[str], None] | None = None,
        initial_recent_searches: list[str] | None = None,
        on_save_recent_searches: Callable[[list[str]], None] | None = None,
    ) -> None:
        super().__init__()
        self._conv_svc = conversation_service
        self._search_svc = search_service
        self._chat_svc = chat_service
        self._bridge = bridge
        self._memory_svc = memory_service
        self._on_configure_provider = on_configure_provider
        self._on_check_secret = on_check_secret
        self._on_delete_secret = on_delete_secret
        self._on_save_recent_searches = on_save_recent_searches

        self.recent_conversations: list[Conversation] = []
        self.old_conversations: list[Conversation] = []
        self.search_hits: list[SearchHit] = []
        self.recent_searches: list[str] = list(initial_recent_searches or [])
        self.active_messages: list[Message] = []
        self.long_term_memories: list[LongTermMemory] = []
        self.has_more_recent = False
        self.has_more_old = False
        self._recent_limit = PAGE_SIZE
        self._old_limit = PAGE_SIZE
        self._stream_chunks: list[str] = []

        self._active_stream_future: Future[Any] | None = None
        self._on_lists_changed: list[Callable[[], None]] = []
        self._on_token_callbacks: list[Callable[[str], None]] = []
        self._on_conversation_loaded: list[Callable[[list[Message]], None]] = []
        self._on_memories_changed: list[Callable[[], None]] = []

    def connect_lists_changed(self, cb: Callable[[], None]) -> None:
        """Register observer for conversation/search list updates."""
        self._on_lists_changed.append(cb)

    def connect_token_stream(self, cb: Callable[[str], None]) -> None:
        """Register observer notified per streamed assistant token on GTK main thread."""
        self._on_token_callbacks.append(cb)

    def connect_conversation_loaded(self, cb: Callable[[list[Message]], None]) -> None:
        """Register observer notified when a conversation transcript is loaded."""
        self._on_conversation_loaded.append(cb)

    def connect_memories_changed(self, cb: Callable[[], None]) -> None:
        """Register observer notified when long-term memories refresh."""
        self._on_memories_changed.append(cb)

    def start_new_conversation(self) -> None:
        """Reset to a clean draft conversation without creating an empty Recent row."""
        self.props.error_text = ""
        self.props.active_tab = ConversationBucket.NEW.value
        self.props.dropdown_open = False
        self.props.streaming_text = ""
        self.props.active_conversation_id = 0
        self.props.active_conversation_title = "New Conversation"
        self.props.sync_status = "idle"
        self.active_messages = []
        for cb in self._on_conversation_loaded:
            cb([])

    def open_recent_panel(self) -> None:
        """Handle clicking the Recent button."""
        self._recent_limit = PAGE_SIZE
        self.props.active_tab = ConversationBucket.RECENT.value
        self.props.dropdown_open = True
        self._refresh_recent()

    def open_old_panel(self) -> None:
        """Handle clicking the Old button."""
        self._old_limit = PAGE_SIZE
        self.props.active_tab = ConversationBucket.OLD.value
        self.props.dropdown_open = True
        self._refresh_old()

    def load_more_recent(self) -> None:
        """Increase page window and reload recent conversations."""
        self._recent_limit += PAGE_SIZE
        self._refresh_recent()

    def load_more_old(self) -> None:
        """Increase page window and reload old conversations."""
        self._old_limit += PAGE_SIZE
        self._refresh_old()

    def open_search_panel(self) -> None:
        """Handle clicking the Search button."""
        if not str(self.props.search_query).strip():
            self.search_hits = []
        self.props.active_tab = ConversationBucket.SEARCH.value
        self.props.dropdown_open = True
        self._emit_lists_changed()

    def close_dropdown(self) -> None:
        """Collapse the Recent/Old/Search dropdown panel."""
        self.props.dropdown_open = False

    def select_conversation(self, conversation_id: int, title: str) -> None:
        """Load selected conversation into working memory and chat buffer."""
        self.props.active_conversation_id = conversation_id
        self.props.active_conversation_title = title
        self.props.dropdown_open = False
        self.props.error_text = ""

        def _load() -> None:
            msgs = self._conv_svc.load_messages(conversation_id)
            self._bridge.run_on_main(self._apply_loaded_messages, msgs)

        self._bridge.submit(self._run_sync(_load))

    def delete_conversation(self, conversation_id: int) -> None:
        """Optimistically delete a conversation and refresh lists."""
        if int(self.props.active_conversation_id) == conversation_id:
            self.props.active_conversation_id = 0
            self.props.active_conversation_title = "New Conversation"
            self.active_messages = []
            for cb in self._on_conversation_loaded:
                cb([])

        async def _del() -> None:
            await self._conv_svc.delete_conversation(conversation_id)
            self._bridge.run_on_main(self._refresh_after_delete)

        self._bridge.submit(_del())

    def archive_conversation(self, conversation_id: int, archived: bool = True) -> None:
        """Move a conversation between Recent and Old lists."""

        def _archive() -> None:
            self._conv_svc.archive_conversation(conversation_id, archived=archived)
            self._bridge.run_on_main(self._refresh_after_delete)

        self._bridge.submit(self._run_sync(_archive))

    def clear_old_conversations(self) -> None:
        """Delete all old/archived conversations."""

        def _clear() -> None:
            self._conv_svc.clear_old()
            self._bridge.run_on_main(self._refresh_old)

        self._bridge.submit(self._run_sync(_clear))

    def clear_recent_conversations(self) -> None:
        """Delete all recent conversations and reset active draft if it was in Recent."""
        if int(self.props.active_conversation_id) != 0:
            self.start_new_conversation()

        def _clear() -> None:
            self._conv_svc.clear_recent()
            self._bridge.run_on_main(self._refresh_recent)

        self._bridge.submit(self._run_sync(_clear))

    def record_search(self, query: str) -> None:
        """Store a non-empty search query in bounded recent searches history."""
        clean = query.strip()
        if not clean:
            return
        updated = [clean, *[q for q in self.recent_searches if q.lower() != clean.lower()]]
        self.recent_searches = updated[:10]
        if self._on_save_recent_searches is not None:
            self._on_save_recent_searches(self.recent_searches)
        self._emit_lists_changed()

    def remove_recent_search(self, query: str) -> None:
        """Remove a single query from recent searches history."""
        self.recent_searches = [q for q in self.recent_searches if q != query]
        if self._on_save_recent_searches is not None:
            self._on_save_recent_searches(self.recent_searches)
        self._emit_lists_changed()

    def clear_recent_searches(self) -> None:
        """Clear all saved recent search queries."""
        self.recent_searches = []
        if self._on_save_recent_searches is not None:
            self._on_save_recent_searches(self.recent_searches)
        self._emit_lists_changed()

    def run_search(self, query: str) -> None:
        """Run async FTS5 search from the Search panel."""
        self.props.search_query = query
        if not query.strip():
            self.search_hits = []
            self._emit_lists_changed()
            return

        async def _do_search() -> None:
            hits = await self._search_svc.search(query, limit=25)
            self._bridge.run_on_main(self._apply_search_hits, hits)

        self._bridge.submit(_do_search())

    def send_prompt(self, text: str) -> None:
        """Submit user prompt optimistically and stream assistant response."""
        clean = text.strip()
        if not clean or bool(self.props.is_busy):
            return

        self.props.is_busy = True
        self.props.error_text = ""
        self._stream_chunks = []
        self.props.streaming_text = ""
        self.props.sync_status = "pending"
        self.props.dropdown_open = False

        conv_id: int | None = int(self.props.active_conversation_id) or None

        def _on_token(token: str) -> None:
            self._bridge.run_on_main(self._append_token, token)

        def _on_conv_ready(resolved_id: int) -> None:
            self._bridge.run_on_main(self._set_active_conv_id, resolved_id)

        async def _send() -> None:
            try:
                await self._chat_svc.send_message(
                    conversation_id=conv_id,
                    user_text=clean,
                    on_token=_on_token,
                    on_conversation_ready=_on_conv_ready,
                )
                self._bridge.run_on_main(self._finish_send, "")
            except asyncio.CancelledError:
                self._bridge.run_on_main(self._finish_send, "")
                raise
            except Exception as exc:
                self._bridge.run_on_main(self._finish_send, str(exc))

        self._active_stream_future = self._bridge.submit(_send())

    def cancel_stream(self) -> None:
        """Cancel in-flight assistant stream."""
        if self._active_stream_future is not None and not self._active_stream_future.done():
            self._active_stream_future.cancel()
        self.props.is_busy = False

    def load_memories(self) -> None:
        """Load long-term memories asynchronously for user review."""
        if self._memory_svc is None:
            return
        mem_svc = self._memory_svc

        def _fetch() -> None:
            items = mem_svc.list_memories(limit=50, offset=0)
            self._bridge.run_on_main(self._apply_memories, items)

        self._bridge.submit(self._run_sync(_fetch))

    def delete_memory(self, memory_id: int) -> None:
        """Delete a long-term memory entry asynchronously."""
        if self._memory_svc is None:
            return
        mem_svc = self._memory_svc

        def _del() -> None:
            mem_svc.delete_memory(memory_id)
            items = mem_svc.list_memories(limit=50, offset=0)
            self._bridge.run_on_main(self._apply_memories, items)

        self._bridge.submit(self._run_sync(_del))

    def set_auto_memory(self, enabled: bool) -> None:
        """Enable or disable automatic long-term memory extraction."""
        self.props.auto_memory_enabled = enabled
        if self._memory_svc is not None:
            self._memory_svc.auto_memory_enabled = enabled

    def has_provider_secret(self, provider_name: str) -> bool:
        """Return whether an API key is currently stored for the given provider."""
        if self._on_check_secret is None:
            return False
        return bool(self._on_check_secret(provider_name))

    def delete_provider_secret(self, provider_name: str) -> None:
        """Remove a stored API key for the given provider from Secret Service."""
        if self._on_delete_secret is None:
            return
        preset = get_provider_preset(provider_name)
        canonical_name = preset.name if preset is not None else provider_name
        self._on_delete_secret(canonical_name)

    def configure_provider(
        self, provider_name: str, model: str | None, api_key: str | None
    ) -> None:
        """Switch provider/model and optionally store API key in Secret Service."""
        if self._on_configure_provider is None:
            return
        preset = get_provider_preset(provider_name)
        canonical_name = preset.name if preset is not None else provider_name
        clean_model = (model or "").strip() or (preset.default_model if preset else "")
        try:
            self._on_configure_provider(canonical_name, clean_model or None, api_key)
            self.props.active_provider_name = canonical_name
            if clean_model:
                self.props.active_model_name = clean_model
            self.props.error_text = ""
        except Exception as exc:
            self.props.error_text = str(exc)

    def _refresh_after_delete(self) -> None:
        self._refresh_recent()
        self._refresh_old()

    def _refresh_recent(self) -> None:
        limit = self._recent_limit + 1

        def _fetch() -> None:
            items = self._conv_svc.list_recent(limit=limit, offset=0)
            self._bridge.run_on_main(self._apply_recent, items)

        self._bridge.submit(self._run_sync(_fetch))

    def _refresh_old(self) -> None:
        limit = self._old_limit + 1

        def _fetch() -> None:
            items = self._conv_svc.list_old(limit=limit, offset=0)
            self._bridge.run_on_main(self._apply_old, items)

        self._bridge.submit(self._run_sync(_fetch))

    @staticmethod
    async def _run_sync(fn: Callable[[], None]) -> None:
        await asyncio.to_thread(fn)

    def _apply_recent(self, items: list[Conversation]) -> None:
        self.has_more_recent = len(items) > self._recent_limit
        self.recent_conversations = items[: self._recent_limit]
        self._emit_lists_changed()

    def _apply_old(self, items: list[Conversation]) -> None:
        self.has_more_old = len(items) > self._old_limit
        self.old_conversations = items[: self._old_limit]
        self._emit_lists_changed()

    def _apply_search_hits(self, hits: list[SearchHit]) -> None:
        self.search_hits = hits
        self._emit_lists_changed()

    def _apply_loaded_messages(self, msgs: list[Message]) -> None:
        self.active_messages = msgs
        for cb in self._on_conversation_loaded:
            cb(msgs)

    def _apply_memories(self, memories: list[LongTermMemory]) -> None:
        self.long_term_memories = memories
        for cb in self._on_memories_changed:
            cb()

    def _set_active_conv_id(self, conv_id: int) -> None:
        self.props.active_conversation_id = conv_id

    def _append_token(self, token: str) -> None:
        self._stream_chunks.append(token)
        for cb in self._on_token_callbacks:
            cb(token)

    def _finish_send(self, error_msg: str) -> None:
        if self._stream_chunks:
            self.props.streaming_text = "".join(self._stream_chunks)
        self.props.is_busy = False
        self.props.sync_status = "error" if error_msg else "persisted"
        if error_msg:
            self.props.error_text = error_msg
        self._refresh_recent()

    def _emit_lists_changed(self) -> None:
        for cb in self._on_lists_changed:
            cb()
