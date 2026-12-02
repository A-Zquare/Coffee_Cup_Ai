"""CLI entrypoint for Mini AI in Panel."""

from __future__ import annotations

import os
import sys

_SNAP_POLLUTED_VARS = (
    "GTK_PATH",
    "GTK_EXE_PREFIX",
    "GTK_IM_MODULE_FILE",
    "GTK_MODULES",
    "GIO_MODULE_DIR",
    "GDK_PIXBUF_MODULE_FILE",
    "GDK_PIXBUF_MODULEDIR",
    "GSETTINGS_SCHEMA_DIR",
    "LOCPATH",
    "SNAP_LIBRARY_PATH",
)


def _sanitize_snap_gtk_env() -> None:
    """Strip Snap-injected GTK/GIO paths before loading host PyGObject/GTK4."""
    for var in _SNAP_POLLUTED_VARS:
        val = os.environ.get(var, "")
        if "/snap/" in val or (var == "GTK_MODULES" and "SNAP" in os.environ):
            os.environ.pop(var, None)
    orig_xdg = os.environ.get("XDG_DATA_DIRS_VSCODE_SNAP_ORIG")
    if orig_xdg:
        os.environ["XDG_DATA_DIRS"] = orig_xdg


def main(argv: list[str] | None = None) -> int:
    """Launch or toggle the assistant application (GTK4 on Linux, Qt6 tray on Windows)."""
    if sys.platform == "win32":
        from coffee_ai_panel.ui.windows_app import run_windows_app

        return run_windows_app()

    _sanitize_snap_gtk_env()
    raw_args = list(sys.argv if argv is None else argv)
    if "--toggle" in raw_args:
        from coffee_ai_panel.infrastructure.ipc import send_ipc_command

        try:
            send_ipc_command("toggle")
            return 0
        except Exception as exc:
            import logging

            logging.getLogger(__name__).debug("IPC toggle fallback to DBus: %s", exc)
            try:
                from gi.repository import Gio, GLib

                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                owners = bus.call_sync(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "NameHasOwner",
                    GLib.Variant("(s)", ("io.github.coffe-cup-ai",)),
                    GLib.VariantType("(b)"),
                    Gio.DBusCallFlags.NONE,
                    500,
                    None,
                )
                if owners.unpack()[0]:
                    bus.call_sync(
                        "io.github.coffe-cup-ai",
                        "/io/github/coffe_cup_ai",
                        "org.gtk.Actions",
                        "Activate",
                        GLib.Variant("(sava{sv})", ("toggle", [], {})),
                        None,
                        Gio.DBusCallFlags.NONE,
                        1000,
                        None,
                    )
                    return 0
            except Exception as dbus_exc:
                logging.getLogger(__name__).debug("DBus toggle fallback failed: %s", dbus_exc)

    from gi.repository import GLib

    GLib.set_prgname("io.github.coffe-cup-ai")
    from coffee_ai_panel.ui.app import AssistantApplication

    start_hidden = "--hidden" in raw_args or "--background" in raw_args
    gtk_args = [arg for arg in raw_args if arg not in ("--hidden", "--background", "--toggle")]
    app = AssistantApplication(start_hidden=start_hidden)
    return int(app.run(gtk_args))


if __name__ == "__main__":
    raise SystemExit(main())
