"""Lightweight DBus StatusNotifierItem tray icon with animated Coffee pixmap."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable

from gi.repository import Gio, GLib

try:
    import cairo
except ImportError:  # pragma: no cover
    cairo = None  # type: ignore[assignment]

_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <signal name="NewIcon"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
  </interface>
</node>
"""

_MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="Status" type="s" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
  </interface>
</node>
"""

_MENU_ITEMS: tuple[tuple[int, str, str], ...] = (
    (1, "Open Coffee", "toggle"),
    (2, "New Conversation", "new_conversation"),
    (3, "Quit Coffee", "quit"),
)


def _render_coffee_pixmap(thinking: bool, frame: int) -> bytes:
    """Render a crisp 22x22 big-endian ARGB32 Coffee icon for StatusNotifierItem."""
    if cairo is None:
        return b""
    size = 22
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)

    # Monochrome white Coffee mug matching GNOME top-panel / Discord tray style
    cr.set_source_rgba(0.95, 0.95, 0.95, 1.0)
    # Mug body
    cr.new_sub_path()
    cr.move_to(4.0, 8.0)
    cr.line_to(15.0, 8.0)
    cr.line_to(15.0, 15.5)
    cr.arc(12.5, 15.5, 2.5, 0.0, math.pi * 0.5)
    cr.line_to(6.5, 18.0)
    cr.arc(6.5, 15.5, 2.5, math.pi * 0.5, math.pi)
    cr.close_path()
    cr.fill()

    # Mug handle
    cr.set_line_width(1.8)
    cr.arc(15.2, 12.2, 2.6, -math.pi * 0.45, math.pi * 0.45)
    cr.stroke()

    # Steam wisps (animated shift when thinking)
    cr.set_line_width(1.4)
    shift = -1.2 if (thinking and frame % 2 == 1) else 0.0
    for sx in (7.5, 11.5):
        cr.move_to(sx, 6.2 + shift)
        cr.curve_to(sx - 1.2, 4.8 + shift, sx + 1.2, 3.6 + shift, sx, 2.2 + shift)
        cr.stroke()

    # Activity dot (Discord-style badge when Coffee is thinking)
    if thinking:
        cr.set_source_rgba(0.98, 0.55, 0.22, 1.0 if frame % 2 == 0 else 0.65)
        cr.arc(17.5, 5.0, 3.0, 0.0, math.tau)
        cr.fill()

    surface.flush()
    raw = bytes(surface.get_data())
    # Convert native little-endian BGRA -> SNI network-order ARGB
    out = bytearray(len(raw))
    out[0::4] = raw[3::4]
    out[1::4] = raw[2::4]
    out[2::4] = raw[1::4]
    out[3::4] = raw[0::4]
    return bytes(out)


class StatusNotifierTray:
    """Register an AppIndicator/StatusNotifierItem icon on the session DBus."""

    def __init__(self, on_command: Callable[[str], None]) -> None:
        self._on_command = on_command
        self._bus: Gio.DBusConnection | None = None
        self._sni_reg_id = 0
        self._menu_reg_id = 0
        self._thinking = False
        self._frame = 0
        self._anim_id = 0
        self._idle_pixmap = _render_coffee_pixmap(False, 0)
        self._think_pixmaps = (
            _render_coffee_pixmap(True, 0),
            _render_coffee_pixmap(True, 1),
        )

    def start(self) -> None:
        """Export StatusNotifierItem + dbusmenu and register with StatusNotifierWatcher."""
        if self._bus is not None:
            return
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            sni_info = Gio.DBusNodeInfo.new_for_xml(_SNI_XML)
            menu_info = Gio.DBusNodeInfo.new_for_xml(_MENU_XML)

            self._sni_reg_id = self._bus.register_object(
                "/StatusNotifierItem",
                sni_info.interfaces[0],
                self._on_sni_call,
                self._on_sni_get_prop,
                None,
            )
            self._menu_reg_id = self._bus.register_object(
                "/Menu",
                menu_info.interfaces[0],
                self._on_menu_call,
                self._on_menu_get_prop,
                None,
            )
            unique = self._bus.get_unique_name() or ""
            if unique:
                self._bus.call(
                    "org.kde.StatusNotifierWatcher",
                    "/StatusNotifierWatcher",
                    "org.kde.StatusNotifierWatcher",
                    "RegisterStatusNotifierItem",
                    GLib.Variant("(s)", (unique,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                    None,
                )
        except Exception as exc:
            logging.getLogger(__name__).debug("Tray icon registration skipped: %s", exc)

    def set_thinking(self, thinking: bool) -> None:
        """Animate the top-panel Coffee icon while Coffee is brewing a reply."""
        if self._thinking == thinking:
            return
        self._thinking = thinking
        if thinking:
            self._frame = 0
            self._emit_new_icon()
            if self._anim_id == 0:
                self._anim_id = GLib.timeout_add(450, self._on_anim_tick)
        else:
            if self._anim_id != 0:
                GLib.source_remove(self._anim_id)
                self._anim_id = 0
            self._emit_new_icon()

    def _on_anim_tick(self) -> bool:
        if not self._thinking:
            self._anim_id = 0
            return False
        self._frame = (self._frame + 1) % 2
        self._emit_new_icon()
        return True

    def _emit_new_icon(self) -> None:
        if self._bus is None:
            return
        try:
            self._bus.emit_signal(
                None,
                "/StatusNotifierItem",
                "org.kde.StatusNotifierItem",
                "NewIcon",
                None,
            )
        except Exception as exc:
            logging.getLogger(__name__).debug("NewIcon emit skipped: %s", exc)

    def stop(self) -> None:
        """Unregister exported DBus objects and stop any animation timer."""
        if self._anim_id != 0:
            GLib.source_remove(self._anim_id)
            self._anim_id = 0
        if self._bus is None:
            return
        if self._sni_reg_id:
            self._bus.unregister_object(self._sni_reg_id)
            self._sni_reg_id = 0
        if self._menu_reg_id:
            self._bus.unregister_object(self._menu_reg_id)
            self._menu_reg_id = 0
        self._bus = None

    def _on_sni_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        _params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method in ("Activate", "SecondaryActivate"):
            self._on_command("toggle")
        invocation.return_value(None)

    def _on_sni_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> GLib.Variant | None:
        if prop == "IconPixmap":
            data = (
                self._think_pixmaps[self._frame % 2]
                if self._thinking
                else self._idle_pixmap
            )
            if data:
                return GLib.Variant("a(iiay)", [(22, 22, data)])
            return GLib.Variant("a(iiay)", [])

        props: dict[str, GLib.Variant] = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "coffee-ai-panel"),
            "Title": GLib.Variant("s", "Coffee AI"),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", "io.github.coffe-cup-ai"),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", "/Menu"),
        }
        return props.get(prop)

    def _on_menu_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "GetLayout":
            children = [
                GLib.Variant(
                    "(ia{sv}av)",
                    (
                        item_id,
                        {
                            "label": GLib.Variant("s", label),
                            "enabled": GLib.Variant("b", True),
                            "visible": GLib.Variant("b", True),
                        },
                        [],
                    ),
                )
                for item_id, label, _cmd in _MENU_ITEMS
            ]
            root = (0, {"children-display": GLib.Variant("s", "submenu")}, children)
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (1, root)))
            return

        if method == "GetGroupProperties":
            ids, _prop_names = params.unpack()
            res = []
            for item_id, label, _cmd in _MENU_ITEMS:
                if not ids or item_id in ids:
                    res.append(
                        (
                            item_id,
                            {
                                "label": GLib.Variant("s", label),
                                "enabled": GLib.Variant("b", True),
                                "visible": GLib.Variant("b", True),
                            },
                        )
                    )
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
            return

        if method == "Event":
            item_id, event_id, _data, _ts = params.unpack()
            if event_id == "clicked":
                for mid, _label, cmd in _MENU_ITEMS:
                    if mid == item_id:
                        self._on_command(cmd)
                        break
            invocation.return_value(None)
            return

        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return

        invocation.return_value(None)

    def _on_menu_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> GLib.Variant | None:
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "Status":
            return GLib.Variant("s", "normal")
        return None
