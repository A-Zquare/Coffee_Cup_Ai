# GNOME Extension Engineering Skill

## Purpose

Build the GNOME Shell extension that places the assistant icon in the top panel. The extension launches and focuses the Python application. It contains no AI logic, no network access, and no database access. This skill complements `system-architecture` with extension-specific isolation rules.

## Target stack

- GNOME Shell extension written in JavaScript for GNOME 45+ (ESM `extension.js`).
- `St`, `Main.panel`, `GLib`, `Gio` from the Shell runtime only.
- Launch the assistant via `Gio.Subprocess` or `Gio.AppInfo.launch_default_for_uri` on a registered desktop entry.
- Package metadata in `metadata.json` with `shell-version`, `uuid`, `name`, `description`.

## Mandatory practices

1. Keep the extension under 200 lines of JavaScript. Anything larger belongs in the Python app.
2. Expose exactly one panel button with an icon and a tooltip.
3. Left-click launches the assistant if it is not running, or focuses the existing window if it is.
4. Right-click opens a small menu with two items: `New Conversation` and `Quit Assistant`.
5. Detect a running assistant with a Unix domain socket probe or a lock file under `$XDG_RUNTIME_DIR`. Never poll the network.
6. Register a desktop entry so the extension and the Flatpak share one launch path.
7. Handle extension disable by removing the panel button and leaving any running assistant untouched.
8. Declare `session-modes: ["user"]` in `metadata.json`. The extension never runs in lock or unlock screens.
9. Log launch failures through `console.error` only. Never write files from the extension.
10. Ship a `Makefile` or `meson` target that installs to `~/.local/share/gnome-shell/extensions/<uuid>/` and runs `gnome-extensions enable <uuid>`.

## Standards

- Extension sources live under `extension/`.
- `metadata.json` must list every supported Shell version explicitly.
- No external npm packages. Shell runtime APIs only.
- Code passes `eslint` with the GNOME Shell plugin configuration.

## Prohibited practices

- Never import Python, call an LLM, read SQLite, or touch Secret Service from the extension.
- Never open sockets to the assistant except the documented local launch/focus protocol.
- Never persist conversation data, prompts, or model output in extension settings.
- Never run shell commands with user-controlled strings.
- Never disable or replace other extensions' panel indicators.
- Never request network or filesystem permissions beyond the launch path.

## Completion criteria

- Extension installs, enables, and shows one icon in the top panel.
- Left-click starts or focuses the assistant exactly once per click.
- Right-click menu items work and leave no orphan processes.
- Disabling the extension removes the icon without killing the assistant.
- `eslint` passes and `metadata.json` validates against the GNOME schema.
- A documented process-lifecycle note states that hiding the window is not termination.
