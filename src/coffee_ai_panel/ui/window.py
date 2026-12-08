"""Compact GNOME Quick-Settings-style GTK4/Libadwaita assistant popup window."""

from __future__ import annotations

import gettext
import re
import weakref
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from coffee_ai_panel.application.services import strip_todo_action_tags  # noqa: E402
from coffee_ai_panel.domain.models import (  # noqa: E402
    PROVIDER_CATALOG,
    Conversation,
    ConversationBucket,
    Message,
    SearchHit,
    get_provider_preset,
)
from coffee_ai_panel.ui.coffee_pet import CoffeePetWidget, CoffeePourLoader  # noqa: E402
from coffee_ai_panel.ui.dialogs.donate_dialog import build_donate_dialog  # noqa: E402
from coffee_ai_panel.ui.dialogs.settings_dialog import build_settings_dialog  # noqa: E402
from coffee_ai_panel.ui.panels.todo_panel import TodoPanel  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402
from coffee_ai_panel.ui.widgets.markdown_view import (  # noqa: E402
    _populate_structured_body,
    _set_safe_markup,
)

_ = gettext.gettext
_CSS_LOADED = False
_STYLE_PATH = Path(__file__).resolve().parent / "assets" / "style.css"
_DONATE_QR_PATH = Path(__file__).resolve().parent / "assets" / "donate-upi-qr.png"
_UPI_ID = "adithyen@kotakbank"
_REPO_URL = "https://github.com/A-Zquare/Coffee_Cup_Ai"
_PROVIDERS = tuple(preset.name for preset in PROVIDER_CATALOG)
MAX_VISIBLE_MESSAGES = 20


class PromptComposerProxy:
    """Switches seamlessly between single-line Gtk.Entry and multi-line scrollable TextView."""

    def __init__(
        self,
        single_entry: Gtk.Entry,
        multi_scroll: Gtk.ScrolledWindow,
        multi_view: Gtk.TextView,
    ) -> None:
        self._single = single_entry
        self._scroll = multi_scroll
        self._multi = multi_view
        self._syncing = False
        self._anim_id: int = 0
        self._anim_height: int = 38

    def is_multi(self) -> bool:
        return bool(self._scroll.get_visible())

    def _animate_scroll_height(self, target_h: int, on_done: Any = None) -> None:
        if self._anim_id:
            GLib.source_remove(self._anim_id)
            self._anim_id = 0
        start_h = self._anim_height
        step = 0
        total_steps = 4

        def _tick() -> bool:
            nonlocal step
            step += 1
            t = step / total_steps
            eased = 1.0 - (1.0 - t) ** 2
            h = round(start_h + (target_h - start_h) * eased)
            self._anim_height = h
            self._scroll.set_size_request(-1, h)
            if step >= total_steps:
                self._anim_id = 0
                if on_done is not None:
                    on_done()
                return False
            return True

        self._anim_id = GLib.timeout_add(24, _tick)

    def _show_mode(self, multi: bool, animate: bool = True) -> None:
        if multi:
            self._single.set_visible(False)
            self._scroll.set_visible(True)
            if animate:
                self._anim_height = 38
                self._scroll.set_size_request(-1, 38)
                self._animate_scroll_height(96)
            else:
                self._anim_height = 96
                self._scroll.set_size_request(-1, 96)
        else:
            if animate and self._scroll.get_visible():
                def _finish_hide() -> None:
                    self._scroll.set_visible(False)
                    self._single.set_visible(True)

                self._animate_scroll_height(36, on_done=_finish_hide)
            else:
                self._scroll.set_visible(False)
                self._single.set_visible(True)
                self._anim_height = 36

    def get_text(self) -> str:
        if self.is_multi():
            buf = self._multi.get_buffer()
            start, end = buf.get_bounds()
            return buf.get_text(start, end, False)
        return self._single.get_text()

    def set_text(self, value: str) -> None:
        self._syncing = True
        try:
            use_multi = "\n" in value or len(value) >= 44
            self._single.set_text("" if use_multi else value)
            self._multi.get_buffer().set_text(value if use_multi else "")
            self._show_mode(use_multi, animate=False)
        finally:
            self._syncing = False

    def grab_focus(self) -> bool:
        target: Gtk.Widget = self._multi if self.is_multi() else self._single
        return bool(target.grab_focus())

    def sync_from_single(self) -> None:
        if self._syncing:
            return
        txt = self._single.get_text()
        if "\n" in txt or len(txt) >= 44:
            self._syncing = True
            try:
                self._multi.get_buffer().set_text(txt)
                self._show_mode(True, animate=True)
                self._multi.grab_focus()
                buf = self._multi.get_buffer()
                buf.place_cursor(buf.get_end_iter())
            finally:
                self._syncing = False

    def sync_from_multi(self) -> None:
        if self._syncing:
            return
        buf = self._multi.get_buffer()
        start, end = buf.get_bounds()
        txt = buf.get_text(start, end, False)
        if "\n" not in txt and len(txt) < 38:
            self._syncing = True
            try:
                self._single.set_text(txt)
                self._show_mode(False, animate=False)
                self._single.grab_focus()
                self._single.set_position(-1)
            finally:
                self._syncing = False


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
        self.connect("destroy", self._on_destroy)

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        shell.add_css_class("mini-ai-popup-shell")
        shell.set_overflow(Gtk.Overflow.HIDDEN)
        self._toast_overlay.set_child(shell)

        self._build_header(shell)
        self._build_action_bar(shell)
        self._build_main_stack(shell)
        self._build_composer(shell)
        self._install_shortcuts()
        self._bind_view_model()
        self._refresh_empty_state()

    def allow_close_exit(self) -> None:
        """Permit window destruction during explicit Quit."""
        self._allow_quit = True

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        for attr in (
            "_search_timeout_id",
            "_scroll_idle_id",
            "_scroll_timeout_id",
            "_typing_timer_id",
        ):
            src_id = getattr(self, attr, 0)
            if src_id:
                GLib.source_remove(src_id)
                setattr(self, attr, 0)
        anim_id = getattr(getattr(self, "prompt_entry", None), "_anim_id", 0)
        if anim_id:
            GLib.source_remove(anim_id)
            self.prompt_entry._anim_id = 0

    def get_transcript_text(self) -> str:
        """Return plain-text representation of the visible chat transcript."""
        return "\n\n".join(self._transcript_entries)

    def _build_header(self, root: Gtk.Box) -> None:
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.add_css_class("mini-ai-header")

        self.coffee_pet = CoffeePetWidget(on_pet=self._on_pet_coffee)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_box.set_hexpand(True)

        self._title_label = Gtk.Label(label=_("Coffee"), xalign=0)
        self._title_label.add_css_class("mini-ai-title")
        self._title_label.set_single_line_mode(True)
        self._title_label.set_max_width_chars(28)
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
            self.settings_button,
            hide_btn,
        ):
            header.append(widget)

        root.append(header)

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

        self.todos_button = Gtk.Button(label=_("Todos"))
        self.todos_button.add_css_class("mini-ai-tab-button")
        self.todos_button.set_tooltip_text(_("Tasks, reminders & AI rewrite"))
        self.todos_button.connect("clicked", self._on_todos_clicked)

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
            self.todos_button,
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

    def _build_main_stack(self, root: Gtk.Box) -> None:
        self.main_stack = Gtk.Stack()
        self.main_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.main_stack.set_transition_duration(140)
        self.main_stack.set_vexpand(True)
        self.main_stack.set_hexpand(True)

        self.recent_list = self._make_scrolled_list()
        self.old_list = self._make_scrolled_list()

        search_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        search_box.add_css_class("mini-ai-dropdown-panel")
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_property("placeholder-text", _("Search messages and memories..."))
        self.search_entry.connect("search-changed", self._on_search_changed)
        search_box.append(self.search_entry)
        self.search_list = self._make_scrolled_list()
        search_box.append(self.search_list["scroll"])

        self._build_chat_area(self.main_stack)
        self.todo_panel = TodoPanel(self._vm)
        self.main_stack.add_named(self.recent_list["scroll"], ConversationBucket.RECENT.value)
        self.main_stack.add_named(self.old_list["scroll"], ConversationBucket.OLD.value)
        self.main_stack.add_named(search_box, ConversationBucket.SEARCH.value)
        self.main_stack.add_named(self.todo_panel, ConversationBucket.TODOS.value)
        self.main_stack.set_visible_child_name("chat")

        root.append(self.main_stack)

    @staticmethod
    def _make_scrolled_list() -> dict[str, Any]:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.add_css_class("mini-ai-dropdown-panel")
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll.set_child(listbox)
        return {"scroll": scroll, "list": listbox}

    def _build_chat_area(self, stack: Gtk.Stack) -> None:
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
        stack.add_named(self.chat_scroll, "chat")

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
        self._onboard_key.set_visibility(False)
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

        input_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        input_box.set_hexpand(True)
        input_box.set_valign(Gtk.Align.CENTER)

        single_entry = Gtk.Entry()
        single_entry.set_hexpand(True)
        single_entry.add_css_class("mini-ai-single-entry")
        single_entry.set_placeholder_text(_("Ask anything... (Enter to send)"))
        single_entry.connect("activate", self._on_send_clicked)

        multi_view = Gtk.TextView()
        multi_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        multi_view.set_accepts_tab(False)
        multi_view.set_hexpand(True)
        multi_view.set_top_margin(7)
        multi_view.set_bottom_margin(7)
        multi_view.set_left_margin(12)
        multi_view.set_right_margin(12)
        multi_view.add_css_class("mini-ai-prompt-entry")

        key_ctrl = Gtk.EventControllerKey()

        def _on_prompt_key(
            _ctrl: Gtk.EventControllerKey,
            keyval: int,
            _keycode: int,
            state: Gdk.ModifierType,
        ) -> bool:
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                if not bool(state & Gdk.ModifierType.SHIFT_MASK):
                    self._on_send_clicked(multi_view)
                    return True
            return False

        key_ctrl.connect("key-pressed", _on_prompt_key)
        multi_view.add_controller(key_ctrl)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(-1, 96)
        scroll.set_hexpand(True)
        scroll.set_visible(False)
        scroll.add_css_class("mini-ai-prompt-scroll")
        scroll.set_child(multi_view)

        input_box.append(single_entry)
        input_box.append(scroll)

        self.prompt_entry = PromptComposerProxy(single_entry, scroll, multi_view)
        single_entry.connect("changed", lambda _e: self.prompt_entry.sync_from_single())
        multi_view.get_buffer().connect("changed", lambda _b: self.prompt_entry.sync_from_multi())

        self.cancel_button = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self.cancel_button.set_valign(Gtk.Align.END)
        self.cancel_button.set_tooltip_text(_("Stop streaming (Esc)"))
        self.cancel_button.set_sensitive(False)
        self.cancel_button.set_visible(False)
        self.cancel_button.connect("clicked", self._on_cancel_clicked)

        self.send_button = Gtk.Button(label=_("Send"))
        self.send_button.set_valign(Gtk.Align.END)
        self.send_button.add_css_class("suggested-action")
        self.send_button.add_css_class("mini-ai-send-btn")
        self.send_button.connect("clicked", self._on_send_clicked)

        composer.append(input_box)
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

    def _on_todos_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_open_on(ConversationBucket.TODOS):
            self._vm.close_dropdown()
        else:
            self._vm.open_todos_panel()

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
        else:
            app = self.get_application()
            trim_fn = getattr(app, "_trim_memory", None)
            if callable(trim_fn):
                GLib.idle_add(lambda: trim_fn() and False)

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
        if ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_N):
            self._on_new_clicked(self.new_button)
            return True
        if ctrl and keyval in (Gdk.KEY_k, Gdk.KEY_K):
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
            dialog, mem_list, refresh_fn = build_settings_dialog(
                parent=self,
                vm=self._vm,
                repo_url=_REPO_URL,
                on_open_donate=self._open_donate_dialog,
                on_quit=self._on_quit_clicked,
            )
            self._memory_list = mem_list
            self._settings_refresh = refresh_fn
            self._settings_dialog = dialog

        if self._settings_refresh is not None:
            self._settings_refresh()
        self._vm.load_memories()
        self._settings_dialog.present()

    def _open_donate_dialog(self) -> None:
        if self._donate_dialog is None:
            self._donate_dialog = build_donate_dialog(
                parent=self,
                upi_id=_UPI_ID,
                qr_path=_DONATE_QR_PATH,
                on_copy_upi=self._copy_text,
            )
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
                full = strip_todo_action_tags("".join(self._active_stream_chunks))
                bubble = self._active_stream_label.get_parent()
                if isinstance(bubble, Gtk.Box):
                    bubble.remove(self._active_stream_label)
                    structured = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                    _populate_structured_body(structured, full)
                    bubble.append(structured)
                    bubble._coffee_raw_text = full
                else:
                    _set_safe_markup(self._active_stream_label, full)
                if self._transcript_entries:
                    self._transcript_entries[-1] = f"{_('Coffee')}: {full}"
                self.coffee_pet.set_state("happy")
                self._scroll_to_bottom()
            else:
                if self._active_stream_label is not None:
                    bubble = self._active_stream_label.get_parent()
                    if isinstance(bubble, Gtk.Widget) and bubble.get_parent() is self.chat_box:
                        self.chat_box.remove(bubble)
                    if (
                        self._transcript_entries
                        and self._transcript_entries[-1] == f"{_('Coffee')}: "
                    ):
                        self._transcript_entries.pop()
                self._refresh_empty_state()
            self._active_stream_label = None
            self._active_stream_chunks = []

    def _on_vm_error_changed(self, _obj: object, _pspec: object) -> None:
        err = str(self._vm.props.error_text)
        if err:
            self.coffee_pet.set_state("error")
            self._toast_overlay.add_toast(Adw.Toast(title=err))

    def _sync_active_view(self) -> None:
        tab = str(self._vm.props.active_tab)
        panel_open = bool(self._vm.props.dropdown_open)
        if panel_open and tab in (
            ConversationBucket.RECENT.value,
            ConversationBucket.OLD.value,
            ConversationBucket.SEARCH.value,
            ConversationBucket.TODOS.value,
        ):
            self.main_stack.set_visible_child_name(tab)
            highlighted = tab
        else:
            self.main_stack.set_visible_child_name("chat")
            highlighted = ConversationBucket.NEW.value
        for btn, target in (
            (self.new_button, ConversationBucket.NEW.value),
            (self.recent_button, ConversationBucket.RECENT.value),
            (self.old_button, ConversationBucket.OLD.value),
            (self.todos_button, ConversationBucket.TODOS.value),
            (self.search_button, ConversationBucket.SEARCH.value),
        ):
            if highlighted == target:
                btn.add_css_class("active-tab")
            else:
                btn.remove_css_class("active-tab")

    def _on_vm_dropdown_changed(self, _obj: object, _pspec: object) -> None:
        self._sync_active_view()

    def _on_vm_tab_changed(self, _obj: object, _pspec: object) -> None:
        self._sync_active_view()

    def _on_vm_title_changed(self, _obj: object, _pspec: object) -> None:
        clean = " ".join(str(self._vm.props.active_conversation_title).split())
        self._title_label.set_label(clean or _("New Conversation"))

    def _on_token_received(self, token: str) -> None:
        if not self._active_stream_chunks and not token.strip():
            return
        if self._active_stream_label is None:
            self._active_stream_chunks = []
            self._active_stream_label = self._append_bubble("assistant", "")
        self._active_stream_chunks.append(token)
        if self._transcript_entries:
            self._transcript_entries[-1] = f"{_('Coffee')}: {''.join(self._active_stream_chunks)}"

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
            bubble_ref = weakref.ref(bubble)
            lbl_ref = weakref.ref(body_lbl)

            def _on_copy(_b: Gtk.Button, br=bubble_ref, lr=lbl_ref) -> None:
                b_obj = br()
                l_obj = lr()
                raw = getattr(b_obj, "_coffee_raw_text", "") if b_obj is not None else ""
                if not raw and l_obj is not None:
                    raw = l_obj.get_text()
                self._copy_text(raw)

            copy_btn.connect("clicked", _on_copy)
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
            clean_title = " ".join(conv.title.split())
            title_lbl = Gtk.Label(label=clean_title, xalign=0)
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
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            hit_title = " ".join(f"[{hit.source_type}] {hit.title}".split())
            title_lbl = Gtk.Label(label=hit_title, xalign=0)
            title_lbl.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
            title_lbl.set_single_line_mode(True)
            title_lbl.set_max_width_chars(44)
            sub = Gtk.Label(label=" ".join(hit.snippet.split()), xalign=0)
            sub.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
            sub.set_single_line_mode(True)
            sub.set_max_width_chars(44)
            sub.add_css_class("mini-ai-row-subtitle")
            vbox.append(title_lbl)
            vbox.append(sub)
            if hit.conversation_id is not None:
                btn = Gtk.Button(hexpand=True)
                btn.add_css_class("flat")
                btn.set_child(vbox)
                btn.connect(
                    "clicked",
                    lambda _b, cid=hit.conversation_id, t=hit.title: (
                        self._vm.select_conversation(cid, t)
                    ),
                )
                listbox.append(btn)
            else:
                listbox.append(vbox)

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
