"""Buy Me a Coffee (UPI) support dialog."""

from __future__ import annotations

import gettext
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

_ = gettext.gettext


def build_donate_dialog(
    parent: Gtk.Window,
    upi_id: str,
    qr_path: Path,
    on_copy_upi: Callable[[str], None],
) -> Adw.Window:
    """Create the reusable non-modal Buy Me a Coffee dialog."""
    dialog = Adw.Window(
        transient_for=parent,
        modal=False,
        resizable=False,
        title=_("Buy Me a Coffee"),
        default_width=320,
        default_height=360 if qr_path.exists() else 210,
    )
    dialog.set_hide_on_close(True)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    outer.append(Adw.HeaderBar())

    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for setter in (
        body.set_margin_top,
        body.set_margin_bottom,
        body.set_margin_start,
        body.set_margin_end,
    ):
        setter(14)

    intro_text = _(
        "Support Coffee AI development — scan with any UPI app or copy the UPI ID."
    )
    intro = Gtk.Label(label=intro_text, xalign=0.5)
    intro.set_justify(Gtk.Justification.CENTER)
    intro.set_wrap(True)
    intro.add_css_class("mini-ai-row-subtitle")
    body.append(intro)

    if qr_path.exists():
        qr_pic = Gtk.Picture.new_for_filename(str(qr_path))
        qr_pic.set_can_shrink(True)
        qr_pic.set_size_request(190, 190)
        qr_pic.set_halign(Gtk.Align.CENTER)
        body.append(qr_pic)

    upi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    upi_row.set_halign(Gtk.Align.CENTER)
    upi_lbl = Gtk.Label(label=f"UPI ID: {upi_id}")
    upi_lbl.set_selectable(True)
    upi_lbl.add_css_class("mini-ai-title")
    copy_upi_btn = Gtk.Button(label=_("Copy UPI ID"))
    copy_upi_btn.add_css_class("suggested-action")
    copy_upi_btn.connect("clicked", lambda _b: on_copy_upi(upi_id))
    upi_row.append(upi_lbl)
    upi_row.append(copy_upi_btn)
    body.append(upi_row)

    outer.append(body)
    dialog.set_content(outer)
    return dialog
