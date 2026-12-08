"""Tests for TodoService, global Summary Memories, MCP integrations, and Privacy controls."""

from __future__ import annotations

import time
from pathlib import Path

from coffee_ai_panel.application.memory import MemoryService
from coffee_ai_panel.application.ports import ProviderCapabilities
from coffee_ai_panel.application.privacy import (
    export_conversation_markdown,
    redact_outbound_secrets,
)
from coffee_ai_panel.application.services import TodoService
from coffee_ai_panel.domain.models import Message, MessageRole, PromptMessage
from coffee_ai_panel.infrastructure.db import (
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSummaryRepository,
)
from coffee_ai_panel.infrastructure.db.repositories import (
    SQLiteTodoRepository,
    SQLiteUserProfileRepository,
)
from coffee_ai_panel.infrastructure.mcp.registry import MCPIntegrationRegistry

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


class _RewriteProvider:
    @property
    def name(self) -> str:
        return "fake"

    @property
    def model(self) -> str:
        return "fake-1"

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(streaming=False, context_length=4096)

    def validate_config(self) -> None:
        return None

    async def stream_chat(self, messages: list[PromptMessage]):  # type: ignore[no-untyped-def]
        yield "ok"

    async def complete_chat(self, messages: list[PromptMessage]) -> str:
        return "TITLE: Finish SQLite migration\nNOTES: - Add tests\n- Run pytest"


async def test_todo_service_reminders_and_ai_rewrite(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "todos.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        repo = SQLiteTodoRepository(manager)
        svc = TodoService(repo)

        past_ms = int(time.time() * 1000) - 5000
        item = svc.create_todo("fix db thing", notes="later", due_at_ms=past_ms)
        due = svc.list_due_unreminded()
        assert len(due) == 1 and due[0].id == item.id

        svc.mark_reminded(item.id)
        assert svc.list_due_unreminded() == []

        rewritten = await svc.rewrite_todo_with_ai(
            item.id, item.title, item.notes, _RewriteProvider()
        )
        assert rewritten.title == "Finish SQLite migration"
        assert "Add tests" in rewritten.notes

        svc.set_completed(item.id, True)
        assert svc.list_todos(include_completed=False) == []
        svc.delete_todo(item.id)
        assert svc.list_todos() == []
    finally:
        manager.close_all()


def test_global_profile_summary_and_mcp_and_privacy(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "profile.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        msg_repo = SQLiteMessageRepository(manager)
        sum_repo = SQLiteSummaryRepository(manager)
        mem_repo = SQLiteMemoryRepository(manager)
        profile_repo = SQLiteUserProfileRepository(manager)

        mem_svc = MemoryService(msg_repo, sum_repo, mem_repo, profile_repo=profile_repo)
        mem_svc.set_user_profile_summary("Name: Adithyen\nStack: Python & GTK4")

        ctx = mem_svc.build_context(0, "Hello")
        prompts = ctx.to_prompt_messages("Hello")
        assert "About the user" in prompts[0].content
        assert "Adithyen" in prompts[0].content

        profile_repo.set("share_profile_memory", "0")
        ctx_private = mem_svc.build_context(0, "Hello")
        assert ctx_private.user_profile_summary == ""

        (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
        mcp = MCPIntegrationRegistry(profile_repo=profile_repo)
        mcp.set_enabled("file_manager", True)
        mcp.set_allowed_dir(str(tmp_path))
        assert "notes.txt" in mcp.list_scoped_files()
        assert any(i.id == "file_manager" and i.enabled for i in mcp.list_integrations())

        masked, count = redact_outbound_secrets("my key is sk-1234567890abcdef123456")
        assert count == 1
        assert "[REDACTED_SECRET]" in masked

        md = export_conversation_markdown(
            "Test Chat",
            [
                Message(1, 1, MessageRole.USER, "key gsk_abcdefghijklmnopqrstuvwxyz", 5, 1000),
                Message(2, 1, MessageRole.ASSISTANT, "Noted.", 2, 1001),
            ],
        )
        assert "[REDACTED_SECRET]" in md
        assert "gsk_abcdef" not in md
    finally:
        manager.close_all()


def test_parse_and_strip_todo_action_tags() -> None:
    from coffee_ai_panel.application.services import (
        parse_todo_action_tags,
        strip_todo_action_tags,
    )

    reply = (
        "Got it! I've set a reminder for tomorrow at 5 PM.\n"
        "[ADD_TODO: Complete class work | 2026-12-04T17:00]"
    )
    items = parse_todo_action_tags(reply)
    assert len(items) == 1
    assert items[0][0] == "Complete class work"
    assert items[0][1] is not None
    cleaned = strip_todo_action_tags(reply)
    assert cleaned == "Got it! I've set a reminder for tomorrow at 5 PM."


def test_default_migrations_dir_resolves_without_name_error() -> None:
    from coffee_ai_panel.ui.app import _default_migrations_dir

    resolved = _default_migrations_dir()
    assert resolved.name == "migrations"


async def test_mcp_search_triggers_and_symlink_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pytest

    manager = SQLiteConnectionManager(tmp_path / "mcp_guard.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        profile_repo = SQLiteUserProfileRepository(manager)
        mcp = MCPIntegrationRegistry(profile_repo=profile_repo)
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        (allowed / "ok.txt").write_text("hi", encoding="utf-8")
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        (allowed / "escape").symlink_to(outside)
        mcp.set_allowed_dir(str(allowed))

        listed = mcp.list_scoped_files()
        assert listed == ["ok.txt"]

        called_queries: list[str] = []

        async def _fake_lookup(query: str) -> str:
            called_queries.append(query)
            return "mocked result"

        monkeypatch.setattr(mcp, "_quick_web_lookup", _fake_lookup)
        assert await mcp.gather_tool_context("What happened in 2025 or today?") == ""
        assert await mcp.gather_tool_context("What is the current time?") == ""
        assert called_queries == []

        out = await mcp.gather_tool_context("@search latest news on Python")
        assert "mocked result" in out
        assert len(called_queries) == 1
    finally:
        manager.close_all()
