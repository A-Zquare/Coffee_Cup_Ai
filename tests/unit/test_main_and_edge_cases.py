"""Additional line-by-line tests for main, memory, optimistic, DB, IPC, and UI edge cases."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GLib  # noqa: E402

import mini_ai_panel.main as main_mod  # noqa: E402
from mini_ai_panel.application.memory import MemoryService  # noqa: E402
from mini_ai_panel.application.optimistic import (  # noqa: E402
    OptimisticStateCoordinator,
    estimate_tokens,
)
from mini_ai_panel.domain.exceptions import (  # noqa: E402
    IPCError,
    MigrationError,
    OptimisticRollbackError,
    PersistenceError,
)
from mini_ai_panel.domain.models import (  # noqa: E402
    Conversation,
    LongTermMemory,
    MessageRole,
    TokenBudget,
)
from mini_ai_panel.infrastructure.db import (  # noqa: E402
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)
from mini_ai_panel.infrastructure.ipc import IPCServer, send_ipc_command  # noqa: E402
from mini_ai_panel.ui.app import AssistantApplication  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def test_main_sanitize_env_and_hidden_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GTK_PATH", "/snap/code/current/usr/lib/gtk")
    monkeypatch.setenv("SNAP", "/snap/code/1")
    monkeypatch.setenv("GTK_MODULES", "gail:atk-bridge")
    monkeypatch.setenv("XDG_DATA_DIRS_VSCODE_SNAP_ORIG", "/usr/share")

    main_mod._sanitize_snap_gtk_env()
    assert "GTK_PATH" not in main_mod.os.environ
    assert "GTK_MODULES" not in main_mod.os.environ
    assert main_mod.os.environ["XDG_DATA_DIRS"] == "/usr/share"

    captured: dict[str, Any] = {}

    class _FakeApp:
        def __init__(self, start_hidden: bool = False) -> None:
            captured["start_hidden"] = start_hidden

        def run(self, argv: list[str]) -> int:
            captured["argv"] = argv
            return 0

    fake_ui_app = ModuleType("mini_ai_panel.ui.app")
    fake_ui_app.AssistantApplication = _FakeApp  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mini_ai_panel.ui.app", fake_ui_app)

    rc = main_mod.main(["mini-ai-panel", "--hidden"])
    assert rc == 0
    assert captured["start_hidden"] is True
    assert captured["argv"] == ["mini-ai-panel"]


async def test_db_error_paths_memory_edge_cases_and_optimistic_rollback(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "edge.db")
    with pytest.raises(MigrationError):
        MigrationRunner(manager, tmp_path / "missing_migrations").apply_pending()

    mig_dir = tmp_path / "migs"
    mig_dir.mkdir()
    (mig_dir / "README.txt").write_text("ignore me", encoding="utf-8")
    (mig_dir / "0001_init.sql").write_text(
        (MIGRATIONS_DIR / "0001_init.sql").read_text(encoding="utf-8"), encoding="utf-8"
    )
    assert MigrationRunner(manager, mig_dir).apply_pending() == [1]

    with pytest.raises(PersistenceError), manager.transaction() as conn:
        conn.execute("INSERT INTO nonexistent_table VALUES (1)")

    conv_repo = SQLiteConversationRepository(manager)
    msg_repo = SQLiteMessageRepository(manager)
    sum_repo = SQLiteSummaryRepository(manager)
    mem_repo = SQLiteMemoryRepository(manager)
    search_repo = SQLiteSearchRepository(manager)

    assert estimate_tokens("   ") == 0
    assert search_repo.search("   ") == []
    assert mem_repo.search_relevant("   ") == []

    conv = conv_repo.create("Edge Chat", now_ms=1000)
    conv_repo.touch(conv.id, now_ms=2000)
    m1 = msg_repo.append(conv.id, MessageRole.USER, "My name is Alex", 4, 2100)
    mem = mem_repo.upsert("profile", "My name is Alex", 0.9, m1.id, now_ms=2200)
    mem_repo.update(mem.id, "profile", "My name is Alex Linux", 0.95)
    assert mem_repo.list_all()[0].content == "My name is Alex Linux"
    mem_repo.delete(mem.id)
    assert mem_repo.list_all() == []

    memory_svc = MemoryService(
        msg_repo,
        sum_repo,
        mem_repo,
        budget=TokenBudget(max_context_tokens=512, reserved_output_tokens=128),
    )
    memory_svc.auto_memory_enabled = False
    assert memory_svc.extract_and_store_memories("I prefer dark mode", m1.id) == []
    memory_svc.auto_memory_enabled = True
    assert memory_svc.extract_and_store_memories("   ", m1.id) == []

    class _FailingMsgRepo(SQLiteMessageRepository):
        def append(self, *args: Any, **kwargs: Any):  # type: ignore[override]
            raise PersistenceError("write failed")

    class _FailingConvRepo(SQLiteConversationRepository):
        def delete(self, conversation_id: int) -> None:
            raise PersistenceError("delete blocked")

    errors: list[str] = []
    coord = OptimisticStateCoordinator(
        _FailingConvRepo(manager), _FailingMsgRepo(manager), errors.append
    )
    await coord.flush()
    msg_repo.append(conv.id, MessageRole.ASSISTANT, "Reply", 2, 2300)
    c_local = Conversation(conv.id, "Edge Chat", 1000, 2000, False, "")
    coord.state.recent_conversations.append(c_local)

    _, fail_msg_task = coord.append_message_optimistic(conv.id, MessageRole.USER, "Boom")
    with pytest.raises(OptimisticRollbackError):
        await fail_msg_task
    assert any("Message save failed" in e for e in errors)

    with pytest.raises(PersistenceError):
        await coord.delete_conversation_optimistic(conv.id)
    assert any("Delete failed" in e for e in errors)

    c2 = conv_repo.create("Archive Me", now_ms=3000)
    conv_repo.set_archived(c2.id, True)
    assert conv_repo.delete_old(cutoff_ms=2500) >= 1
    c3 = conv_repo.create("Recent Delete Me", now_ms=4000)
    conv_repo.set_archived(c3.id, False)
    assert conv_repo.delete_recent(cutoff_ms=3500) >= 1
    manager.close_all()


async def test_ipc_error_and_stale_lock_handling(tmp_path: Path) -> None:
    sock = tmp_path / "app.sock"
    lock = tmp_path / "app.lock"
    lock.write_text("999999", encoding="utf-8")

    with pytest.raises(IPCError):
        send_ipc_command("ping", socket_path=sock)

    srv = IPCServer(lambda _cmd: None, socket_path=sock, lock_path=lock)
    await srv.start()
    try:
        reader, writer = await asyncio.open_unix_connection(str(sock))
        writer.write(b'{"type":"unknown_cmd"}\n')
        await writer.drain()
        resp = json.loads((await reader.readline()).decode("utf-8"))
        assert resp["type"] == "error"
        writer.close()
        await writer.wait_closed()

        reader2, writer2 = await asyncio.open_unix_connection(str(sock))
        writer2.write(b"not-json\n")
        await writer2.drain()
        resp2 = json.loads((await reader2.readline()).decode("utf-8"))
        assert resp2["type"] == "error"
        writer2.close()
        await writer2.wait_closed()
    finally:
        await srv.stop()


def test_hidden_startup_settings_delete_and_memory_ui(tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{corrupt", encoding="utf-8")

    app = AssistantApplication(
        db_path=tmp_path / "hidden.db",
        migrations_dir=MIGRATIONS_DIR,
        start_hidden=True,
    )
    app.register(None)
    app.do_activate()
    try:
        assert app._window is not None
        assert app._window.is_visible() is False
        assert app._load_provider_settings() == (None, None)
        app._save_provider_settings("groq", "llama-3.1-8b-instant")
        assert app._load_provider_settings() == ("groq", "llama-3.1-8b-instant")

        win = app._window
        vm = app._vm
        assert vm is not None

        # Open settings via Ctrl+, shortcut and exercise memories & error toast
        assert win._on_key_pressed(None, Gdk.KEY_comma, 0, Gdk.ModifierType.CONTROL_MASK) is True  # type: ignore[arg-type]
        assert win._settings_dialog is not None
        vm.long_term_memories = [LongTermMemory(1, "pref", "Prefers Ubuntu", 0.9, None, 1000, 1000)]
        win._refresh_memories_ui()
        assert win._memory_list is not None and win._memory_list.get_first_child() is not None
        vm.props.error_text = "Missing API key for provider 'groq'"
        vm.record_search("python files")
        vm.record_search("gtk4 panel")
        assert vm.recent_searches == ["gtk4 panel", "python files"]
        assert app._load_settings_payload()[2] == ["gtk4 panel", "python files"]
        win._on_recent_search_clicked(win.clear_search_button, "python files")
        assert win.search_entry.get_text() == "python files"
        win._on_clear_search_clicked(win.clear_search_button)
        assert win.search_entry.get_text() == ""
        vm.remove_recent_search("gtk4 panel")
        assert vm.recent_searches == ["python files"]
        vm.clear_recent_searches()
        assert vm.recent_searches == []
        vm.archive_conversation(999, archived=True)
        vm.clear_old_conversations()
        vm.clear_recent_conversations()
        vm.run_search("")
        assert vm.search_hits == []
        vm.delete_conversation(999)
        win._settings_dialog.close()
        GLib.MainContext.default().iteration(False)
    finally:
        app._dispatch_ipc_on_main("quit")
        app.do_shutdown()
