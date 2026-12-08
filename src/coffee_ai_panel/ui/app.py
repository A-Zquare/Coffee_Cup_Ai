"""Libadwaita application wiring Clean Architecture layers and IPC lifecycle."""

from __future__ import annotations

import ctypes
import gc
import json
import logging
import os
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402

from coffee_ai_panel.application.memory import MemoryService  # noqa: E402
from coffee_ai_panel.application.optimistic import OptimisticStateCoordinator  # noqa: E402
from coffee_ai_panel.application.services import (  # noqa: E402
    ChatService,
    ConversationService,
    SearchService,
    TodoService,
)
from coffee_ai_panel.domain.exceptions import ProviderError, SecretNotFoundError  # noqa: E402
from coffee_ai_panel.infrastructure.db import (  # noqa: E402
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)
from coffee_ai_panel.infrastructure.db.repositories import (  # noqa: E402
    SQLiteTodoRepository,
    SQLiteUserProfileRepository,
)
from coffee_ai_panel.infrastructure.ipc import IPCServer  # noqa: E402
from coffee_ai_panel.infrastructure.mcp.registry import MCPIntegrationRegistry  # noqa: E402
from coffee_ai_panel.infrastructure.providers import create_provider  # noqa: E402
from coffee_ai_panel.infrastructure.secrets import (  # noqa: E402
    SecretServiceStore,
    install_log_redaction,
)
from coffee_ai_panel.ui.async_bridge import AsyncioGtkBridge  # noqa: E402
from coffee_ai_panel.ui.tray import StatusNotifierTray  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402
from coffee_ai_panel.ui.window import AssistantWindow  # noqa: E402

APP_ID = "io.github.coffe-cup-ai"


def _default_data_dir() -> Path:
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / "coffe-cup-ai"


def _default_config_dir() -> Path:
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg) if xdg_cfg else Path.home() / ".config"
    return base / "coffe-cup-ai"


def _default_migrations_dir() -> Path:
    pkg_local = Path(__file__).resolve().parents[3] / "migrations"
    for candidate in (
        pkg_local,
        Path("/app/share/coffe-cup-ai-migrations"),
        Path("/usr/share/coffee-ai-panel/migrations"),
        Path(sys.prefix) / "share" / "coffe-cup-ai-migrations",
    ):
        if candidate.is_dir():
            return candidate
    return pkg_local


class AssistantApplication(Adw.Application):
    """Single-instance GTK4/Libadwaita application hosting the assistant panel."""

    def __init__(
        self,
        db_path: Path | None = None,
        migrations_dir: Path | None = None,
        start_hidden: bool = False,
        application_id: str = APP_ID,
    ) -> None:
        super().__init__(application_id=application_id, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self._db_path = db_path
        self._migrations_dir = migrations_dir
        self._start_hidden = start_hidden
        self._initial_activation = True
        self._last_toggle_ts = 0.0
        self._todo_timer_id: int = 0
        self._db_manager: SQLiteConnectionManager | None = None
        self._bridge: AsyncioGtkBridge | None = None
        self._window: AssistantWindow | None = None
        self._ipc_server: IPCServer | None = None
        self._tray: StatusNotifierTray | None = None
        self._vm: AssistantViewModel | None = None
        self._chat_svc: ChatService | None = None
        self._secret_store: SecretServiceStore | None = None
        self._settings_path = (
            db_path.parent / "settings.json"
            if db_path is not None
            else _default_config_dir() / "settings.json"
        )

    def do_startup(self) -> None:
        """Initialize DB, migrations, worker loop, and ViewModel only in primary instance."""
        Adw.Application.do_startup(self)
        install_log_redaction(logging.getLogger())

        data_dir = _default_data_dir()
        self._db_manager = SQLiteConnectionManager(self._db_path or (data_dir / "assistant.db"))
        MigrationRunner(
            self._db_manager, self._migrations_dir or _default_migrations_dir()
        ).apply_pending()

        self._bridge = AsyncioGtkBridge()
        self._vm = self._build_view_model(data_dir)
        self._register_actions()
        self.hold()

    def _register_actions(self) -> None:
        for cmd in ("toggle", "hide", "new_conversation", "quit"):
            act = Gio.SimpleAction.new(cmd, None)
            act.connect("activate", lambda _a, _p, c=cmd: self._dispatch_ipc_on_main(c))
            self.add_action(act)

    def _build_view_model(self, data_dir: Path) -> AssistantViewModel:
        assert self._db_manager is not None
        assert self._bridge is not None

        conv_repo = SQLiteConversationRepository(self._db_manager)
        msg_repo = SQLiteMessageRepository(self._db_manager)
        sum_repo = SQLiteSummaryRepository(self._db_manager)
        mem_repo = SQLiteMemoryRepository(self._db_manager)
        search_repo = SQLiteSearchRepository(self._db_manager)
        todo_repo = SQLiteTodoRepository(self._db_manager)
        profile_repo = SQLiteUserProfileRepository(self._db_manager)

        optimistic = OptimisticStateCoordinator(conv_repo, msg_repo)
        memory_svc = MemoryService(msg_repo, sum_repo, mem_repo, profile_repo=profile_repo)
        todo_svc = TodoService(todo_repo)
        mcp_registry = MCPIntegrationRegistry(profile_repo=profile_repo)
        # Prefer GNOME Keyring; fall back to 0600 Fernet-encrypted file if Keyring is unavailable.
        fallback_secrets = (
            self._db_path.parent / "secrets.enc"
            if self._db_path is not None
            else _default_config_dir() / "secrets.enc"
        )
        self._secret_store = SecretServiceStore(
            fallback_path=fallback_secrets,
            allow_env_fallback=False,
            use_keyring=False,
        )
        conv_repo.prune(max_conversations=500)

        saved_provider, saved_model = self._load_provider_settings()
        if saved_provider == "groq" and saved_model in (
            "llama-3.1-8b-instant",
            "llama-3.3-70b-versatile",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "qwen/qwen3-32b",
        ):
            saved_model = "openai/gpt-oss-20b"
        provider_name = os.environ.get("MINI_AI_PANEL_PROVIDER") or saved_provider or "groq"
        model_name = os.environ.get("MINI_AI_PANEL_MODEL") or saved_model
        try:
            provider = create_provider(provider_name, self._secret_store, model=model_name)
        except ProviderError as exc:
            logging.getLogger(__name__).warning(
                "Invalid provider %r (%s); using groq", provider_name, exc
            )
            provider = create_provider("groq", self._secret_store, model=None)

        conv_svc = ConversationService(conv_repo, optimistic)
        search_svc = SearchService(search_repo)
        self._chat_svc = ChatService(
            optimistic,
            memory_svc,
            provider,
            conv_repo,
            mcp_registry=mcp_registry,
            todo_service=todo_svc,
        )
        self._chat_svc.redact_secrets_outbound = (
            profile_repo.get("redact_secrets_outbound", "1") != "0"
        )
        self._todo_svc = todo_svc

        vm = AssistantViewModel(
            conv_svc,
            search_svc,
            self._chat_svc,
            self._bridge,
            memory_service=memory_svc,
            on_configure_provider=self._configure_provider,
            on_check_secret=self._has_secret,
            on_delete_secret=self._delete_secret,
            todo_service=todo_svc,
            profile_repo=profile_repo,
            mcp_registry=mcp_registry,
        )
        vm.props.active_provider_name = provider.name
        vm.props.active_model_name = provider.model
        self._todo_timer_id = GLib.timeout_add_seconds(30, self._check_todo_reminders)
        return vm

    def _check_todo_reminders(self) -> bool:
        todo_svc = getattr(self, "_todo_svc", None)
        if todo_svc is None:
            return True
        try:
            for item in todo_svc.list_due_unreminded():
                notif = Gio.Notification.new(f"Coffee Reminder: {item.title}")
                if item.notes:
                    notif.set_body(item.notes[:140])
                self.send_notification(f"todo-{item.id}", notif)
                todo_svc.mark_reminded(item.id)
        except Exception as exc:
            logging.getLogger(__name__).debug("Todo reminder check skipped: %s", exc)
        return True

    def _load_provider_settings(self) -> tuple[str | None, str | None]:
        if not self._settings_path.is_file():
            return None, None
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, None
        if not isinstance(data, dict):
            return None, None
        prov = data.get("provider")
        model = data.get("model")
        return (
            str(prov).strip() if isinstance(prov, str) and prov.strip() else None,
            str(model).strip() if isinstance(model, str) and model.strip() else None,
        )

    def _save_provider_settings(self, provider_name: str, model: str) -> None:
        try:
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"provider": provider_name, "model": model}
            self._settings_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            logging.getLogger(__name__).warning("Failed to save provider settings: %s", exc)

    def _has_secret(self, provider_name: str) -> bool:
        if self._secret_store is None:
            return False
        try:
            return bool(self._secret_store.get_secret(provider_name).strip())
        except SecretNotFoundError:
            return False

    def _delete_secret(self, provider_name: str) -> None:
        if self._secret_store is not None:
            self._secret_store.delete_secret(provider_name)

    def _configure_provider(
        self, provider_name: str, model: str | None, api_key: str | None
    ) -> None:
        if self._secret_store is None or self._chat_svc is None:
            return
        if api_key:
            self._secret_store.set_secret(provider_name, api_key)
        old_provider = getattr(self._chat_svc, "_provider", None)
        provider = create_provider(provider_name, self._secret_store, model=model)
        self._chat_svc.set_provider(provider)
        self._save_provider_settings(provider.name, provider.model)
        aclose = getattr(old_provider, "aclose", None)
        if callable(aclose) and self._bridge is not None:
            self._bridge.submit(aclose())

    def do_activate(self) -> None:
        """Show or raise the panel window and start the IPC listener once."""
        if self._bridge is None or self._vm is None:
            self.do_startup()
        assert self._bridge is not None
        assert self._vm is not None

        self._bridge.start()
        if self._ipc_server is None:
            self._ipc_server = IPCServer(on_command=self._handle_ipc_command)
            self._bridge.submit(self._ipc_server.start())
        is_gnome = "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if not is_gnome and self._tray is None:
            self._tray = StatusNotifierTray(on_command=self._dispatch_ipc_on_main)
            self._tray.start()
            self._vm.connect(
                "notify::is-busy",
                lambda vm, _p: (
                    self._tray.set_thinking(bool(vm.props.is_busy))
                    if self._tray is not None
                    else None
                ),
            )

        if self._window is None:
            self._window = AssistantWindow(self, self._vm)
        if self._start_hidden and self._initial_activation:
            self._initial_activation = False
            self._window.set_visible(False)
            return
        self._initial_activation = False
        self._window.set_visible(True)
        self._window.present()

    def do_shutdown(self) -> None:
        """Stop tray icon, IPC server, HTTP clients, asyncio loop, and SQLite connections."""
        if self._todo_timer_id:
            GLib.source_remove(self._todo_timer_id)
            self._todo_timer_id = 0
        if self._tray is not None:
            self._tray.stop()
            self._tray = None
        if self._bridge is not None:
            if self._chat_svc is not None:
                provider = getattr(self._chat_svc, "_provider", None)
                aclose = getattr(provider, "aclose", None)
                if callable(aclose):
                    try:
                        self._bridge.submit(aclose()).result(timeout=1.5)
                    except Exception as exc:
                        logging.getLogger(__name__).debug("Provider HTTP close error: %s", exc)
            if self._ipc_server is not None:
                fut = self._bridge.submit(self._ipc_server.stop())
                try:
                    fut.result(timeout=2.0)
                except Exception as exc:
                    logging.getLogger(__name__).debug("IPC shutdown error: %s", exc)
            self._bridge.stop()
        if self._db_manager is not None:
            self._db_manager.close_all()
        Adw.Application.do_shutdown(self)

    def _handle_ipc_command(self, command: str) -> None:
        if self._bridge is not None:
            self._bridge.run_on_main(self._dispatch_ipc_on_main, command)

    def _dispatch_ipc_on_main(self, command: str) -> None:
        if self._window is None or self._vm is None:
            return
        if command == "toggle":
            now = time.monotonic()
            if now - self._last_toggle_ts < 0.25:
                return
            self._last_toggle_ts = now
            if self._window.is_visible():
                self._window.set_visible(False)
            else:
                self._window.set_visible(True)
                self._window.present()
        elif command == "hide":
            if self._window.is_visible():
                self._window.set_visible(False)
        elif command == "new_conversation":
            self._vm.start_new_conversation()
            self._window.present()
        elif command == "quit":
            self._window.allow_close_exit()
            self._window.destroy()
            self.release()
            self.quit()

    def _trim_memory(self) -> None:
        """Release idle SQLite cache pages, Python objects, and glibc heap arenas."""
        if self._db_manager is not None:
            try:
                conn = self._db_manager.get_connection()
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                conn.execute("PRAGMA shrink_memory")
            except Exception as exc:
                logging.getLogger(__name__).debug("SQLite shrink_memory skipped: %s", exc)
        gc.collect()
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception as exc:
            logging.getLogger(__name__).debug("malloc_trim skipped: %s", exc)
