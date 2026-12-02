"""Lightweight Windows Qt6/PySide6 system-tray popup sharing the Clean Architecture core."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from coffee_ai_panel.application.memory import MemoryService
from coffee_ai_panel.application.optimistic import OptimisticStateCoordinator
from coffee_ai_panel.application.services import ChatService, ConversationService, SearchService
from coffee_ai_panel.domain.exceptions import ProviderError, SecretNotFoundError
from coffee_ai_panel.domain.models import PROVIDER_CATALOG, MessageRole
from coffee_ai_panel.infrastructure.db import (
    MigrationRunner,
    SQLiteConnectionManager,
    SQLiteConversationRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteSearchRepository,
    SQLiteSummaryRepository,
)
from coffee_ai_panel.infrastructure.providers import create_provider
from coffee_ai_panel.infrastructure.secrets import SecretServiceStore


def _app_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "CoffeeAI"


def _migrations_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "migrations"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parents[3] / "migrations"


def _coffee_tray_icon() -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#3b2316"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(2, 2, 28, 28, 7, 7)
    p.setBrush(QColor("#f5e6d3"))
    p.drawRoundedRect(8, 12, 14, 12, 4, 4)
    p.setPen(QColor("#f5cfa7"))
    p.drawLine(12, 9, 12, 6)
    p.drawLine(17, 9, 17, 6)
    p.end()
    return QIcon(pix)


class _Bridge(QObject):
    token_received = Signal(str)
    finished = Signal(str)
    conv_id_ready = Signal(int)


class CoffeeWindowsPopup(QWidget):
    """Frameless dark popup anchored above the Windows system tray."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(480, 640)

        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()

        data_dir = _app_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        self._settings_path = data_dir / "settings.json"
        self._db = SQLiteConnectionManager(data_dir / "assistant.db")
        MigrationRunner(self._db, _migrations_dir()).apply_pending()

        self._conv_repo = SQLiteConversationRepository(self._db)
        self._msg_repo = SQLiteMessageRepository(self._db)
        self._sum_repo = SQLiteSummaryRepository(self._db)
        self._mem_repo = SQLiteMemoryRepository(self._db)
        self._search_repo = SQLiteSearchRepository(self._db)
        self._optimistic = OptimisticStateCoordinator(self._conv_repo, self._msg_repo)
        self._memory_svc = MemoryService(self._msg_repo, self._sum_repo, self._mem_repo)
        self._conv_svc = ConversationService(self._conv_repo, self._optimistic)
        self._search_svc = SearchService(self._search_repo)
        self._secrets = SecretServiceStore(
            fallback_path=data_dir / "secrets.enc", allow_env_fallback=False, use_keyring=False
        )

        prov_name, model_name = self._load_settings()
        try:
            provider = create_provider(prov_name or "groq", self._secrets, model=model_name)
        except ProviderError:
            provider = create_provider("groq", self._secrets, model=None)
        self._chat_svc = ChatService(self._optimistic, self._memory_svc, provider, self._conv_repo)

        self._active_conv_id = 0
        self._stream_chunks: list[str] = []
        self._stream_label: QLabel | None = None
        self._bridge = _Bridge()
        self._bridge.token_received.connect(self._on_token)
        self._bridge.finished.connect(self._on_finished)
        self._bridge.conv_id_ready.connect(self._on_conv_id)

        self._build_ui()
        self._refresh_onboarding()

    def _load_settings(self) -> tuple[str | None, str | None]:
        if not self._settings_path.is_file():
            return None, None
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
            return data.get("provider"), data.get("model")
        except Exception:
            return None, None

    def _save_settings(self, provider: str, model: str) -> None:
        self._settings_path.write_text(
            json.dumps({"provider": provider, "model": model}, indent=2), encoding="utf-8"
        )

    def _has_key(self, provider: str) -> bool:
        try:
            return bool(self._secrets.get_secret(provider).strip())
        except SecretNotFoundError:
            return False

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        shell = QWidget()
        shell.setObjectName("shell")
        shell.setStyleSheet(
            """
            #shell {
                background-color: #242428;
                border: 1px solid #3c3c44;
                border-radius: 16px;
                color: #f2f2f5;
                font-size: 14px;
            }
            QPushButton {
                background-color: #32323a;
                color: #f2f2f5;
                border-radius: 10px;
                padding: 6px 12px;
            }
            QPushButton:hover { background-color: #42424d; }
            QLineEdit, QComboBox {
                background-color: #1b1b20;
                color: #f2f2f5;
                border: 1px solid #3c3c44;
                border-radius: 10px;
                padding: 7px 10px;
            }
            """
        )
        outer.addWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        title = QLabel("Coffee AI")
        title.setStyleSheet("font-weight: 700; font-size: 16px;")
        self._pill = QLabel(f"{self._chat_svc._provider.name} · {self._chat_svc._provider.model}")
        self._pill.setStyleSheet("color: #c2b6ff; font-size: 12px;")
        hide_btn = QPushButton("×")
        hide_btn.setFixedWidth(30)
        hide_btn.clicked.connect(self.hide)
        hdr.addWidget(title)
        hdr.addWidget(self._pill)
        hdr.addStretch()
        hdr.addWidget(hide_btn)
        layout.addLayout(hdr)

        # Tabs
        tabs = QHBoxLayout()
        new_btn = QPushButton("New")
        new_btn.clicked.connect(self._on_new)
        rec_btn = QPushButton("Recent")
        rec_btn.clicked.connect(self._on_recent)
        all_btn = QPushButton("Chats")
        all_btn.clicked.connect(self._on_all_chats)
        tabs.addWidget(new_btn)
        tabs.addWidget(rec_btn)
        tabs.addWidget(all_btn)
        tabs.addStretch()
        layout.addLayout(tabs)

        self._list_widget = QListWidget()
        self._list_widget.setMaximumHeight(180)
        self._list_widget.setVisible(False)
        self._list_widget.itemClicked.connect(self._on_list_clicked)
        layout.addWidget(self._list_widget)

        # Onboarding API key card
        self._onboard = QWidget()
        ob_l = QVBoxLayout(self._onboard)
        ob_l.addWidget(QLabel("Connect your AI API Key"))
        self._prov_combo = QComboBox()
        for preset in PROVIDER_CATALOG:
            self._prov_combo.addItem(preset.display_name, preset.name)
        self._key_input = QLineEdit()
        self._key_input.setPlaceholderText("Paste your API key here...")
        save_key_btn = QPushButton("Save Key & Start Chatting")
        save_key_btn.setStyleSheet("background-color: #6b5ce7; font-weight: 600;")
        save_key_btn.clicked.connect(self._on_save_key)
        ob_l.addWidget(self._prov_combo)
        ob_l.addWidget(self._key_input)
        ob_l.addWidget(save_key_btn)
        layout.addWidget(self._onboard)

        # Chat scroll
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet("border: none; background: transparent;")
        self._chat_container = QWidget()
        self._chat_layout = QVBoxLayout(self._chat_container)
        self._chat_layout.addStretch()
        self._scroll.setWidget(self._chat_container)
        layout.addWidget(self._scroll, 1)

        # Composer
        comp = QHBoxLayout()
        self._prompt = QLineEdit()
        self._prompt.setPlaceholderText("Ask Coffee anything... (Enter to send)")
        self._prompt.returnPressed.connect(self._on_send)
        send_btn = QPushButton("Send")
        send_btn.setStyleSheet("background-color: #6b5ce7; font-weight: 600;")
        send_btn.clicked.connect(self._on_send)
        comp.addWidget(self._prompt, 1)
        comp.addWidget(send_btn)
        layout.addLayout(comp)

    def _refresh_onboarding(self) -> None:
        has_key = self._has_key(self._chat_svc._provider.name)
        self._onboard.setVisible(not has_key and self._active_conv_id == 0)

    def _on_save_key(self) -> None:
        pname = str(self._prov_combo.currentData())
        key = self._key_input.text().strip()
        if not key:
            return
        self._secrets.set_secret(pname, key)
        provider = create_provider(pname, self._secrets)
        self._chat_svc.set_provider(provider)
        self._save_settings(provider.name, provider.model)
        self._pill.setText(f"{provider.name} · {provider.model}")
        self._key_input.clear()
        self._refresh_onboarding()

    def _append_msg(self, prefix: str, text: str, is_user: bool) -> QLabel:
        lbl = QLabel(f"{prefix}: {text}")
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bg = "#3e3766" if is_user else "#2d2d35"
        lbl.setStyleSheet(f"background: {bg}; border-radius: 12px; padding: 9px 12px;")
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, lbl)
        QTimer.singleShot(
            30,
            lambda: self._scroll.verticalScrollBar().setValue(
                self._scroll.verticalScrollBar().maximum()
            ),
        )
        return lbl

    def _clear_chat(self) -> None:
        while self._chat_layout.count() > 1:
            item = self._chat_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _on_new(self) -> None:
        self._active_conv_id = 0
        self._list_widget.setVisible(False)
        self._clear_chat()
        self._refresh_onboarding()

    def _on_recent(self) -> None:
        self._show_list(self._conv_svc.list_recent(limit=6, offset=0))

    def _on_all_chats(self) -> None:
        self._show_list(self._conv_svc.list_recent(limit=50, offset=0))

    def _show_list(self, items: list[Any]) -> None:
        self._list_widget.clear()
        for conv in items:
            it = QListWidgetItem(conv.title)
            it.setData(Qt.ItemDataRole.UserRole, conv.id)
            self._list_widget.addItem(it)
        self._list_widget.setVisible(not self._list_widget.isVisible() or bool(items))

    def _on_list_clicked(self, item: QListWidgetItem) -> None:
        cid = int(item.data(Qt.ItemDataRole.UserRole))
        self._active_conv_id = cid
        self._list_widget.setVisible(False)
        self._clear_chat()
        for msg in self._conv_svc.load_messages(cid):
            is_user = msg.role == MessageRole.USER
            self._append_msg("You" if is_user else "Coffee", msg.content, is_user)

    def _on_send(self) -> None:
        text = self._prompt.text().strip()
        if not text:
            return
        self._onboard.setVisible(False)
        self._prompt.clear()
        self._append_msg("You", text, True)
        self._stream_chunks = []
        self._stream_label = self._append_msg("Coffee", "Pouring reply...", False)
        cid = self._active_conv_id or None

        async def _run() -> None:
            try:
                await self._chat_svc.send_message(
                    conversation_id=cid,
                    user_text=text,
                    on_token=self._bridge.token_received.emit,
                    on_conversation_id=self._bridge.conv_id_ready.emit,
                )
                self._bridge.finished.emit("")
            except Exception as exc:
                self._bridge.finished.emit(str(exc))

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    def _on_conv_id(self, cid: int) -> None:
        self._active_conv_id = cid

    def _on_token(self, tok: str) -> None:
        self._stream_chunks.append(tok)
        if self._stream_label is not None:
            self._stream_label.setText(f"Coffee: {''.join(self._stream_chunks)}")

    def _on_finished(self, err: str) -> None:
        if err and self._stream_label is not None:
            self._stream_label.setText(f"Coffee: {err}")
        self._stream_label = None

    def show_anchored(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.right() - self.width() - 10, geo.bottom() - self.height() - 10)
        self.show()
        self.raise_()
        self.activateWindow()


def run_windows_app() -> int:
    """Launch the Windows system-tray Coffee AI popup."""
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    popup = CoffeeWindowsPopup()

    tray = QSystemTrayIcon(_coffee_tray_icon(), app)
    tray.setToolTip("Coffee AI")
    menu = QMenu()
    open_act = QAction("Open Coffee", menu)
    open_act.triggered.connect(lambda: popup.hide() if popup.isVisible() else popup.show_anchored())
    quit_act = QAction("Quit", menu)
    quit_act.triggered.connect(app.quit)
    menu.addAction(open_act)
    menu.addAction(quit_act)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: (
            popup.hide()
            if popup.isVisible()
            else popup.show_anchored()
        )
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()
    popup.show_anchored()
    return int(app.exec())
