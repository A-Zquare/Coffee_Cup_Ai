"""Compact GTK4/Libadwaita assistant popup window with New/Recent/Old/Search panel."""

from __future__ import annotations

import gettext
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from mini_ai_panel.domain.models import (  # noqa: E402
    PROVIDER_CATALOG,
    Conversation,
    ConversationBucket,
    Message,
    SearchHit,
    get_provider_preset,
)
from mini_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402

_ = gettext.gettext
_CSS_LOADED = False
_STYLE_PATH = Path(__file__).resolve().parent / "assets" / "style.css"
_PROVIDERS = tuple(preset.name for preset in PROVIDER_CATALOG)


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
    """Compact panel-adjacent assistant window (420x640)."""

    def __init__(self, application: Adw.Application, view_model: AssistantViewModel) -> None:
        super().__init__(application=application, title=_("Mini AI Assistant"))
        load_css_once()
        self._vm = view_model
        self._allow_quit = False
        self._search_timeout_id: int = 0
        self._settings_dialog: Adw.Window | None = None
        self._memory_list: Gtk.ListBox | None = None
        self._settings_refresh: Any = None

        self.set_default_size(420, 640)
        self.set_size_request(360, 480)
        self.add_css_class("mini-ai-panel-window")
        self.connect("close-request", self._on_close_request)

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._toast_overlay.set_child(root)

        self._build_header(root)
        self._build_action_bar(root)
        self._build_dropdown_panel(root)
        self._build_chat_area(root)
        self._build_composer(root)
        self._install_shortcuts()
        self._bind_view_model()

    def allow_close_exit(self) -> None:
        """Permit window destruction during explicit Quit."""
        self._allow_quit = True

    def _build_header(self, root: Gtk.Box) -> None:
        header = Adw.HeaderBar()
        self._title_widget = Adw.WindowTitle(title=_("Mini AI"), subtitle=self._ready_subtitle())
        header.set_title_widget(self._title_widget)

        self.spinner = Gtk.Spinner()
        header.pack_start(self.spinner)

        self.settings_button = Gtk.Button(icon_name="emblem-system-symbolic")
        self.settings_button.set_tooltip_text(_("Provider & Memory Settings"))
        self.settings_button.connect("clicked", self._on_settings_clicked)
        header.pack_end(self.settings_button)

        quit_btn = Gtk.Button(icon_name="application-exit-symbolic")
        quit_btn.set_tooltip_text(_("Quit Assistant"))
        quit_btn.connect("clicked", self._on_quit_clicked)
        header.pack_end(quit_btn)

        root.append(header)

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

        self.old_button = Gtk.Button(label=_("Old"))
        self.old_button.add_css_class("mini-ai-tab-button")
        self.old_button.set_tooltip_text(_("Show older conversations"))
        self.old_button.connect("clicked", self._on_old_clicked)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self.search_button = Gtk.Button(icon_name="system-search-symbolic", label=_("Search"))
        self.search_button.add_css_class("mini-ai-tab-button")
        self.search_button.set_tooltip_text(_("Search history and memory (Ctrl+K)"))
        self.search_button.connect("clicked", self._on_search_clicked)

        for widget in (
            self.new_button,
            self.recent_button,
            self.old_button,
            spacer,
            self.search_button,
        ):
            bar.append(widget)
        root.append(bar)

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

        recent_box, self.clear_recent_button = self._make_bucket_panel(
            _("Recent Conversations"),
            _("Clear Recent"),
            lambda _b: self._vm.clear_recent_conversations(),
            self.recent_list["scroll"],
        )
        old_box, self.clear_old_button = self._make_bucket_panel(
            _("Old & Archived"),
            _("Remove Old"),
            lambda _b: self._vm.clear_old_conversations(),
            self.old_list["scroll"],
        )

        search_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        search_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_hexpand(True)
        self.search_entry.set_placeholder_text(_("Search all chats and memories..."))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("activate", self._on_search_activated)

        self.clear_search_button = Gtk.Button(label=_("Clear"))
        self.clear_search_button.add_css_class("flat")
        self.clear_search_button.set_tooltip_text(_("Clear search query"))
        self.clear_search_button.connect("clicked", self._on_clear_search_clicked)

        search_bar.append(self.search_entry)
        search_bar.append(self.clear_search_button)
        search_box.append(search_bar)
        self.search_list = self._make_scrolled_list()
        search_box.append(self.search_list["scroll"])

        self.dropdown_stack.add_named(recent_box, ConversationBucket.RECENT.value)
        self.dropdown_stack.add_named(old_box, ConversationBucket.OLD.value)
        self.dropdown_stack.add_named(search_box, ConversationBucket.SEARCH.value)

        box.append(self.dropdown_stack)
        root.append(self.dropdown_revealer)

    @staticmethod
    def _make_bucket_panel(
        title: str,
        clear_label: str,
        on_clear: Any,
        scroll_widget: Gtk.Widget,
    ) -> tuple[Gtk.Box, Gtk.Button]:
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl = Gtk.Label(label=title, hexpand=True, xalign=0)
        lbl.add_css_class("mini-ai-row-subtitle")
        clear_btn = Gtk.Button(label=clear_label)
        clear_btn.add_css_class("flat")
        clear_btn.connect("clicked", on_clear)
        header.append(lbl)
        header.append(clear_btn)
        panel.append(header)
        panel.append(scroll_widget)
        return panel, clear_btn

    @staticmethod
    def _make_scrolled_list() -> dict[str, Any]:
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(160)
        scroll.set_max_content_height(240)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll.set_child(listbox)
        return {"scroll": scroll, "list": listbox}

    def _build_chat_area(self, root: Gtk.Box) -> None:
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_hexpand(True)

        self.chat_view = Gtk.TextView()
        self.chat_view.set_editable(False)
        self.chat_view.set_cursor_visible(False)
        self.chat_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.chat_view.add_css_class("mini-ai-chat-view")
        self.chat_buffer = self.chat_view.get_buffer()
        self._role_tag = self.chat_buffer.create_tag("role_label", weight=700)
        self._end_mark = self.chat_buffer.create_mark("end", self.chat_buffer.get_end_iter(), False)

        scroll.set_child(self.chat_view)
        root.append(scroll)

    def _build_composer(self, root: Gtk.Box) -> None:
        composer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        composer.add_css_class("mini-ai-composer")

        self.prompt_entry = Gtk.Entry()
        self.prompt_entry.set_hexpand(True)
        self.prompt_entry.set_placeholder_text(_("Ask Mini AI... (Ctrl+Enter to send)"))
        self.prompt_entry.connect("activate", self._on_send_clicked)

        self.cancel_button = Gtk.Button(label=_("Cancel"))
        self.cancel_button.set_sensitive(False)
        self.cancel_button.connect("clicked", self._on_cancel_clicked)

        self.send_button = Gtk.Button(label=_("Send"))
        self.send_button.add_css_class("suggested-action")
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

    def _on_search_activated(self, entry: Gtk.SearchEntry) -> None:
        query = entry.get_text().strip()
        if query:
            self._vm.record_search(query)
            self._vm.run_search(query)

    def _on_clear_search_clicked(self, _btn: Gtk.Button) -> None:
        self.search_entry.set_text("")
        self._vm.run_search("")
        self.search_entry.grab_focus()

    def _trigger_search(self, query: str) -> bool:
        self._search_timeout_id = 0
        self._vm.run_search(query)
        return False

    def _on_send_clicked(self, _widget: Gtk.Widget) -> None:
        text = self.prompt_entry.get_text()
        if not text.strip() or bool(self._vm.props.is_busy):
            return
        if self.chat_buffer.get_char_count() > 0:
            self._append_chat_line("\n\n")
        self._append_tagged_line(f"{_('You')}: ")
        self._append_chat_line(f"{text}\n")
        self._append_tagged_line(f"{_('Assistant')}: ")
        self.prompt_entry.set_text("")
        self._vm.send_prompt(text)

    def _on_cancel_clicked(self, _btn: Gtk.Button) -> None:
        self._vm.cancel_stream()

    def _on_quit_clicked(self, _btn: Gtk.Button) -> None:
        self.allow_close_exit()
        self.destroy()
        app = self.get_application()
        if app is not None:
            app.quit()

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
            else:
                self._vm.close_dropdown()
            return True
        return False

    # Settings & Memory Review Dialog
    def _open_settings_dialog(self) -> None:
        if self._settings_dialog is None:
            dialog = Adw.Window(title=_("Provider & Memory"), transient_for=self, modal=True)
            dialog.set_default_size(400, 560)
            dialog.connect("close-request", lambda d: d.set_visible(False) or True)

            toast_overlay = Adw.ToastOverlay()
            dialog.set_content(toast_overlay)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            toast_overlay.set_child(outer)

            header = Adw.HeaderBar()
            outer.append(header)

            body_scroll = Gtk.ScrolledWindow()
            body_scroll.set_vexpand(True)
            outer.append(body_scroll)

            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            body.set_margin_top(12)
            body.set_margin_bottom(12)
            body.set_margin_start(12)
            body.set_margin_end(12)
            body_scroll.set_child(body)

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

            key_entry = Gtk.PasswordEntry()
            key_entry.set_show_peek_icon(True)
            key_entry.set_property("placeholder-text", _("Enter API Key (stored in GNOME Keyring)"))

            syncing_ui = False
            current_models: list[str] = []

            def _update_key_status(provider_name: str) -> None:
                preset = get_provider_preset(provider_name)
                needs_key = preset.requires_api_key if preset is not None else True
                key_entry.set_sensitive(needs_key)
                clear_key_btn.set_sensitive(needs_key)
                if not needs_key:
                    key_entry.set_text("")
                    key_entry.set_property(
                        "placeholder-text", _("No API key required for local Ollama")
                    )
                    key_status_label.set_text(_("API key status: Not required (runs locally)"))
                    return
                key_entry.set_property(
                    "placeholder-text", _("Enter API Key (stored in GNOME Keyring)")
                )
                if self._vm.has_provider_secret(provider_name):
                    key_status_label.set_text(_("API key status: Configured"))
                else:
                    key_status_label.set_text(_("API key status: Not set (enter key below)"))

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
                    key_entry.set_text("")
                    _update_key_status(provider_name)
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

            def _on_clear_key_clicked(_btn: Gtk.Button) -> None:
                idx = provider_combo.get_selected()
                provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
                self._vm.delete_provider_secret(provider_name)
                key_entry.set_text("")
                _update_key_status(provider_name)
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

            provider_combo.connect("notify::selected", _on_provider_selected)
            model_combo.connect("notify::selected", _on_model_selected)

            security_note = Gtk.Label(
                label=_("Security: API keys stay in GNOME Keyring only (never local files)."),
                xalign=0,
            )
            security_note.set_wrap(True)
            security_note.add_css_class("mini-ai-security-note")

            provider_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            provider_card.add_css_class("mini-ai-settings-card")
            for widget in (
                Gtk.Label(label=_("AI Provider (Free Tier Supported)"), xalign=0),
                provider_combo,
                hint_label,
                Gtk.Label(label=_("Recommended Free / Efficient Model"), xalign=0),
                model_combo,
                model_entry,
                key_status_label,
                key_entry,
                security_note,
                btn_row,
            ):
                provider_card.append(widget)

            auto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            auto_row.append(
                Gtk.Label(label=_("Automatic Long-Term Memory"), hexpand=True, xalign=0)
            )
            auto_switch = Gtk.Switch(active=bool(self._vm.props.auto_memory_enabled))
            auto_switch.connect(
                "notify::active", lambda sw, _p: self._vm.set_auto_memory(sw.get_active())
            )
            auto_row.append(auto_switch)

            mem_scroll = Gtk.ScrolledWindow()
            mem_scroll.set_min_content_height(130)
            mem_scroll.set_vexpand(True)
            mem_list = Gtk.ListBox()
            mem_list.set_selection_mode(Gtk.SelectionMode.NONE)
            mem_scroll.set_child(mem_list)
            self._memory_list = mem_list

            for widget in (
                provider_card,
                auto_row,
                Gtk.Label(label=_("Stored Long-Term Memories"), xalign=0),
                mem_scroll,
            ):
                body.append(widget)

            self._settings_refresh = _refresh_settings_state
            self._settings_dialog = dialog

        if self._settings_refresh is not None:
            self._settings_refresh()
        self._vm.load_memories()
        self._settings_dialog.present()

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
            self._title_widget.set_subtitle(self._ready_subtitle())

    def _on_vm_busy_changed(self, _obj: object, _pspec: object) -> None:
        busy = bool(self._vm.props.is_busy)
        self.send_button.set_sensitive(not busy)
        self.cancel_button.set_sensitive(busy)
        if busy:
            self.spinner.start()
            self._title_widget.set_subtitle(_("Streaming response..."))
            self.chat_view.update_property(
                [Gtk.AccessibleProperty.LABEL], [_("Assistant is generating a response")]
            )
        else:
            self.spinner.stop()
            self._title_widget.set_subtitle(self._ready_subtitle())
            self.chat_view.update_property(
                [Gtk.AccessibleProperty.LABEL], [_("Assistant response complete")]
            )

    def _on_vm_error_changed(self, _obj: object, _pspec: object) -> None:
        err = str(self._vm.props.error_text)
        if err:
            toast = Adw.Toast(title=err)
            lowered = err.lower()
            if "api key" in lowered or "authentication" in lowered:
                toast.set_button_label(_("Settings"))
                toast.connect("button-clicked", lambda _t: self._open_settings_dialog())
            self._toast_overlay.add_toast(toast)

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
        self._title_widget.set_title(str(self._vm.props.active_conversation_title))

    def _on_token_received(self, token: str) -> None:
        self._append_chat_line(token)

    def _on_conversation_loaded(self, messages: list[Message]) -> None:
        self.chat_buffer.set_text("")
        for idx, msg in enumerate(messages):
            if idx > 0:
                self._append_chat_line("\n\n")
            prefix = _("You") if msg.role.value == "user" else _("Assistant")
            self._append_tagged_line(f"{prefix}: ")
            self._append_chat_line(msg.content)

    def _append_tagged_line(self, text: str) -> None:
        end_iter = self.chat_buffer.get_end_iter()
        self.chat_buffer.insert_with_tags(end_iter, text, self._role_tag)
        self.chat_view.scroll_mark_onscreen(self._end_mark)

    def _append_chat_line(self, text: str) -> None:
        end_iter = self.chat_buffer.get_end_iter()
        self.chat_buffer.insert(end_iter, text)
        self.chat_view.scroll_mark_onscreen(self._end_mark)

    def _refresh_lists_ui(self) -> None:
        self.clear_recent_button.set_sensitive(bool(self._vm.recent_conversations))
        self.clear_old_button.set_sensitive(bool(self._vm.old_conversations))
        self._populate_conv_list(
            self.recent_list["list"],
            self._vm.recent_conversations,
            _("No recent conversations"),
            has_more=self._vm.has_more_recent,
            on_more=self._vm.load_more_recent,
            is_old=False,
        )
        self._populate_conv_list(
            self.old_list["list"],
            self._vm.old_conversations,
            _("No older conversations"),
            has_more=self._vm.has_more_old,
            on_more=self._vm.load_more_old,
            is_old=True,
        )
        self._populate_search_list(self.search_list["list"], self._vm.search_hits)

    def _populate_conv_list(
        self,
        listbox: Gtk.ListBox,
        items: list[Conversation],
        empty_label: str,
        has_more: bool = False,
        on_more: Any = None,
        is_old: bool = False,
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
            title_lbl = Gtk.Label(label=conv.title, xalign=0)
            sub_lbl = Gtk.Label(label=conv.preview or _("Empty conversation"), xalign=0)
            sub_lbl.add_css_class("mini-ai-row-subtitle")
            vbox.append(title_lbl)
            vbox.append(sub_lbl)
            btn.set_child(vbox)
            btn.connect(
                "clicked",
                lambda _b, cid=conv.id, t=conv.title: self._vm.select_conversation(cid, t),
            )
            archive_btn = Gtk.Button(
                icon_name="edit-undo-symbolic" if is_old else "folder-symbolic"
            )
            archive_btn.add_css_class("flat")
            archive_btn.set_tooltip_text(_("Move back to Recent") if is_old else _("Move to Old"))
            archive_btn.connect(
                "clicked",
                lambda _b, cid=conv.id, target=not is_old: self._vm.archive_conversation(
                    cid, archived=target
                ),
            )
            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.set_tooltip_text(_("Delete conversation"))
            del_btn.connect(
                "clicked",
                lambda _b, cid=conv.id: self._vm.delete_conversation(cid),
            )
            row.append(btn)
            row.append(archive_btn)
            row.append(del_btn)
            listbox.append(row)

        if has_more and on_more is not None:
            more_btn = Gtk.Button(label=_("Load more..."))
            more_btn.add_css_class("flat")
            more_btn.connect("clicked", lambda _b: on_more())
            listbox.append(more_btn)

    def _populate_search_list(self, listbox: Gtk.ListBox, hits: list[SearchHit]) -> None:
        self._clear_listbox(listbox)
        active_query = str(self._vm.props.search_query).strip()
        if not active_query:
            if not self._vm.recent_searches:
                hint = Gtk.Label(
                    label=_("Type to search messages, titles, and memories..."),
                    xalign=0,
                )
                hint.add_css_class("mini-ai-row-subtitle")
                listbox.append(hint)
                return

            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            hdr_lbl = Gtk.Label(label=_("Recent Searches"), hexpand=True, xalign=0)
            hdr_lbl.add_css_class("mini-ai-row-subtitle")
            clear_btn = Gtk.Button(label=_("Clear Searches"))
            clear_btn.add_css_class("flat")
            clear_btn.connect("clicked", lambda _b: self._vm.clear_recent_searches())
            header.append(hdr_lbl)
            header.append(clear_btn)
            listbox.append(header)

            for query_text in self._vm.recent_searches:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                q_btn = Gtk.Button(label=query_text, hexpand=True)
                q_btn.add_css_class("flat")
                q_btn.connect("clicked", self._on_recent_search_clicked, query_text)
                rm_btn = Gtk.Button(icon_name="window-close-symbolic")
                rm_btn.add_css_class("flat")
                rm_btn.set_tooltip_text(_("Remove recent search"))
                rm_btn.connect(
                    "clicked", lambda _b, qt=query_text: self._vm.remove_recent_search(qt)
                )
                row.append(q_btn)
                row.append(rm_btn)
                listbox.append(row)
            return

        if not hits:
            listbox.append(Gtk.Label(label=_("No matching results"), xalign=0))
            return
        for hit in hits:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            btn = Gtk.Button(hexpand=True)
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
                    lambda _b, cid=hit.conversation_id, t=hit.title, q=active_query: (
                        self._on_search_hit_clicked(cid, t, q)
                    ),
                )
                del_btn = Gtk.Button(icon_name="user-trash-symbolic")
                del_btn.add_css_class("flat")
                del_btn.set_tooltip_text(_("Delete conversation"))
                del_btn.connect(
                    "clicked",
                    lambda _b, cid=hit.conversation_id: self._vm.delete_conversation(cid),
                )
                row.append(btn)
                row.append(del_btn)
            else:
                row.append(btn)
            listbox.append(row)

    def _on_search_hit_clicked(self, conversation_id: int, title: str, query_text: str) -> None:
        self._vm.record_search(query_text)
        self._vm.select_conversation(conversation_id, title)

    def _on_recent_search_clicked(self, _btn: Gtk.Button, query_text: str) -> None:
        self.search_entry.set_text(query_text)
        self._vm.record_search(query_text)
        self._vm.run_search(query_text)

    def _is_open_on(self, bucket: ConversationBucket) -> bool:
        return bool(self._vm.props.dropdown_open) and str(self._vm.props.active_tab) == bucket.value

    @staticmethod
    def _clear_listbox(listbox: Gtk.ListBox) -> None:
        child = listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            listbox.remove(child)
            child = nxt
