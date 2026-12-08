"""Single GObject.Object view-model for the assistant popup panel."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from gi.repository import GObject

from coffee_ai_panel.application.memory import MemoryService
from coffee_ai_panel.application.ports import UserProfileRepoProtocol
from coffee_ai_panel.application.services import (
    ChatService,
    ConversationService,
    SearchService,
    TodoService,
)
from coffee_ai_panel.domain.models import (
    Conversation,
    ConversationBucket,
    LongTermMemory,
    MCPIntegration,
    Message,
    PrivacySettings,
    SearchHit,
    TodoItem,
    get_provider_preset,
)
from coffee_ai_panel.infrastructure.mcp.registry import MCPIntegrationRegistry
from coffee_ai_panel.ui.async_bridge import AsyncioGtkBridge

PAGE_SIZE = 30
RECENT_MAX_ITEMS = 6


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
    active_model_name = GObject.Property(type=str, default="openai/gpt-oss-20b")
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
        todo_service: TodoService | None = None,
        profile_repo: UserProfileRepoProtocol | None = None,
        mcp_registry: MCPIntegrationRegistry | None = None,
    ) -> None:
        super().__init__()
        self._conv_svc = conversation_service
        self._search_svc = search_service
        self._chat_svc = chat_service
        self._bridge = bridge
        self._memory_svc = memory_service
        self._todo_svc = todo_service
        self._profile_repo = profile_repo
        self._mcp_registry = mcp_registry
        self._on_configure_provider = on_configure_provider
        self._on_check_secret = on_check_secret
        self._on_delete_secret = on_delete_secret

        if self._profile_repo is not None:
            saved_auto = self._profile_repo.get("auto_memory_enabled", "1") != "0"
            self.props.auto_memory_enabled = saved_auto
            if self._memory_svc is not None:
                self._memory_svc.auto_memory_enabled = saved_auto

        self.recent_conversations: list[Conversation] = []
        self.old_conversations: list[Conversation] = []
        self.search_hits: list[SearchHit] = []
        self.active_messages: list[Message] = []
        self.long_term_memories: list[LongTermMemory] = []
        self.todos: list[TodoItem] = []
        self.has_more_recent = False
        self.has_more_old = False
        self._recent_limit = PAGE_SIZE
        self._old_limit = PAGE_SIZE
        self._stream_chunks: list[str] = []

        self._active_stream_future: Future[Any] | None = None
        self._stream_generation = 0
        self._load_generation = 0
        self._search_generation = 0
        self._on_lists_changed: list[Callable[[], None]] = []
        self._on_token_callbacks: list[Callable[[str], None]] = []
        self._on_conversation_loaded: list[Callable[[list[Message]], None]] = []
        self._on_memories_changed: list[Callable[[], None]] = []
        self._on_todos_changed: list[Callable[[], None]] = []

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

    def connect_todos_changed(self, cb: Callable[[], None]) -> None:
        """Register observer notified when todo items refresh."""
        self._on_todos_changed.append(cb)

    def open_todos_panel(self) -> None:
        """Switch to the Todos & Reminders panel and load items."""
        self.props.active_tab = ConversationBucket.TODOS.value
        self.props.dropdown_open = True
        self.load_todos()

    def start_new_conversation(self) -> None:
        """Reset to a clean draft conversation without creating an empty Recent row."""
        self._load_generation += 1
        if bool(self.props.is_busy):
            self.cancel_stream()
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
        """Handle clicking the Recent button (shows the latest 6 chats)."""
        self._recent_limit = RECENT_MAX_ITEMS
        self.props.active_tab = ConversationBucket.RECENT.value
        self.props.dropdown_open = True
        self._refresh_recent()
        self.load_todos()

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
        self.load_todos()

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
        self._load_generation += 1
        gen = self._load_generation
        if bool(self.props.is_busy):
            self.cancel_stream()
        self.props.active_conversation_id = conversation_id
        self.props.active_conversation_title = title
        self.props.dropdown_open = False
        self.props.error_text = ""

        def _load() -> None:
            msgs = self._conv_svc.load_messages(conversation_id)
            self._bridge.run_on_main(self._apply_loaded_messages, msgs, gen)

        self._bridge.submit(self._run_sync(_load))

    def delete_conversation(self, conversation_id: int) -> None:
        """Optimistically delete a conversation and refresh lists."""
        if int(self.props.active_conversation_id) == conversation_id:
            self._load_generation += 1
            self.props.active_conversation_id = 0
            self.props.active_conversation_title = "New Conversation"
            self.active_messages = []
            for cb in self._on_conversation_loaded:
                cb([])

        self.search_hits = [h for h in self.search_hits if h.conversation_id != conversation_id]

        async def _del() -> None:
            await self._conv_svc.delete_conversation(conversation_id)
            self._bridge.run_on_main(self._refresh_after_delete)

        self._bridge.submit(_del())

    def rename_conversation(self, conversation_id: int, new_title: str) -> None:
        """Rename a conversation and refresh Recent/Chats lists."""
        clean = new_title.strip()
        if not clean or conversation_id <= 0:
            return
        if int(self.props.active_conversation_id) == conversation_id:
            self.props.active_conversation_title = clean

        def _ren() -> None:
            self._conv_svc.rename_conversation(conversation_id, clean)
            self._bridge.run_on_main(self._refresh_after_delete)

        self._bridge.submit(self._run_sync(_ren))

    def run_search(self, query: str) -> None:
        """Run async FTS5 search from the Search panel."""
        self._search_generation += 1
        gen = self._search_generation
        self.props.search_query = query
        if not query.strip():
            self.search_hits = []
            self._emit_lists_changed()
            return

        async def _do_search() -> None:
            hits = await self._search_svc.search(query, limit=25)
            self._bridge.run_on_main(self._apply_search_hits, hits, gen)

        self._bridge.submit(_do_search())

    def send_prompt(self, text: str) -> None:
        """Submit user prompt optimistically and stream assistant response."""
        clean = text.strip()
        if not clean or bool(self.props.is_busy):
            return

        self._stream_generation += 1
        gen = self._stream_generation
        self.props.is_busy = True
        self.props.error_text = ""
        self._stream_chunks = []
        self.props.streaming_text = ""
        self.props.sync_status = "pending"
        self.props.dropdown_open = False

        conv_id: int | None = int(self.props.active_conversation_id) or None

        def _on_token(token: str) -> None:
            self._bridge.run_on_main(self._append_token, token, gen)

        def _on_conv_ready(resolved_id: int) -> None:
            self._bridge.run_on_main(self._set_active_conv_id, resolved_id, gen)

        async def _send() -> None:
            try:
                await asyncio.wait_for(
                    self._chat_svc.send_message(
                        conversation_id=conv_id,
                        user_text=clean,
                        on_token=_on_token,
                        on_conversation_ready=_on_conv_ready,
                    ),
                    timeout=60.0,
                )
                self._bridge.run_on_main(self._finish_send, "", gen)
            except asyncio.TimeoutError:
                self._bridge.run_on_main(
                    self._finish_send, "Request timed out. Please try again.", gen
                )
            except asyncio.CancelledError:
                self._bridge.run_on_main(self._finish_send, "", gen)
                raise
            except Exception as exc:
                self._bridge.run_on_main(self._finish_send, str(exc), gen)

        self._active_stream_future = self._bridge.submit(_send())

    def cancel_stream(self) -> None:
        """Cancel in-flight assistant stream."""
        self._stream_generation += 1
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
        if self._profile_repo is not None:
            self._profile_repo.set("auto_memory_enabled", "1" if enabled else "0")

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
        self.load_todos()
        self._refresh_old()

    def _refresh_recent(self) -> None:
        def _fetch() -> None:
            items = self._conv_svc.list_recent(limit=RECENT_MAX_ITEMS, offset=0)
            self._bridge.run_on_main(self._apply_recent, items)

        self._bridge.submit(self._run_sync(_fetch))

    def _refresh_old(self) -> None:
        limit = self._old_limit + 1

        def _fetch() -> None:
            all_recent = self._conv_svc.list_recent(limit=limit, offset=0)
            archived_or_old = self._conv_svc.list_old(limit=limit, offset=0)
            seen: set[int] = set()
            merged: list[Conversation] = []
            for conv in (*all_recent, *archived_or_old):
                if conv.id not in seen:
                    seen.add(conv.id)
                    merged.append(conv)
            merged.sort(key=lambda c: (-c.updated_at_ms, -c.id))
            self._bridge.run_on_main(self._apply_old, merged)

        self._bridge.submit(self._run_sync(_fetch))

    @staticmethod
    async def _run_sync(fn: Callable[[], None]) -> None:
        await asyncio.to_thread(fn)

    def _apply_recent(self, items: list[Conversation]) -> None:
        self.has_more_recent = False
        self.recent_conversations = items[:RECENT_MAX_ITEMS]
        active_id = int(self.props.active_conversation_id)
        if active_id > 0:
            for conv in self.recent_conversations:
                if conv.id == active_id:
                    self.props.active_conversation_title = conv.title
                    break
        self._emit_lists_changed()

    def _apply_old(self, items: list[Conversation]) -> None:
        self.has_more_old = len(items) > self._old_limit
        self.old_conversations = items[: self._old_limit]
        self._emit_lists_changed()

    def _apply_search_hits(self, hits: list[SearchHit], gen: int | None = None) -> None:
        if gen is not None and gen != self._search_generation:
            return
        self.search_hits = hits
        self._emit_lists_changed()

    def _apply_loaded_messages(
        self, msgs: list[Message], gen: int | None = None
    ) -> None:
        if gen is not None and gen != self._load_generation:
            return
        self.active_messages = msgs
        for cb in self._on_conversation_loaded:
            cb(msgs)

    def _apply_memories(self, memories: list[LongTermMemory]) -> None:
        self.long_term_memories = memories
        for cb in self._on_memories_changed:
            cb()

    def _set_active_conv_id(self, conv_id: int, gen: int | None = None) -> None:
        if gen is not None and gen != self._stream_generation:
            return
        self.props.active_conversation_id = conv_id

    def _append_token(self, token: str, gen: int | None = None) -> None:
        if gen is not None and gen != self._stream_generation:
            return
        self._stream_chunks.append(token)
        for cb in self._on_token_callbacks:
            cb(token)

    def _finish_send(self, error_msg: str, gen: int | None = None) -> None:
        if gen is not None and gen != self._stream_generation:
            return
        if self._stream_chunks:
            self.props.streaming_text = "".join(self._stream_chunks)
        self.props.is_busy = False
        self.props.sync_status = "error" if error_msg else "persisted"
        if error_msg:
            self.props.error_text = error_msg
        self._refresh_recent()
        self.load_todos()

    def _emit_lists_changed(self) -> None:
        for cb in self._on_lists_changed:
            cb()

    def _emit_todos_changed(self) -> None:
        for cb in self._on_todos_changed:
            cb()

    def load_todos(self) -> None:
        if self._todo_svc is None:
            return
        svc = self._todo_svc

        def _fetch() -> None:
            items = svc.list_todos()
            self._bridge.run_on_main(self._apply_todos, items)

        self._bridge.submit(self._run_sync(_fetch))

    def _apply_todos(self, items: list[TodoItem]) -> None:
        self.todos = items
        self._emit_todos_changed()

    def add_todo(self, title: str, notes: str = "", due_at_ms: int | None = None) -> None:
        if self._todo_svc is None or not title.strip():
            return
        svc = self._todo_svc

        def _create() -> None:
            svc.create_todo(title=title, notes=notes, due_at_ms=due_at_ms)
            items = svc.list_todos()
            self._bridge.run_on_main(self._apply_todos, items)

        self._bridge.submit(self._run_sync(_create))

    def toggle_todo(self, todo_id: int, completed: bool) -> None:
        if self._todo_svc is None:
            return
        svc = self._todo_svc

        def _toggle() -> None:
            svc.set_completed(todo_id, completed)
            items = svc.list_todos()
            self._bridge.run_on_main(self._apply_todos, items)

        self._bridge.submit(self._run_sync(_toggle))

    def delete_todo(self, todo_id: int) -> None:
        if self._todo_svc is None:
            return
        svc = self._todo_svc

        def _del() -> None:
            svc.delete_todo(todo_id)
            items = svc.list_todos()
            self._bridge.run_on_main(self._apply_todos, items)

        self._bridge.submit(self._run_sync(_del))

    def rewrite_todo_with_ai(self, todo_id: int, title: str, notes: str) -> None:
        if self._todo_svc is None:
            return
        svc = self._todo_svc
        provider = getattr(self._chat_svc, "_provider", None)
        if provider is None:
            return

        async def _rewrite() -> None:
            try:
                await svc.rewrite_todo_with_ai(todo_id, title, notes, provider)
                items = await asyncio.to_thread(svc.list_todos)
                self._bridge.run_on_main(self._apply_todos, items)
            except Exception as exc:
                self._bridge.run_on_main(setattr, self.props, "error_text", str(exc))

        self._bridge.submit(_rewrite())

    def get_profile_summary(self) -> str:
        if self._memory_svc is None:
            return ""
        return self._memory_svc.get_user_profile_summary()

    def save_profile_summary(self, text: str) -> None:
        if self._memory_svc is not None:
            self._memory_svc.set_user_profile_summary(text)

    def get_privacy_settings(self) -> PrivacySettings:
        if self._profile_repo is None:
            return PrivacySettings(
                share_profile_memory=True,
                redact_secrets_outbound=bool(self._chat_svc.redact_secrets_outbound),
                private_chat_mode=bool(self._chat_svc.private_chat_mode),
            )
        return PrivacySettings(
            share_profile_memory=self._profile_repo.get("share_profile_memory", "1") != "0",
            redact_secrets_outbound=self._profile_repo.get("redact_secrets_outbound", "1") != "0",
            private_chat_mode=bool(self._chat_svc.private_chat_mode),
        )

    def set_privacy_settings(
        self, share_profile: bool, redact_secrets: bool, private_mode: bool
    ) -> None:
        self._chat_svc.redact_secrets_outbound = redact_secrets
        self._chat_svc.private_chat_mode = private_mode
        if self._profile_repo is not None:
            self._profile_repo.set("share_profile_memory", "1" if share_profile else "0")
            self._profile_repo.set("redact_secrets_outbound", "1" if redact_secrets else "0")

    def list_integrations(self) -> list[MCPIntegration]:
        if self._mcp_registry is None:
            return []
        return self._mcp_registry.list_integrations()

    def set_integration_enabled(self, integration_id: str, enabled: bool) -> None:
        if self._mcp_registry is not None:
            self._mcp_registry.set_enabled(integration_id, enabled)

    def get_allowed_dir(self) -> str:
        if self._mcp_registry is None:
            return ""
        return self._mcp_registry.get_allowed_dir()

    def set_allowed_dir(self, folder_path: str) -> None:
        if self._mcp_registry is not None:
            self._mcp_registry.set_allowed_dir(folder_path)
