"""UI, ViewModel, AsyncioGtkBridge, and AssistantApplication tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib  # noqa: E402

from coffee_ai_panel.application.optimistic import OptimisticStateCoordinator  # noqa: E402
from coffee_ai_panel.domain.models import (  # noqa: E402
    Conversation,
    ConversationBucket,
    Message,
    MessageRole,
    SearchHit,
)
from coffee_ai_panel.infrastructure.db import (  # noqa: E402
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMessageRepository,
)
from coffee_ai_panel.ui.app import AssistantApplication  # noqa: E402
from coffee_ai_panel.ui.async_bridge import AsyncioGtkBridge  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402
from coffee_ai_panel.ui.window import AssistantWindow  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


class _InlineBridge:
    """Test bridge safely executing coroutines even when nested inside another run."""

    def submit(self, coro: Coroutine[Any, Any, Any]) -> Future[Any]:
        fut: Future[Any] = Future()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None and loop.is_running():
            task = loop.create_task(coro)
            task.add_done_callback(lambda t: fut.set_result(t.result()))
            return fut

        try:
            res = asyncio.run(coro)
            fut.set_result(res)
        except Exception as exc:
            fut.set_exception(exc)
        return fut

    @staticmethod
    def run_on_main(callback: Callable[..., object], *args: Any) -> None:
        callback(*args)


class _FakeConvService:
    def __init__(self) -> None:
        self.recent = [Conversation(1, "Recent Topic", 1000, 2000, False, "Latest message")]
        self.old = [Conversation(2, "Old Topic", 100, 200, True, "Archived message")]
        self.created_count = 0

    def new_conversation(self, title: str = "New Conversation"):  # type: ignore[no-untyped-def]
        self.created_count += 1
        conv = Conversation(10 + self.created_count, title, 3000, 3000, False, "")

        async def _done() -> Conversation:
            return conv

        return conv, asyncio.create_task(_done())

    def list_recent(self, limit: int = 30, offset: int = 0) -> list[Conversation]:
        return self.recent

    def list_old(self, limit: int = 30, offset: int = 0) -> list[Conversation]:
        return self.old

    def load_messages(self, conversation_id: int) -> list[Message]:
        return [
            Message(1, conversation_id, MessageRole.USER, "Hi", 1, 1000),
            Message(2, conversation_id, MessageRole.ASSISTANT, "Hello!", 2, 1001),
        ]


class _FakeSearchService:
    async def search(self, query: str, limit: int = 25) -> list[SearchHit]:
        return [
            SearchHit(
                source_type="message",
                record_id=5,
                conversation_id=1,
                title="Recent Topic",
                snippet=f"Matched [{query}]",
                rank=-1.0,
                created_at_ms=2000,
            )
        ]


class _FakeChatService:
    async def send_message(  # type: ignore[no-untyped-def]
        self,
        conversation_id: int | None,
        user_text: str,
        on_token: Callable[[str], None],
        on_conversation_ready: Callable[[int], None] | None = None,
    ) -> Message:
        if on_conversation_ready is not None:
            on_conversation_ready(conversation_id or 1)
        for tok in ("rm -rf /", " (shown as text only)"):
            on_token(tok)
        return Message(99, conversation_id or 1, MessageRole.ASSISTANT, "done", 4, 4000)


def _flush_gtk() -> None:
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)


def test_viewmodel_buttons_search_shortcuts_and_malicious_text() -> None:
    bridge = _InlineBridge()
    vm = AssistantViewModel(
        _FakeConvService(),  # type: ignore[arg-type]
        _FakeSearchService(),  # type: ignore[arg-type]
        _FakeChatService(),  # type: ignore[arg-type]
        bridge,  # type: ignore[arg-type]
    )

    app = Adw.Application(application_id="io.github.mini_ai_panel.test")
    app.register(None)
    win = AssistantWindow(app, vm)
    try:
        assert win.get_default_size() == (520, 680)
        assert win.new_button.get_label() == "New"
        assert win.recent_button.get_label() == "Recent"
        assert win.old_button.get_label() == "Chats"
        assert win.search_button.get_label() == "Search"

        # Clicking Recent drops open Recent list, clicking again closes it
        win.recent_button.emit("clicked")
        _flush_gtk()
        assert vm.props.dropdown_open is True
        assert vm.props.active_tab == ConversationBucket.RECENT.value
        assert len(vm.recent_conversations) == 1
        win.recent_button.emit("clicked")
        assert vm.props.dropdown_open is False

        # Clicking Old opens Old list, clicking again closes
        win.old_button.emit("clicked")
        _flush_gtk()
        assert vm.props.dropdown_open is True
        assert vm.props.active_tab == ConversationBucket.OLD.value
        assert len(vm.old_conversations) == 2
        win.old_button.emit("clicked")
        assert vm.props.dropdown_open is False

        # Clicking Search with empty input shows prompt hint and does not add to Recent
        conv_svc_before = win._vm._conv_svc.created_count  # type: ignore[attr-defined]
        win.search_button.emit("clicked")
        _flush_gtk()
        assert vm.props.active_tab == ConversationBucket.SEARCH.value
        assert vm.search_hits == []
        first_search_row = win.search_list["list"].get_first_child()
        assert first_search_row is not None
        assert "Type to search" in first_search_row.get_child().get_label()  # type: ignore[union-attr]
        vm.run_search("sqlite")
        assert len(vm.search_hits) == 1
        vm.select_conversation(1, "Recent Topic")
        assert vm.props.active_conversation_id == 1

        # Keyboard shortcuts: Ctrl+K opens search, Escape closes dropdown, Ctrl+N starts clean draft
        assert win._on_key_pressed(None, Gdk.KEY_k, 0, Gdk.ModifierType.CONTROL_MASK) is True  # type: ignore[arg-type]
        assert vm.props.active_tab == ConversationBucket.SEARCH.value
        assert win._on_key_pressed(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0)) is True  # type: ignore[arg-type]
        assert vm.props.dropdown_open is False
        assert win._on_key_pressed(None, Gdk.KEY_n, 0, Gdk.ModifierType.CONTROL_MASK) is True  # type: ignore[arg-type]
        assert vm.props.active_tab == ConversationBucket.NEW.value
        assert vm.props.active_conversation_id == 0
        assert win._vm._conv_svc.created_count == conv_svc_before  # type: ignore[attr-defined]

        # Send prompt with malicious model fixture rendered safely as text
        win.prompt_entry.set_text("Explain safety")
        assert (
            win._on_key_pressed(None, Gdk.KEY_Return, 0, Gdk.ModifierType.CONTROL_MASK) is True  # type: ignore[arg-type]
        )
        _flush_gtk()
        text = win.get_transcript_text()
        assert "rm -rf / (shown as text only)" in text
        assert vm.props.is_busy is False

        # Close hides window rather than destroying unless allow_close_exit() called
        assert win._on_close_request(win) is True
        win.allow_close_exit()
        assert win._on_close_request(win) is False

        # Settings & Memory dialog opens cleanly and reflects provider/model updates
        configured: list[tuple[str, str | None, str | None]] = []
        vm._on_configure_provider = lambda p, m, k: configured.append((p, m, k))
        vm._on_check_secret = lambda p: p == "nvidia-nim"
        win.settings_button.emit("clicked")
        _flush_gtk()
        assert win._settings_dialog is not None
        vm.configure_provider("nvidia-nim", "mistralai/mistral-7b-instruct-v0.3", None)
        assert vm.props.active_provider_name == "nvidia-nim"
        assert vm.props.active_model_name == "mistralai/mistral-7b-instruct-v0.3"
        assert vm.has_provider_secret("nvidia-nim") is True
        assert configured[-1] == ("nvidia-nim", "mistralai/mistral-7b-instruct-v0.3", None)
        win._settings_dialog.close()

        # Pagination, auto-memory, and cancel stream controls
        vm.load_more_recent()
        vm.load_more_old()
        vm.set_auto_memory(False)
        assert vm.props.auto_memory_enabled is False
        vm.cancel_stream()
        assert vm.props.is_busy is False
    finally:
        win.destroy()


def test_asyncio_gtk_bridge_and_application_lifecycle(tmp_path: Path) -> None:
    bridge = AsyncioGtkBridge()
    bridge.start()
    try:

        async def _add(a: int, b: int) -> int:
            return a + b

        assert bridge.submit(_add(2, 3)).result(timeout=2.0) == 5
        ran: list[str] = []
        bridge.run_on_main(ran.append, "ok")
        _flush_gtk()
        assert ran == ["ok"]
    finally:
        bridge.stop()

    app = AssistantApplication(
        db_path=tmp_path / "app.db",
        migrations_dir=MIGRATIONS_DIR,
        application_id="io.github.coffe-cup-ai.lifecycle-test",
    )
    app.register(None)
    app.do_activate()
    try:
        assert app._window is not None
        app._configure_provider("nvidia-nim", "meta/llama-3.1-8b-instruct", None)
        loaded_provider, loaded_model = app._load_provider_settings()
        assert loaded_provider == "nvidia-nim"
        assert loaded_model == "meta/llama-3.1-8b-instruct"
        app._dispatch_ipc_on_main("new_conversation")
        app._dispatch_ipc_on_main("toggle")
        app._dispatch_ipc_on_main("quit")
    finally:
        app.do_shutdown()


async def test_optimistic_delete_persists(tmp_path: Path) -> None:
    manager = SQLiteConnectionManager(tmp_path / "del.db")
    MigrationRunner(manager, MIGRATIONS_DIR).apply_pending()
    try:
        conv_repo = SQLiteConversationRepository(manager)
        msg_repo = SQLiteMessageRepository(manager)
        coord = OptimisticStateCoordinator(conv_repo, msg_repo)

        conv, conv_task = coord.create_conversation_optimistic("Temp")
        saved = await conv_task
        del_task = coord.delete_conversation_optimistic(saved.id)
        await del_task
        assert conv_repo.get(saved.id) is None
        assert conv.id == saved.id
    finally:
        manager.close_all()


def test_coffee_pet_pour_loader_and_structured_markdown() -> None:
    import cairo
    from gi.repository import Gtk

    from coffee_ai_panel.ui.coffee_pet import CoffeePetWidget, CoffeePourLoader
    from coffee_ai_panel.ui.window import _populate_structured_body

    pet = CoffeePetWidget()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 48, 48)
    cr = cairo.Context(surface)
    for mood in ("idle", "thinking", "happy", "sleepy", "error"):
        pet.set_state(mood)
        pet._on_tick()
        pet._on_draw(pet, cr, 44, 44)

    loader = CoffeePourLoader()
    loader._on_tick()
    loader._on_draw(loader, cr, 170, 38)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    md = (
        "# Heading\n"
        "- bullet **bold** `code`\n\n"
        "| Col A | Col B |\n"
        "|---|---|\n"
        "| 1 | 2 |\n\n"
        "```python\nprint('hi')\n```\n"
    )
    _populate_structured_body(box, md)
    assert box.get_first_child() is not None
