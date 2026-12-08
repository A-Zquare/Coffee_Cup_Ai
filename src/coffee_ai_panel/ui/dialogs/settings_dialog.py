"""Tabbed Settings dialog (Provider & Key, Summary Memories, MCP Integrations, Privacy)."""

from __future__ import annotations

import gettext
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from coffee_ai_panel.domain.models import PROVIDER_CATALOG, get_provider_preset  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402

_ = gettext.gettext
_PROVIDERS = tuple(preset.name for preset in PROVIDER_CATALOG)


def build_settings_dialog(
    parent: Gtk.Window,
    vm: AssistantViewModel,
    repo_url: str,
    on_open_donate: Callable[[], None],
    on_quit: Callable[[Gtk.Button], None],
) -> tuple[Adw.Window, Gtk.ListBox, Callable[[], None]]:
    """Build the clean 4-tab Settings dialog and return (dialog, memory_list, refresh_fn)."""
    dialog = Adw.Window(
        title=_("Settings"),
        transient_for=parent,
        modal=False,
        resizable=False,
    )
    dialog.set_default_size(430, 510)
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
    mcp_scroll, mcp_page = _make_tab_page()
    privacy_scroll, privacy_page = _make_tab_page()

    stack.add_titled(provider_scroll, "provider", _("API & Model"))
    stack.add_titled(memory_scroll, "memory", _("Profile"))
    stack.add_titled(mcp_scroll, "integrations", _("MCP"))
    stack.add_titled(privacy_scroll, "privacy", _("Privacy"))

    # --- Tab 1: Provider & Key ---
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
    key_entry.set_visibility(False)
    key_entry.set_property("placeholder-text", _("Enter API Key"))

    syncing_ui = False
    current_models: list[str] = []

    def _update_key_status(provider_name: str) -> None:
        if vm.has_provider_secret(provider_name):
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
                active_model = str(vm.props.active_model_name)
                target_model = (
                    active_model
                    if use_vm_model and active_model in current_models
                    else preset.default_model
                )
                if (
                    use_vm_model
                    and active_model
                    and preset.name == str(vm.props.active_provider_name)
                ):
                    target_model = active_model
                if target_model in current_models:
                    model_combo.set_selected(current_models.index(target_model))
                model_entry.set_text(target_model)
            _update_key_status(provider_name)
        finally:
            syncing_ui = False

    provider_combo.connect(
        "notify::selected",
        lambda _d, _p: None if syncing_ui else _sync_provider_widgets(use_vm_model=False),
    )

    def _on_model_selected(_dd: Gtk.DropDown, _pspec: object) -> None:
        if syncing_ui:
            return
        m_idx = model_combo.get_selected()
        if m_idx < len(current_models):
            model_entry.set_text(current_models[m_idx])

    model_combo.connect("notify::selected", _on_model_selected)

    def _on_save_clicked(_btn: Gtk.Button) -> None:
        idx = provider_combo.get_selected()
        provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
        model = model_entry.get_text().strip()
        api_key = key_entry.get_text().strip()
        vm.configure_provider(provider_name, model or None, api_key or None)
        key_entry.set_text("")
        _update_key_status(provider_name)
        toast_overlay.add_toast(Adw.Toast(title=_("Saved provider & model")))

    def _on_clear_key_clicked(_btn: Gtk.Button) -> None:
        idx = provider_combo.get_selected()
        provider_name = _PROVIDERS[idx] if idx < len(_PROVIDERS) else _PROVIDERS[0]
        vm.clear_provider_secret(provider_name)
        key_entry.set_text("")
        _update_key_status(provider_name)
        toast_overlay.add_toast(Adw.Toast(title=_("API key removed")))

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
    provider_page.append(provider_card)

    # --- Tab 2: Profile & Summary Memories ---
    profile_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    profile_card.add_css_class("mini-ai-settings-card")
    prof_hdr = Gtk.Label(label=_("About You (Shared Across All Chats)"), xalign=0)
    prof_hdr.add_css_class("mini-ai-title")
    prof_sub = Gtk.Label(
        label=_("Coffee uses this summary in every chat so it knows your context like ChatGPT."),
        xalign=0,
    )
    prof_sub.set_wrap(True)
    prof_sub.add_css_class("mini-ai-row-subtitle")

    prof_view = Gtk.TextView()
    prof_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    prof_scroll = Gtk.ScrolledWindow()
    prof_scroll.set_min_content_height(88)
    prof_scroll.set_child(prof_view)

    def _on_save_profile(_btn: Gtk.Button) -> None:
        buf = prof_view.get_buffer()
        start, end = buf.get_bounds()
        vm.save_profile_summary(buf.get_text(start, end, False))
        toast_overlay.add_toast(Adw.Toast(title=_("Saved profile summary")))

    save_prof_btn = Gtk.Button(label=_("Save Summary Profile"))
    save_prof_btn.add_css_class("suggested-action")
    save_prof_btn.connect("clicked", _on_save_profile)

    for widget in (prof_hdr, prof_sub, prof_scroll, save_prof_btn):
        profile_card.append(widget)

    mem_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    mem_card.add_css_class("mini-ai-settings-card")
    auto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    auto_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    auto_text.append(Gtk.Label(label=_("Automatic Long-Term Memory"), xalign=0))
    auto_sub = Gtk.Label(
        label=_("Automatically extracts facts and preferences from chats"),
        xalign=0,
    )
    auto_sub.add_css_class("mini-ai-row-subtitle")
    auto_text.append(auto_sub)
    auto_row.append(auto_text)
    auto_switch = Gtk.Switch(active=bool(vm.props.auto_memory_enabled))
    auto_switch.set_valign(Gtk.Align.CENTER)
    auto_switch.connect("notify::active", lambda sw, _p: vm.set_auto_memory(sw.get_active()))
    auto_row.append(auto_switch)

    mem_scroll = Gtk.ScrolledWindow()
    mem_scroll.set_min_content_height(110)
    mem_scroll.set_vexpand(True)
    mem_list = Gtk.ListBox()
    mem_list.set_selection_mode(Gtk.SelectionMode.NONE)
    mem_scroll.set_child(mem_list)

    for widget in (auto_row, Gtk.Label(label=_("Stored Facts"), xalign=0), mem_scroll):
        mem_card.append(widget)
    memory_page.append(profile_card)
    memory_page.append(mem_card)

    # --- Tab 3: MCP Integrations ---
    mcp_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    mcp_card.add_css_class("mini-ai-settings-card")
    mcp_hdr = Gtk.Label(label=_("MCP Integrations"), xalign=0)
    mcp_hdr.add_css_class("mini-ai-title")
    mcp_sub = Gtk.Label(
        label=_("Opt-in tools Coffee can read when you type @files or @search in chat."),
        xalign=0,
    )
    mcp_sub.set_wrap(True)
    mcp_sub.add_css_class("mini-ai-row-subtitle")
    mcp_card.append(mcp_hdr)
    mcp_card.append(mcp_sub)

    mcp_rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    mcp_card.append(mcp_rows_box)

    dir_lbl = Gtk.Label(label=_("Approved Folder (File Manager MCP)"), xalign=0)
    dir_entry = Gtk.Entry()
    dir_entry.set_text(vm.get_allowed_dir())
    dir_save = Gtk.Button(label=_("Save Approved Folder"))
    dir_save.connect(
        "clicked",
        lambda _b: (
            vm.set_allowed_dir(dir_entry.get_text()),
            toast_overlay.add_toast(Adw.Toast(title=_("Updated File Manager MCP folder"))),
        ),
    )
    mcp_card.append(dir_lbl)
    mcp_card.append(dir_entry)
    mcp_card.append(dir_save)
    mcp_page.append(mcp_card)

    # --- Tab 4: Privacy & App ---
    priv_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    priv_card.add_css_class("mini-ai-settings-card")
    priv_hdr = Gtk.Label(label=_("Secure Data Interchange"), xalign=0)
    priv_hdr.add_css_class("mini-ai-title")
    priv_card.append(priv_hdr)

    def _make_switch_row(
        title_txt: str, sub_txt: str
    ) -> tuple[Gtk.Box, Gtk.Switch]:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        tbox.append(Gtk.Label(label=title_txt, xalign=0))
        slbl = Gtk.Label(label=sub_txt, xalign=0)
        slbl.set_wrap(True)
        slbl.add_css_class("mini-ai-row-subtitle")
        tbox.append(slbl)
        sw = Gtk.Switch()
        sw.set_valign(Gtk.Align.CENTER)
        row.append(tbox)
        row.append(sw)
        return row, sw

    redact_row, redact_sw = _make_switch_row(
        _("Redact Secrets Outbound"),
        _("Masks API keys, tokens, and private keys before sending prompts."),
    )
    share_row, share_sw = _make_switch_row(
        _("Share Profile Memory"),
        _("Include your About You summary across chats."),
    )
    private_row, private_sw = _make_switch_row(
        _("Private Chat Mode"),
        _("Do not save new facts or send profile memory in this session."),
    )

    syncing_privacy = False

    def _on_privacy_changed(_sw: Gtk.Switch, _p: object) -> None:
        if syncing_privacy:
            return
        vm.set_privacy_settings(
            share_profile=share_sw.get_active(),
            redact_secrets=redact_sw.get_active(),
            private_mode=private_sw.get_active(),
        )

    for row_w, sw_w in (
        (redact_row, redact_sw),
        (share_row, share_sw),
        (private_row, private_sw),
    ):
        sw_w.connect("notify::active", _on_privacy_changed)
        priv_card.append(row_w)

    donate_btn = Gtk.Button(label=_("Buy Me a Coffee (UPI)"))
    donate_btn.add_css_class("suggested-action")
    donate_btn.connect("clicked", lambda _b: on_open_donate())

    source_btn = Gtk.Button(label=_("Source Code (GitHub)"))
    source_btn.connect(
        "clicked",
        lambda _b: Gtk.show_uri(dialog, repo_url, Gdk.CURRENT_TIME),
    )

    quit_btn = Gtk.Button(label=_("Quit Background Service"))
    quit_btn.add_css_class("destructive-action")
    quit_btn.connect("clicked", on_quit)

    for widget in (priv_card, donate_btn, source_btn, quit_btn):
        privacy_page.append(widget)

    def _refresh_settings_state() -> None:
        nonlocal syncing_ui, syncing_privacy
        active_provider = str(vm.props.active_provider_name)
        if active_provider in _PROVIDERS:
            syncing_ui = True
            try:
                provider_combo.set_selected(_PROVIDERS.index(active_provider))
            finally:
                syncing_ui = False
        _sync_provider_widgets(use_vm_model=True)

        prof_view.get_buffer().set_text(vm.get_profile_summary())
        auto_switch.set_active(bool(vm.props.auto_memory_enabled))

        priv = vm.get_privacy_settings()
        syncing_privacy = True
        try:
            redact_sw.set_active(priv.redact_secrets_outbound)
            share_sw.set_active(priv.share_profile_memory)
            private_sw.set_active(priv.private_chat_mode)
        finally:
            syncing_privacy = False

        child = mcp_rows_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            mcp_rows_box.remove(child)
            child = nxt
        for integ in vm.list_integrations():
            irow, isw = _make_switch_row(integ.name, integ.description)
            isw.set_active(integ.enabled)
            isw.connect(
                "notify::active",
                lambda sw, _p, iid=integ.id: vm.set_integration_enabled(iid, sw.get_active()),
            )
            mcp_rows_box.append(irow)
        dir_entry.set_text(vm.get_allowed_dir())

    return dialog, mem_list, _refresh_settings_state
