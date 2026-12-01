# Panel UI Engineering Skill

## Purpose

Build the GNOME top-panel AI assistant window with GTK4 and Libadwaita. The UI launches from a panel icon, opens a compact conversation window, streams model responses, and never contains business logic. This skill complements `system-architecture` with panel-specific UI rules.

## Target stack

- GTK4 via PyGObject with Python 3.
- Libadwaita widgets for adaptive layout (`Adw.ApplicationWindow`, `Adw.MessageDialog`, `Adw.ToastOverlay`).
- Asyncio for network calls. GTK main loop stays synchronous.
- CSS via `Gtk.CssProvider` loaded from a single stylesheet file.

## Mandatory practices

1. Keep every GTK signal handler thin. Signal handlers call one application-service method and update one view-model property.
2. Use one `GObject.Object` subclass as the window's view-model. It exposes properties such as `is_busy`, `streaming_text`, and `error_text`. Widgets bind to these properties with `Gtk.Expression` or manual `connect`.
3. Run HTTPX requests with `asyncio` on a dedicated loop. Bridge results back to GTK with `GLib.idle_add`.
4. Disable the send button while a request is in flight. Show a spinner in the header bar.
5. Render streamed tokens by appending to a single `Gtk.TextView` buffer. Never rebuild the whole conversation widget per token.
6. Handle window close explicitly. Closing the window hides it; it does not terminate the process unless the user selects Quit.
7. Load CSS once at application start. Theme colors come from the stylesheet, not inline widget code.
8. Support keyboard navigation: `Ctrl+Enter` sends, `Escape` cancels a stream, `Ctrl+N` clears the conversation.
9. Size the window to a compact panel-adjacent default of 420×640 with a sensible minimum.
10. Announce streaming status to assistive tech with `Gtk.Accessible.update_property`.

## Standards

- Widget classes live under `src/mini_ai_panel/ui/`.
- View-models live under `src/mini_ai_panel/ui/viewmodels/`.
- Each file declares `from __future__ import annotations` and full type annotations.
- Ruff and Mypy pass before a UI change is considered done.
- User-facing strings go through `gettext` for future translation.

## Prohibited practices

- Never place HTTP calls, database queries, or key lookups inside a signal handler.
- Never import `gi` modules from the domain, application, or infrastructure layers.
- Never block the GTK main thread with `time.sleep`, synchronous HTTP, or a synchronous SQLite call.
- Never store conversation text in widget private fields instead of the view-model.
- Never auto-execute a command that a model response contains.
- Never hardcode API keys, model names, or provider URLs in widget code.

## Completion criteria

- Window opens from a panel activation and renders the initial conversation state.
- Send, cancel, clear, and quit flows work with keyboard and mouse.
- Streaming text appends without freezing the UI for more than 16 ms per frame.
- No network, database, or secret call appears in any `ui/` module.
- `pytest` UI tests pass with a mocked view-model.
- `ruff check` and `mypy src/` report no errors.
