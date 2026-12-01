"""Libadwaita application wiring Clean Architecture layers and IPC lifecycle."""

from __future__ import annotations

import json
import logging
import os
import socket
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402

from mini_ai_panel.application.memory import MemoryService  # noqa: E402
from mini_ai_panel.application.optimistic import OptimisticStateCoordinator  # noqa: E402
from mini_ai_panel.application.services import (  # noqa: E402
    ChatService,
    ConversationService,
    SearchService,
)
from mini_ai_panel.domain.exceptions import ProviderError, SecretNotFoundError  # noqa: E402
from mini_ai_panel.infrastructure.db import (  # noqa: E402
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)
from mini_ai_panel.infrastructure.ipc import IPCServer  # noqa: E402
from mini_ai_panel.infrastructure.providers import create_provider  # noqa: E402
from mini_ai_panel.infrastructure.secrets import (  # noqa: E402
    SecretServiceStore,
    install_log_redaction,
)
from mini_ai_panel.ui.async_bridge import AsyncioGtkBridge  # noqa: E402
from mini_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402
from mini_ai_panel.ui.window import AssistantWindow  # noqa: E402

APP_ID = "io.github.mini-ai-panel"


def _default_data_dir() -> Path:
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / "mini-ai-panel"


def _default_config_dir() -> Path:
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_cfg) if xdg_cfg else Path.home() / ".config"
    return base / "mini-ai-panel"


def _default_migrations_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "migrations"


class AssistantApplication(Adw.Application):
    """Single-instance GTK4/Libadwaita application hosting the assistant panel."""

    def __init__(
        self,
        db_path: Path | None = None,
        migrations_dir: Path | None = None,
        start_hidden: bool = False,
    ) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self._db_path = db_path
        self._migrations_dir = migrations_dir
        self._start_hidden = start_hidden
        self._initial_activation = True
        self._db_manager: SQLiteConnectionManager | None = None
        self._bridge: AsyncioGtkBridge | None = None
        self._window: AssistantWindow | None = None
        self._ipc_server: IPCServer | None = None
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

    def _build_view_model(self, data_dir: Path) -> AssistantViewModel:
        assert self._db_manager is not None
        assert self._bridge is not None

        conv_repo = SQLiteConversationRepository(self._db_manager)
        msg_repo = SQLiteMessageRepository(self._db_manager)
        sum_repo = SQLiteSummaryRepository(self._db_manager)
        mem_repo = SQLiteMemoryRepository(self._db_manager)
        search_repo = SQLiteSearchRepository(self._db_manager)

        optimistic = OptimisticStateCoordinator(conv_repo, msg_repo)
        memory_svc = MemoryService(msg_repo, sum_repo, mem_repo)
        # Strictly store/read API keys via GNOME Keyring only (never local files).
        self._secret_store = SecretServiceStore(fallback_path=None, allow_env_fallback=False)
        conv_repo.prune(max_conversations=500)

        saved_provider, saved_model, saved_searches = self._load_settings_payload()
        default_provider = (
            "ollama"
            if (not self._has_secret("groq") and self._is_local_ollama_running())
            else "groq"
        )
        provider_name = (
            os.environ.get("MINI_AI_PANEL_PROVIDER") or saved_provider or default_provider
        )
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
        self._chat_svc = ChatService(optimistic, memory_svc, provider, conv_repo)

        vm = AssistantViewModel(
            conv_svc,
            search_svc,
            self._chat_svc,
            self._bridge,
            memory_service=memory_svc,
            on_configure_provider=self._configure_provider,
            on_check_secret=self._has_secret,
            on_delete_secret=self._delete_secret,
            initial_recent_searches=saved_searches,
            on_save_recent_searches=self._save_recent_searches,
        )
        vm.props.active_provider_name = provider.name
        vm.props.active_model_name = provider.model
        return vm

    def _load_settings_payload(self) -> tuple[str | None, str | None, list[str]]:
        if not self._settings_path.is_file():
            return None, None, []
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, None, []
        if not isinstance(data, dict):
            return None, None, []
        prov = data.get("provider")
        model = data.get("model")
        raw_searches = data.get("recent_searches")
        searches = (
            [str(s).strip() for s in raw_searches if isinstance(s, str) and s.strip()][:10]
            if isinstance(raw_searches, list)
            else []
        )
        return (
            str(prov).strip() if isinstance(prov, str) and prov.strip() else None,
            str(model).strip() if isinstance(model, str) and model.strip() else None,
            searches,
        )

    def _load_provider_settings(self) -> tuple[str | None, str | None]:
        prov, model, _ = self._load_settings_payload()
        return prov, model

    def _write_settings_dict(self, updates: dict[str, object]) -> None:
        try:
            existing: dict[str, object] = {}
            if self._settings_path.is_file():
                try:
                    parsed = json.loads(self._settings_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        existing = parsed
                except (OSError, ValueError):
                    existing = {}
            existing.update(updates)
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        except OSError as exc:
            logging.getLogger(__name__).warning("Failed to save settings: %s", exc)

    def _save_provider_settings(self, provider_name: str, model: str) -> None:
        self._write_settings_dict({"provider": provider_name, "model": model})

    def _save_recent_searches(self, searches: list[str]) -> None:
        self._write_settings_dict({"recent_searches": list(searches[:10])})

    @staticmethod
    def _is_local_ollama_running() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", 11434), timeout=0.15):
                return True
        except OSError:
            return False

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
        provider = create_provider(provider_name, self._secret_store, model=model)
        self._chat_svc.set_provider(provider)
        self._save_provider_settings(provider.name, provider.model)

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

        if self._window is None:
            self._window = AssistantWindow(self, self._vm)
        if self._start_hidden and self._initial_activation:
            self._initial_activation = False
            self._window.set_visible(False)
            return
        self._initial_activation = False
        self._window.present()

    def do_shutdown(self) -> None:
        """Stop IPC server, asyncio loop, and SQLite connections on exit."""
        if self._ipc_server is not None and self._bridge is not None:
            fut = self._bridge.submit(self._ipc_server.stop())
            try:
                fut.result(timeout=2.0)
            except Exception as exc:
                logging.getLogger(__name__).debug("IPC shutdown error: %s", exc)
        if self._bridge is not None:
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
            if self._window.is_visible() and self._window.is_active():
                self._window.set_visible(False)
            else:
                self._window.present()
        elif command == "new_conversation":
            self._vm.start_new_conversation()
            self._window.present()
        elif command == "quit":
            self._window.allow_close_exit()
            self._window.destroy()
            self.quit()
