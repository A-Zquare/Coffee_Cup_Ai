"""Compact GNOME Quick-Settings-style GTK4/Libadwaita assistant popup window."""

from __future__ import annotations

import gettext
import html
import re
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from coffee_ai_panel.domain.models import (  # noqa: E402
    PROVIDER_CATALOG,
    Conversation,
    ConversationBucket,
    Message,
    SearchHit,
    get_provider_preset,
)
from coffee_ai_panel.ui.coffee_pet import CoffeePetWidget, CoffeePourLoader  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402

_ = gettext.gettext
_CSS_LOADED = False
_STYLE_PATH = Path(__file__).resolve().parent / "assets" / "style.css"
_DONATE_QR_PATH = Path(__file__).resolve().parent / "assets" / "donate-upi-qr.png"
_UPI_ID = "adithyen@kotakbank"
_REPO_URL = "https://github.com/A-Zquare/Coffee_Cup_Ai"
_PROVIDERS = tuple(preset.name for preset in PROVIDER_CATALOG)
MAX_VISIBLE_MESSAGES = 50

_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_BOLD_SPAN_RE = re.compile(r"\*\*([^\n*]+)\*\*")
_HEADING_RE = re.compile(r"^#{1,4}\s+(.+)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")


def _to_safe_pango(text: str) -> str:
    """Convert markdown prose (headings, bullets, **bold**, `code`) to escaped Pango."""
    lines_out: list[str] = []
    for raw_line in text.splitlines():
        h_match = _HEADING_RE.match(raw_line)
        if h_match:
            inner = html.escape(h_match.group(1), quote=False)
            inner = _CODE_SPAN_RE.sub(r"<tt>\1</tt>", inner)
            inner = _BOLD_SPAN_RE.sub(r"\1", inner)
            lines_out.append(f"<b>{inner}</b>")
            continue
        b_match = _BULLET_RE.match(raw_line)
        prefix = "  •  " if b_match else ""
        content = b_match.group(1) if b_match else raw_line
        escaped = html.escape(content, quote=False)
        escaped = _CODE_SPAN_RE.sub(r"<tt>\1</tt>", escaped)
        escaped = _BOLD_SPAN_RE.sub(r"<b>\1</b>", escaped)
        lines_out.append(f"{prefix}{escaped}")
    return "\n".join(lines_out)


def _is_table_sep(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped:
        return False
    cleaned = stripped.strip("|").replace("|", "").replace("-", "").replace(":", "").strip()
    return cleaned == "" and "-" in stripped


def _parse_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _populate_structured_body(container: Gtk.Box, text: str) -> None:
    """Render prose, fenced code blocks, and markdown tables as structured GTK4 widgets."""
    lines = text.splitlines()
    idx = 0
    prose_buf: list[str] = []

    def _flush_prose() -> None:
        if not prose_buf:
            return
        chunk = "\n".join(prose_buf).strip("\n")
        prose_buf.clear()
        if not chunk:
            return
        lbl = Gtk.Label(xalign=0)
        lbl.set_wrap(True)
        lbl.set_wrap_mode(2)
        lbl.set_selectable(True)
        lbl.set_max_width_chars(52)
        lbl.set_markup(_to_safe_pango(chunk))
        container.append(lbl)

    while idx < len(lines):
        line = lines[idx]
        if line.strip().startswith("```"):
            _flush_prose()
            idx += 1
            code_lines: list[str] = []
            while idx < len(lines) and not lines[idx].strip().startswith("```"):
                code_lines.append(lines[idx])
                idx += 1
            if idx < len(lines):
                idx += 1
            code_lbl = Gtk.Label(label="\n".join(code_lines), xalign=0)
            code_lbl.set_wrap(True)
            code_lbl.set_wrap_mode(2)
            code_lbl.set_selectable(True)
            code_lbl.set_max_width_chars(52)
            code_lbl.add_css_class("mini-ai-code-block")
            container.append(code_lbl)
            continue

        if "|" in line and idx + 1 < len(lines) and _is_table_sep(lines[idx + 1]):
            _flush_prose()
            headers = _parse_table_row(line)
            idx += 2
            rows: list[list[str]] = []
            while idx < len(lines) and "|" in lines[idx] and lines[idx].strip():
                rows.append(_parse_table_row(lines[idx]))
                idx += 1

            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            card.add_css_class("mini-ai-table-card")
            grid = Gtk.Grid(column_spacing=12, row_spacing=6)
            for col_i, h_text in enumerate(headers):
                hlbl = Gtk.Label(xalign=0)
                hlbl.set_wrap(True)
                hlbl.set_wrap_mode(2)
                hlbl.set_selectable(True)
                hlbl.set_max_width_chars(18)
                hlbl.add_css_class("mini-ai-table-header")
                hlbl.set_markup(_to_safe_pango(h_text))
                grid.attach(hlbl, col_i, 0, 1, 1)
            for row_i, row_cells in enumerate(rows, start=1):
                for col_i in range(len(headers)):
                    cell_text = row_cells[col_i] if col_i < len(row_cells) else ""
                    clbl = Gtk.Label(xalign=0, yalign=0)
                    clbl.set_wrap(True)
                    clbl.set_wrap_mode(2)
                    clbl.set_selectable(True)
                    clbl.set_max_width_chars(24)
                    clbl.add_css_class("mini-ai-table-cell")
                    clbl.set_markup(_to_safe_pango(cell_text))
                    grid.attach(clbl, col_i, row_i, 1, 1)
            card.append(grid)
            container.append(card)
            continue

        prose_buf.append(line)
        idx += 1

    _flush_prose()


def load_css_once() -> None:
    """Load the single application stylesheet once per display."""
    global _CSS_LOADED
    if _CSS_LOADED:
        return
    display = Gdk.Display.get_default()
    if display is None or not _STYLE_PATH.is_file():
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(_STYLE_PATH))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _CSS_LOADED = True


class AssistantWindow(Adw.ApplicationWindow):
    """Compact panel-adjacent assistant popup (420x640)."""

    def __init__(self, application: Adw.Application, view_model: AssistantViewModel) -> None:
        super().__init__(application=application, title=_("Coffee"))
        load_css_once()
        self._vm = view_model
        self._allow_quit = False
        self._is_popout = False
        self._search_timeout_id: int = 0
        self._scroll_idle_id: int = 0
        self._scroll_timeout_id: int = 0
        self._typing_timer_id: int = 0
        self._typing_step: int = 0
        self._stick_to_bottom: bool = True
        self._settings_dialog: Adw.Window | None = None
        self._donate_dialog: Adw.Window | None = None
        self._memory_list: Gtk.ListBox | None = None
        self._settings_refresh: Any = None
        self._active_stream_label: Gtk.Label | None = None
        self._active_pour_loader: CoffeePourLoader | None = None
        self._active_stream_chunks: list[str] = []
        self._transcript_entries: list[str] = []

        self.set_default_size(520, 680)
        self.set_size_request(420, 500)
        self.set_decorated(False)
        self.set_resizable(False)
        self.add_css_class("coffe-cup-ai-window")
        self.connect("close-request", self._on_close_request)
        self.connect("notify::visible", self._on_visible_changed)

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        shell.add_css_class("mini-ai-popup-shell")
        shell.set_overflow(Gtk.Overflow.HIDDEN)
        self._toast_overlay.set_child(shell)

        self._build_header(shell)
        self._build_action_bar(shell)
        self._build_dropdown_panel(shell)
        self._build_chat_area(shell)
        self._build_composer(shell)
        self._install_shortcuts()
        self._bind_view_model()
        self._refresh_empty_state()

    def allow_close_exit(self) -> None:
        """Permit window destruction during explicit Quit."""
        self._allow_quit = True

    def get_transcript_text(self) -> str:
        """Return plain-text representation of the visible chat transcript."""
        return "\n\n".join(self._transcript_entries)

    def _build_header(self, root: Gtk.Box) -> None:
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.add_css_class("mini-ai-header")

        drag_click = Gtk.GestureClick()
        drag_click.set_button(1)
        drag_click.connect("pressed", self._on_header_pressed)
        header.add_controller(drag_click)

        self.coffee_pet = CoffeePetWidget(on_pet=self._on_pet_coffee)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_box.set_hexpand(True)

        self._title_label = Gtk.Label(label=_("Coffee"), xalign=0)
        self._title_label.add_css_class("mini-ai-title")
        self._title_label.set_ellipsize(3)  # PANGO_ELLIPSIZE_END

        self.model_pill_button = Gtk.Button(label=self._ready_subtitle())
        self.model_pill_button.set_halign(Gtk.Align.START)
        self.model_pill_button.add_css_class("flat")
        self.model_pill_button.add_css_class("mini-ai-model-pill")
        self.model_pill_button.set_tooltip_text(_("Switch provider, model, or API key"))
        self.model_pill_button.connect("clicked", self._on_settings_clicked)

        title_box.append(self._title_label)
        title_box.append(self.model_pill_button)

        self.spinner = Gtk.Spinner()

        self.donate_button = Gtk.Button(icon_name="emblem-favorite-symbolic")
        self.donate_button.add_css_class("flat")
        self.donate_button.set_tooltip_text(_("Buy Me a Coffee (UPI)"))
        self.donate_button.connect("clicked", lambda _b: self._open_donate_dialog())

        self.popout_button = Gtk.Button(icon_name="window-new-symbolic")
        self.popout_button.add_css_class("flat")
        self.popout_button.set_tooltip_text(_("Pop out as resizable window"))
        self.popout_button.connect("clicked", self._on_popout_clicked)

        self.settings_button = Gtk.Button(icon_name="emblem-system-symbolic")
        self.settings_button.add_css_class("flat")
        self.settings_button.set_tooltip_text(_("Provider & Memory Settings (Ctrl+,)"))
        self.settings_button.connect("clicked", self._on_settings_clicked)

        hide_btn = Gtk.Button(icon_name="window-close-symbolic")
        hide_btn.add_css_class("flat")
        hide_btn.set_tooltip_text(_("Hide Popup (Esc)"))
        hide_btn.connect("clicked", lambda _b: self.set_visible(False))

        for widget in (
            self.coffee_pet,
            title_box,
            self.spinner,
            self.donate_button,
            self.popout_button,
            self.settings_button,
            hide_btn,
        ):
            header.append(widget)

        root.append(header)

    def _on_header_pressed(
        self, gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        if not self._is_popout:
            return
        surface = self.get_surface()
        display = Gdk.Display.get_default()
        seat = display.get_default_seat() if display is not None else None
        device = seat.get_pointer() if seat is not None else None
        if surface is not None and device is not None:
            surface.begin_move(device, gesture.get_current_button(), x, y, Gdk.CURRENT_TIME)

    def _on_popout_clicked(self, _btn: Gtk.Button) -> None:
        self._is_popout = not self._is_popout
        if self._is_popout:
            self.set_resizable(True)
            self.set_decorated(True)
            self.set_default_size(680, 720)
            self.popout_button.set_icon_name("view-restore-symbolic")
            self.popout_button.set_tooltip_text(_("Pin back to top-right popup"))
        else:
            self.set_default_size(520, 680)
            self.set_decorated(False)
            self.set_resizable(False)
            self.popout_button.set_icon_name("window-new-symbolic")
            self.popout_button.set_tooltip_text(_("Pop out as resizable window"))

    def _on_pet_coffee(self) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=_("Coffee is awake and ready to help!")))

    def _build_action_bar(self, root: Gtk.Box) -> None:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.add_css_class("mini-ai-action-bar")

        self.new_button = Gtk.Button(label=_("New"))
        self.new_button.add_css_class("mini-ai-tab-button")
        self.new_button.set_tooltip_text(_("Start a new conversation (Ctrl+N)"))
        self.new_button.connect("clicked", self._on_new_clicked)

        self.recent_button = Gtk.Button(label=_("Recent"))
        self.recent_button.add_css_class("mini-ai-tab-button")
        self.recent_button.set_tooltip_text(_("Show recent conversations"))
        self.recent_button.connect("clicked", self._on_recent_clicked)

        self.old_button = Gtk.Button(label=_("Chats"))
        self.old_button.add_css_class("mini-ai-tab-button")
        self.old_button.set_tooltip_text(_("Show all chat history"))
        self.old_button.connect("clicked", self._on_old_clicked)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self.search_button = Gtk.Button(icon_name="system-search-symbolic", label=_("Search"))
        self.search_button.add_css_class("mini-ai-tab-button")
        self.search_button.set_tooltip_text(_("Search history and memory (Ctrl+K)"))
        self.search_button.connect("clicked", self._on_search_clicked)

        self.delete_chat_button = Gtk.Button(icon_name="user-trash-symbolic")
        self.delete_chat_button.add_css_class("flat")
        self.delete_chat_button.set_tooltip_text(_("Delete current chat"))
        self.delete_chat_button.connect("clicked", self._on_delete_active_clicked)

        for widget in (
            self.new_button,
            self.recent_button,
            self.old_button,
            spacer,
            self.search_button,
            self.delete_chat_button,
        ):
            bar.append(widget)
        root.append(bar)

    def _on_delete_active_clicked(self, _btn: Gtk.Button) -> None:
        cid = int(self._vm.props.active_conversation_id)
        if cid > 0:
            self._vm.delete_conversation(cid)
            self._toast_overlay.add_toast(Adw.Toast(title=_("Deleted conversation")))
        else:
            self._vm.start_new_conversation()

    def _build_dropdown_panel(self, root: Gtk.Box) -> None:
        self.dropdown_revealer = Gtk.Revealer()
        self.dropdown_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("mini-ai-dropdown-panel")
        self.dropdown_revealer.set_child(box)

        self.dropdown_stack = Gtk.Stack()
        self.dropdown_stack.set_vhomogeneous(False)

        self.recent_list = self._make_scrolled_list()
        self.old_list = self._make_scrolled_list()

        search_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_property("placeholder-text", _("Search messages and memories..."))
        self.search_entry.connect("search-changed", self._on_search_changed)
        search_box.append(self.search_entry)
        self.search_list = self._make_scrolled_list()
        search_box.append(self.search_list["scroll"])

        self.dropdown_stack.add_named(self.recent_list["scroll"], ConversationBucket.RECENT.value)
        self.dropdown_stack.add_named(self.old_list["scroll"], ConversationBucket.OLD.value)
        self.dropdown_stack.add_named(search_box, ConversationBucket.SEARCH.value)

        box.append(self.dropdown_stack)
        root.append(self.dropdown_revealer)

    @staticmethod
    def _make_scrolled_list() -> dict[str, Any]:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(150)
        scroll.set_max_content_height(240)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll.set_child(listbox)
        return {"scroll": scroll, "list": listbox}

    def _build_chat_area(self, root: Gtk.Box) -> None:
        self.chat_scroll = Gtk.ScrolledWindow()
        self.chat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.chat_scroll.set_vexpand(True)
        self.chat_scroll.set_hexpand(True)
        self.chat_scroll.add_css_class("mini-ai-chat-scroll")

        self.chat_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.chat_box.add_css_class("mini-ai-chat-container")
        self.chat_box.set_valign(Gtk.Align.START)

        self._onboarding_card = self._build_onboarding_card()
        self.chat_box.append(self._onboarding_card)

        self.chat_scroll.set_child(self.chat_box)
        adj = self.chat_scroll.get_vadjustment()
        if adj is not None:
            adj.connect("notify::upper", self._on_chat_upper_changed)
            adj.connect("notify::page-size", self._on_chat_upper_changed)
        root.append(self.chat_scroll)

    def _build_onboarding_card(self) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("mini-ai-onboarding-card")

        title = Gtk.Label(label=_("Connect your AI API Key"), xalign=0)
        title.add_css_class("mini-ai-onboarding-title")

        subtitle = Gtk.Label(
            label=_(
                "Use your own API key directly in this popup — no browser tabs needed. "
                "Keys stay encrypted on your device."
            ),
            xalign=0,
        )
        subtitle.set_wrap(True)
        subtitle.add_css_class("mini-ai-row-subtitle")

        provider_labels = [preset.display_name for preset in PROVIDER_CATALOG]
        self._onboard_provider = Gtk.DropDown.new_from_strings(provider_labels)
        current = str(self._vm.props.active_provider_name)
        if current in _PROVIDERS:
            self._onboard_provider.set_selected(_PROVIDERS.index(current))

        self._onboard_hint = Gtk.Label(xalign=0)
        self._onboard_hint.add_css_class("mini-ai-row-subtitle")
        self._onboard_hint.set_wrap(True)

        self._onboard_key = Gtk.Entry()
        self._onboard_key.set_property("placeholder-text", _("Paste your API key here..."))

        def _sync_hint(_dd: object = None, _pspec: object = None) -> None:
            idx = self._onboard_provider.get_selected()
            pname = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
            preset = get_provider_preset(pname)
            if preset is not None:
                self._onboard_hint.set_text(preset.free_tier_hint)

        _sync_hint()
        self._onboard_provider.connect("notify::selected", _sync_hint)

        save_btn = Gtk.Button(label=_("Save Key & Start Chatting"))
        save_btn.add_css_class("suggested-action")
        save_btn.add_css_class("mini-ai-send-btn")

        def _on_save_inline(_btn: Gtk.Button) -> None:
            idx = self._onboard_provider.get_selected()
            pname = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
            key_val = self._onboard_key.get_text().strip()
            if not key_val:
                self._toast_overlay.add_toast(Adw.Toast(title=_("Please paste an API key first.")))
                return
            self._vm.configure_provider(pname, None, key_val)
            if not str(self._vm.props.error_text):
                self._onboard_key.set_text("")
                self._refresh_empty_state()
                self._toast_overlay.add_toast(
                    Adw.Toast(title=f"Connected {pname}! Ask anything below.")
                )
                self.prompt_entry.grab_focus()

        save_btn.connect("clicked", _on_save_inline)

        for w in (
            title,
            subtitle,
            self._onboard_provider,
            self._onboard_hint,
            self._onboard_key,
            save_btn,
        ):
            card.append(w)
        return card

    def _build_composer(self, root: Gtk.Box) -> None:
        composer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        composer.add_css_class("mini-ai-composer")

        self.prompt_entry = Gtk.Entry()
        self.prompt_entry.set_hexpand(True)
        self.prompt_entry.add_css_class("mini-ai-prompt-entry")
        self.prompt_entry.set_placeholder_text(_("Ask anything... (Enter to send)"))
        self.prompt_entry.connect("activate", self._on_send_clicked)

        self.cancel_button = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self.cancel_button.set_tooltip_text(_("Stop streaming (Esc)"))
        self.cancel_button.set_sensitive(False)
        self.cancel_button.set_visible(False)
        self.cancel_button.connect("clicked", self._on_cancel_clicked)

        self.send_button = Gtk.Button(label=_("Send"))
        self.send_button.add_css_class("suggested-action")
        self.send_button.add_css_class("mini-ai-send-btn")
        self.send_button.connect("clicked", self._on_send_clicked)

        composer.append(self.prompt_entry)
        composer.append(self.cancel_button)
        composer.append(self.send_button)
        root.append(composer)

    def _install_shortcuts(self) -> None:
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(controller)

    def _bind_view_model(self) -> None:
        self._vm.connect("notify::is-busy", self._on_vm_busy_changed)
        self._vm.connect("notify::error-text", self._on_vm_error_changed)
        self._vm.connect("notify::dropdown-open", self._on_vm_dropdown_changed)
        self._vm.connect("notify::active-tab", self._on_vm_tab_changed)
        self._vm.connect("notify::active-conversation-title", self._on_vm_title_changed)
        self._vm.connect("notify::active-provider-name", self._on_vm_provider_changed)
        self._vm.connect("notify::active-model-name", self._on_vm_provider_changed)
        self._vm.connect_token_stream(self._on_token_received)
        self._vm.connect_conversation_loaded(self._on_conversation_loaded)
        self._vm.connect_lists_changed(self._refresh_lists_ui)
        self._vm.connect_memories_changed(self._refresh_memories_ui)

    def _refresh_empty_state(self) -> None:
        has_messages = bool(self._transcript_entries)
        provider_name = str(self._vm.props.active_provider_name)
        has_key = self._vm.has_provider_secret(provider_name)
        self._onboarding_card.set_visible(not has_messages and not has_key)
        if not bool(self._vm.props.is_busy):
            self.coffee_pet.set_state("sleepy" if not has_key else "idle")

    # Thin GTK signal handlers
    def _on_new_clicked(self, _btn: Gtk.Button) -> None:
        self._vm.start_new_conversation()
        self.prompt_entry.grab_focus()

    def _on_recent_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_open_on(ConversationBucket.RECENT):
            self._vm.close_dropdown()
        else:
            self._vm.open_recent_panel()

    def _on_old_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_open_on(ConversationBucket.OLD):
            self._vm.close_dropdown()
        else:
            self._vm.open_old_panel()

    def _open_search_tab(self) -> None:
        if not self.search_entry.get_text().strip():
            self._vm.props.search_query = ""
        self._vm.open_search_panel()
        self.search_entry.grab_focus()

    def _on_search_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_open_on(ConversationBucket.SEARCH):
            self._vm.close_dropdown()
        else:
            self._open_search_tab()

    def _on_settings_clicked(self, _btn: Gtk.Button) -> None:
        self._open_settings_dialog()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        if self._search_timeout_id:
            GLib.source_remove(self._search_timeout_id)
        query = entry.get_text()
        self._search_timeout_id = GLib.timeout_add(180, self._trigger_search, query)

    def _trigger_search(self, query: str) -> bool:
        self._search_timeout_id = 0
        self._vm.run_search(query)
        return False

    def _on_send_clicked(self, _widget: Gtk.Widget) -> None:
        text = self.prompt_entry.get_text()
        if not text.strip() or bool(self._vm.props.is_busy):
            return
        self._stick_to_bottom = True
        self._onboarding_card.set_visible(False)
        self._append_bubble("user", text)
        self._active_stream_chunks = []
        self._active_stream_label = self._append_bubble("assistant", "")
        self._start_typing_indicator()
        self.prompt_entry.set_text("")
        self._scroll_to_bottom()
        self._vm.send_prompt(text)

    def _start_typing_indicator(self) -> None:
        self._stop_typing_indicator()
        if self._active_stream_label is None:
            return
        bubble = self._active_stream_label.get_parent()
        if isinstance(bubble, Gtk.Box):
            loader = CoffeePourLoader()
            bubble.append(loader)
            self._active_pour_loader = loader
            self._active_stream_label.set_visible(False)

    def _stop_typing_indicator(self) -> None:
        if self._typing_timer_id != 0:
            GLib.source_remove(self._typing_timer_id)
            self._typing_timer_id = 0
        if self._active_pour_loader is not None:
            parent = self._active_pour_loader.get_parent()
            if isinstance(parent, Gtk.Box):
                parent.remove(self._active_pour_loader)
            self._active_pour_loader = None
        if self._active_stream_label is not None:
            self._active_stream_label.set_visible(True)

    def _on_cancel_clicked(self, _btn: Gtk.Button) -> None:
        self._vm.cancel_stream()

    def _on_visible_changed(self, _win: Gtk.Window, _pspec: object) -> None:
        if self.get_visible():
            self._scroll_to_bottom()
            GLib.idle_add(lambda: self.prompt_entry.grab_focus() and False)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if self._allow_quit:
            return False
        self.set_visible(False)
        return True

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._on_send_clicked(self.prompt_entry)
            return True
        if ctrl and keyval == Gdk.KEY_n:
            self._on_new_clicked(self.new_button)
            return True
        if ctrl and keyval == Gdk.KEY_k:
            self._open_search_tab()
            return True
        if ctrl and keyval == Gdk.KEY_comma:
            self._open_settings_dialog()
            return True
        if keyval == Gdk.KEY_Escape:
            if bool(self._vm.props.is_busy):
                self._vm.cancel_stream()
            elif bool(self._vm.props.dropdown_open):
                self._vm.close_dropdown()
            else:
                self.set_visible(False)
            return True
        return False

    # Settings & Memory Review Dialog
    def _open_settings_dialog(self) -> None:
        if self._settings_dialog is None:
            dialog = Adw.Window(title=_("Settings"), transient_for=self, modal=True)
            dialog.set_default_size(400, 490)
            dialog.connect("close-request", lambda d: d.set_visible(False) or True)

            toast_overlay = Adw.ToastOverlay()
            dialog.set_content(toast_overlay)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            toast_overlay.set_child(outer)

            stack = Gtk.Stack()
            stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
            stack.set_vexpand(True)

            switcher = Gtk.StackSwitcher()
            switcher.set_stack(stack)

            header = Adw.HeaderBar()
            header.set_title_widget(switcher)
            outer.append(header)
            outer.append(stack)

            def _make_tab_page() -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
                scroll = Gtk.ScrolledWindow()
                scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                scroll.set_vexpand(True)
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
                for setter in (
                    box.set_margin_top,
                    box.set_margin_bottom,
                    box.set_margin_start,
                    box.set_margin_end,
                ):
                    setter(12)
                scroll.set_child(box)
                return scroll, box

            provider_scroll, provider_page = _make_tab_page()
            memory_scroll, memory_page = _make_tab_page()
            stack.add_titled(provider_scroll, "provider", _("Provider & Key"))
            stack.add_titled(memory_scroll, "memory", _("Memory & App"))

            provider_labels = [preset.display_name for preset in PROVIDER_CATALOG]
            provider_combo = Gtk.DropDown.new_from_strings(provider_labels)

            hint_label = Gtk.Label(xalign=0)
            hint_label.add_css_class("mini-ai-row-subtitle")
            hint_label.set_wrap(True)

            model_combo = Gtk.DropDown.new_from_strings([])
            model_entry = Gtk.Entry()
            model_entry.set_placeholder_text(_("Model ID (e.g. llama-3.1-8b-instant)"))

            key_status_label = Gtk.Label(xalign=0)
            key_status_label.add_css_class("mini-ai-row-subtitle")

            key_entry = Gtk.Entry()
            key_entry.set_property("placeholder-text", _("Enter API Key"))

            syncing_ui = False
            current_models: list[str] = []

            def _update_key_status(provider_name: str) -> None:
                if self._vm.has_provider_secret(provider_name):
                    key_status_label.set_text(_("✓ API Key Saved (encrypted & active)"))
                    key_status_label.add_css_class("mini-ai-security-note")
                    key_entry.set_property(
                        "placeholder-text",
                        _("••••••••••••  (saved — paste new key to replace)"),
                    )
                else:
                    key_status_label.set_text(_("API key status: Not set — paste your key below"))
                    key_status_label.remove_css_class("mini-ai-security-note")
                    key_entry.set_property("placeholder-text", _("Paste API Key"))

            def _sync_provider_widgets(use_vm_model: bool) -> None:
                nonlocal syncing_ui, current_models
                syncing_ui = True
                try:
                    idx = provider_combo.get_selected()
                    provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
                    preset = get_provider_preset(provider_name)
                    if preset is not None:
                        hint_label.set_text(preset.free_tier_hint)
                        current_models = list(preset.models)
                        model_combo.set_model(Gtk.StringList.new(current_models))
                        active_model = str(self._vm.props.active_model_name)
                        target_model = (
                            active_model
                            if use_vm_model and active_model in current_models
                            else preset.default_model
                        )
                        if (
                            use_vm_model
                            and active_model
                            and preset.name == str(self._vm.props.active_provider_name)
                        ):
                            target_model = active_model
                        if target_model in current_models:
                            model_combo.set_selected(current_models.index(target_model))
                        model_entry.set_text(target_model)
                    _update_key_status(provider_name)
                finally:
                    syncing_ui = False

            def _on_provider_selected(_dd: Gtk.DropDown, _pspec: object) -> None:
                if not syncing_ui:
                    _sync_provider_widgets(use_vm_model=False)

            def _on_model_selected(_dd: Gtk.DropDown, _pspec: object) -> None:
                if syncing_ui:
                    return
                m_idx = model_combo.get_selected()
                if m_idx < len(current_models):
                    model_entry.set_text(current_models[m_idx])

            def _on_save_clicked(_btn: Gtk.Button) -> None:
                idx = provider_combo.get_selected()
                provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
                chosen_model = model_entry.get_text().strip() or None
                new_key = key_entry.get_text().strip() or None
                self._vm.configure_provider(provider_name, chosen_model, new_key)
                if not str(self._vm.props.error_text):
                    _update_key_status(provider_name)
                    self._refresh_empty_state()
                    active_m = str(self._vm.props.active_model_name)
                    toast_overlay.add_toast(Adw.Toast(title=f"Saved {provider_name} ({active_m})"))

            def _refresh_settings_state() -> None:
                nonlocal syncing_ui
                syncing_ui = True
                try:
                    current = str(self._vm.props.active_provider_name)
                    if current in _PROVIDERS:
                        provider_combo.set_selected(_PROVIDERS.index(current))
                finally:
                    syncing_ui = False
                _sync_provider_widgets(use_vm_model=True)

            provider_combo.connect("notify::selected", _on_provider_selected)
            model_combo.connect("notify::selected", _on_model_selected)

            def _on_clear_key_clicked(_btn: Gtk.Button) -> None:
                idx = provider_combo.get_selected()
                provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
                self._vm.delete_provider_secret(provider_name)
                key_entry.set_text("")
                _update_key_status(provider_name)
                self._refresh_empty_state()
                toast_overlay.add_toast(Adw.Toast(title=f"Removed key for {provider_name}"))

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            save_btn = Gtk.Button(label=_("Save Provider & Model"), hexpand=True)
            save_btn.add_css_class("suggested-action")
            save_btn.connect("clicked", _on_save_clicked)

            clear_key_btn = Gtk.Button(label=_("Clear Key"))
            clear_key_btn.add_css_class("destructive-action")
            clear_key_btn.connect("clicked", _on_clear_key_clicked)
            btn_row.append(save_btn)
            btn_row.append(clear_key_btn)

            security_note = Gtk.Label(
                label=_("Saved encrypted locally on your device — no OS password prompt."),
                xalign=0,
            )
            security_note.set_wrap(True)
            security_note.add_css_class("mini-ai-security-note")

            sec1_hdr = Gtk.Label(label=_("1. AI Provider & Model"), xalign=0)
            sec1_hdr.add_css_class("mini-ai-title")

            sec2_hdr = Gtk.Label(label=_("2. Your API Key"), xalign=0)
            sec2_hdr.add_css_class("mini-ai-title")

            provider_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            provider_card.add_css_class("mini-ai-settings-card")
            for widget in (
                sec1_hdr,
                Gtk.Label(label=_("Provider"), xalign=0),
                provider_combo,
                hint_label,
                Gtk.Label(label=_("Model"), xalign=0),
                model_combo,
                model_entry,
                Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
                sec2_hdr,
                key_status_label,
                key_entry,
                security_note,
                btn_row,
            ):
                provider_card.append(widget)

            sec3_hdr = Gtk.Label(label=_("3. Memory & Background Service"), xalign=0)
            sec3_hdr.add_css_class("mini-ai-title")

            mem_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            mem_card.add_css_class("mini-ai-settings-card")

            auto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            auto_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            auto_text.append(Gtk.Label(label=_("Automatic Long-Term Memory"), xalign=0))
            auto_sub = Gtk.Label(
                label=_("Remembers helpful preferences across conversations"),
                xalign=0,
            )
            auto_sub.add_css_class("mini-ai-row-subtitle")
            auto_text.append(auto_sub)
            auto_row.append(auto_text)
            auto_switch = Gtk.Switch(active=bool(self._vm.props.auto_memory_enabled))
            auto_switch.set_valign(Gtk.Align.CENTER)
            auto_switch.connect(
                "notify::active", lambda sw, _p: self._vm.set_auto_memory(sw.get_active())
            )
            auto_row.append(auto_switch)

            mem_scroll = Gtk.ScrolledWindow()
            mem_scroll.set_min_content_height(120)
            mem_scroll.set_vexpand(True)
            mem_list = Gtk.ListBox()
            mem_list.set_selection_mode(Gtk.SelectionMode.NONE)
            mem_scroll.set_child(mem_list)
            self._memory_list = mem_list

            donate_btn = Gtk.Button(label=_("Buy Me a Coffee (UPI)"))
            donate_btn.add_css_class("suggested-action")
            donate_btn.connect("clicked", lambda _b: self._open_donate_dialog())

            source_btn = Gtk.Button(label=_("Source Code (GitHub)"))
            source_btn.connect(
                "clicked",
                lambda _b: Gtk.show_uri(dialog, _REPO_URL, Gdk.CURRENT_TIME),
            )

            quit_row = Gtk.Button(label=_("Quit Background Service"))
            quit_row.add_css_class("destructive-action")
            quit_row.connect("clicked", self._on_quit_clicked)

            for widget in (
                sec3_hdr,
                auto_row,
                Gtk.Label(label=_("Stored Long-Term Memories"), xalign=0),
                mem_scroll,
            ):
                mem_card.append(widget)

            provider_page.append(provider_card)
            for widget in (mem_card, donate_btn, source_btn, quit_row):
                memory_page.append(widget)

            self._settings_refresh = _refresh_settings_state
            self._settings_dialog = dialog

        if self._settings_refresh is not None:
            self._settings_refresh()
        self._vm.load_memories()
        self._settings_dialog.present()

    def _open_donate_dialog(self) -> None:
        if self._donate_dialog is None:
            dialog = Adw.Window(
                transient_for=self,
                modal=True,
                title=_("Buy Me a Coffee"),
                default_width=320,
                default_height=360 if _DONATE_QR_PATH.exists() else 210,
            )
            dialog.set_hide_on_close(True)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            hdr = Adw.HeaderBar()
            outer.append(hdr)

            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            for setter in (
                body.set_margin_top,
                body.set_margin_bottom,
                body.set_margin_start,
                body.set_margin_end,
            ):
                setter(14)

            intro = Gtk.Label(
                label=_("Support Coffee AI development — scan with any UPI app or copy the UPI ID."),
                xalign=0.5,
            )
            intro.set_justify(Gtk.Justification.CENTER)
            intro.set_wrap(True)
            intro.add_css_class("mini-ai-row-subtitle")
            body.append(intro)

            if _DONATE_QR_PATH.exists():
                qr_pic = Gtk.Picture.new_for_filename(str(_DONATE_QR_PATH))
                qr_pic.set_can_shrink(True)
                qr_pic.set_size_request(190, 190)
                qr_pic.set_halign(Gtk.Align.CENTER)
                body.append(qr_pic)

            upi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            upi_row.set_halign(Gtk.Align.CENTER)
            upi_lbl = Gtk.Label(label=f"UPI ID: {_UPI_ID}")
            upi_lbl.set_selectable(True)
            upi_lbl.add_css_class("mini-ai-title")
            copy_upi_btn = Gtk.Button(label=_("Copy UPI ID"))
            copy_upi_btn.add_css_class("suggested-action")
            copy_upi_btn.connect("clicked", lambda _b: self._copy_text(_UPI_ID))
            upi_row.append(upi_lbl)
            upi_row.append(copy_upi_btn)
            body.append(upi_row)

            outer.append(body)
            dialog.set_content(outer)
            self._donate_dialog = dialog

        self._donate_dialog.present()

    def _on_quit_clicked(self, _btn: Gtk.Button) -> None:
        self.allow_close_exit()
        self.destroy()
        app = self.get_application()
        if app is not None:
            app.release()
            app.quit()

    def _refresh_memories_ui(self) -> None:
        if self._memory_list is None:
            return
        self._clear_listbox(self._memory_list)
        if not self._vm.long_term_memories:
            self._memory_list.append(Gtk.Label(label=_("No stored memories yet"), xalign=0))
            return
        for mem in self._vm.long_term_memories:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lbl = Gtk.Label(label=f"[{mem.category}] {mem.content}", hexpand=True, xalign=0)
            lbl.set_wrap(True)
            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.connect("clicked", lambda _b, mid=mem.id: self._vm.delete_memory(mid))
            row.append(lbl)
            row.append(del_btn)
            self._memory_list.append(row)

    # ViewModel observers
    def _ready_subtitle(self) -> str:
        provider = str(self._vm.props.active_provider_name)
        model = str(self._vm.props.active_model_name)
        return f"{provider} · {model}" if model else _("Ready")

    def _on_vm_provider_changed(self, _obj: object, _pspec: object) -> None:
        if not bool(self._vm.props.is_busy):
            self.model_pill_button.set_label(self._ready_subtitle())
        self._refresh_empty_state()

    def _on_vm_busy_changed(self, _obj: object, _pspec: object) -> None:
        busy = bool(self._vm.props.is_busy)
        self.send_button.set_sensitive(not busy)
        self.send_button.set_visible(not busy)
        self.cancel_button.set_sensitive(busy)
        self.cancel_button.set_visible(busy)
        if busy:
            self.spinner.start()
            self.coffee_pet.set_state("thinking")
            self.model_pill_button.set_label(_("Coffee is thinking..."))
        else:
            self._stop_typing_indicator()
            self.spinner.stop()
            self.model_pill_button.set_label(self._ready_subtitle())
            if self._active_stream_label is not None and self._active_stream_chunks:
                full = "".join(self._active_stream_chunks)
                bubble = self._active_stream_label.get_parent()
                if isinstance(bubble, Gtk.Box):
                    bubble.remove(self._active_stream_label)
                    structured = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                    _populate_structured_body(structured, full)
                    bubble.append(structured)
                    bubble._coffee_raw_text = full
                else:
                    self._active_stream_label.set_markup(_to_safe_pango(full))
                if self._transcript_entries:
                    self._transcript_entries[-1] = f"{_('Coffee')}: {full}"
                self.coffee_pet.set_state("happy")
            else:
                self._refresh_empty_state()
            self._active_stream_label = None
            self._active_stream_chunks = []

    def _on_vm_error_changed(self, _obj: object, _pspec: object) -> None:
        err = str(self._vm.props.error_text)
        if err:
            self.coffee_pet.set_state("error")
            self._toast_overlay.add_toast(Adw.Toast(title=err))

    def _on_vm_dropdown_changed(self, _obj: object, _pspec: object) -> None:
        self.dropdown_revealer.set_reveal_child(bool(self._vm.props.dropdown_open))

    def _on_vm_tab_changed(self, _obj: object, _pspec: object) -> None:
        tab = str(self._vm.props.active_tab)
        if tab in (
            ConversationBucket.RECENT.value,
            ConversationBucket.OLD.value,
            ConversationBucket.SEARCH.value,
        ):
            self.dropdown_stack.set_visible_child_name(tab)
        for btn, target in (
            (self.new_button, ConversationBucket.NEW.value),
            (self.recent_button, ConversationBucket.RECENT.value),
            (self.old_button, ConversationBucket.OLD.value),
            (self.search_button, ConversationBucket.SEARCH.value),
        ):
            if tab == target:
                btn.add_css_class("active-tab")
            else:
                btn.remove_css_class("active-tab")

    def _on_vm_title_changed(self, _obj: object, _pspec: object) -> None:
        self._title_label.set_label(str(self._vm.props.active_conversation_title))

    def _on_token_received(self, token: str) -> None:
        if not self._active_stream_chunks and not token.strip():
            return
        self._stop_typing_indicator()
        if self._active_stream_label is None:
            self._active_stream_chunks = []
            self._active_stream_label = self._append_bubble("assistant", "")
        self._active_stream_chunks.append(token)
        text = "".join(self._active_stream_chunks)
        self._active_stream_label.set_text(text)
        if self._transcript_entries:
            self._transcript_entries[-1] = f"{_('Assistant')}: {text}"
        self._scroll_to_bottom()

    def _on_conversation_loaded(self, messages: list[Message]) -> None:
        self._clear_chat_bubbles()
        visible = messages[-MAX_VISIBLE_MESSAGES:]
        for msg in visible:
            self._append_bubble(msg.role.value, msg.content)
        self._refresh_empty_state()
        self._scroll_to_bottom()

    def _append_bubble(self, role: str, content: str) -> Gtk.Label:
        is_user = role == "user"
        prefix = _("You") if is_user else _("Coffee")
        self._transcript_entries.append(f"{prefix}: {content}")

        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        bubble.add_css_class("mini-ai-bubble-user" if is_user else "mini-ai-bubble-assistant")
        bubble.set_halign(Gtk.Align.END if is_user else Gtk.Align.START)

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        role_lbl = Gtk.Label(label=prefix, xalign=0, hexpand=True)
        role_lbl.add_css_class("mini-ai-bubble-role")
        top_row.append(role_lbl)

        body_lbl = Gtk.Label(xalign=0)
        body_lbl.set_wrap(True)
        body_lbl.set_wrap_mode(2)  # PANGO_WRAP_WORD_CHAR
        body_lbl.set_selectable(True)
        body_lbl.set_max_width_chars(52)
        bubble._coffee_raw_text = content

        if not is_user:
            copy_btn = Gtk.Button(icon_name="edit-copy-symbolic")
            copy_btn.add_css_class("flat")
            copy_btn.add_css_class("mini-ai-copy-btn")
            copy_btn.set_tooltip_text(_("Copy response"))
            copy_btn.connect(
                "clicked",
                lambda _b, b=bubble, lbl=body_lbl: self._copy_text(
                    getattr(b, "_coffee_raw_text", "") or lbl.get_text()
                ),
            )
            top_row.append(copy_btn)

        bubble.append(top_row)
        if content and not is_user:
            structured = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            _populate_structured_body(structured, content)
            bubble.append(structured)
        else:
            if content:
                body_lbl.set_text(content)
            bubble.append(body_lbl)
        self.chat_box.append(bubble)
        self._trim_excess_bubbles()
        self._scroll_to_bottom()
        return body_lbl

    def _copy_text(self, text: str) -> None:
        display = Gdk.Display.get_default()
        if display is not None and text:
            display.get_clipboard().set(text)
            self._toast_overlay.add_toast(Adw.Toast(title=_("Copied to clipboard")))

    def _trim_excess_bubbles(self) -> None:
        children: list[Gtk.Widget] = []
        child = self.chat_box.get_first_child()
        while child is not None:
            if child is not self._onboarding_card:
                children.append(child)
            child = child.get_next_sibling()
        while len(children) > MAX_VISIBLE_MESSAGES:
            oldest = children.pop(0)
            self.chat_box.remove(oldest)
            if self._transcript_entries:
                self._transcript_entries.pop(0)

    def _clear_chat_bubbles(self) -> None:
        self._transcript_entries.clear()
        self._active_stream_label = None
        self._active_stream_chunks = []
        child = self.chat_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            if child is not self._onboarding_card:
                self.chat_box.remove(child)
            child = nxt

    def _on_chat_upper_changed(self, _adj: Gtk.Adjustment, _pspec: object) -> None:
        if self._stick_to_bottom:
            self._schedule_scroll_idle()

    def _apply_scroll_to_bottom(self) -> None:
        adj = self.chat_scroll.get_vadjustment()
        if adj is None or not self._stick_to_bottom:
            return
        target = max(0.0, adj.get_upper() - adj.get_page_size())
        if abs(adj.get_value() - target) > 0.5:
            adj.set_value(target)

    def _schedule_scroll_idle(self) -> None:
        if self._scroll_idle_id:
            return

        def _do_scroll() -> bool:
            self._scroll_idle_id = 0
            self._apply_scroll_to_bottom()
            return False

        self._scroll_idle_id = GLib.idle_add(_do_scroll)

    def _scroll_to_bottom(self) -> None:
        self._stick_to_bottom = True
        self._schedule_scroll_idle()
        if self._scroll_timeout_id:
            GLib.source_remove(self._scroll_timeout_id)

        def _delayed_scroll() -> bool:
            self._scroll_timeout_id = 0
            self._apply_scroll_to_bottom()
            return False

        self._scroll_timeout_id = GLib.timeout_add(60, _delayed_scroll)

    def _refresh_lists_ui(self) -> None:
        self._populate_conv_list(
            self.recent_list["list"],
            self._vm.recent_conversations,
            _("No recent conversations"),
            has_more=self._vm.has_more_recent,
            on_more=self._vm.load_more_recent,
        )
        self._populate_conv_list(
            self.old_list["list"],
            self._vm.old_conversations,
            _("No chats yet"),
            has_more=self._vm.has_more_old,
            on_more=self._vm.load_more_old,
        )
        self._populate_search_list(self.search_list["list"], self._vm.search_hits)

    def _populate_conv_list(
        self,
        listbox: Gtk.ListBox,
        items: list[Conversation],
        empty_label: str,
        has_more: bool = False,
        on_more: Any = None,
    ) -> None:
        self._clear_listbox(listbox)
        if not items:
            listbox.append(Gtk.Label(label=empty_label, xalign=0))
            return
        for conv in items:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            btn = Gtk.Button(hexpand=True)
            btn.add_css_class("flat")
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            vbox.set_hexpand(True)
            title_lbl = Gtk.Label(label=conv.title, xalign=0)
            title_lbl.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
            title_lbl.set_single_line_mode(True)
            summary = self._format_summary_line(conv.preview)
            sub_lbl = Gtk.Label(label=summary or _("Empty conversation"), xalign=0)
            sub_lbl.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
            sub_lbl.set_single_line_mode(True)
            sub_lbl.add_css_class("mini-ai-row-subtitle")
            vbox.append(title_lbl)
            vbox.append(sub_lbl)
            btn.set_child(vbox)
            btn.connect(
                "clicked",
                lambda _b, cid=conv.id, t=conv.title: self._vm.select_conversation(cid, t),
            )
            rename_btn = Gtk.Button(icon_name="document-edit-symbolic")
            rename_btn.add_css_class("flat")
            rename_btn.set_tooltip_text(_("Rename conversation"))
            rename_btn.connect(
                "clicked",
                lambda _b, cid=conv.id, t=conv.title: self._open_rename_dialog(cid, t),
            )
            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.set_tooltip_text(_("Delete conversation"))
            del_btn.connect(
                "clicked",
                lambda _b, cid=conv.id: self._vm.delete_conversation(cid),
            )
            row.append(btn)
            row.append(rename_btn)
            row.append(del_btn)
            listbox.append(row)

        if has_more and on_more is not None:
            more_btn = Gtk.Button(label=_("Load more..."))
            more_btn.add_css_class("flat")
            more_btn.connect("clicked", lambda _b: on_more())
            listbox.append(more_btn)

    def _open_rename_dialog(self, conversation_id: int, current_title: str) -> None:
        dialog = Adw.Window(title=_("Rename Chat"), transient_for=self, modal=True)
        dialog.set_default_size(340, 140)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(14)
        box.set_margin_end(14)
        dialog.set_content(box)

        title_lbl = Gtk.Label(label=_("Rename Chat"), xalign=0)
        title_lbl.add_css_class("mini-ai-title")

        entry = Gtk.Entry()
        entry.set_text(current_title)
        entry.set_hexpand(True)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)
        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: dialog.close())
        save_btn = Gtk.Button(label=_("Save"))
        save_btn.add_css_class("suggested-action")

        def _commit(_w: object = None) -> None:
            new_title = entry.get_text().strip()
            if new_title:
                self._vm.rename_conversation(conversation_id, new_title)
            dialog.close()

        save_btn.connect("clicked", _commit)
        entry.connect("activate", _commit)
        btn_row.append(cancel_btn)
        btn_row.append(save_btn)

        for w in (title_lbl, entry, btn_row):
            box.append(w)
        dialog.present()
        entry.grab_focus()

    def _populate_search_list(self, listbox: Gtk.ListBox, hits: list[SearchHit]) -> None:
        self._clear_listbox(listbox)
        if not str(self._vm.props.search_query).strip():
            hint = Gtk.Label(
                label=_("Type to search messages, titles, and memories..."),
                xalign=0,
            )
            hint.add_css_class("mini-ai-row-subtitle")
            listbox.append(hint)
            return
        if not hits:
            listbox.append(Gtk.Label(label=_("No matching results"), xalign=0))
            return
        for hit in hits:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            vbox.append(Gtk.Label(label=f"[{hit.source_type}] {hit.title}", xalign=0))
            sub = Gtk.Label(label=hit.snippet, xalign=0)
            sub.add_css_class("mini-ai-row-subtitle")
            vbox.append(sub)
            btn.set_child(vbox)
            if hit.conversation_id is not None:
                btn.connect(
                    "clicked",
                    lambda _b, cid=hit.conversation_id, t=hit.title: self._vm.select_conversation(
                        cid, t
                    ),
                )
            listbox.append(btn)

    def _is_open_on(self, bucket: ConversationBucket) -> bool:
        return bool(self._vm.props.dropdown_open) and str(self._vm.props.active_tab) == bucket.value

    @staticmethod
    def _format_summary_line(raw: str) -> str:
        if not raw:
            return ""
        cleaned = re.sub(r"[`*_#|>-]+", " ", raw)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:80]

    @staticmethod
    def _clear_listbox(listbox: Gtk.ListBox) -> None:
        child = listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            listbox.remove(child)
            child = nxt
