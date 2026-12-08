"""Application services for conversations, search, and streaming chat."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import re
import time
from collections.abc import Callable

from typing import Any

from coffee_ai_panel.application.memory import MemoryService
from coffee_ai_panel.application.optimistic import OptimisticStateCoordinator
from coffee_ai_panel.application.ports import (
    AIProviderProtocol,
    ConversationRepoProtocol,
    SearchRepoProtocol,
    TodoRepoProtocol,
)
from coffee_ai_panel.application.privacy import redact_outbound_secrets
from coffee_ai_panel.domain.models import (
    Conversation,
    Message,
    MessageRole,
    PromptMessage,
    SearchHit,
    SyncStatus,
    TodoItem,
)

RECENT_WINDOW_MS = 7 * 24 * 60 * 60 * 1000  # 7 days
_ADD_TODO_TAG_RE = re.compile(r"\[ADD_TODO:\s*([^|\]]+?)\s*\|\s*([^\]]+?)\s*\]", re.IGNORECASE)


def strip_todo_action_tags(text: str) -> str:
    """Remove internal [ADD_TODO: ...] tags from assistant-visible text."""
    return _ADD_TODO_TAG_RE.sub("", text).strip()


def parse_todo_action_tags(text: str) -> list[tuple[str, int | None]]:
    """Extract (title, due_at_ms) pairs from [ADD_TODO: title | YYYY-MM-DDTHH:MM] tags."""
    items: list[tuple[str, int | None]] = []
    for match in _ADD_TODO_TAG_RE.finditer(text):
        title = match.group(1).strip()
        raw_due = match.group(2).strip()
        due_ms: int | None = None
        if raw_due and raw_due.upper() != "NONE":
            for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
                try:
                    dt = datetime.strptime(raw_due, fmt)
                    due_ms = int(dt.timestamp() * 1000)
                    break
                except ValueError:
                    continue
        if title:
            items.append((title, due_ms))
    return items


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

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        """Persist a renamed conversation title."""
        clean = title.strip()
        if clean:
            self._repo.rename(conversation_id, clean)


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
        mcp_registry: Any = None,
        todo_service: TodoService | None = None,
    ) -> None:
        self._optimistic = optimistic
        self._memory = memory_service
        self._provider = provider
        self._conv_repo = conversation_repo
        self._mcp_registry = mcp_registry
        self._todo_svc = todo_service
        self.redact_secrets_outbound: bool = True
        self.private_chat_mode: bool = False
        self._background_tasks: set[asyncio.Task[None]] = set()

    def cancel_background_tasks(self) -> None:
        """Cancel any in-flight post-turn background tasks."""
        for task in list(self._background_tasks):
            if not task.done():
                task.cancel()
        self._background_tasks.clear()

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
            single_line = " ".join(clean_text.split())
            title = single_line[:48] + ("..." if len(single_line) > 48 else "")
            conv, conv_task = self._optimistic.create_conversation_optimistic(title=title)
            active_id = conv.id
            if on_conversation_ready is not None:
                on_conversation_ready(active_id)
        else:
            active_id = self._optimistic.resolve_conversation_id(conversation_id)

        cached = self._optimistic.load_working_messages(active_id)
        redacted_user_text = (
            redact_outbound_secrets(clean_text)[0]
            if self.redact_secrets_outbound
            else clean_text
        )
        outbound_text = redacted_user_text
        if self._mcp_registry is not None and not self.private_chat_mode:
            try:
                tool_ctx = await self._mcp_registry.gather_tool_context(outbound_text)
                if tool_ctx:
                    outbound_text = f"{outbound_text}\n\n{tool_ctx}"
            except Exception as exc:
                logging.getLogger(__name__).debug("MCP tool context skipped: %s", exc)

        context = await asyncio.to_thread(
            self._memory.build_context,
            active_id,
            outbound_text,
            cached,
            max_context_tokens=self._provider.capabilities().context_length,
            include_profile=not self.private_chat_mode,
            include_memories=not self.private_chat_mode,
        )
        prompt_messages = context.to_prompt_messages(outbound_text)

        _, user_msg_task = self._optimistic.append_message_optimistic(
            conversation_id=active_id,
            role=MessageRole.USER,
            content=clean_text,
            parent_task=conv_task,
        )

        # Auto-title first-turn conversations with a clean single-line placeholder.
        if active_id > 0 and not cached:
            single_line = " ".join(clean_text.split())
            new_title = single_line[:48] + ("..." if len(single_line) > 48 else "")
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

        raw_assistant_text = "".join(chunks)
        todo_actions = parse_todo_action_tags(raw_assistant_text)
        assistant_text = strip_todo_action_tags(raw_assistant_text)
        if todo_actions and self._todo_svc is not None:
            for todo_title, due_ms in todo_actions:
                await asyncio.to_thread(
                    self._todo_svc.create_todo,
                    todo_title,
                    "",
                    due_ms,
                )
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
        if not self.private_chat_mode:
            await asyncio.to_thread(
                self._memory.extract_and_store_memories,
                redacted_user_text,
                saved_user_msg.id,
            )

        bg_provider = self._provider

        async def _post_turn_background() -> None:
            if not cached and assistant_text.strip():
                try:
                    title_prompt = [
                        PromptMessage(
                            role=MessageRole.SYSTEM,
                            content=(
                                "Generate a concise 3 to 5 word title for this conversation. "
                                "Reply with ONLY the title, no quotes, no markdown, one line."
                            ),
                        ),
                        PromptMessage(
                            role=MessageRole.USER,
                            content=f"User: {clean_text[:300]}\nAssistant: {assistant_text[:300]}",
                        ),
                    ]
                    raw_title = await bg_provider.complete_chat(title_prompt)
                    ai_title = " ".join(raw_title.strip().strip("\"'`").split())[:48]
                    if ai_title:
                        await asyncio.to_thread(self._conv_repo.rename, resolved_conv_id, ai_title)
                        for conv_item in self._optimistic.state.recent_conversations:
                            if conv_item.id == resolved_conv_id:
                                conv_item.title = ai_title
                                break
                except Exception as exc:
                    logging.getLogger(__name__).debug("AI title generation skipped: %s", exc)

            if not self.private_chat_mode:
                try:
                    await self._memory.extract_memories_with_ai(
                        redacted_user_text,
                        assistant_text,
                        saved_user_msg.id,
                        bg_provider,
                    )
                except Exception as exc:
                    logging.getLogger(__name__).debug(
                        "Background AI memory extraction skipped: %s", exc
                    )
                try:
                    await self._memory.maybe_refresh_summary(resolved_conv_id, bg_provider)
                except Exception as exc:
                    logging.getLogger(__name__).debug(
                        "Background summary refresh skipped: %s", exc
                    )

        bg_task = asyncio.create_task(_post_turn_background())
        self._background_tasks.add(bg_task)
        bg_task.add_done_callback(self._background_tasks.discard)
        return saved_assistant_msg


class TodoService:
    """Manage todo items, reminder notifications, and AI-assisted task rewriting."""

    def __init__(self, repo: TodoRepoProtocol) -> None:
        self._repo = repo

    def create_todo(
        self,
        title: str,
        notes: str = "",
        due_at_ms: int | None = None,
        priority: str = "normal",
    ) -> TodoItem:
        return self._repo.create(title=title, notes=notes, due_at_ms=due_at_ms, priority=priority)

    def list_todos(self, include_completed: bool = True) -> list[TodoItem]:
        return self._repo.list_all(include_completed=include_completed)

    def list_due_unreminded(self) -> list[TodoItem]:
        return self._repo.list_due_unreminded()

    def set_completed(self, todo_id: int, completed: bool) -> None:
        self._repo.set_completed(todo_id, completed)

    def mark_reminded(self, todo_id: int) -> None:
        self._repo.mark_reminded(todo_id)

    def delete_todo(self, todo_id: int) -> None:
        self._repo.delete(todo_id)

    async def rewrite_todo_with_ai(
        self,
        todo_id: int,
        raw_title: str,
        raw_notes: str,
        provider: AIProviderProtocol,
    ) -> TodoItem:
        """Ask AI to rewrite a rough todo into a crisp title and actionable steps."""
        prompt = [
            PromptMessage(
                role=MessageRole.SYSTEM,
                content=(
                    "Rewrite the user's rough task into a clear, concise todo title and short "
                    "actionable sub-steps. Reply strictly in the format:\n"
                    "TITLE: <short clear title>\n"
                    "NOTES: <1-3 concise bullet points>"
                ),
            ),
            PromptMessage(
                role=MessageRole.USER,
                content=f"Task: {raw_title}\nNotes: {raw_notes}",
            ),
        ]
        raw = (await provider.complete_chat(prompt)).strip()
        new_title = raw_title.strip()
        new_notes = raw_notes.strip()
        if "TITLE:" in raw:
            lines = raw.splitlines()
            title_line = next((ln for ln in lines if ln.startswith("TITLE:")), "")
            if title_line:
                new_title = title_line.split("TITLE:", 1)[1].strip() or new_title
            if "NOTES:" in raw:
                new_notes = raw.split("NOTES:", 1)[1].strip()
        elif raw:
            new_title = raw.splitlines()[0].strip()[:80]
            new_notes = "\n".join(raw.splitlines()[1:]).strip()
        self._repo.update(todo_id, new_title, new_notes, "normal")
        for item in self._repo.list_all():
            if item.id == todo_id:
                return item
        return TodoItem(id=todo_id, title=new_title, notes=new_notes)
