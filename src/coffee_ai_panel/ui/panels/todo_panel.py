"""Todo list panel with quick reminder scheduling and AI task rewriting."""

from __future__ import annotations

import gettext
import time
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from coffee_ai_panel.domain.models import TodoItem  # noqa: E402
from coffee_ai_panel.ui.viewmodels.assistant_vm import AssistantViewModel  # noqa: E402

_ = gettext.gettext
_REMINDER_OPTIONS: tuple[tuple[str, int | None], ...] = (
    ("No reminder", None),
    ("In 15 min", 15 * 60 * 1000),
    ("In 1 hour", 60 * 60 * 1000),
    ("In 3 hours", 3 * 60 * 60 * 1000),
)


class TodoPanel(Gtk.Box):
    """Compact Todo & Reminder manager with one-click AI task rewriting."""

    def __init__(self, view_model: AssistantViewModel) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._vm = view_model
        self._rewriting_ids: set[int] = set()
        self.add_css_class("mini-ai-dropdown-panel")
        self.set_vexpand(True)

        add_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_card.add_css_class("mini-ai-settings-card")

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._title_entry = Gtk.Entry()
        self._title_entry.set_hexpand(True)
        self._title_entry.set_placeholder_text(_("Add a task or rough note..."))
        self._title_entry.connect("activate", self._on_add_clicked)

        add_btn = Gtk.Button(label=_("Add"))
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", self._on_add_clicked)
        top_row.append(self._title_entry)
        top_row.append(add_btn)

        rem_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rem_lbl = Gtk.Label(label=_("Reminder:"), xalign=0)
        rem_lbl.add_css_class("mini-ai-row-subtitle")
        self._reminder_dd = Gtk.DropDown.new_from_strings(
            [_(label) for label, _offset in _REMINDER_OPTIONS]
        )
        self._reminder_dd.set_hexpand(True)
        rem_row.append(rem_lbl)
        rem_row.append(self._reminder_dd)

        add_card.append(top_row)
        add_card.append(rem_row)
        self.append(add_card)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll.set_child(self._list)
        self.append(scroll)

        self._vm.connect_todos_changed(self.refresh)
        self._vm.connect("notify::error-text", self._on_vm_error)

    def _on_vm_error(self, _obj: object, _pspec: object) -> None:
        if str(self._vm.props.error_text) and self._rewriting_ids:
            self._rewriting_ids.clear()
            self.refresh()

    def _on_add_clicked(self, _widget: Gtk.Widget) -> None:
        title = self._title_entry.get_text().strip()
        if not title:
            return
        idx = self._reminder_dd.get_selected()
        offset = _REMINDER_OPTIONS[idx][1] if idx < len(_REMINDER_OPTIONS) else None
        due_at_ms = int(time.time() * 1000) + offset if offset is not None else None
        self._vm.add_todo(title=title, notes="", due_at_ms=due_at_ms)
        self._title_entry.set_text("")
        self._reminder_dd.set_selected(0)

    def refresh(self) -> None:
        """Re-render todo rows from ViewModel state."""
        self._rewriting_ids.clear()
        child = self._list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._list.remove(child)
            child = nxt

        if not self._vm.todos:
            empty = Gtk.Label(
                label=_("No tasks yet — add one above or ask Coffee to rewrite it."),
                xalign=0,
            )
            empty.set_wrap(True)
            empty.add_css_class("mini-ai-row-subtitle")
            self._list.append(empty)
            return

        for item in self._vm.todos:
            self._list.append(self._build_row(item))

    def _build_row(self, item: TodoItem) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("mini-ai-todo-row")
        if item.completed:
            row.add_css_class("mini-ai-todo-done")

        check = Gtk.CheckButton(active=item.completed)
        check.set_valign(Gtk.Align.START)
        check.connect(
            "toggled",
            lambda btn, tid=item.id: self._vm.toggle_todo(tid, btn.get_active()),
        )

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title_lbl = Gtk.Label(label=item.title, xalign=0)
        title_lbl.set_wrap(True)
        title_lbl.set_wrap_mode(2)
        text_col.append(title_lbl)

        if item.notes:
            notes_lbl = Gtk.Label(label=item.notes, xalign=0)
            notes_lbl.set_wrap(True)
            notes_lbl.set_wrap_mode(2)
            notes_lbl.add_css_class("mini-ai-row-subtitle")
            text_col.append(notes_lbl)

        if item.due_at_ms is not None:
            due_str = datetime.fromtimestamp(item.due_at_ms / 1000.0).strftime("%b %d %H:%M")
            badge_text = _("Reminded") if item.reminded else _("Remind at {t}").format(t=due_str)
            badge = Gtk.Label(label=badge_text, xalign=0)
            badge.set_halign(Gtk.Align.START)
            badge.add_css_class("mini-ai-badge-pill")
            text_col.append(badge)

        rewrite_btn = Gtk.Button(icon_name="document-edit-symbolic")
        rewrite_btn.add_css_class("flat")
        rewrite_btn.set_valign(Gtk.Align.START)
        rewrite_btn.set_tooltip_text(_("AI Rewrite into clear steps"))
        rewrite_btn.set_sensitive(
            item.id not in self._rewriting_ids and not bool(self._vm.props.is_busy)
        )

        def _on_rewrite(
            btn: Gtk.Button,
            tid: int = item.id,
            t: str = item.title,
            n: str = item.notes,
        ) -> None:
            if bool(self._vm.props.is_busy) or tid in self._rewriting_ids:
                return
            self._rewriting_ids.add(tid)
            btn.set_sensitive(False)
            self._vm.rewrite_todo_with_ai(tid, t, n)

        rewrite_btn.connect("clicked", _on_rewrite)

        del_btn = Gtk.Button(icon_name="user-trash-symbolic")
        del_btn.add_css_class("flat")
        del_btn.set_valign(Gtk.Align.START)
        del_btn.set_tooltip_text(_("Delete task"))
        del_btn.connect("clicked", lambda _b, tid=item.id: self._vm.delete_todo(tid))

        row.append(check)
        row.append(text_col)
        row.append(rewrite_btn)
        row.append(del_btn)
        return row
