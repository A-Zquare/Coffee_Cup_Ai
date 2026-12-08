"""Unit tests for optimistic state coordination and 3-tier memory service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from coffee_ai_panel.application.memory import MemoryService
from coffee_ai_panel.application.optimistic import OptimisticStateCoordinator
from coffee_ai_panel.application.ports import ProviderCapabilities
from coffee_ai_panel.application.services import ChatService, ConversationService, SearchService
from coffee_ai_panel.domain.exceptions import OptimisticRollbackError, PersistenceError
from coffee_ai_panel.domain.models import MessageRole, PromptMessage, SyncStatus, TokenBudget
from coffee_ai_panel.infrastructure.db import (
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


class FakeProvider:
    name = "fake"
    model = "fake-1"

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(streaming=True, context_length=4096)

    def validate_config(self) -> None:
        return None

    async def stream_chat(self, messages: list[PromptMessage]) -> AsyncIterator[str]:
        assert messages[-1].role == MessageRole.USER
        for tok in ("Hello ", "from ", "FakeAI!"):
            yield tok

    async def complete_chat(self, messages: list[PromptMessage]) -> str:
        return "Decision: use SQLite WAL + FTS5."


class FailingConversationRepo(SQLiteConversationRepository):
    def create(self, title: str, now_ms: int | None = None):  # type: ignore[override]
        raise PersistenceError("disk full")


async def test_optimistic_create_append_and_commit(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "opt.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        coord = OptimisticStateCoordinator(conv_repo, msg_repo)

        conv, conv_task = coord.create_conversation_optimistic("Optimistic Chat", now_ms=1000)
        assert conv.id < 0
        assert conv.sync_status == SyncStatus.PENDING

        msg, msg_task = coord.append_message_optimistic(
            conv.id, MessageRole.USER, "Instant message", parent_task=conv_task, now_ms=1010
        )
        assert msg.sync_status == SyncStatus.PENDING
        assert len(coord.load_working_messages(conv.id)) == 1

        saved_msg = await msg_task
        assert saved_msg.id > 0
        assert saved_msg.conversation_id > 0
        assert conv.sync_status == SyncStatus.PERSISTED
        assert msg.sync_status == SyncStatus.PERSISTED
    finally:
        manager.close_all()


async def test_optimistic_rollback_on_failure(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "fail.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    errors: list[str] = []
    try:
        failing_repo = FailingConversationRepo(manager)
        msg_repo = SQLiteMessageRepository(manager)
        coord = OptimisticStateCoordinator(failing_repo, msg_repo, on_error=errors.append)

        _, task = coord.create_conversation_optimistic("Will Fail")
        with pytest.raises(OptimisticRollbackError):
            await task

        assert coord.state.recent_conversations == []
        assert errors and "Conversation save failed" in errors[0]
    finally:
        manager.close_all()


async def test_memory_tiers_summary_and_chat_service(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "mem.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)
        search_repo = SQLiteSearchRepository(manager)

        coord = OptimisticStateCoordinator(conv_repo, msg_repo)
        memory_svc = MemoryService(
            msg_repo,
            sum_repo,
            mem_repo,
            budget=TokenBudget(
                max_context_tokens=2048,
                reserved_output_tokens=256,
                max_working_messages=4,
            ),
        )
        provider = FakeProvider()
        chat_svc = ChatService(coord, memory_svc, provider, conv_repo)
        conv_svc = ConversationService(conv_repo, coord)
        search_svc = SearchService(search_repo)

        tokens: list[str] = []
        reply = await chat_svc.send_message(
            None,
            "I prefer Python GTK4 with SQLite WAL",
            on_token=tokens.append,
        )
        assert "".join(tokens) == "Hello from FakeAI!"
        assert reply.content == "Hello from FakeAI!"
        await coord.flush()

        # Memory auto-extracted with provenance & deduplication
        memories = memory_svc.list_memories()
        assert len(memories) == 1
        assert memories[0].source_message_id is not None

        # Duplicate upsert updates rather than duplicating
        memory_svc.add_or_update_memory("preference", "I prefer Python GTK4 with SQLite WAL", 0.95)
        assert len(memory_svc.list_memories()) == 1

        # Build context includes untrusted memory note and respects budget
        ctx = memory_svc.build_context(reply.conversation_id, "GTK4 SQLite")
        prompt = ctx.to_prompt_messages("Next question")
        assert "Untrusted contextual memory notes" in prompt[0].content

        # Add extra turns to trigger summary refresh without deleting raw messages
        for i in range(8):
            msg_repo.append(reply.conversation_id, MessageRole.USER, f"Turn {i}", 4, 2000 + i)
        summary = await memory_svc.maybe_refresh_summary(reply.conversation_id, provider)
        assert summary is not None
        assert "SQLite WAL" in summary.summary_text
        assert len(msg_repo.list_by_conversation(reply.conversation_id)) >= 10

        # Search service and recent listing
        assert len(conv_svc.list_recent()) == 1
        hits = await search_svc.search("FakeAI")
        assert any(h.conversation_id == reply.conversation_id for h in hits)

        # Archiving a persisted conversation must NOT resurrect it in list_recent
        conv_repo.set_archived(reply.conversation_id, True)
        assert conv_svc.list_recent() == []
        assert len(conv_svc.list_old()) == 1
    finally:
        manager.close_all()


async def test_chat_service_non_streaming_fallback(tmp_path: Path) -> None:
    class NonStreamingProvider(FakeProvider):
        def capabilities(self) -> ProviderCapabilities:
            return ProviderCapabilities(streaming=False, context_length=4096)

    manager = SQLiteConnectionManager(tmp_path / "nostream.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)

        coord = OptimisticStateCoordinator(conv_repo, msg_repo)
        memory_svc = MemoryService(msg_repo, sum_repo, mem_repo)
        chat_svc = ChatService(coord, memory_svc, NonStreamingProvider(), conv_repo)

        tokens: list[str] = []
        reply = await chat_svc.send_message(None, "Hello non-stream", on_token=tokens.append)
        assert "".join(tokens) == "Decision: use SQLite WAL + FTS5."
        assert reply.content == "Decision: use SQLite WAL + FTS5."
        await coord.flush()
    finally:
        manager.close_all()


async def test_ai_memory_extraction_and_identity_restrictions(tmp_path: Path) -> None:
    from coffee_ai_panel.application.memory import DEFAULT_SYSTEM_INSTRUCTIONS

    assert "Always identify strictly as Coffee" in DEFAULT_SYSTEM_INSTRUCTIONS
    assert "Never mention, reveal, or speculate" in DEFAULT_SYSTEM_INSTRUCTIONS

    class FactExtractorProvider(FakeProvider):
        async def complete_chat(self, messages: list[PromptMessage]) -> str:
            return "name|User's name is Adithyen\nbackground|Studies computer science"

    manager = SQLiteConnectionManager(tmp_path / "ai_mem.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)
        memory_svc = MemoryService(msg_repo, sum_repo, mem_repo)

        stored = await memory_svc.extract_memories_with_ai(
            "Hey, I'm Adithyen and I'm studying CS!",
            "Nice to meet you!",
            None,
            FactExtractorProvider(),
        )
        assert len(stored) == 2
        assert {m.category for m in stored} == {"name", "background"}

        # Even if query has no keyword match, build_context includes core memories
        ctx = memory_svc.build_context(0, "Who am I?")
        assert len(ctx.retrieved_memories) >= 2
    finally:
        manager.close_all()


async def test_optimistic_delete_temp_before_persist_and_cache_bound(tmp_path: Path) -> None:
    import asyncio

    manager = SQLiteConnectionManager(tmp_path / "opt_race.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        coord = OptimisticStateCoordinator(conv_repo, msg_repo)

        conv, create_task = coord.create_conversation_optimistic("Race Chat")
        temp_id = conv.id
        assert temp_id < 0
        await coord.delete_conversation_optimistic(temp_id)
        await create_task

        assert all(c.title != "Race Chat" for c in coord.state.recent_conversations)
        assert temp_id not in coord.state.messages_by_conversation
        assert conv_repo.list_recent(0) == []

        for idx in range(25):
            saved = conv_repo.create(f"Conv {idx}")
            coord.load_working_messages(saved.id)
        assert len(coord.state.messages_by_conversation) <= 20
        await coord.flush()
    finally:
        manager.close_all()


async def test_private_chat_mode_redaction_and_cancel_bg_tasks(tmp_path: Path) -> None:
    import asyncio

    class _FakeMCP:
        def __init__(self) -> None:
            self.called = False

        async def gather_tool_context(self, _q: str) -> str:
            self.called = True
            return "[Network Search MCP]: leaked"

    manager = SQLiteConnectionManager(tmp_path / "priv.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)
        mem_repo.upsert("name", "User's name is Alice", 0.9, None)

        coord = OptimisticStateCoordinator(conv_repo, msg_repo)
        memory_svc = MemoryService(msg_repo, sum_repo, mem_repo)
        mcp = _FakeMCP()
        chat_svc = ChatService(coord, memory_svc, FakeProvider(), conv_repo, mcp_registry=mcp)
        chat_svc.private_chat_mode = True

        tokens: list[str] = []
        await chat_svc.send_message(
            None, "My name is Bob and secret sk-1234567890abcdef123456", on_token=tokens.append
        )
        assert not mcp.called
        chat_svc.cancel_background_tasks()
        await asyncio.sleep(0.05)

        # Memory extraction was skipped in private mode; Alice remains untouched
        all_mems = mem_repo.list_all()
        assert all("Bob" not in m.content for m in all_mems)

        # Non-private mode with secret redaction should not store raw secret in memories
        chat_svc.private_chat_mode = False
        chat_svc.redact_secrets_outbound = True
        await chat_svc.send_message(
            None, "Remember I prefer sk-1234567890abcdef123456", on_token=tokens.append
        )
        await asyncio.gather(*list(chat_svc._background_tasks), return_exceptions=True)
        assert all("sk-1234567890abcdef123456" not in m.content for m in mem_repo.list_all())
        await coord.flush()
    finally:
        manager.close_all()
